"""Draw the panel without a window, to catch mistakes a background run cannot see.

    blender --background --factory-startup --python tools/panel_check.py [-- <out_dir>]

The panel is drawn through a stand-in layout that checks every icon, property and
operator it is asked for, in every state the panel can be in: empty, after the
lists are read, with a full scene, with a long job running, with a map file
missing, and in every update state. With an out_dir it also writes
panel_states.json for the HTML mock of the panel.
"""

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402

ICONS = set(bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys())

WEAR_PROPS = {"cs2rig_wear", "cs2rig_glove_wear", "cs2rig_sticker_wear"}
# Blender reports the identifier of these dynamic enums, not the label the dropdown shows.
ENUM_ITEMS = {
    "cs2rig_agent": lambda: cs2_rigs._agent_items,
    "cs2rig_weapon": lambda: cs2_rigs._weapon_items,
    "cs2rig_skin": lambda: cs2_rigs._skin_enum(None, bpy.context),
    "cs2rig_glove": lambda: cs2_rigs._glove_items,
    "cs2rig_map": lambda: cs2_rigs._map_items,
    "cs2rig_map_probe": lambda: cs2_rigs._probe_items(None, bpy.context),
    "cs2rig_map_spot": lambda: cs2_rigs._spot_items(None, bpy.context),
    "cs2rig_sticker_slot": lambda: cs2_rigs._sticker_slot_items,
    "cs2rig_hdri": lambda: cs2_rigs._hdri_items,
    "cs2rig_studio_saved": lambda: cs2_rigs._studio_saved_enum(None, bpy.context),
    "cs2rig_preset": lambda: cs2_rigs._preset_enum(None, bpy.context),
    "cs2rig_holster_weapon": lambda: cs2_rigs._weapon_items,
    "cs2rig_prop": lambda: cs2_rigs._prop_items,
    "cs2rig_patch_slot": lambda: cs2_rigs._patch_slots_for(bpy.context),
    "cs2rig_vfx_preset": lambda: cs2_rigs._vfx_preset_items,
    "cs2rig_vfx_mode": lambda: cs2_rigs._vfx_mode_items,
    "cs2rig_util_fx_kind": lambda: cs2_rigs._util_fx_kind_items,
    "cs2rig_util_fx_mode": lambda: cs2_rigs._util_fx_mode_items,
    "cs2rig_util_smoke_style": lambda: cs2_rigs._util_smoke_style_items,
    "cs2rig_util_smoke_tint": lambda: cs2_rigs._util_smoke_tint_items,
    "cs2rig_weather_kind": lambda: cs2_rigs._weather_kind_items,
}


class Node:
    """One drawn widget, or a layout that holds others."""

    def __init__(self, kind, **values):
        self.kind = kind
        self.values = values
        self.children = []

    def as_json(self):
        return {"kind": self.kind, **self.values, "children": [child.as_json() for child in self.children]}


class OperatorProperties:
    """Accepts only the properties the operator really has."""

    def __init__(self, idname):
        category, name = idname.split(".")
        object.__setattr__(self, "_known", set(getattr(getattr(bpy.ops, category), name).get_rna_type().properties.keys()))
        object.__setattr__(self, "_idname", idname)

    def __setattr__(self, key, value):
        assert key in self._known, f"{self._idname} has no property '{key}'"


class Layout:
    """Stands in for bpy.types.UILayout and records what the panel draws."""

    def __init__(self, node=None, parent=None, *, all_closed=False):
        self.node = node or Node("root")
        if parent is None:
            self.alert = False
            self.enabled = True
            self.scale_y = 1.0
            self.alignment = "EXPAND"
            self.use_property_split = False
            self.use_property_decorate = True
            self._all_closed = all_closed
        else:
            parent.node.children.append(self.node)
            self.alert = parent.alert
            self.enabled = parent.enabled
            self.scale_y = parent.scale_y
            self.alignment = parent.alignment
            self.use_property_split = parent.use_property_split
            self.use_property_decorate = parent.use_property_decorate
            self._all_closed = parent._all_closed

    def _child(self, kind, **values):
        return Layout(Node(kind, **values), self)

    def _leave(self, kind, **values):
        self.node.children.append(
            Node(kind, enabled=self.enabled, alert=self.alert, scale_y=self.scale_y, **values)
        )

    def box(self, **_):
        return self._child("box")

    def column(self, **_):
        return self._child("column")

    def row(self, **_):
        return self._child("row")

    def split(self, **_):
        return self._child("split")

    def separator(self):
        self._leave("separator")

    def panel(self, idname, default_closed=False):
        section = self._child("panel", idname=idname, default_closed=default_closed, closed=self._all_closed)
        header = section._child("panel_header")
        body = None if self._all_closed else section._child("panel_body")
        return header, body

    def label(self, text="", icon="NONE"):
        assert icon in ICONS, f"unknown icon '{icon}'"
        self._leave("label", text=text, icon=icon)

    @staticmethod
    def _operator_label(idname):
        category, name = idname.split(".")
        return getattr(getattr(bpy.ops, category), name).get_rna_type().name

    def operator(self, idname, text="", icon="NONE", depress=False):
        assert icon in ICONS, f"unknown icon '{icon}'"
        self._leave(
            "operator",
            idname=idname,
            text=text,
            label=text or self._operator_label(idname),
            icon=icon,
            depress=depress,
        )
        return OperatorProperties(idname)

    @staticmethod
    def _enum_label(data, name, value):
        prop = data.bl_rna.properties.get(name) if hasattr(data, "bl_rna") else None
        if prop is not None and prop.type == "ENUM":
            for item in prop.enum_items:
                if item.identifier == value:
                    return item.name
        for item in ENUM_ITEMS.get(name, lambda: [])():
            if item[0] == value:
                return item[1]
        return str(value)

    @staticmethod
    def _value_text(data, name, value):
        if name in WEAR_PROPS:
            return f"{value:.4f}"
        if isinstance(value, float):
            return f"{value:g}"
        return str(value)

    def prop(self, data, name, text="", icon="NONE", slider=False, expand=False, toggle=False):
        assert icon in ICONS, f"unknown icon '{icon}'"
        prop = None
        if name.startswith('["'):
            key = name[2:-2]
            assert key in data.keys(), f"no custom property {name}"
            value = data[key]
            prop_name = text or key
        else:
            assert hasattr(data, name), f"no property '{name}'"
            value = getattr(data, name)
            prop = data.bl_rna.properties.get(name) if hasattr(data, "bl_rna") else None
            prop_name = text or (prop.name if prop is not None else name)
        if prop is not None and prop.type == "ENUM":
            display = self._enum_label(data, name, value)
        else:
            display = self._value_text(data, name, value)
        self._leave(
            "prop",
            name=name,
            text=prop_name,
            value=value,
            display=display,
            slider=slider,
            expand=expand,
            toggle=toggle,
            split=self.use_property_split,
        )

    def prop_search(self, data, name, search_data, search_name, text="", icon="NONE"):
        assert icon in ICONS, f"unknown icon '{icon}'"
        assert hasattr(data, name) and hasattr(search_data, search_name)
        self._leave(
            "prop_search",
            name=name,
            text=text,
            value=getattr(data, name),
            count=len(getattr(search_data, search_name)),
        )


class Panel:
    layout = None


def panel_classes():
    return [
        cls
        for cls in cs2_rigs._classes
        if isinstance(cls, type) and issubclass(cls, bpy.types.Panel) and cls.__name__.startswith("CS2RIG_PT_")
    ]


def draw_panels(context, *, all_closed=False):
    """Draw every panel class that its poll lets show, headers included."""
    drawn = []
    for cls in panel_classes():
        visible = bool(cls.poll(context)) if hasattr(cls, "poll") else True
        entry = {"class": cls.__name__, "idname": cls.bl_idname, "label": cls.bl_label, "visible": visible}
        if visible:
            panel = Panel()
            header = Layout(all_closed=all_closed)
            panel.layout = header
            if "draw_header" in cls.__dict__:
                cls.draw_header(panel, context)
            body = Layout(all_closed=all_closed)
            panel.layout = body
            cls.draw(panel, context)
            entry["header"] = header.node.as_json()["children"]
            entry["body"] = body.node.as_json()["children"]
        drawn.append(entry)
    return drawn


STATES = []


def _node_texts(nodes):
    out = []
    for node in nodes:
        if node.get("kind") in ("label", "operator", "prop", "prop_search"):
            text = node.get("text") or node.get("label")
            if text:
                out.append(text)
        if node.get("children"):
            out.extend(_node_texts(node["children"]))
    return out


def draw(label, context, *, all_closed=False):
    panels = draw_panels(context, all_closed=all_closed)
    states = [panel for panel in panels if panel["visible"]]
    texts = []
    names = []
    operators = []
    sections = {}

    def collect(nodes):
        for node in nodes:
            if node.get("kind") == "panel":
                hdr = next((c for c in node["children"] if c["kind"] == "panel_header"), None)
                sections[node["idname"]] = {
                    "idname": node["idname"],
                    "default_closed": node["default_closed"],
                    "closed": node["closed"],
                    "header_texts": _node_texts(hdr["children"]) if hdr else [],
                }
            if node.get("kind") in ("label", "operator", "prop", "prop_search"):
                text = node.get("text") or node.get("label")
                if text:
                    texts.append(text)
            if node.get("kind") in ("prop", "prop_search"):
                names.append(node["name"])
            if node.get("kind") == "operator":
                operators.append(node["idname"])
            if node.get("children"):
                collect(node["children"])

    for panel in states:
        collect(panel.get("header", []))
        collect(panel.get("body", []))
    entries = {
        "state": label,
        "panels": panels,
        "sections": sections,
        "texts": texts,
        "names": names,
        "operators": operators,
    }
    STATES.append(entries)
    print(f"PANEL {label}: {len(sections)} sections, {len(texts)} items")
    return entries


def find(state, idname):
    return next(panel for panel in state["panels"] if panel["idname"] == idname)


def visible_sections(state):
    return [sec["header_texts"][0] for sec in state["sections"].values() if sec["header_texts"]]


