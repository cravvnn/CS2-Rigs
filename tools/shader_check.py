"""End-to-end check of the render-time shader effects in a real Blender.

    blender --background --factory-startup --python tools/shader_check.py -- <work_dir>

Covers pearlescence on a Printstream (including stickers on top, a finish swap
and a save/reopen), glitter/holo/foil/lenticular sticker layers with live
transforms, and the glove sheen/coat/anisotropy wiring.
"""

import sys
import time
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import gloves, importer, paint, stickers  # noqa: E402
from cs2_rigs.core import gloves as gloves_mod  # noqa: E402
from cs2_rigs.core import shaders  # noqa: E402
from cs2_rigs.session import get as session  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
work = Path(args[0])
work.mkdir(parents=True, exist_ok=True)


def start():
    if not hasattr(bpy.types.WindowManager, "cs2rig_skin"):
        cs2_rigs.register()
    assert bpy.ops.cs2rig.refresh() == {"FINISHED"}


def upstream_nodes(material):
    """Every node reachable backwards from the material's Principled inputs."""
    shader = paint._principled(material)
    found, pending = set(), [link.from_node for socket in shader.inputs for link in socket.links]
    while pending:
        node = pending.pop()
        if node.name in found:
            continue
        found.add(node.name)
        if node.type == "GROUP" and node.node_tree is not None:
            pending += [link.from_node for socket in node.node_tree.nodes["Group Input"].outputs for link in socket.links]
        pending += [link.from_node for socket in node.inputs for link in socket.links]
    return found


def group_nodes(material, prefix):
    return [node for node in material.node_tree.nodes if node.type == "GROUP" and node.node_tree is not None and node.node_tree.name.startswith(prefix)]


def paint_material(target):
    for obj in importer.weapon_objects(target):
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is not None and paint.BASE_MATERIAL_PROP in material.keys():
                return obj, material
    raise AssertionError("no painted material")


def pearl_wired(material):
    groups = [node for node in material.node_tree.nodes if node.type == "GROUP" and node.node_tree is not None and node.node_tree.name == paint.PEARL_GROUP]
    if len(groups) != 1:
        return False
    shader = paint._principled(material)
    return bool(shader.inputs["Coat Weight"].links) and bool(shader.inputs["Thin Film Thickness"].links)


def sticker_kit(material):
    return next(kit for kit in session().stickers() if kit.material == material)


def timed_live(target, slot):
    best = 1e9
    for index in range(6):
        started = time.perf_counter()
        assert stickers.update_slot_live(target, slot, offset=(0.11 + index * 0.002, -0.42), scale=14.0 + index, rotation_deg=5.0 + index)
        best = min(best, time.perf_counter() - started)
    return best * 1000.0


start()
wm = bpy.context.window_manager
wm.cs2rig_auto_rig = False
wm.cs2rig_weapon = "m4a1_silencer"
assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
target = bpy.context.active_object
wm.cs2rig_skin = "cu_m4a1s_printstream"
wm.cs2rig_wear, wm.cs2rig_seed = 0.0, 0
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
body, material = paint_material(target)
assert pearl_wired(material), "Printstream has no pearlescent node group"
pearl = next(node for node in material.node_tree.nodes if node.type == "GROUP" and node.node_tree and node.node_tree.name == paint.PEARL_GROUP)
assert abs(pearl.inputs["Hue Cycles"].default_value - shaders.pearlescent_hue_cycles(20.0)) < 1e-4
assert abs(material[paint.PEARL_SCALE_PROP] - 20.0) < 1e-4
print("SHADER pearl group wired on", material.name)

slots = [index for index, default in stickers.body_defaults(session(), target).slots.items() if default.scale > 0.0]
assert len(slots) >= 4, slots
chosen = {
    "Glitter": "community/fruits_veggies/glitter_aceberry",
    "Holo": "emskatowice2014/3dmax_holo",
    "Foil": "emskatowice2014/3dmax_foil",
    "Lenticular": "community/sticker_craft/lenticular_googly_eye",
}
for index, (kind, path) in enumerate(chosen.items()):
    kit = sticker_kit(path)
    assert kit.finish_type == kind, (kind, kit.label, kit.finish_type)
    stickers.apply_sticker(session(), target, kit, slots[index], wear=0.2)
body, material = paint_material(target)
print("SHADER stickers applied:", [node.label for node in group_nodes(material, stickers.STICKER_GROUP_PREFIX)])

nv = stickers.applied_stickers(target)
assert len(nv) == 4
assert pearl_wired(material), "sticker layers broke the pearlescent chain"
for node in group_nodes(material, stickers.STICKER_GROUP_PREFIX):
    kind = nv[[item.slot for item in nv].index(node[stickers.STICKER_SLOT_PROP])].material
    types = {child.type for child in node.node_tree.nodes}
    if kind.endswith("glitter"):
        assert "TEX_VORONOI" in types, "glitter layer has no micro-facet Voronoi"
    elif kind.endswith("holo"):
        assert "HUE_SAT" in types, "holo layer has no spectrum hue shift"
    elif "lenticular" in kind:
        assert "TEX_WAVE" in types, "lenticular layer has no lens ridges"
    if kind.endswith("foil"):
        assert "TEX_VORONOI" not in types

