"""End-to-end checks for the 0.6.0 polish pack, and its GPU showcase renders.

    blender --background --factory-startup --python tools/polish_check.py -- <out_dir>

Covers Auto-Add Pose Controls, the eye target's world lock, real CS2 agent
patches on several agents (including Rig Mode and Clip Mode), and a complete
loadout preset round-trip. With an out_dir it also renders the three showcase
images with Cycles on the GPU.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import loadouts, patches, rig  # noqa: E402
from cs2_rigs.core import attachments as attachments_core  # noqa: E402
from cs2_rigs.core import loadouts as loadouts_core  # noqa: E402
from cs2_rigs.core import patches as patches_core  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else Path(__file__).resolve().parent / "polish_check"
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
wm = context.window_manager
scene = context.scene
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
session = cs2_rigs.session.get()

loadouts.PRESET_PATH = out_dir / "presets.json"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def remove_agent(agent):
    if agent is None:
        return
    if rig.has_rig(agent):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        rig.remove(agent, quiet=True)
    collection = agent.users_collection[0] if agent.users_collection else None
    objects = [agent, *agent.children_recursive]
    for obj in objects:
        if obj.name in bpy.data.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
    if collection is not None and not collection.objects and not collection.children:
        bpy.data.collections.remove(collection)


def import_agent(key: str, auto_rig: bool = True):
    wm.cs2rig_auto_rig = auto_rig
    wm.cs2rig_agent = key
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    return cs2_rigs.importer.find_agent_armature(context)


def body_mesh(agent):
    return next(
        obj
        for obj in agent.children_recursive
        if obj.type == "MESH" and obj.name.endswith("thirdperson_body")
    )


def evaluated_points(mesh):
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = mesh.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    points = [vertex.co.copy() for vertex in data.vertices]
    evaluated.to_mesh_clear()
    return points


def patch_layers(agent) -> list:
    found = []
    for mesh in rig._agent_meshes(agent):
        for slot in mesh.material_slots:
            material = slot.material
            if material is None or material.node_tree is None:
                continue
            for node in material.node_tree.nodes:
                if node.type == "GROUP" and node.node_tree is not None and node.node_tree.name.startswith(
                    patches.PATCH_GROUP_PREFIX
                ):
                    found.append(node)
    return found


def patch_data_counts(agent) -> tuple[int, int, int]:
    patch_materials = [
        material
        for mesh in rig._agent_meshes(agent)
        for slot in mesh.material_slots
        if slot.material is not None and patches.PATCH_BASE_MATERIAL_PROP in slot.material.keys()
        for material in [slot.material]
    ]
    groups = [
        group
        for group in bpy.data.node_groups
        if group.name.startswith(patches.PATCH_GROUP_PREFIX)
    ]
    images = [image for image in bpy.data.images if image.get(patches.PATCH_IMAGE_PROP)]
    return len(set(patch_materials)), len(groups), len(images)


def assert_clean_patches():
    assert not [
        material
        for material in bpy.data.materials
        if patches.PATCH_BASE_MATERIAL_PROP in material.keys() and material.users
    ], "a patch material copy was left behind"
    assert not [
        group for group in bpy.data.node_groups if group.name.startswith(patches.PATCH_GROUP_PREFIX) and group.users
    ], "a patch layer node group was left behind"
    assert not [
        image for image in bpy.data.images if image.get(patches.PATCH_IMAGE_PROP) and image.users
    ], "a patch texture was left behind"


def look_at(camera, point):
    direction = Vector(point) - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def studio(scene, *, dark: bool = False, backdrop: bool = True):
    """Neutral studio lighting and a seamless grey backdrop for the showcase renders."""
    world = bpy.data.worlds.new("polish world")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs[0].default_value = (0.035, 0.038, 0.042, 1.0) if dark else (0.055, 0.06, 0.068, 1.0)
    background.inputs[1].default_value = 1.0
    scene.world = world

    if backdrop:
        floor_material = bpy.data.materials.new("polish floor")
        floor_material.use_nodes = True
        shader = next(node for node in floor_material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        shader.inputs["Base Color"].default_value = (0.055, 0.058, 0.062, 1.0) if dark else (0.11, 0.115, 0.12, 1.0)
        shader.inputs["Roughness"].default_value = 0.65
        bpy.ops.mesh.primitive_plane_add(size=24, location=(0.0, 0.0, -0.002))
        floor = context.active_object
        floor.data.materials.append(floor_material)
        bpy.ops.mesh.primitive_plane_add(size=44, location=(0.0, 6.0, 7.0), rotation=(math.radians(90), 0.0, 0.0))
        wall = context.active_object
        wall.data.materials.append(floor_material)

    def area(name, location, rotation, energy, size, color=(1.0, 1.0, 1.0)):
        data = bpy.data.lights.new(name, "AREA")
        data.energy = energy
        data.size = size
        data.color = color
        light = bpy.data.objects.new(name, data)
        scene.collection.objects.link(light)
        light.location = location
        light.rotation_euler = rotation

    area("polish key", (1.7, -2.0, 2.7), (math.radians(52), 0.0, math.radians(40)), 500, 1.8, (1.0, 0.96, 0.9))
    area("polish fill", (-2.1, -1.5, 1.6), (math.radians(74), 0.0, math.radians(-52)), 180, 2.4, (0.86, 0.92, 1.0))
    area("polish rim", (0.4, 2.4, 2.4), (math.radians(115), 0.0, math.radians(178)), 450, 1.6, (0.92, 0.96, 1.0))
    return world


def render(scene, *, location, target, lens, path, dark=False, backdrop=True):
    studio(scene, dark=dark, backdrop=backdrop)
    cam_data = bpy.data.cameras.new("polish camera")
    cam_data.lens = lens
    cam_data.sensor_width = 36.0
    camera = bpy.data.objects.new("polish camera", cam_data)
    scene.collection.objects.link(camera)
    camera.location = location
    look_at(camera, target)
    scene.camera = camera

    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.get_devices()
    for device in prefs.devices:
        device.use = device.type == "OPTIX"
    scene.cycles.device = "GPU"
    scene.cycles.samples = 128
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.view_settings.view_transform = "AgX"
    for look in ("AgX - Medium High Contrast", "Medium High Contrast", "None"):
        try:
            scene.view_settings.look = look
            break
        except TypeError:
            continue
    scene.render.resolution_x = 1920
    scene.render.resolution_y = 1080
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    print("POLISH render:", path)


# --------------------------------------------------------------------------- #
# 1. Auto-Add Pose Controls
# --------------------------------------------------------------------------- #
wm.cs2rig_auto_rig = False
agent = import_agent("ctm_fbi/ctm_fbi_varianth", auto_rig=False)
assert not rig.has_rig(agent), "Auto-Add Pose Controls off still built the controls"
stock_bones = len(agent.data.bones)
assert stock_bones > 80, stock_bones
remove_agent(agent)

agent = import_agent("ctm_fbi/ctm_fbi_varianth", auto_rig=True)
assert rig.has_rig(agent), "Auto-Add Pose Controls on did not build the controls"
assert len(rig.rigged_limbs(agent)) == 4
assert len([bone for bone in agent.data.bones if bone.name.startswith(rig.CTL)]) == 71
assert len(agent.data.bones) == stock_bones + 157, len(agent.data.bones)
assert rig.EYE_LOCK_PROP in agent.keys()
print(f"POLISH auto-rig: off imported {stock_bones} bones, on imported {stock_bones} + 157 rig bones")


# --------------------------------------------------------------------------- #
# 2. Eye Target World-Lock
# --------------------------------------------------------------------------- #
bpy.ops.object.mode_set(mode="POSE")
eye_target = agent.pose.bones["CTL_eye_target"]
head = agent.pose.bones["CTL_head_0"]
pelvis = agent.pose.bones["CTL_pelvis"]
rest_gaze = {
    eye: agent.data.bones[eye].matrix_local.to_3x3().inverted() @ Vector((0, -1, 0))
    for eye in ("eyeball_l", "eyeball_r")
}

locked_at = eye_target.matrix.translation.copy()
head.rotation_mode = "XYZ"
head.rotation_euler = (0.0, math.radians(20.0), 0.0)
context.view_layer.update()
unlocked_move = (eye_target.matrix.translation - locked_at).length
assert unlocked_move > 0.5, f"unlocked eye target did not follow 20 deg head yaw ({unlocked_move:.4f} m)"
head.rotation_euler = (0.0, 0.0, 0.0)
context.view_layer.update()

assert bpy.ops.cs2rig.set_follow(prop=rig.EYE_LOCK_PROP, on=True) == {"FINISHED"}
context.view_layer.update()
toggle_pop = (eye_target.matrix.translation - locked_at).length
assert toggle_pop < 0.0001, f"turning the lock on moved the eye target {toggle_pop * 1000:.3f} mm"

worst_drift, worst_gaze = 0.0, 0.0
for euler in (
    (0.0, math.radians(20.0), 0.0),
    (0.0, math.radians(-20.0), 0.0),
    (math.radians(15.0), 0.0, 0.0),
    (math.radians(-15.0), 0.0, 0.0),
):
    head.rotation_euler = euler
    context.view_layer.update()
    worst_drift = max(worst_drift, (eye_target.matrix.translation - locked_at).length)
    for eye in ("eyeball_l", "eyeball_r"):
        pose_bone = agent.pose.bones[eye]
        gaze = (pose_bone.matrix.to_3x3() @ rest_gaze[eye]).normalized()
        to_target = (agent.pose.bones["eye_target"].head - pose_bone.head).normalized()
        worst_gaze = max(worst_gaze, math.degrees(gaze.angle(to_target)))
pelvis.location = (0.3, 0.2, 0.1)
context.view_layer.update()
worst_drift = max(worst_drift, (eye_target.matrix.translation - locked_at).length)
pelvis.location = (0.0, 0.0, 0.0)
assert worst_drift < 0.0001, f"the locked eye target drifted {worst_drift * 1000:.3f} mm"
assert worst_gaze < 0.5, f"the eyes were {worst_gaze:.3f} deg off the locked target"
head.rotation_euler = (0.0, 0.0, 0.0)
context.view_layer.update()
assert bpy.ops.cs2rig.set_follow(prop=rig.EYE_LOCK_PROP, on=False) == {"FINISHED"}
context.view_layer.update()
unlock_pop = (eye_target.matrix.translation - locked_at).length
assert unlock_pop < 0.0001, f"turning the lock off moved the eye target {unlock_pop * 1000:.3f} mm"
print(
    "POLISH eye world-lock: unlocked yaw %.3f m, toggle %.4f mm, head/pelvis drift %.4f mm, gaze %.3f deg, unlock %.4f mm"
    % (unlocked_move, toggle_pop * 1000, worst_drift * 1000, worst_gaze, unlock_pop * 1000)
)
bpy.ops.object.mode_set(mode="OBJECT")
remove_agent(agent)


# --------------------------------------------------------------------------- #
# 3. Agent Patches, on two agents, through Rig Mode and Clip Mode
# --------------------------------------------------------------------------- #
def patch_agent(key: str) -> None:
    agent = import_agent(key, auto_rig=True)
    slots = patches.available_slots(session, agent)
    assert len(slots) >= 2, f"{key} has only {len(slots)} patch slots"
    kit_a = next(kit for kit in session.patches() if kit.name == "patch_banana")
    kit_b = next(kit for kit in session.patches() if kit.name == "patch_howl")
    assert patches.apply_patch(session, context, agent, kit_a, slot=slots[0].slot, material=slots[0].material)
    assert patches.apply_patch(session, context, agent, kit_b, slot=slots[1].slot, material=slots[1].material)
    applied = patches.applied_patches(agent)
    assert [(item.slot, item.name) for item in applied] == [
        (slots[0].slot, "patch_banana"),
        (slots[1].slot, "patch_howl"),
    ], applied
    layers = patch_layers(agent)
    assert len(layers) == 2, f"{key} has {len(layers)} patch layers"
    copied, groups, images = patch_data_counts(agent)
    assert copied == 1 and groups >= 2 and images >= 3, (copied, groups, images)

    # Rig Mode: a turned head and spine must deform the body under the patch.
    bpy.ops.object.mode_set(mode="POSE")
    body = body_mesh(agent)
    before = evaluated_points(body)
    head = agent.pose.bones["CTL_head_0"]
    spine = agent.pose.bones["CTL_spine_2"]
    head.rotation_mode = spine.rotation_mode = "XYZ"
    head.rotation_euler = (0.0, 0.0, math.radians(25.0))
    spine.rotation_euler = (0.0, math.radians(12.0), 0.0)
    context.view_layer.update()
    after = evaluated_points(body)
    moved = max((a - b).length for a, b in zip(before, after))
    assert moved > 0.01, f"{key}'s body did not move under the rig ({moved:.4f} m)"
    assert len(patch_layers(agent)) == 2, "the patch layers fell off in Rig Mode"
    head.rotation_euler = (0.0, 0.0, 0.0)
    spine.rotation_euler = (0.0, 0.0, 0.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    context.view_layer.update()

    # Clip Mode: a game clip plays on the bare skeleton with the patch layers intact.
    wm.cs2rig_clip = "world/rifle/_default_rifle/run_n_rifle"
    assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
    assert rig.clip_mode(agent), "loading a clip did not enter Clip Mode"
    scene.frame_set((scene.frame_start + scene.frame_end) // 2)
    context.view_layer.update()
    assert len(patch_layers(agent)) == 2, "the patch layers fell off in Clip Mode"
    assert len(patches.applied_patches(agent)) == 2
    rig.enter_rig_mode(agent)
    assert not rig.clip_mode(agent)
    assert len(patch_layers(agent)) == 2, "the patch layers fell off coming back to Rig Mode"

    # Removal leaves no patch material, node group or texture behind.
    assert patches.remove_patch(agent, slots[0].slot, slots[0].material, session=session)
    assert [(item.slot, item.name) for item in patches.applied_patches(agent)] == [(slots[1].slot, "patch_howl")]
    assert len(patch_layers(agent)) == 1
    assert patches.clear_patches(agent) == 1
    assert patches.applied_patches(agent) == []
    assert patch_layers(agent) == []
    assert_clean_patches()
    print(f"POLISH patches on {key}: 2 layers, rig {moved * 1000:.1f} mm of body, clip mode, clean removal")
    remove_agent(agent)


patch_agent("ctm_sas/ctm_sas_variantf")
patch_agent("ctm_fbi/ctm_fbi_varianth")


# --------------------------------------------------------------------------- #
# 4. Complete Loadout Preset round-trip
# --------------------------------------------------------------------------- #
agent = import_agent("ctm_fbi/ctm_fbi_varianth", auto_rig=True)
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
wm.cs2rig_skin = "gs_ak47_bloodsport"
wm.cs2rig_wear, wm.cs2rig_seed = 0.15, 42
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
wm.cs2rig_sticker_slot = "0"
wm.cs2rig_sticker = "Crown (Foil)"
assert bpy.ops.cs2rig.apply_sticker() == {"FINISHED"}
wm.cs2rig_glove = "slick_red"
wm.cs2rig_glove_wear, wm.cs2rig_glove_seed = 0.15, 44
assert bpy.ops.cs2rig.apply_gloves() == {"FINISHED"}
wm.cs2rig_charm = "That's Bananas"
wm.cs2rig_charm_offset_x, wm.cs2rig_charm_offset_y, wm.cs2rig_charm_offset_z = 0.5, -0.25, 1.75
wm.cs2rig_charm_scale = 1.35
assert bpy.ops.cs2rig.attach_charm() == {"FINISHED"}
wm.cs2rig_stattrak_kills = 1337
assert bpy.ops.cs2rig.attach_stattrak() == {"FINISHED"}
wm.cs2rig_nametag_text = "PHANTOM"
assert bpy.ops.cs2rig.attach_nametag() == {"FINISHED"}
wm.cs2rig_holster_weapon = "awp"
wm.cs2rig_holster_slot = "primary"
assert bpy.ops.cs2rig.holster_weapon() == {"FINISHED"}
slot = next(item for item in cs2_rigs._patch_slots_for(context) if item[0] != "NONE")
wm.cs2rig_patch_slot = slot[0]
wm.cs2rig_patch = "Crazy Banana"
assert bpy.ops.cs2rig.apply_patch() == {"FINISHED"}

saved = loadouts.capture_preset(context, session, "PHANTOM FULL")
loadouts.preset_store().save(saved)
assert saved.charm is not None and saved.charm.scale == 1.35, saved.charm
assert saved.stattrak == 1337 and saved.nametag == "PHANTOM"
assert [(h.key, h.slot) for h in saved.holstered] == [("awp", "primary")], saved.holstered
assert len(saved.patches) == 1 and saved.patches[0].name == "patch_banana"
print("POLISH preset saved:", saved.name)

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
for collection in list(bpy.data.collections):
    bpy.data.collections.remove(collection)
assert len(bpy.data.objects) == 0

restored = loadouts.apply_preset(context, session, loadouts.preset_store().get("PHANTOM FULL"))
assert not restored.warnings, restored.warnings
agent = cs2_rigs.importer.find_agent_armature(context)
target = cs2_rigs.importer.find_weapon_target(context)
assert agent is not None and target is not None
assert agent.get(cs2_rigs.importer.AGENT_KEY_PROP) == "ctm_fbi/ctm_fbi_varianth"
assert cs2_rigs.importer.weapon_key(target) == "ak47"
skin = cs2_rigs.paint.worn_skin_settings(target)
assert skin is not None and skin[0] == "gs_ak47_bloodsport" and abs(skin[1] - 0.15) < 1e-4 and skin[2] == 42, skin
worn = cs2_rigs.gloves.worn_glove_settings(agent)
assert worn is not None and worn[0] == "slick_red" and abs(worn[1] - 0.15) < 1e-4 and worn[2] == 44, worn
applied_stickers = cs2_rigs.stickers.applied_stickers(target)
assert len(applied_stickers) == 1 and applied_stickers[0].label == "Crown (Foil)"
charm = cs2_rigs.attachment_mod.charm_state(target)
assert charm is not None and charm.name == "kc_missinglink_banana"
assert charm.offset == (0.5, -0.25, 1.75) and abs(charm.scale - 1.35) < 1e-4, charm
assert cs2_rigs.attachment_mod.stat_trak_state(target).kills == 1337
assert cs2_rigs.attachment_mod.name_tag_state(target).text == "PHANTOM"
assert cs2_rigs.attachment_mod.holstered_weapons(agent) == [
    attachments_core.HolsteredWeapon(key="awp", slot="primary")
]
assert [(item.slot, item.name) for item in patches.applied_patches(agent)] == [(0, "patch_banana")]
print("POLISH preset restored: agent, AK-47 Bloodsport, sticker, gloves, charm, StatTrak, name tag, AWP, patch")


# --------------------------------------------------------------------------- #
# 5. Showcase renders (Cycles OPTIX)
# --------------------------------------------------------------------------- #
# Patch close-up: a clean FBI agent whose outfit shows two real patches.
bpy.ops.object.mode_set(mode="OBJECT")
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
for collection in list(bpy.data.collections):
    bpy.data.collections.remove(collection)
wm.cs2rig_auto_rig = True
agent = import_agent("ctm_fbi/ctm_fbi_varianth", auto_rig=True)
slots = patches.available_slots(session, agent)
patch_a = next(kit for kit in session.patches() if kit.name == "patch_banana")
patch_b = next(kit for kit in session.patches() if kit.name == "patch_howl")
patches.apply_patch(session, context, agent, patch_a, slot=slots[0].slot)
patches.apply_patch(session, context, agent, patch_b, slot=slots[1].slot)
render(
    scene,
    location=(0.75, -3.55, 1.56),
    target=(0.0, 0.0, 1.52),
    lens=78,
    path=out_dir / "agent_patches_closeup.png",
)

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
for collection in list(bpy.data.collections):
    bpy.data.collections.remove(collection)

# Eye world-lock: lock eye target onto camera lens, then yaw head horizontally 22 degrees.
agent = import_agent("ctm_fbi/ctm_fbi_varianth", auto_rig=True)
bpy.ops.object.mode_set(mode="POSE")
eye_locked = agent.pose.bones["CTL_eye_target"]
camera_location = Vector((-0.30, -1.55, 1.74))
eye_mat = eye_locked.matrix.copy()
eye_mat.translation = camera_location + Vector((0.0, 0.0, 0.02))
eye_locked.matrix = eye_mat
context.view_layer.update()
rig.set_eye_world_lock(context, agent, True)
context.view_layer.update()
locked_pos = eye_locked.matrix.translation.copy()
head = agent.pose.bones["CTL_head_0"]
head.rotation_mode = "XYZ"
head.rotation_euler = (0.0, math.radians(-22.0), 0.0)
context.view_layer.update()
assert (eye_locked.matrix.translation - locked_pos).length < 0.0001
bpy.ops.object.mode_set(mode="OBJECT")
render(
    scene,
    location=camera_location,
    target=(0.0, 0.0, 1.75),
    lens=70,
    path=out_dir / "eye_world_lock.png",
    dark=True,
    backdrop=False,
)

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
for collection in list(bpy.data.collections):
    bpy.data.collections.remove(collection)

# The complete preset scene again, for the last picture.
cs2_rigs._fill_lists(context, session)
restored = loadouts.apply_preset(context, session, loadouts.preset_store().get("PHANTOM FULL"))
assert not restored.warnings, restored.warnings
render(
    scene,
    location=(-3.4, -3.1, 1.48),
    target=(0.0, 0.0, 0.94),
    lens=45,
    path=out_dir / "full_preset_restored.png",
)

print("POLISH OK")