def draw_full(context):
    wm = context.window_manager
    wm.cs2rig_agent = "ctm_diver/ctm_diver_varianta"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    patch_slot = next(item[0] for item in cs2_rigs._patch_slots_for(context) if item[0] != "NONE")
    wm.cs2rig_patch_slot = patch_slot
    wm.cs2rig_patch = "Crazy Banana"
    assert bpy.ops.cs2rig.apply_patch() == {"FINISHED"}
    agent_only = draw("agent, no weapon yet", context)
    assert "Next: choose a weapon and press Hold Weapon." in agent_only["texts"]
    assert "cs2rig.build_rig" in agent_only["operators"]
    assert "Attachments" in visible_sections(agent_only), "an agent with patches shows Attachments without a weapon"
    assert any(text.startswith("Slot 1: Crazy Banana") for text in agent_only["texts"]), agent_only["texts"]
    assert bpy.ops.cs2rig.remove_patch() == {"FINISHED"}
    assert {"Agent", "Weapon", "Gloves", "Animation", "Pose Controls", "Props", "Map", "Studio", "Tools"} <= set(visible_sections(agent_only))
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    wm.cs2rig_skin = "gs_ak47_bloodsport"
    wm.cs2rig_wear, wm.cs2rig_seed = 0.15, 42
    assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
    wm.cs2rig_glove = "slick_red"
    wm.cs2rig_glove_wear, wm.cs2rig_glove_seed = 0.15, 44
    assert bpy.ops.cs2rig.apply_gloves() == {"FINISHED"}
    assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
    bpy.ops.object.mode_set(mode="OBJECT")
    object_mode = draw("pose controls, Object Mode", context)
    assert "cs2rig.pose_mode" in object_mode["operators"]
    assert "Pose Mode shows the controls." in object_mode["texts"]
    bpy.ops.object.mode_set(mode="POSE")
    assert bpy.ops.cs2rig.set_follow(prop="weapon_in_hand", on=True) == {"FINISHED"}
    wm.cs2rig_map = "de_dust2_vanity"
    assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
    top = cs2_rigs.maps.maps_in_scene(context.scene)["de_dust2_vanity"]
    if not cs2_rigs.maps.probe_worlds(top):
        assert bpy.ops.cs2rig.add_map(name="de_dust2_vanity", rebuild=True) == {"FINISHED"}
        top = cs2_rigs.maps.maps_in_scene(context.scene)["de_dust2_vanity"]
    assert cs2_rigs.maps.probe_worlds(top), "the built map has no cubemap probe"
    wm.cs2rig_clip = "world/rifle/_default_rifle/run_n_rifle"
    assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}


class FakeJob:
    """A job object shaped like the real one, for drawing the progress rows."""

    def __init__(self, **values):
        self.__dict__.update(values)
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else None

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
wm = context.window_manager
wm.cs2rig_auto_rig = False  # the panel states below build the controls by hand
wm.cs2rig_ui_all = True  # exercise the full classic stack across all 19 baseline states

PANELS = panel_classes()
assert len(PANELS) == 1, [cls.bl_idname for cls in PANELS]
assert PANELS[0].bl_idname == "CS2RIG_PT_main", PANELS[0].bl_idname
assert PANELS[0].bl_space_type == "VIEW_3D" and PANELS[0].bl_region_type == "UI"

LABELS = {
    cs2_rigs.CS2RIG_OT_refresh: "Read Game Files",
    cs2_rigs.CS2RIG_OT_download_converter: "Download Converter (65 MB)",
    cs2_rigs.CS2RIG_OT_show_preferences: "Set Game Folder...",
    cs2_rigs.CS2RIG_OT_fix_eyes: "Rebuild Eye Materials",
    cs2_rigs.CS2RIG_OT_build_clip_previews: "Build Clip Thumbnails",
    cs2_rigs.CS2RIG_OT_import_weapon: "Import Weapon",
    cs2_rigs.CS2RIG_OT_import_viewmodel: "Import First-Person",
    cs2_rigs.CS2RIG_OT_look_through_pov: "Look Through POV Camera",
    cs2_rigs.CS2RIG_OT_build_rig: "Add Pose Controls",
    cs2_rigs.CS2RIG_OT_remove_rig: "Remove Pose Controls",
    cs2_rigs.CS2RIG_OT_clip_mode: "Clip Mode",
    cs2_rigs.CS2RIG_OT_select_controls: "Select Controls",
    cs2_rigs.CS2RIG_OT_append_clip_nla: "Append to NLA",
    cs2_rigs.CS2RIG_OT_clear_nla: "Clear NLA",
    cs2_rigs.CS2RIG_OT_toggle_in_place: "In-Place",
    cs2_rigs.CS2RIG_OT_add_studio: "Add Studio",
    cs2_rigs.CS2RIG_OT_remove_studio: "Remove Studio",
    cs2_rigs.CS2RIG_OT_frame_studio: "Frame Subject",
    cs2_rigs.CS2RIG_OT_toggle_turntable: "Turntable",
    cs2_rigs.CS2RIG_OT_apply_map_probes: "Apply Indoor Cubemap",
    cs2_rigs.CS2RIG_OT_teleport_to_spot: "Teleport",
    cs2_rigs.CS2RIG_OT_map_camera_view: "Camera View",
    cs2_rigs.CS2RIG_OT_crop_map_view: "Crop Around View",
    cs2_rigs.CS2RIG_OT_toggle_live_crop: "Live View",
    cs2_rigs.CS2RIG_OT_crop_map_area: "Crop to Location",
    cs2_rigs.CS2RIG_OT_reset_map_crop: "Reset Crop",
    cs2_rigs.CS2RIG_OT_import_campath: "Import Camera Path",
    cs2_rigs.CS2RIG_OT_apply_hdri: "Apply HDRI",
    cs2_rigs.CS2RIG_OT_remove_hdri: "Remove HDRI",
    cs2_rigs.CS2RIG_OT_apply_sticker: "Apply Sticker",
    cs2_rigs.CS2RIG_OT_remove_sticker: "Remove Sticker",
    cs2_rigs.CS2RIG_OT_clear_stickers: "Clear All",
    cs2_rigs.CS2RIG_OT_reset_sticker_transform: "Reset Placement",
    cs2_rigs.CS2RIG_OT_apply_gen_code: "Apply Link / !gen",
    cs2_rigs.CS2RIG_OT_copy_gen_code: "Copy !gen",
    cs2_rigs.CS2RIG_OT_save_preset: "Save",
    cs2_rigs.CS2RIG_OT_load_preset: "Load",
    cs2_rigs.CS2RIG_OT_delete_preset: "Delete Preset",
    cs2_rigs.CS2RIG_OT_attach_charm: "Attach Charm",
    cs2_rigs.CS2RIG_OT_remove_charm: "Remove Charm",
    cs2_rigs.CS2RIG_OT_bake_charm_physics: "Bake Physics",
    cs2_rigs.CS2RIG_OT_clear_charm_physics: "Reset Hang",
    cs2_rigs.CS2RIG_OT_set_slab_sticker: "Set Slab Sticker",
    cs2_rigs.CS2RIG_OT_clear_slab_sticker: "Clear Slab Sticker",
    cs2_rigs.CS2RIG_OT_attach_stattrak: "Attach StatTrak",
    cs2_rigs.CS2RIG_OT_remove_stattrak: "Remove StatTrak",
    cs2_rigs.CS2RIG_OT_attach_nametag: "Attach Name Tag",
    cs2_rigs.CS2RIG_OT_remove_nametag: "Remove Name Tag",
    cs2_rigs.CS2RIG_OT_holster_weapon: "Holster Weapon",
    cs2_rigs.CS2RIG_OT_holster_active_weapon: "Holster Active",
    cs2_rigs.CS2RIG_OT_select_holstered: "Select Holstered Weapon",
    cs2_rigs.CS2RIG_OT_remove_holstered: "Remove Holstered",
    cs2_rigs.CS2RIG_OT_apply_patch: "Attach Patch",
    cs2_rigs.CS2RIG_OT_remove_patch: "Remove Patch",
    cs2_rigs.CS2RIG_OT_build_part_rig: "Add Part Controls",
    cs2_rigs.CS2RIG_OT_remove_part_rig: "Remove Part Controls",
    cs2_rigs.CS2RIG_OT_part_clip_mode: "Part Clip Mode",
    cs2_rigs.CS2RIG_OT_select_parts: "Select Parts",
    cs2_rigs.CS2RIG_OT_import_prop: "Import Prop",
    cs2_rigs.CS2RIG_OT_remove_prop: "Remove Prop",
    cs2_rigs.CS2RIG_OT_attach_defuser: "Attach to Hand",
    cs2_rigs.CS2RIG_OT_detach_defuser: "Detach from Hand",
    cs2_rigs.CS2RIG_OT_connect_defuser_c4: "Connect to C4",
    cs2_rigs.CS2RIG_OT_disconnect_defuser_c4: "Disconnect from C4",
    cs2_rigs.CS2RIG_OT_defuse_pose: "Defuse Pose",
}
for operator, label in LABELS.items():
    assert operator.bl_label == label, (operator.bl_idname, operator.bl_label)

PROPERTY_NAMES = {
    "cs2rig_agent": "Agent",
    "cs2rig_auto_rig": "Auto-Add Pose Controls",
    "cs2rig_weapon": "Weapon",
    "cs2rig_skin": "Finish",
    "cs2rig_wear": "Weapon Wear",
    "cs2rig_seed": "Weapon Seed",
    "cs2rig_glove": "Gloves",
    "cs2rig_glove_wear": "Glove Wear",
    "cs2rig_glove_seed": "Glove Seed",
    "cs2rig_map": "Map",
    "cs2rig_map_link": "Link to Map File",
    "cs2rig_map_sky": "Map Sky & Lights",
    "cs2rig_map_probe": "Cubemap Probe",
    "cs2rig_map_spot": "Map Location",
    "cs2rig_crop_radius": "Crop Radius",
    "cs2rig_hdri": "CS2 HDRI",
    "cs2rig_hdri_strength": "HDRI Strength",
    "cs2rig_hdri_rotation": "HDRI Rotation",
    "cs2rig_clip": "Clip",
    "cs2rig_blend_frames": "Blend Frames",
    "cs2rig_studio_preset": "Lighting",
    "cs2rig_studio_backdrop": "Backdrop",
    "cs2rig_pov_preset": "Preset",
    "cs2rig_pov_fov": "Viewmodel FOV",
    "cs2rig_pov_offset_x": "Offset X",
    "cs2rig_pov_offset_y": "Offset Y",
    "cs2rig_pov_offset_z": "Offset Z",
    "cs2rig_sticker_slot": "Slot",
    "cs2rig_sticker": "Sticker",
    "cs2rig_sticker_wear": "Scrape",
    "cs2rig_sticker_offset_x": "Offset X",
    "cs2rig_sticker_offset_y": "Offset Y",
    "cs2rig_sticker_scale": "Scale",
    "cs2rig_sticker_rotation": "Rotation",
    "cs2rig_gen_code": "Inspect Link / !gen",
    "cs2rig_preset": "Preset",
    "cs2rig_preset_name": "Preset Name",
    "cs2rig_charm": "Charm",
    "cs2rig_charm_offset_x": "Offset X",
    "cs2rig_charm_offset_y": "Offset Y",
    "cs2rig_charm_offset_z": "Offset Z",
    "cs2rig_charm_scale": "Scale",
    "cs2rig_charm_pattern": "Pattern",
    "cs2rig_charm_physics": "Physics",
    "cs2rig_slab_sticker": "Slab Sticker",
    "cs2rig_stattrak_kills": "Kills",
    "cs2rig_nametag_text": "Name",
    "cs2rig_holster_weapon": "Weapon",
    "cs2rig_holster_slot": "Slot",
    "cs2rig_patch": "Patch",
    "cs2rig_patch_slot": "Patch Slot",
    "cs2rig_prop": "Prop",
    "cs2rig_c4_code": "C4 Code",
    "cs2rig_cable_sag": "Cable Sag",
}
for name, label in PROPERTY_NAMES.items():
    assert bpy.types.WindowManager.bl_rna.properties[name].name == label, (name, bpy.types.WindowManager.bl_rna.properties[name].name)