for index, item in enumerate(nv):
    millis = timed_live(target, item.slot)
    print(f"SHADER live {item.material.rsplit('/', 1)[-1]}: {millis:.3f} ms")
    assert millis < 1.0, f"live sticker update took {millis:.3f} ms"

# Swap finishes under the stickers, then back: pearlescence must leave and return,
# and every sticker layer must be rebuilt on the new paint.
wm.cs2rig_skin = "cu_m4a1-s_silence"
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
body, material = paint_material(target)
assert len(stickers.applied_stickers(target)) == 4, "stickers were lost by a finish swap"
assert not pearl_wired(material), "a non-pearlescent finish gained a pearl group"
assert len(group_nodes(material, stickers.STICKER_GROUP_PREFIX)) == 4
wm.cs2rig_skin = "cu_m4a1s_printstream"
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
body, material = paint_material(target)
assert pearl_wired(material) and len(group_nodes(material, stickers.STICKER_GROUP_PREFIX)) == 4
print("SHADER finish swap kept pearlescence and stickers")

file = work / "shader_reopen.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(file))
bpy.ops.wm.open_mainfile(filepath=str(file))
start()
wm = bpy.context.window_manager
target = next(obj for obj in bpy.data.objects if importer.WEAPON_KEY_PROP in obj.keys())
body, material = paint_material(target)
assert pearl_wired(material), "pearlescence did not survive save/reopen"
assert len(group_nodes(material, stickers.STICKER_GROUP_PREFIX)) == 4, "stickers did not survive save/reopen"
millis = timed_live(target, stickers.applied_stickers(target)[0].slot)
print(f"SHADER reopened live update: {millis:.3f} ms")
assert millis < 1.0
print("SHADER reopen kept pearlescence and stickers")

# Gloves: Vice must have a real sheen, and whichever glove authors real
# anisotropy must drive Principled's anisotropic lobe and tangent.
wm.cs2rig_auto_rig = False
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
armature = bpy.context.active_object
wm.cs2rig_glove = "sporty_blue_pink"
assert bpy.ops.cs2rig.apply_gloves() == {"FINISHED"}
mesh = next(obj for obj in gloves._glove_meshes(armature) if not obj.hide_render)
glove_material = next(slot.material for slot in mesh.material_slots if slot.material is not None and gloves.SHEEN_NODE in [node.name for node in slot.material.node_tree.nodes])
shader = paint._principled(glove_material)
assert shader.inputs["Sheen Weight"].links and shader.inputs["Sheen Tint"].links and shader.inputs["Sheen Roughness"].links
assert shader.inputs["Coat Weight"].links and 0.35 <= shader.inputs["Coat Roughness"].default_value <= 0.50
sheen_node = glove_material.node_tree.nodes[gloves.SHEEN_NODE]
assert sheen_node.image is not None and sheen_node.image.packed_file is not None
values = session().glove_values(cs2_rigs._kits["sporty_blue_pink"], gloves_mod.is_left(paint._game_material(glove_material)), 0, 0.0)
spec = gloves_mod.shader_sheen(values)
print("SHADER glove sheen:", spec)
assert spec.enabled and shader.inputs["Sheen Weight"].links
print("SHADER Vice sheen wired")

if abs(shader.inputs["Anisotropic"].default_value) < 0.05:
    # Nocts samples a textile that enables F_ANISOTROPIC_GLOSS.
    for name, kit in cs2_rigs._kits.items():
        if not gloves_mod.is_glove_kit(kit) or name not in cs2_rigs._paintable:
            continue
        try:
            candidate = gloves_mod.shader_sheen(session().glove_values(kit, True, 0, 0.0))
        except Exception:
            continue
        if candidate.anisotropy > 0.1 and candidate.enabled:
            wm.cs2rig_glove = name
            assert bpy.ops.cs2rig.apply_gloves() == {"FINISHED"}
            mesh = next(obj for obj in gloves._glove_meshes(armature) if not obj.hide_render)
            glove_material = next(slot.material for slot in mesh.material_slots if slot.material is not None and gloves.SHEEN_NODE in [node.name for node in slot.material.node_tree.nodes])
            shader = paint._principled(glove_material)
            assert shader.inputs["Anisotropic"].default_value > 0.1, name
            assert shader.inputs["Tangent"].links, name
            print(f"SHADER anisotropic glove wired: {gloves_mod.label(kit)} ({name}) at {shader.inputs['Anisotropic'].default_value:.2f}")
            break
    else:
        raise AssertionError("no glove finish exposed its anisotropy")

print("SHADER OK")