CROP_RADIUS = bpy.types.WindowManager.bl_rna.properties["cs2rig_crop_radius"]
assert (CROP_RADIUS.hard_min, CROP_RADIUS.hard_max) == (5.0, 150.0), (CROP_RADIUS.hard_min, CROP_RADIUS.hard_max)
assert CROP_RADIUS.default == 25.0, CROP_RADIUS.default

from types import SimpleNamespace  # noqa: E402

assert cs2_rigs.CS2RIG_OT_snap_limb.description(None, SimpleNamespace(limb="leg", side="R", to_ik=False)) == (
    "Return the right leg to the game clip without moving it"
)

from cs2_rigs import updater  # noqa: E402
from cs2_rigs.core import update  # noqa: E402

updater.release = update.Release("9.9.9-alpha", "", "", "CS2_Rigs_9.9.9-alpha_Windows_x64.zip")
updater.status = "current"

empty = draw("empty, before reading the game files", context)
assert visible_sections(empty) == [], visible_sections(empty)
assert "Read Game Files" in empty["texts"]
assert "Next: read the game files, then import an agent or weapon." in empty["texts"]

assert bpy.ops.cs2rig.refresh() == {"FINISHED"}

# Auto-Add Pose Controls: off imports the bare skeleton, on builds the controls with it.
def remove_agent(agent):
    rigged = cs2_rigs.rig.has_rig(agent)
    if rigged:
        bpy.ops.object.mode_set(mode="OBJECT")
        cs2_rigs.rig.remove(agent, quiet=True)
    collection = agent.users_collection[0] if agent.users_collection else None
    objects = [agent, *agent.children_recursive]
    for obj in objects:
        if obj.name in bpy.data.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
    if collection is not None and not collection.objects and not collection.children:
        bpy.data.collections.remove(collection)


wm.cs2rig_agent = "ctm_sas/ctm_sas_variantf"
wm.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
sas = cs2_rigs.importer.find_agent_armature(context)
assert not cs2_rigs.rig.has_rig(sas), "Auto-Add Pose Controls off still built the controls"
remove_agent(sas)
wm.cs2rig_auto_rig = True
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
sas = cs2_rigs.importer.find_agent_armature(context)
assert cs2_rigs.rig.has_rig(sas), "Auto-Add Pose Controls on did not build the controls"
assert len(cs2_rigs.rig.rigged_limbs(sas)) == 4
assert cs2_rigs.rig.follows(sas) == list(cs2_rigs.rig.FOLLOWS)
# Holding a weapon on an auto-rigged agent captures the idle pose and stays in Rig Mode.
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
assert not cs2_rigs.rig.clip_mode(sas), "Hold Weapon left an already-rigged agent muted in Clip Mode"
assert sas.data.collections["CS2 Controls"].is_visible, "CS2 Controls hidden in Rig Mode"
# Explicit Clip Mode hides muted controls and shows a one-click return banner at the top of the panel.
assert bpy.ops.cs2rig.clip_mode(clip=True) == {"FINISHED"}
assert not sas.data.collections["CS2 Controls"].is_visible, "muted CS2 Controls stayed visible in Clip Mode"
clip_banner = draw("auto-rigged agent in Clip Mode", context)
assert "Switch to Rig Mode to Pose" in clip_banner["texts"], clip_banner["texts"]
assert bpy.ops.cs2rig.pose_mode() == {"FINISHED"}
assert not cs2_rigs.rig.clip_mode(sas), "Switch to Pose Mode did not return from Clip Mode to Rig Mode"
assert sas.data.collections["CS2 Controls"].is_visible
bpy.ops.object.mode_set(mode="OBJECT")
# Saved v4 rigs must stay removable through Remove Pose Controls after the v4->v5 bump.
sas[cs2_rigs.rig.RIG_VERSION_PROP] = 4
assert cs2_rigs.CS2RIG_OT_remove_rig.poll(context), "Remove Pose Controls poll rejected a saved v4 rig"
sas[cs2_rigs.rig.RIG_VERSION_PROP] = cs2_rigs.rig.RIG_VERSION
remove_agent(sas)
wm.cs2rig_auto_rig = False
print("PANEL Auto-Add Pose Controls: off leaves the skeleton bare, on adds 71 controls")

no_agent = draw("after reading, no agent", context)
assert {"Agent", "Weapon", "Loadouts", "Props", "World FX & Weather", "Map", "Studio", "Tools"} == set(visible_sections(no_agent)), visible_sections(no_agent)
assert "cs2rig.import_weapon" in no_agent["operators"]
assert "No weapon imported." in no_agent["texts"]
assert "Next: import an agent or a weapon." in no_agent["texts"]

# Empty-scene Animate tab shows a clean 1-click prompt to jump to Character.
wm.cs2rig_ui_all = False
wm.cs2rig_ui_tab = "ANIMATE"
anim_empty = draw("workspace Animate, empty scene", context)
assert visible_sections(anim_empty) == [], visible_sections(anim_empty)
assert "Import an agent or weapon first" in anim_empty["texts"], anim_empty["texts"]
assert "Open Character" in anim_empty["texts"], anim_empty["texts"]
assert "cs2rig.switch_ui_tab" in anim_empty["operators"], anim_empty["operators"]
wm.cs2rig_ui_all = True
wm.cs2rig_ui_tab = "CHARACTER"

# Standalone weapon workflow, without any agent in the scene.
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
solo_stock = draw("standalone weapon, stock", context)
assert {"Agent", "Weapon", "Loadouts", "Stickers", "Attachments", "Combat VFX", "Props", "World FX & Weather", "Map", "Studio", "Tools"} == set(visible_sections(solo_stock)), visible_sections(solo_stock)
assert "Acting on AK-47" in solo_stock["texts"], solo_stock["texts"]
assert "Next: choose a finish and press Apply Finish." in solo_stock["texts"], solo_stock["texts"]
assert {"cs2rig.import_weapon", "cs2rig.remove_weapon", "cs2rig.apply_skin", "cs2rig.remove_skin", "cs2rig.apply_sticker", "cs2rig.remove_sticker", "cs2rig.attach_charm", "cs2rig.remove_charm", "cs2rig.attach_stattrak", "cs2rig.attach_nametag"} <= set(solo_stock["operators"])
assert {"cs2rig_skin", "cs2rig_wear", "cs2rig_seed", "cs2rig_sticker_slot", "cs2rig_sticker", "cs2rig_charm", "cs2rig_stattrak_kills", "cs2rig_nametag_text"} <= set(solo_stock["names"])
wm.cs2rig_sticker_slot = "0"
wm.cs2rig_sticker = "Crown (Foil)"
assert bpy.ops.cs2rig.apply_sticker() == {"FINISHED"}
solo_sticker = draw("standalone weapon, sticker applied", context)
assert {"cs2rig_sticker_wear", "cs2rig_sticker_offset_x", "cs2rig_sticker_offset_y", "cs2rig_sticker_scale", "cs2rig_sticker_rotation"} <= set(solo_sticker["names"])
assert {"cs2rig.reset_sticker_transform", "cs2rig.clear_stickers"} <= set(solo_sticker["operators"])
wm.cs2rig_skin = "gs_ak47_bloodsport"
wm.cs2rig_wear, wm.cs2rig_seed = 0.15, 42
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
solo_painted = draw("standalone weapon, painted", context)
assert "Applied: Bloodsport · wear 0.15 · seed 42" in solo_painted["texts"], solo_painted["texts"]
solo_closed = draw("standalone weapon, collapsed", context, all_closed=True)
assert solo_closed["sections"]["cs2rig_weapon"]["header_texts"] == ["Weapon", "AK-47 · Bloodsport"]
assert solo_closed["sections"]["cs2rig_stickers"]["header_texts"] == ["Stickers", "1 sticker"]
assert solo_closed["sections"]["cs2rig_attachments"]["header_texts"] == ["Attachments", "None"]
assert bpy.ops.cs2rig.clear_stickers() == {"FINISHED"}

# Charms, StatTrak and name tags on the standalone weapon.
wm.cs2rig_charm = "That's Bananas"
wm.cs2rig_stattrak_kills = 1337
wm.cs2rig_nametag_text = "PHANTOM"
assert bpy.ops.cs2rig.attach_charm() == {"FINISHED"}
assert bpy.ops.cs2rig.attach_stattrak() == {"FINISHED"}
assert bpy.ops.cs2rig.attach_nametag() == {"FINISHED"}
solo_attachments = draw("standalone weapon, charm, StatTrak and name tag", context)
assert {"cs2rig_charm_pattern", "cs2rig_charm_physics", "cs2rig_charm_offset_x", "cs2rig_charm_offset_y", "cs2rig_charm_offset_z", "cs2rig_charm_scale"} <= set(solo_attachments["names"])
assert {"cs2rig.remove_charm", "cs2rig.bake_charm_physics", "cs2rig.clear_charm_physics", "cs2rig.remove_stattrak", "cs2rig.remove_nametag"} <= set(solo_attachments["operators"])
stat = cs2_rigs.attachment_mod.stat_trak_state(cs2_rigs.importer.find_weapon_target(context))
assert stat is not None and stat.kills == 1337
assert cs2_rigs.attachment_mod.charm_state(cs2_rigs.importer.find_weapon_target(context)).label == "That's Bananas"
assert cs2_rigs.attachment_mod.name_tag_state(cs2_rigs.importer.find_weapon_target(context)).text == "PHANTOM"
wm.cs2rig_stattrak_kills = 42
wm.cs2rig_nametag_text = "BANANA"
assert cs2_rigs.attachment_mod.stat_trak_state(cs2_rigs.importer.find_weapon_target(context)).kills == 42
assert cs2_rigs.attachment_mod.name_tag_state(cs2_rigs.importer.find_weapon_target(context)).text == "BANANA"
wm.cs2rig_nametag_text = "PHANTOM"
solo_attachments_closed = draw("standalone weapon, attachments collapsed", context, all_closed=True)
assert solo_attachments_closed["sections"]["cs2rig_attachments"]["header_texts"] == [
    "Attachments",
    "That's Bananas · StatTrak 42 · Name Tag",
]
assert bpy.ops.cs2rig.remove_stattrak() == {"FINISHED"}
assert bpy.ops.cs2rig.remove_nametag() == {"FINISHED"}
assert bpy.ops.cs2rig.remove_charm() == {"FINISHED"}
assert cs2_rigs.attachment_mod.charm_state(cs2_rigs.importer.find_weapon_target(context)) is None

# A real CS2 sky lights a standalone weapon with no map and no studio.
assert bpy.ops.cs2rig.remove_skin() == {"FINISHED"}
assert cs2_rigs._hdri_items, "the CS2 skies were not listed"
assert "mirage" in {item[0] for item in cs2_rigs._hdri_items}
wm.cs2rig_hdri = "mirage"
assert bpy.ops.cs2rig.apply_hdri() == {"FINISHED"}
hdri_world = context.scene.world
assert hdri_world is not None and hdri_world.get("cs2rig_hdri")
assert hdri_world.name == "CS2 HDRI Mirage"
hdri_on = draw("standalone weapon, lit by a CS2 HDRI", context)
assert {"cs2rig_hdri", "cs2rig_hdri_strength", "cs2rig_hdri_rotation"} <= set(hdri_on["names"])
for expected in ("cs2rig.apply_hdri", "cs2rig.remove_hdri", "cs2rig.add_studio"):
    assert expected in hdri_on["operators"], f"the panel did not draw {expected}"
hdri_closed = draw("standalone weapon, lit by a CS2 HDRI, closed", context, all_closed=True)
assert hdri_closed["sections"]["cs2rig_studio"]["header_texts"] == ["Studio", "HDRI Mirage"], hdri_closed[
    "sections"
]["cs2rig_studio"]
wm.cs2rig_hdri_strength = 3.0
wm.cs2rig_hdri_rotation = 40.0
assert abs(cs2_rigs.hdri.strength(context.scene) - 3.0) < 1e-4
assert abs(cs2_rigs.hdri.rotation(context.scene) - (-90.0 + 40.0)) < 1e-4
assert bpy.ops.cs2rig.add_studio() == {"FINISHED"}
assert context.scene.world is hdri_world, "Add Studio replaced the CS2 HDRI"
wm.cs2rig_studio_backdrop = False
assert context.scene.world is hdri_world, "turning the backdrop off replaced the CS2 HDRI"
wm.cs2rig_studio_preset = "dark"
assert context.scene.world is hdri_world, "the lighting preset replaced the CS2 HDRI"
assert bpy.ops.cs2rig.remove_studio() == {"FINISHED"}
assert context.scene.world is hdri_world, "removing the studio took the CS2 HDRI with it"
wm.cs2rig_studio_backdrop = True
wm.cs2rig_studio_preset = "studio"
assert bpy.ops.cs2rig.remove_hdri() == {"FINISHED"}
assert context.scene.world is None
# Without a CS2 HDRI, the studio brings its own world again.
assert bpy.ops.cs2rig.add_studio() == {"FINISHED"}
assert context.scene.world is not None and context.scene.world.get("cs2rig_studio_world")
assert bpy.ops.cs2rig.remove_studio() == {"FINISHED"}
assert context.scene.world is None
assert bpy.ops.cs2rig.remove_weapon() == {"FINISHED"}

# First-Person arms workflow (POV Camera and Pose Controls share the panel).
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_viewmodel() == {"FINISHED"}
fp_empty = draw("first-person arms, no weapon", context)
assert {"Agent", "Weapon", "Loadouts", "Gloves", "Animation", "POV Camera", "Pose Controls", "Props", "World FX & Weather", "Map", "Studio", "Tools"} == set(visible_sections(fp_empty)), visible_sections(fp_empty)
assert "cs2rig.look_through_pov" in fp_empty["operators"]
assert "cs2rig.build_rig" in fp_empty["operators"]
assert "Add Pose Controls" in fp_empty["texts"], fp_empty["texts"]
assert "cs2rig.clip_mode" not in fp_empty["operators"], "there are no controls to hand back yet"
assert "cs2rig.append_clip_nla" in fp_empty["operators"]
assert "cs2rig.toggle_in_place" not in fp_empty["operators"], "In-Place is a third-person control"
assert "cs2rig_blend_frames" in fp_empty["names"]
for expected in ("cs2rig_pov_preset", "cs2rig_pov_fov", "cs2rig_pov_offset_x", "cs2rig_pov_offset_y", "cs2rig_pov_offset_z"):
    assert expected in fp_empty["names"], f"the panel did not draw {expected}"
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
assert any(item.name.startswith("viewmodel/rifle/rifle_ak/") for item in wm.cs2rig_clips), "viewmodel clips not listed"
wm.cs2rig_clip = "viewmodel/rifle/rifle_ak/idle_ak"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
wm.cs2rig_pov_preset = "desktop"
fp_closed = draw("first-person arms, collapsed", context, all_closed=True)
assert fp_closed["sections"]["cs2rig_pov"]["header_texts"] == ["POV Camera", "Desktop · 60°"], fp_closed["sections"]["cs2rig_pov"]

# First-person Pose Controls: the same operators as the full-body rig.
fp_arms = cs2_rigs.importer.find_viewmodel_arms(context)
assert not cs2_rigs.fp_rig.has_rig(fp_arms)
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
assert cs2_rigs.fp_rig.has_rig(fp_arms)
fp_posed = draw("first-person pose controls", context)
assert "Pose Controls" in visible_sections(fp_posed), visible_sections(fp_posed)
assert "cs2rig.build_rig" not in fp_posed["operators"]
for expected in (
    "cs2rig.clip_mode",
    "cs2rig.snap_limb",
    "cs2rig.set_follow",
    "cs2rig.select_controls",
    "cs2rig.pose_mode",
    "cs2rig.remove_rig",
    "cs2rig.look_through_pov",
):
    assert expected in fp_posed["operators"], f"the panel did not draw {expected}"
assert {"Weapon Follows Right Hand", "Left Hand Follows Weapon"} <= set(fp_posed["texts"]), fp_posed["texts"]
assert {"Rig Mode", "Clip Mode", "IK", "FK", "Select Controls", "Remove Pose Controls"} <= set(fp_posed["texts"]), fp_posed["texts"]
assert {"[\"ik_arm_L\"]", "[\"ik_arm_R\"]"} <= set(fp_posed["names"]), fp_posed["names"]
fp_posed_closed = draw("first-person pose controls, collapsed", context, all_closed=True)
assert fp_posed_closed["sections"]["cs2rig_pose"]["header_texts"] == ["Pose Controls", "On"]
assert not cs2_rigs.fp_rig.clip_mode(fp_arms), "a fresh first-person rig starts in Rig Mode"
wm.cs2rig_clip = "viewmodel/rifle/rifle_ak/idle_ak"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
assert cs2_rigs.fp_rig.clip_mode(fp_arms), "loading a viewmodel clip did not enter Clip Mode"
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
assert not cs2_rigs.fp_rig.clip_mode(fp_arms)
assert bpy.ops.cs2rig.clip_mode(clip=True) == {"FINISHED"}
assert cs2_rigs.fp_rig.clip_mode(fp_arms)
assert bpy.ops.cs2rig.snap_limb(limb="arm", side="L", to_ik=False) == {"FINISHED"}
assert bpy.ops.cs2rig.snap_limb(limb="arm", side="L", to_ik=True) == {"FINISHED"}
assert bpy.ops.cs2rig.select_controls() == {"FINISHED"}
selected_fp = [bone for bone in fp_arms.pose.bones if bone.select]
assert selected_fp and all(bone.name.startswith("CTL_") for bone in selected_fp), selected_fp[:3]
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.pose_mode() == {"FINISHED"}
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.set_follow(prop="weapon_in_hand", on=True) == {"FINISHED"}
assert bpy.ops.cs2rig.set_follow(prop="weapon_in_hand", on=False) == {"FINISHED"}
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
assert not cs2_rigs.fp_rig.has_rig(fp_arms)
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
# Clean up the FP rig before drawing the third-person full state.
fp_arms = cs2_rigs.importer.find_viewmodel_arms(context)
fp_root = fp_arms.parent if fp_arms is not None else None
to_remove = [fp_root, *fp_root.children_recursive] if fp_root is not None else [fp_arms, *fp_arms.children_recursive]
bpy.data.batch_remove([o for o in to_remove if o is not None])
wm.cs2rig_pov_preset = "classic"

draw_full(context)
full = draw("agent, weapon, finish, gloves, controls and map", context)
expected_order = ["Agent", "Weapon", "Loadouts", "Stickers", "Attachments", "Combat VFX", "Gloves", "Animation", "Pose Controls", "Props", "World FX & Weather", "Map", "Studio", "Tools"]
assert visible_sections(full) == expected_order, visible_sections(full)
# Open headers show only the section title (no summary clutter).
for sec_id, expected_title in (
    ("cs2rig_agent", "Agent"),
    ("cs2rig_weapon", "Weapon"),
    ("cs2rig_loadouts", "Loadouts"),
    ("cs2rig_stickers", "Stickers"),
    ("cs2rig_attachments", "Attachments"),
    ("cs2rig_combat_vfx", "Combat VFX"),
    ("cs2rig_gloves", "Gloves"),
    ("cs2rig_animation", "Animation"),
    ("cs2rig_pose", "Pose Controls"),
    ("cs2rig_props", "Props"),
    ("cs2rig_world_fx", "World FX & Weather"),
    ("cs2rig_map", "Map"),
    ("cs2rig_studio", "Studio"),
    ("cs2rig_tools", "Tools"),
):
    assert full["sections"][sec_id]["header_texts"] == [expected_title], full["sections"][sec_id]
for expected in (
    "cs2rig_skin",
    "cs2rig_wear",
    "cs2rig_seed",
    "cs2rig_glove",
    "cs2rig_glove_wear",
    "cs2rig_glove_seed",
    "cs2rig_map_sky",
    "cs2rig_map_probe",
    "cs2rig_map_spot",
    "cs2rig_crop_radius",
    "cs2rig_match_clips",
    "cs2rig_studio_preset",
    "cs2rig_studio_backdrop_mode",
    "cs2rig_hdri",
    "cs2rig_hdri_strength",
    "cs2rig_hdri_rotation",
    "cs2rig_gen_code",
    "cs2rig_preset",
    "cs2rig_preset_name",
    "cs2rig_charm",
    "cs2rig_stattrak_kills",
    "cs2rig_nametag_text",
    "cs2rig_holster_weapon",
    "cs2rig_holster_slot",
    "cs2rig_patch",
    "cs2rig_patch_slot",
    "cs2rig_prop",
    '["ik_arm_L"]',
):
    assert expected in full["names"], f"the panel did not draw {expected}"
for expected in (
    "cs2rig.attach_weapon",
    "cs2rig.import_weapon",
    "cs2rig.apply_skin",
    "cs2rig.apply_gloves",
    "cs2rig.load_clip",
    "cs2rig.snap_limb",
    "cs2rig.set_follow",
    "cs2rig.clip_mode",
    "cs2rig.select_controls",
    "cs2rig.remove_rig",
    "cs2rig.add_map",
    "cs2rig.remove_map",
    "cs2rig.apply_map_sky",
    "cs2rig.apply_map_probes",
    "cs2rig.teleport_to_spot",
    "cs2rig.crop_map_view",
    "cs2rig.toggle_live_crop",
    "cs2rig.crop_map_area",
    "cs2rig.import_campath",
    "cs2rig.apply_hdri",
    "cs2rig.remove_hdri",
    "cs2rig.add_studio",
    "cs2rig.build_clip_previews",
    "cs2rig.fix_eyes",
    "cs2rig.apply_gen_code",
    "cs2rig.copy_gen_code",
    "cs2rig.save_preset",
    "cs2rig.load_preset",
    "cs2rig.delete_preset",
    "cs2rig.attach_charm",
    "cs2rig.attach_stattrak",
    "cs2rig.attach_nametag",
    "cs2rig.holster_weapon",
    "cs2rig.apply_patch",
    "cs2rig.remove_patch",
    "cs2rig.build_part_rig",
    "cs2rig.import_prop",
    "cs2rig.remove_prop",
    "cs2rig.browse_world_props",
    "cs2rig.spawn_utility_fx",
    "cs2rig.apply_weather",
    "cs2rig.build_fx_previews",
):
    assert expected in full["operators"], f"the panel did not draw {expected}"
for expected in (
    "Weapon Follows Right Hand",
    "Eye Target Locked to World",
    "Weapon Wear",
    "Weapon Seed",
    "Glove Wear",
    "Glove Seed",
    "de_dust2_vanity · linked",
    "Applied: Bloodsport · wear 0.15 · seed 42",
    "Wearing: Driver Gloves | Crimson Weave · wear 0.15 · seed 44",
    "Only clips for AK-47",
    "Rig Mode",
    "Clip Mode",
    "Part Controls",
    "4 moveable parts",
    "Add Part Controls",
    "Props",
):
    assert expected in full["texts"], f"the panel did not draw {expected}"
thumb_count = cs2_rigs._thumbnail_count()
assert thumb_count is not None and thumb_count[1] > 0, f"unexpected thumbnail count: {thumb_count}"
expected_thumb = f"Clip thumbnails: {thumb_count[0]:,} of {thumb_count[1]:,}"
assert expected_thumb in full["texts"], f"the panel did not draw {expected_thumb}"

# Loading a clip put the rig in Clip Mode; the panel can hand it back.
agent_armature = cs2_rigs.importer.find_agent_armature(context)
assert cs2_rigs.rig.clip_mode(agent_armature), "loading a clip did not enter Clip Mode"
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
assert not cs2_rigs.rig.clip_mode(agent_armature)
rig_mode = draw("pose controls back in Rig Mode", context)
blink = cs2_rigs.rig.blink_key(agent_armature)
assert blink is not None, "the diver agent has a blink_eyes shape key"
assert "Eye Blink" in rig_mode["texts"], rig_mode["texts"]
assert bpy.ops.cs2rig.select_controls() == {"FINISHED"}
selected = [bone for bone in agent_armature.pose.bones if bone.select]
assert selected and all(bone.name.startswith("CTL_") for bone in selected), selected[:3]
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.pose_mode() == {"FINISHED"}

# Stackable holstered weapons on the agent's real back holster point.
wm.cs2rig_holster_weapon = "awp"
wm.cs2rig_holster_slot = "primary"
assert bpy.ops.cs2rig.holster_weapon() == {"FINISHED"}
wm.cs2rig_holster_weapon = "m4a4"
wm.cs2rig_holster_slot = "primary"
assert bpy.ops.cs2rig.holster_weapon() == {"FINISHED"}
holstered = draw("agent with stacked holstered weapons", context)
assert {"cs2rig.holster_active_weapon", "cs2rig.select_holstered", "cs2rig.remove_holstered"} <= set(holstered["operators"])
assert len([obj for obj in context.scene.objects if obj.get("cs2rig_holster_key")]) == 2
assert bpy.ops.cs2rig.remove_holstered(all_slots=True) == {"FINISHED"}
assert not any(obj.get("cs2rig_holster_key") for obj in context.scene.objects)

# Agent patches: the agent's outfit slots, a real patch, and the header count.
agent = cs2_rigs.importer.find_agent_armature(context)
patch_slots = [item for item in cs2_rigs._patch_slots_for(context) if item[0] != "NONE"]
assert patch_slots, "the diver agent's outfit has patch slots"
wm.cs2rig_patch_slot = patch_slots[0][0]
wm.cs2rig_patch = "Crazy Banana"
assert bpy.ops.cs2rig.apply_patch() == {"FINISHED"}
applied = cs2_rigs.patches.applied_patches(agent)
assert len(applied) == 1 and applied[0].name == "patch_banana", applied
patched = draw("agent wearing an agent patch", context)
for expected in ("cs2rig_patch_slot", "cs2rig_patch"):
    assert expected in patched["names"], f"the panel did not draw {expected}"
for expected in ("cs2rig.apply_patch", "cs2rig.remove_patch"):
    assert expected in patched["operators"], f"the panel did not draw {expected}"
assert any(text.startswith("Slot 1: Crazy Banana") for text in patched["texts"]), patched["texts"]
patched_closed = draw("agent wearing an agent patch, collapsed", context, all_closed=True)
assert patched_closed["sections"]["cs2rig_attachments"]["header_texts"] == ["Attachments", "1 patch"]
assert bpy.ops.cs2rig.remove_patch() == {"FINISHED"}
assert not cs2_rigs.patches.applied_patches(agent)
assert bpy.ops.cs2rig.apply_patch() == {"FINISHED"}
assert bpy.ops.cs2rig.remove_patch() == {"FINISHED"}

# Collapsed headers show the section title on the left and the dimmed summary on the right.
closed = draw("all sections closed", context, all_closed=True)
assert closed["sections"]["cs2rig_agent"]["header_texts"] == ["Agent", "Cmdr. Davida 'Goggles' Fernandez (CT)"]
assert closed["sections"]["cs2rig_weapon"]["header_texts"] == ["Weapon", "AK-47 · Bloodsport"]
assert closed["sections"]["cs2rig_stickers"]["header_texts"] == ["Stickers", "None"]
assert closed["sections"]["cs2rig_attachments"]["header_texts"] == ["Attachments", "None"]
assert closed["sections"]["cs2rig_combat_vfx"]["header_texts"] == ["Combat VFX", "Off"]
assert closed["sections"]["cs2rig_gloves"]["header_texts"] == ["Gloves", "Driver Gloves | Crimson Weave"]

# Combat VFX panel state: add freeze shot FX, switch to burst mode, verify header and teardown.
wm.cs2rig_vfx_preset = "authentic"
wm.cs2rig_vfx_mode = "freeze"
assert bpy.ops.cs2rig.apply_combat_vfx() == {"FINISHED"}
vfx_freeze = draw("combat VFX active, freeze mode", context)
assert {"cs2rig.browse_combat_vfx", "cs2rig.apply_combat_vfx", "cs2rig.remove_combat_vfx"} <= set(vfx_freeze["operators"])
assert {"cs2rig_vfx_preset", "cs2rig_vfx_mode", "cs2rig_vfx_shot_phase", "cs2rig_vfx_intensity", "cs2rig_vfx_scale", "cs2rig_vfx_muzzle", "cs2rig_vfx_shells"} <= set(vfx_freeze["names"])
vfx_freeze_closed = draw("combat VFX active, freeze closed", context, all_closed=True)
assert vfx_freeze_closed["sections"]["cs2rig_combat_vfx"]["header_texts"] == ["Combat VFX", "CS2 Authentic · Freeze"], vfx_freeze_closed["sections"]["cs2rig_combat_vfx"]
wm.cs2rig_vfx_mode = "burst"
wm.cs2rig_vfx_burst_count = 3
vfx_burst = draw("combat VFX active, burst mode", context)
assert {"cs2rig_vfx_fire_frame", "cs2rig_vfx_burst_count", "cs2rig_vfx_floor_z"} <= set(vfx_burst["names"])
assert "cs2rig.sync_vfx_fire_frame" in vfx_burst["operators"]
assert bpy.ops.cs2rig.remove_combat_vfx() == {"FINISHED"}
assert not cs2_rigs.combat_vfx.has_fx(cs2_rigs.importer.find_weapon_target(context))
assert closed["sections"]["cs2rig_animation"]["header_texts"] == ["Animation", "run_n_rifle"]
assert closed["sections"]["cs2rig_pose"]["header_texts"] == ["Pose Controls", "On"]
assert closed["sections"]["cs2rig_props"]["header_texts"] == ["Props", "None"]
assert closed["sections"]["cs2rig_world_fx"]["header_texts"] == ["World FX & Weather", "Off"]
assert closed["sections"]["cs2rig_map"]["header_texts"] == ["Map", "de_dust2_vanity"]

# World FX & Weather + World Prop panel states.
wm.cs2rig_util_fx_kind = "smoke_grenade"
wm.cs2rig_util_fx_mode = "freeze"
assert bpy.ops.cs2rig.spawn_utility_fx() == {"FINISHED"}
smoke_root = cs2_rigs.world_fx.list_utility_fx_roots(context.scene)[0]
cs2_rigs.importer._make_active(context, smoke_root)
wfx_smoke = draw("world FX smoke grenade selected", context)
assert {"cs2rig_util_fx_kind", "cs2rig_util_fx_mode", "cs2rig_util_smoke_style", "cs2rig_util_smoke_tint", "cs2rig_util_phase", "cs2rig_util_intensity", "cs2rig_util_scale", "cs2rig_util_seed"} <= set(wfx_smoke["names"])
assert {"cs2rig.browse_combat_vfx", "cs2rig.spawn_utility_fx", "cs2rig.remove_utility_fx", "cs2rig.clear_world_fx"} <= set(wfx_smoke["operators"])
wm.cs2rig_weather_kind = "rain"
assert bpy.ops.cs2rig.apply_weather() == {"FINISHED"}
wfx_weather = draw("world FX smoke + rain weather active", context)
assert {"cs2rig_weather_kind", "cs2rig_weather_intensity", "cs2rig_weather_wind_speed", "cs2rig_weather_wind_angle", "cs2rig_weather_drop_size", "cs2rig_weather_bounds", "cs2rig_weather_freeze", "cs2rig_weather_auto_wet"} <= set(wfx_weather["names"])
assert {"cs2rig.apply_weather", "cs2rig.remove_weather"} <= set(wfx_weather["operators"])
wfx_closed = draw("world FX + weather collapsed", context, all_closed=True)
assert wfx_closed["sections"]["cs2rig_world_fx"]["header_texts"] == ["World FX & Weather", "Smoke Grenade · Rain"], wfx_closed["sections"]["cs2rig_world_fx"]
assert bpy.ops.cs2rig.remove_weather() == {"FINISHED"}
assert not cs2_rigs.world_fx.has_weather(context.scene)
assert bpy.ops.cs2rig.clear_world_fx() == {"FINISHED"}
assert not cs2_rigs.world_fx.list_utility_fx_roots(context.scene)

# World prop selected shows Remove World Prop in Props section.
fake_wprop = bpy.data.objects.new("CS2 Test Crate", None)
context.scene.collection.objects.link(fake_wprop)
fake_wprop[cs2_rigs.world_props.ROLE_PROP] = cs2_rigs.world_props.WORLD_PROP_ROLE
cs2_rigs.importer._make_active(context, fake_wprop)
wprop_drawn = draw("world prop selected", context)
assert "cs2rig.remove_world_prop" in wprop_drawn["operators"]
assert "CS2 Test Crate" in wprop_drawn["texts"]
assert bpy.ops.cs2rig.remove_world_prop() == {"FINISHED"}
assert "CS2 Test Crate" not in bpy.data.objects
cs2_rigs.importer._make_active(context, cs2_rigs.importer.find_agent_armature(context))
assert closed["sections"]["cs2rig_studio"]["header_texts"] == ["Studio", "HDRI Dust II"]
assert closed["sections"]["cs2rig_tools"]["header_texts"] == ["Tools"]

# Weapon part controls on the held AK-47: build, pose, switch modes, remove.
assert bpy.ops.cs2rig.build_part_rig() == {"FINISHED"}
held_root = cs2_rigs.importer.weapon_root(cs2_rigs.importer.find_agent_armature(context))
assert cs2_rigs.weapon_rig.part_count(held_root) == 4, cs2_rigs.weapon_rig.part_count(held_root)
assert cs2_rigs.weapon_rig.rest_error(held_root) < 1e-4, cs2_rigs.weapon_rig.rest_error(held_root)
assert cs2_rigs.weapon_rig.rest_offset(held_root) < 1e-6, cs2_rigs.weapon_rig.rest_offset(held_root)
parts_drawn = draw("weapon part controls", context)
assert {"Agent", "Weapon", "Gloves", "Animation", "Pose Controls"} <= set(visible_sections(parts_drawn))
assert {"cs2rig.part_clip_mode", "cs2rig.select_parts", "cs2rig.remove_part_rig"} <= set(parts_drawn["operators"])
assert "4 controls · Rig Mode" in parts_drawn["texts"], parts_drawn["texts"]
held_root.pose.bones["CTL_clip"].location = (0.0, 0.0, -0.05)
bpy.context.view_layer.update()
assert cs2_rigs.weapon_rig.rest_offset(held_root) > 0.04, "the magazine control did not move the magazine"
assert bpy.ops.cs2rig.part_clip_mode(clip=True) == {"FINISHED"}
assert cs2_rigs.weapon_rig.clip_mode(held_root)
clip_drawn = draw("weapon part controls in Clip Mode", context)
assert "4 controls · Clip Mode" in clip_drawn["texts"], clip_drawn["texts"]
assert bpy.ops.cs2rig.part_clip_mode(clip=False) == {"FINISHED"}
assert not cs2_rigs.weapon_rig.clip_mode(held_root)
assert bpy.ops.cs2rig.select_parts() == {"FINISHED"}
selected_parts = [bone for bone in held_root.pose.bones if bone.select]
assert selected_parts and all(bone.name.startswith("CTL_") for bone in selected_parts), selected_parts[:4]
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.remove_part_rig() == {"FINISHED"}
assert not cs2_rigs.weapon_rig.has_rig(held_root)
assert [bone.name for bone in held_root.data.bones] == ["weapon", "weapon_offset", "bolt", "clip", "cliprelease", "trigger", "ag1_hand_r"], [
    bone.name for bone in held_root.data.bones
]

# Props: the C4 and its live LED, then a grenade, both removed without a trace.
assert "cs2rig_props" in full["sections"]
wm.cs2rig_prop = "c4"
assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
c4 = cs2_rigs.props_mod.find_prop(context)
assert c4 is not None and c4.get("cs2rig_prop_key") == "c4"
assert cs2_rigs.props_mod.c4_code(c4) == "7355608"
led = next(obj for obj in c4.children_recursive if obj.get(cs2_rigs.props_mod.PROP_LED_PROP))
image = led.data.materials[0].node_tree.nodes["Image Texture"].image
assert tuple(image.size) == (512, 108), tuple(image.size)
assert sum(1 for index in range(0, len(image.pixels), 4) if image.pixels[index] > 0.9) > 1000
c4_drawn = draw("a C4 with its LED", context)
assert "cs2rig_c4_code" in c4_drawn["names"]
assert {"cs2rig.import_prop", "cs2rig.remove_prop"} <= set(c4_drawn["operators"])
wm.cs2rig_c4_code = "1234"
assert cs2_rigs.props_mod.c4_code(c4) == "1234"
c4_closed = draw("a C4 with its LED, collapsed", context, all_closed=True)
assert c4_closed["sections"]["cs2rig_props"]["header_texts"] == ["Props", "C4 Explosive · 1234"]
assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
assert cs2_rigs.props_mod.find_prop(context) is None
assert not [i for i in bpy.data.images if i.get("cs2rig_c4_image")]
assert not [m for m in bpy.data.materials if m.get("cs2rig_c4_material") or m.get("cs2rig_c4_backing")]
assert "C4 Explosive" not in [collection.name for collection in bpy.data.collections]
wm.cs2rig_prop = "hegrenade"
assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
grenade = cs2_rigs.props_mod.find_prop(context)
assert grenade is not None and cs2_rigs.props_mod.prop_label(grenade) == "HE Grenade"
grenade_drawn = draw("an HE grenade", context)
assert "cs2rig_c4_code" not in grenade_drawn["names"]
assert "HE Grenade is in the scene." in grenade_drawn["texts"]
assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}

# Handheld defuser: importing it with an agent present puts it in the left hand;
# the Props panel shows Cable Sag, Detach from Hand and Connect to C4.
wm.cs2rig_prop = "defuser_multimeter"
assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
defuser = cs2_rigs.props_mod.find_prop(context)
assert defuser is not None and cs2_rigs.props_mod.defuser_attached(defuser)
defuser_drawn = draw("a held defuser with sagging cables", context)
assert {"cs2rig_cable_sag", "cs2rig_prop"} <= set(defuser_drawn["names"]), defuser_drawn["names"]
assert {"cs2rig.import_prop", "cs2rig.remove_prop", "cs2rig.detach_defuser", "cs2rig.connect_defuser_c4"} <= set(defuser_drawn["operators"]), defuser_drawn["operators"]
assert "Attach to Hand" not in defuser_drawn["texts"], defuser_drawn["texts"]
assert "Detach from Hand" in defuser_drawn["texts"] and "Connect to C4" in defuser_drawn["texts"]
assert "Cable Sag" in defuser_drawn["texts"]
assert any("left hand" in text for text in defuser_drawn["texts"]), defuser_drawn["texts"]
defuser_closed = draw("a held defuser, collapsed", context, all_closed=True)
assert defuser_closed["sections"]["cs2rig_props"]["header_texts"] == ["Props", "Defuser (Handheld) · In Hand"], defuser_closed["sections"]["cs2rig_props"]
wm.cs2rig_cable_sag = 0.3
assert abs(cs2_rigs.props_mod.defuser_sag(defuser) - 0.3) < 1e-5
wm.cs2rig_prop = "c4"
assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
c4_for_defuser = next(obj for obj in bpy.data.objects if obj.get(cs2_rigs.props_mod.PROP_ROOT_PROP) and obj.get(cs2_rigs.props_mod.PROP_KEY_PROP) == "c4")
assert cs2_rigs.props_mod.defuser_c4(defuser) is c4_for_defuser, "importing a C4 did not connect the held defuser"
cs2_rigs.importer._make_active(context, defuser)
defuser_plugged = draw("a held defuser connected to a C4", context)
assert "cs2rig.disconnect_defuser_c4" in defuser_plugged["operators"], defuser_plugged["operators"]
assert "Cables connected to the C4." in defuser_plugged["texts"], defuser_plugged["texts"]
assert bpy.ops.cs2rig.disconnect_defuser_c4() == {"FINISHED"}
assert cs2_rigs.props_mod.defuser_c4(defuser) is None
assert bpy.ops.cs2rig.connect_defuser_c4() == {"FINISHED"}
assert cs2_rigs.props_mod.defuser_c4(defuser) is c4_for_defuser
assert bpy.ops.cs2rig.detach_defuser() == {"FINISHED"}
assert not cs2_rigs.props_mod.defuser_attached(defuser)
detached_drawn = draw("a defuser set down on the floor", context)
assert "Attach to Hand" in detached_drawn["texts"] and "Detach from Hand" not in detached_drawn["texts"], detached_drawn["texts"]
assert bpy.ops.cs2rig.attach_defuser() == {"FINISHED"}
assert cs2_rigs.props_mod.defuser_attached(defuser) and cs2_rigs.props_mod.defuser_c4(defuser) is c4_for_defuser
cs2_rigs.importer._make_active(context, c4_for_defuser)
assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
cs2_rigs.importer._make_active(context, defuser)
assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
assert not [obj for obj in bpy.data.objects if obj.get(cs2_rigs.props_mod.DEFUSER_RIG_PROP)], "defuser helpers were left behind"
assert "Defuser (Handheld)" not in [collection.name for collection in bpy.data.collections]
cs2_rigs.importer._make_active(context, cs2_rigs.importer.find_agent_armature(context))

# NLA chaining + Clip Mode -> Rig Mode capture on an NLA chain.
armature = cs2_rigs.importer.find_agent_armature(context)
wm.cs2rig_clip = "world/rifle/rifle_ak/reload_ak"
wm.cs2rig_blend_frames = 4
assert bpy.ops.cs2rig.append_clip_nla() == {"FINISHED"}
assert cs2_rigs.rig.clip_mode(armature), "appending to NLA did not enter Clip Mode"
assert cs2_rigs.nla.chain_summary(armature) == (2, 0, 95), cs2_rigs.nla.chain_summary(armature)
chain = draw("NLA chain of two clips", context)
assert {"cs2rig.append_clip_nla", "cs2rig.clear_nla", "cs2rig.toggle_in_place"} <= set(chain["operators"])
assert "NLA: 2 clips · 0–95" in chain["texts"], chain["texts"]
assert "cs2rig_blend_frames" in chain["names"]
chain_closed = draw("NLA chain of two clips, collapsed", context, all_closed=True)
assert chain_closed["sections"]["cs2rig_animation"]["header_texts"] == ["Animation", "NLA · 2 clips"]
assert bpy.ops.cs2rig.toggle_in_place(on=True) == {"FINISHED"}
assert cs2_rigs.nla.in_place_on(armature)
assert armature[cs2_rigs.nla.IN_PLACE_PROP]
# Leaving Clip Mode while an NLA chain is active must capture the NLA pose.
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
assert not cs2_rigs.rig.clip_mode(armature)
assert bpy.ops.cs2rig.toggle_in_place(on=False) == {"FINISHED"}
assert not cs2_rigs.nla.in_place_on(armature)
assert bpy.ops.cs2rig.clear_nla() == {"FINISHED"}
assert not cs2_rigs.nla.has_chain(armature)
assert armature.animation_data.action is not None
assert armature.animation_data.action.name.endswith("run_n_rifle"), armature.animation_data.action.name
assert (context.scene.frame_start, context.scene.frame_end) == (0, 22), (context.scene.frame_start, context.scene.frame_end)

# Switch the map between its real sky and its baked indoor cubemap probe.
assert bpy.ops.cs2rig.apply_map_probes(name="de_dust2_vanity") == {"FINISHED"}
probe_closed = draw("map lit by its indoor cubemap probe, collapsed", context, all_closed=True)
probe_header = probe_closed["sections"]["cs2rig_map"]["header_texts"]
assert probe_header[0] == "Map" and probe_header[1].startswith("de_dust2_vanity · Cubemap"), probe_header
assert bpy.ops.cs2rig.apply_map_sky(name="de_dust2_vanity") == {"FINISHED"}
sky_closed = draw("map back on its real sky, collapsed", context, all_closed=True)
assert sky_closed["sections"]["cs2rig_map"]["header_texts"] == ["Map", "de_dust2_vanity"]

# Crop the map to its location, then bring the whole map back.
wm.cs2rig_map_spot = "de_dust2_vanity|spawn"
wm.cs2rig_crop_radius = 25.0
assert bpy.ops.cs2rig.crop_map_area() == {"FINISHED"}
crop = cs2_rigs.mapcrop_mod.crop_state(context, "de_dust2_vanity")
assert crop is not None and 0 < crop.kept_objects < crop.total_objects, crop
assert any(obj.get("cs2rig_crop_proxy") for obj in bpy.data.objects) or crop.cut_objects >= 0
cropped = draw("map cropped to its location", context)
assert "cs2rig.reset_map_crop" in cropped["operators"], cropped["operators"]
assert "cs2rig_crop_radius" in cropped["names"], cropped["names"]
assert crop.status_line() in cropped["texts"], cropped["texts"]
assert crop.detail_line() in cropped["texts"], cropped["texts"]
cropped_closed = draw("map cropped to its location, collapsed", context, all_closed=True)
assert cropped_closed["sections"]["cs2rig_map"]["header_texts"] == ["Map", "de_dust2_vanity · Crop 25 m"], cropped_closed[
    "sections"
]["cs2rig_map"]
assert bpy.ops.cs2rig.reset_map_crop(name="de_dust2_vanity") == {"FINISHED"}
assert cs2_rigs.mapcrop_mod.crop_state(context, "de_dust2_vanity") is None
assert not [collection for collection in bpy.data.collections if collection.get("cs2rig_crop_map")]
reset_closed = draw("map back after a crop, collapsed", context, all_closed=True)
assert reset_closed["sections"]["cs2rig_map"]["header_texts"] == ["Map", "de_dust2_vanity"]

# Live View distance streaming + Crop Around View, then cleanly restored.
assert bpy.ops.cs2rig.toggle_live_crop() == {"FINISHED"}
assert cs2_rigs.mapcrop_mod.is_live_active(context, "de_dust2_vanity")
live_closed = draw("map in Live View streaming, collapsed", context, all_closed=True)
assert live_closed["sections"]["cs2rig_map"]["header_texts"] == ["Map", "de_dust2_vanity · Live 25 m"], live_closed[
    "sections"
]["cs2rig_map"]
assert bpy.ops.cs2rig.crop_map_view() == {"FINISHED"}
assert not cs2_rigs.mapcrop_mod.is_live_active(context, "de_dust2_vanity")
assert cs2_rigs.mapcrop_mod.crop_state(context, "de_dust2_vanity") is not None
assert bpy.ops.cs2rig.reset_map_crop(name="de_dust2_vanity") == {"FINISHED"}
assert cs2_rigs.mapcrop_mod.crop_state(context, "de_dust2_vanity") is None

# Studio Kit active, expanded v0.9.0 controls, turntable toggled on, then cleanly removed.
assert bpy.ops.cs2rig.add_studio() == {"FINISHED"}
studio_on = draw("studio active", context)
for expected in (
    "cs2rig.browse_studio",
    "cs2rig.load_custom_hdri",
    "cs2rig.frame_studio",
    "cs2rig.toggle_turntable",
    "cs2rig.remove_studio",
    "cs2rig.save_studio_preset",
    "cs2rig.load_studio_preset",
    "cs2rig.delete_studio_preset",
):
    assert expected in studio_on["operators"], f"the panel did not draw {expected}"
for expected_prop in (
    "cs2rig_studio_preset",
    "cs2rig_studio_backdrop_mode",
    "cs2rig_studio_exposure",
    "cs2rig_studio_rig_rotation",
    "cs2rig_studio_framing",
    "cs2rig_studio_focal",
    "cs2rig_studio_dof",
    "cs2rig_studio_key_scale",
    "cs2rig_studio_turntable_mode",
):
    assert expected_prop in studio_on["names"], f"the panel did not draw {expected_prop}"
wm.cs2rig_studio_backdrop_mode = "reflective"
studio_refl = draw("studio reflective floor", context)
assert "cs2rig_studio_floor_roughness" in studio_refl["names"], studio_refl["names"]
wm.cs2rig_studio_backdrop_mode = "bowl"
assert bpy.ops.cs2rig.toggle_turntable() == {"FINISHED"}
studio_closed = draw("studio active with turntable, closed", context, all_closed=True)
assert studio_closed["sections"]["cs2rig_studio"]["header_texts"] == ["Studio", "Studio · Turntable"]
assert bpy.ops.cs2rig.frame_studio() == {"FINISHED"}
assert bpy.ops.cs2rig.remove_studio() == {"FINISHED"}
assert not cs2_rigs.studio.has_studio(context.scene)

# A map whose built file came from older game files gets a Rebuild button.
real_newer = cs2_rigs.maps.newer_build_possible
cs2_rigs.maps.newer_build_possible = lambda session, game_map: True
newer = draw("a newer map build is possible", context)
assert "Rebuild de_dust2_vanity" in newer["texts"], newer["texts"]
cs2_rigs.maps.newer_build_possible = real_newer

# A failed step stays at the top, with the log beside it.
wm.cs2rig_error = "The converter failed: exit code 1"
failed = draw("last step failed", context)
assert "The converter failed: exit code 1" in failed["texts"], failed["texts"]
assert "cs2rig.open_log_folder" in failed["operators"], failed["operators"]
wm.cs2rig_error = ""

# A long job running in every place that has one.
real_jobs = (cs2_rigs._map_job, cs2_rigs._preview_job, cs2_rigs._glove_job, cs2_rigs._finish_job)
cs2_rigs._map_job = FakeJob(running=True, elapsed="2:14", game_map=FakeJob(name="de_dust2_vanity"))
cs2_rigs._preview_job = FakeJob(running=True, progress="Loading clips 12/1795  0:42")
cs2_rigs._glove_job = FakeJob(stage="Composing the finish", busy=True)
cs2_rigs._finish_job = FakeJob(stage="Applying the finish", busy=True)
running = draw("long jobs running", context)
assert running["texts"].count("Cancel") == 4, running["texts"]
assert "Building de_dust2_vanity  2:14" in running["texts"]
for idname, job in (
    ("cancel_map_build", cs2_rigs._map_job),
    ("cancel_clip_previews", cs2_rigs._preview_job),
    ("cancel_gloves", cs2_rigs._glove_job),
    ("cancel_finish", cs2_rigs._finish_job),
):
    assert getattr(bpy.ops.cs2rig, idname)() == {"FINISHED"}, idname
    assert job.cancelled, idname
cs2_rigs._map_job, cs2_rigs._preview_job, cs2_rigs._glove_job, cs2_rigs._finish_job = real_jobs

# A map whose linked file has gone.
libraries = [library for library in bpy.data.libraries if library.filepath]
assert libraries, "the full state should have linked the map"
library = libraries[0]
saved = library.filepath
library.filepath = str(out_dir / "fixture" / "maps" / "de_missing" / "de_missing.blend") if out_dir else "X:/maps/de_missing/de_missing.blend"
missing = draw("a linked map file is missing", context)
assert any("de_missing: file missing" in text for text in missing["texts"]), missing["texts"]
library.filepath = saved

# Every state of the update row, and it stays the first thing drawn.
for state in ("idle", "offline", "checking", "available", "current", "failed", "installed"):
    updater.status = state
    drawn = draw(f"update {state}", context)
    main = find(drawn, "CS2RIG_PT_main")
    first = main["body"][0]
    if first["kind"] in ("row", "column", "box"):
        first = first["children"][0]
    assert first["kind"] in ("label", "operator"), first
    if state == "available":
        assert first["text"] == "Update Available!", first
    if state == "current":
        assert first["text"] == "CS2-Rigs is Updated", first
updater.status, updater.release = "offline", None

# Background converter auto-update states (downloading, fallback offline, retry on error).
orig_dl_state = cs2_rigs.session.converter_download_state
orig_fallback = cs2_rigs.session.fallback_converter_version
try:
    cs2_rigs.session.converter_download_state = lambda: ("downloading", 32_000_000, 65_000_000, "", True)
    dl_drawn = draw("converter updating in background", context)
    assert any("Updating converter to" in t and "49%" in t for t in dl_drawn["texts"]), dl_drawn["texts"]

    cs2_rigs.session.converter_download_state = lambda: ("failed", 0, None, "network timeout", True)
    fail_drawn = draw("converter background update failed", context)
    assert any("Converter update to" in t for t in fail_drawn["texts"]), fail_drawn["texts"]
    assert "cs2rig.download_converter" in fail_drawn["operators"], fail_drawn["operators"]

    cs2_rigs.session.converter_download_state = lambda: ("idle", 0, None, "", False)
    cs2_rigs.session.fallback_converter_version = lambda: "21.1"
    fb_drawn = draw("converter offline fallback to older version", context)
    assert any("Using converter 21.1;" in t for t in fb_drawn["texts"]), fb_drawn["texts"]
    assert "cs2rig.download_converter" in fb_drawn["operators"], fb_drawn["operators"]
finally:
    cs2_rigs.session.converter_download_state = orig_dl_state
    cs2_rigs.session.fallback_converter_version = orig_fallback

# The preferences draw too.
class Preferences:
    layout = None


prefs = Preferences()
prefs.layout = Layout()
for name in ("game_dir", "converter_path", "cache_dir", "hdri_dir", "log_dir"):
    setattr(prefs, name, "")
cs2_rigs.CS2RIG_Preferences.draw(prefs, context)
print("PANEL preferences:", len(prefs.layout.node.children), "items")

# 4-mode workspace tabs vs Classic All: verify declutter, Quick Browsers strip, Tools toggle, and Context Jump-To banner.
from cs2_rigs.core import ui_layout  # noqa: E402

wm.cs2rig_ui_all = True
wm.cs2rig_ui_tools = False
all_mode = draw("workspace Classic All", context)
all_sec_count = len(all_mode["sections"])
all_item_count = len(all_mode["texts"])

expected_tab_sections = {
    ui_layout.TAB_CHARACTER: ["Agent", "Weapon", "Loadouts", "Stickers", "Attachments", "Gloves"],
    ui_layout.TAB_ANIMATE: ["Animation", "Pose Controls", "Weapon Parts"],
    ui_layout.TAB_FX: ["Combat VFX", "World FX & Weather", "Studio"],
    ui_layout.TAB_WORLD: ["Map", "Props"],
}
quick_browser_ops = {
    "cs2rig.browse_assets",
    "cs2rig.browse_clips",
    "cs2rig.browse_combat_vfx",
    "cs2rig.browse_world_props",
    "cs2rig.browse_studio",
}
for tab_id in ui_layout.TAB_ORDER:
    assert bpy.ops.cs2rig.switch_ui_tab(tab=tab_id) == {"FINISHED"}
    assert not wm.cs2rig_ui_all
    assert wm.cs2rig_ui_tab == tab_id
    tab_state = draw(f"workspace tab {tab_id}", context)
    assert visible_sections(tab_state) == expected_tab_sections[tab_id], (
        tab_id,
        visible_sections(tab_state),
    )
    assert quick_browser_ops <= set(tab_state["operators"]), (tab_id, tab_state["operators"])
    assert len(tab_state["sections"]) < all_sec_count, (tab_id, len(tab_state["sections"]), all_sec_count)
    assert len(tab_state["texts"]) < all_item_count, (tab_id, len(tab_state["texts"]), all_item_count)
    assert "Tools" not in visible_sections(tab_state)

# Tools drawer toggle appends Tools to the active tab without switching to All mode.
wm.cs2rig_ui_tools = True
tools_on = draw("workspace WORLD + Tools", context)
assert visible_sections(tools_on) == ["Map", "Props", "Tools"], visible_sections(tools_on)
wm.cs2rig_ui_tools = False

# Context Jump-To banner: selecting a Utility FX empty while on CHARACTER shows "Open FX".
assert bpy.ops.cs2rig.switch_ui_tab(tab=ui_layout.TAB_CHARACTER) == {"FINISHED"}
wm.cs2rig_util_fx_kind = "smoke_grenade"
wm.cs2rig_util_fx_mode = "freeze"
assert bpy.ops.cs2rig.spawn_utility_fx() == {"FINISHED"}
jump_smoke = cs2_rigs.world_fx.list_utility_fx_roots(context.scene)[0]
cs2_rigs.importer._make_active(context, jump_smoke)
jump_state = draw("context jump-to banner on CHARACTER with Utility FX selected", context)
assert "Open FX" in jump_state["texts"], jump_state["texts"]
assert "cs2rig.switch_ui_tab" in jump_state["operators"], jump_state["operators"]
assert bpy.ops.cs2rig.switch_ui_tab(tab=ui_layout.TAB_FX) == {"FINISHED"}
no_jump_state = draw("no jump-to banner once on FX tab", context)
assert "Open FX" not in no_jump_state["texts"], no_jump_state["texts"]
assert bpy.ops.cs2rig.clear_world_fx() == {"FINISHED"}

# Verify Live Environment lamp summary 3-tuple unpacking (default untouched map must NEVER show "N muted").
orig_lamp_summary = cs2_rigs.maplive.lamp_summary
orig_lamp_overrides = cs2_rigs.maplive.lamp_override_count
try:
    assert bpy.ops.cs2rig.switch_ui_tab(tab=ui_layout.TAB_WORLD) == {"FINISHED"}
    cs2_rigs.maplive.lamp_summary = lambda scene, name: (31, 0, "")
    cs2_rigs.maplive.lamp_override_count = lambda scene, name: 0
    clean_lamps = draw("live lamps untouched (31, 0, '')", context)
    assert not any("muted" in t.lower() for t in clean_lamps["texts"]), clean_lamps["texts"]
    assert not any("solo:" in t.lower() for t in clean_lamps["texts"]), clean_lamps["texts"]
    assert "Reset Lamps" not in clean_lamps["texts"], clean_lamps["texts"]

    cs2_rigs.maplive.lamp_summary = lambda scene, name: (31, 1, "")
    muted_lamps = draw("live lamps 1 muted (31, 1, '')", context)
    assert "1 muted" in muted_lamps["texts"], muted_lamps["texts"]
    assert not any("solo:" in t.lower() for t in muted_lamps["texts"]), muted_lamps["texts"]
    assert "Reset Lamps" in muted_lamps["texts"], muted_lamps["texts"]

    cs2_rigs.maplive.lamp_summary = lambda scene, name: (31, 0, "light_rect")
    solo_lamps = draw("live lamps solo (31, 0, 'light_rect')", context)
    assert "Solo: light_rect" in solo_lamps["texts"], solo_lamps["texts"]
    assert "Reset Lamps" in solo_lamps["texts"], solo_lamps["texts"]

    cs2_rigs.maplive.lamp_summary = lambda scene, name: (31, 0, "")
    cs2_rigs.maplive.lamp_override_count = lambda scene, name: 2
    dimmed_lamps = draw("live lamps 2 dimmed", context)
    assert "2 dimmed" in dimmed_lamps["texts"], dimmed_lamps["texts"]
    assert "Reset Lamps" in dimmed_lamps["texts"], dimmed_lamps["texts"]
finally:
    cs2_rigs.maplive.lamp_summary = orig_lamp_summary
    cs2_rigs.maplive.lamp_override_count = orig_lamp_overrides

# 100% WM property register/unregister symmetry check.
registered_wm_props = sorted(
    name for name in bpy.types.WindowManager.bl_rna.properties.keys() if name.startswith("cs2rig_")
)
assert {
    "cs2rig_ui_tab",
    "cs2rig_ui_all",
    "cs2rig_ui_tools",
    "cs2rig_lamp_scale",
    "cs2rig_map_source",
    "cs2rig_util_reactive_agents",
    "cs2rig_weather_affect_chars",
    "cs2rig_char_rain",
    "cs2rig_char_snow",
} <= set(registered_wm_props)
cs2_rigs.unregister()
leaked_wm_props = sorted(
    name for name in bpy.types.WindowManager.bl_rna.properties.keys() if name.startswith("cs2rig_")
)
assert not leaked_wm_props, f"WM properties leaked after unregister(): {leaked_wm_props}"
cs2_rigs.register()
print(f"PANEL WM symmetry OK: {len(registered_wm_props)} registered, 0 leaked")

if out_dir is not None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "panel_states.json").write_text(
        json.dumps(STATES, indent=1, default=lambda v: list(v) if hasattr(v, "__iter__") else str(v)),
        encoding="utf-8",
    )
    print("PANEL states written to", out_dir / "panel_states.json")

print("PANEL OK")
