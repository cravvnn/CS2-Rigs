"""Check the first-person control rig against real viewmodel arms, a weapon and clips.

    blender --background --factory-startup --python tools/fp_rig_check.py -- <out_dir>

Covers what the panel exposes for first-person arms: the 50 controls and their
widgets, rest-pose accuracy, arm IK, FK/IK snapping without skin jumps, the
weapon and hand-mount controls, the follow switches, Clip Mode and switching
back to Rig Mode from an action or a CS2 Rigs NLA chain without moving the arms,
POV camera invariance, duplicate safety, and Remove Pose Controls returning the
stock skeleton and mesh.
"""

import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import fp_rig, importer, nla, viewmodel  # noqa: E402
from cs2_rigs.core import fprigdata as fpdata  # noqa: E402

out_dir = Path(sys.argv[sys.argv.index("--") + 1])
out_dir.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
wm = bpy.context.window_manager
context = bpy.context
scene = context.scene

assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_viewmodel() == {"FINISHED"}
armature = context.active_object
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
weapon = importer.held_weapon_root(armature)
body = next(
    obj
    for obj in armature.children_recursive
    if obj.type == "MESH" and obj.get("cs2rig_role") == "default_gloves"
)
sleeves = next(obj for obj in armature.children_recursive if obj.type == "MESH" and obj.get("cs2rig_role") == "firstperson_sleeves")

# Start from the bind pose, the state Remove Pose Controls has to give back.
armature.animation_data.action = None
for bone in armature.pose.bones:
    bone.matrix_basis.identity()
bpy.ops.object.mode_set(mode="OBJECT")
context.view_layer.update()

bones_before = len(armature.data.bones)
stock = {
    bone.name: (bone.parent.name if bone.parent else None, bone.head_local.copy(), bone.matrix_local.copy())
    for bone in armature.data.bones
}
camera = viewmodel.find_pov_camera(armature)
assert camera is not None
pov_before = (
    tuple(armature.location),
    tuple(round(value, 9) for row in camera.matrix_world for value in row),
    camera.data.angle,
    camera.data.clip_start,
    camera.data.clip_end,
    viewmodel.read_pov_settings(armature),
    armature.parent.name if armature.parent else "",
)
weapon_parent = (weapon.parent, weapon.parent_type, weapon.parent_bone)

metrics = {}


def skin(obj):
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    points = [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    evaluated.to_mesh_clear()
    return points


def all_skin():
    return skin(body) + skin(sleeves)


def rotation_error(first, second):
    return first.to_quaternion().rotation_difference(second.to_quaternion()).angle


def reset_controls():
    for pose_bone in armature.pose.bones:
        if pose_bone.name.startswith(fp_rig.CTL):
            pose_bone.matrix_basis.identity()
    context.view_layer.update()


def joints(side):
    names = fpdata.limb_bones(side)
    pose_bones = armature.pose.bones
    return [pose_bones[names[key]].head.copy() for key in ("upper", "lower", "end")]


def pov_after():
    return (
        tuple(armature.location),
        tuple(round(value, 9) for row in camera.matrix_world for value in row),
        camera.data.angle,
        camera.data.clip_start,
        camera.data.clip_end,
        viewmodel.read_pov_settings(armature),
        armature.parent.name if armature.parent else "",
    )


# 1. Build through the panel operator; the arms armature is the character rig.
started = time.monotonic()
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
build_seconds = time.monotonic() - started
assert fp_rig.has_rig(armature)
assert not cs2_rigs.rig.has_rig(armature), "the first-person rig must not claim the full-body version"
limbs = fp_rig.rigged_limbs(armature)
controls = [bone.name for bone in armature.data.bones if bone.name.startswith(fp_rig.CTL)]
mechanisms = [
    bone.name
    for bone in armature.data.bones
    if bone.name.startswith((fp_rig.MCH, fp_rig.IKB))
]
print(
    "FP limbs:",
    limbs,
    "bones:",
    bones_before,
    "->",
    len(armature.data.bones),
    "controls:",
    len(controls),
    "mechanisms:",
    len(mechanisms),
)
assert limbs == [("arm", "L"), ("arm", "R")], limbs
assert sorted(controls) == sorted(fpdata.CONTROLS), (len(controls), len(fpdata.CONTROLS))
assert sorted(mechanisms) == sorted(fpdata.MECHANISMS), (len(mechanisms), len(fpdata.MECHANISMS))
assert len(controls) == 52 and len(mechanisms) == 62
assert len(armature.data.bones) == bones_before + 114
metrics["build_seconds"] = round(build_seconds, 2)
metrics["bones_added"] = len(armature.data.bones) - bones_before
metrics["controls"] = len(controls)

# 2. Structure: game bones untouched, rig in its own collections.
missing = [name for name in stock if name not in armature.data.bones]
assert not missing, missing
for name, (parent, head, matrix) in stock.items():
    bone = armature.data.bones[name]
    assert (bone.parent.name if bone.parent else None) == parent, name
    assert (bone.head_local - head).length < 1e-6, name
    assert max(abs(a - b) for row_a, row_b in zip(bone.matrix_local, matrix) for a, b in zip(row_a, row_b)) < 1e-6, name
collections = {collection.name: collection for collection in armature.data.collections_all}
assert collections["CS2 Controls"].is_visible
assert not collections["CS2 MCH"].is_visible and not collections["CS2 Deform"].is_visible
assert {bone.name for bone in collections["CS2 Controls"].bones} == set(controls)
assert all(
    len(bone.collections) == 1 and bone.collections[0].name == "CS2 Deform"
    for bone in armature.data.bones
    if not cs2_rigs.rig.is_rig_bone(bone.name)
)
assert armature.show_in_front
shaped = [bone for bone in armature.pose.bones if bone.name.startswith(fp_rig.CTL) and bone.custom_shape]
assert len(shaped) == 52, len(shaped)
assert armature.data.display_type == "STICK"

# 3. Rest pose: every stock bone reproduces the import exactly.
worst = ("", 0.0, 0.0)
for name, (_parent, head, matrix) in stock.items():
    pose_bone = armature.pose.bones[name]
    translation = (pose_bone.matrix.translation - matrix.translation).length
    angle = rotation_error(pose_bone.matrix, matrix)
    angle = min(abs(angle), abs(abs(angle) - 2 * math.pi))
    if math.degrees(angle) > worst[1]:
        worst = (name, math.degrees(angle), translation)
print("FP rest pose worst: %s %.6f deg, %.9f m" % worst)
assert worst[1] < 0.1 and worst[2] < 0.0001, worst
metrics["rest_worst_deg"] = round(worst[1], 6)
metrics["rest_worst_mm"] = round(worst[2] * 1000, 6)

# 4. Arm IK is a true two-bone solve, and the sleeve follows the upper arm.
assert armature[fp_rig.arm_switch("L")] == 1.0 and armature[fp_rig.arm_switch("R")] == 1.0
hand_target = Vector((0.30, -0.28, 1.22))
matrix = armature.pose.bones["CTL_hand_ik_L"].matrix.copy()
matrix.translation = hand_target
armature.pose.bones["CTL_hand_ik_L"].matrix = matrix
context.view_layer.update()
shoulder, elbow, tip = joints("L")
reach_error = (tip - hand_target).length
chain_error = (armature.pose.bones[fpdata.IKB + fpdata.FOREARM["L"]].tail - tip).length
upper_length = (stock[fpdata.FOREARM["L"]][1] - stock[fpdata.UPPER["L"]][1]).length
lower_length = (stock[fpdata.HAND["L"]][1] - stock[fpdata.FOREARM["L"]][1]).length
assert reach_error < 0.0001, reach_error
assert chain_error < 0.0001, chain_error
assert abs((elbow - shoulder).length - upper_length) < 0.0001
assert abs((tip - elbow).length - lower_length) < 0.0001
assert 0.01 < (elbow - shoulder).cross(tip - shoulder).length / (tip - shoulder).length < 0.3
# The sleeve cuff keeps its rest offset on the forearm in both modes.
forearm_rest = armature.data.bones[fpdata.FOREARM["L"]].matrix_local
cuff_rest = forearm_rest.inverted() @ armature.data.bones[fpdata.SLEEVE["L"]].matrix_local
cuff_now = armature.pose.bones[fpdata.FOREARM["L"]].matrix.inverted() @ armature.pose.bones[fpdata.SLEEVE["L"]].matrix
cuff_error = rotation_error(cuff_now, cuff_rest) + (cuff_now.translation - cuff_rest.translation).length
assert cuff_error < 1e-4, cuff_error
print(
    "FP arm IK error: %.6f mm (chain %.6f mm), cuff offset error: %.6f"
    % (reach_error * 1000, chain_error * 1000, cuff_error)
)
metrics["ik_reach_mm"] = round(reach_error * 1000, 6)
metrics["ik_chain_mm"] = round(chain_error * 1000, 6)
metrics["cuff_follow_error"] = round(cuff_error, 9)

# 5. FK <-> IK snaps hold the joints and the skin still.
reset_controls()
for name, rotation in (
    ("CTL_armUpperShoulder_L", (0.45, 0.0, 0.0)),
    ("CTL_arm_lower_L", (0.65, 0.0, 0.0)),
    ("CTL_armUpperShoulder_R", (-0.35, 0.0, 0.0)),
    ("CTL_arm_lower_R", (0.5, 0.0, 0.0)),
    ("CTL_hand_L", (0.0, 0.6, 0.0)),
):
    pose_bone = armature.pose.bones[name]
    pose_bone.rotation_mode = "XYZ"
    pose_bone.rotation_euler = rotation
context.view_layer.update()
worst_joint = worst_mean = worst_skin = 0.0
for limb, side in limbs:
    fp_rig.snap_fk_to_ik(context, armature, limb, side)
    fk_points = joints(side)
    before = all_skin()
    fp_rig.snap_ik_to_fk(context, armature, limb, side)
    ik_points = joints(side)
    after = all_skin()
    joint_shift = max((a - b).length for a, b in zip(fk_points, ik_points))
    distances = [(a - b).length for a, b in zip(before, after)]
    worst_joint = max(worst_joint, joint_shift)
    worst_mean = max(worst_mean, sum(distances) / len(distances))
    worst_skin = max(worst_skin, max(distances))
    print(
        "FP snap %s %s: joint %.4f mm, skin mean %.4f mm, max %.2f mm"
        % (limb, side, joint_shift * 1000, sum(distances) / len(distances) * 1000, max(distances) * 1000)
    )
assert worst_joint < 0.0001, worst_joint
assert worst_mean < 0.0005, worst_mean
assert worst_skin < 0.005, worst_skin
metrics["snap_joint_mm"] = round(worst_joint * 1000, 6)
metrics["snap_skin_mean_mm"] = round(worst_mean * 1000, 6)
metrics["snap_skin_max_mm"] = round(worst_skin * 1000, 3)

# Finger curl bends toward the palm and the hand carries it.
reset_controls()
tip_rest = armature.pose.bones["finger_middle_2_L"].head.copy()
finger = armature.pose.bones["CTL_finger_middle_0_L"]
finger.rotation_mode = "XYZ"
finger.rotation_euler = (0.9, 0.0, 0.0)
context.view_layer.update()
finger_move = (armature.pose.bones["finger_middle_2_L"].head - tip_rest).length
print("FP finger tip: %.1f mm" % (finger_move * 1000))
assert finger_move > 0.008
metrics["finger_tip_mm"] = round(finger_move * 1000, 2)

# The weapon is still bone-parented to the mount control's game bone.
assert weapon.parent is armature and weapon.parent_type == "BONE" and weapon.parent_bone == "wpn"
reset_controls()

# 6. Loading a viewmodel clip enters Clip Mode and Capture keeps the pose.
wm.cs2rig_clip = "viewmodel/rifle/rifle_ak/lookat01_ak"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
assert fp_rig.clip_mode(armature), "loading a viewmodel clip did not enter Clip Mode"
scene.frame_set((scene.frame_start + scene.frame_end) // 2)
context.view_layer.update()
assert all(
    constraint.mute
    for pose_bone in armature.pose.bones
    for constraint in pose_bone.constraints
    if constraint.name.startswith(fp_rig.RIG_CON)
)
clip_skin = all_skin()
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
assert not fp_rig.clip_mode(armature)
rig_skin = all_skin()
capture_shift = max((a - b).length for a, b in zip(clip_skin, rig_skin))
print("FP capture shift (action): %.4f mm" % (capture_shift * 1000))
assert capture_shift < 0.0001, capture_shift
metrics["capture_action_mm"] = round(capture_shift * 1000, 4)

# 7. The POV camera and its calibration never move.
assert pov_after() == pov_before, (pov_after(), pov_before)
print("FP POV unchanged:", viewmodel.read_pov_settings(armature))
metrics["pov_preset"] = viewmodel.read_pov_settings(armature)[0]

# 8. Follow switches: the weapon rides the right hand, the left hand rides the weapon.
assert fp_rig.follows(armature) == list(fp_rig.FOLLOWS)
# Weapon Follows Right Hand: move the right-hand IK control and check the
# weapon keeps its grip offset and actually travels with the hand.
assert bpy.ops.cs2rig.set_follow(prop="weapon_in_hand", on=True) == {"FINISHED"}
context.view_layer.update()
# A follow that is on survives a Clip Mode round trip without jumping.
wpn_rig = armature.pose.bones["wpn"].matrix.copy()
assert bpy.ops.cs2rig.clip_mode(clip=True) == {"FINISHED"}
assert fp_rig.clip_mode(armature)
context.view_layer.update()
wpn_clip = armature.pose.bones["wpn"].matrix.copy()
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
context.view_layer.update()
wpn_back = armature.pose.bones["wpn"].matrix.copy()
round_trip = max(
    (wpn_clip.translation - wpn_back.translation).length,
    rotation_error(wpn_clip, wpn_back),
)
print("FP follow across a Clip Mode round trip: %.4f (clip moved %.3f mm)" % (
    round_trip,
    (wpn_clip.translation - wpn_rig.translation).length * 1000,
))
assert round_trip < 1e-4, round_trip
metrics["follow_clip_round_trip"] = round(round_trip, 9)
wpn_before = armature.pose.bones["wpn"].matrix.copy()
hand_before = armature.pose.bones["hand_R"].matrix.copy()
grip_before = hand_before.inverted() @ wpn_before
right_ik = armature.pose.bones["CTL_hand_ik_R"]
right_matrix = right_ik.matrix.copy()
right_matrix.translation += Vector((-0.02, -0.05, 0.02))
right_ik.matrix = right_matrix
context.view_layer.update()
hand_after = armature.pose.bones["hand_R"].matrix.copy()
wpn_after = armature.pose.bones["wpn"].matrix.copy()
weapon_shift = (wpn_after.translation - wpn_before.translation).length
weapon_slip = ((hand_after.inverted() @ wpn_after) - grip_before).translation.length
assert weapon_shift > 0.01, weapon_shift
assert weapon_slip < 0.0001, weapon_slip
print("FP follow weapon_in_hand: weapon moved %.3f mm, slip %.4f mm" % (weapon_shift * 1000, weapon_slip * 1000))
metrics["follow_weapon_in_hand_slip_mm"] = round(weapon_slip * 1000, 6)
metrics["follow_weapon_in_hand_travel_mm"] = round(weapon_shift * 1000, 3)
assert bpy.ops.cs2rig.set_follow(prop="weapon_in_hand", on=False) == {"FINISHED"}
reset_controls()

# Left Hand Follows Weapon: move the weapon control and check the left-hand IK
# control keeps its foregrip offset and actually travels with the weapon.
assert bpy.ops.cs2rig.set_follow(prop="hand_L_on_weapon", on=True) == {"FINISHED"}
context.view_layer.update()
left_before = armature.pose.bones["CTL_hand_ik_L"].matrix.copy()
mount_before = armature.pose.bones["wpnHand_L"].matrix.copy()
grip_before = mount_before.inverted() @ left_before
left_hand_before = armature.pose.bones["hand_L"].head.copy()
weapon_control = armature.pose.bones["CTL_wpn"]
weapon_matrix = weapon_control.matrix.copy()
weapon_matrix = weapon_matrix @ Matrix.Rotation(math.radians(8), 4, "Z") @ Matrix.Translation((0.02, 0.0, 0.01))
weapon_control.matrix = weapon_matrix
context.view_layer.update()
mount_after = armature.pose.bones["wpnHand_L"].matrix.copy()
left_after = armature.pose.bones["CTL_hand_ik_L"].matrix.copy()
follow_shift = (left_after.translation - left_before.translation).length
follow_slip = ((mount_after.inverted() @ left_after) - grip_before).translation.length
left_hand_after = armature.pose.bones["hand_L"].head.copy()
assert follow_shift > 0.005, follow_shift
assert follow_slip < 0.0001, follow_slip
assert (left_hand_after - left_hand_before).length > 0.005
print("FP follow hand_L_on_weapon: hand control moved %.3f mm, slip %.4f mm" % (follow_shift * 1000, follow_slip * 1000))
metrics["follow_hand_L_on_weapon_slip_mm"] = round(follow_slip * 1000, 6)
metrics["follow_hand_L_on_weapon_travel_mm"] = round(follow_shift * 1000, 3)
assert bpy.ops.cs2rig.set_follow(prop="hand_L_on_weapon", on=False) == {"FINISHED"}
reset_controls()

# Toggling a follow never moves its owner.
for prop, (owner_name, _leader, _label) in fp_rig.FOLLOWS.items():
    before = armature.pose.bones[owner_name].matrix.copy()
    assert bpy.ops.cs2rig.set_follow(prop=prop, on=True) == {"FINISHED"}
    context.view_layer.update()
    shift = (armature.pose.bones[owner_name].matrix.translation - before.translation).length
    shift += rotation_error(armature.pose.bones[owner_name].matrix, before)
    assert bpy.ops.cs2rig.set_follow(prop=prop, on=False) == {"FINISHED"}
    context.view_layer.update()
    print("FP follow %s toggle shift: %.4f mm" % (prop, shift * 1000))
    assert shift < 0.0001, (prop, shift)
    reset_controls()

# The weapon mount points stay put on the weapon in Rig Mode.
context.view_layer.update()
pose_wpn = armature.pose.bones["wpn"].matrix
rest_wpn = armature.data.bones["wpn"].matrix_local
for side in fpdata.SIDES:
    mount = fpdata.WEAPON_HAND[side]
    local = pose_wpn.inverted() @ armature.pose.bones[mount].matrix
    rest = rest_wpn.inverted() @ armature.data.bones[mount].matrix_local
    assert rotation_error(local, rest) < 0.001
    assert (local.translation - rest.translation).length < 0.0001

# 9. Appending to NLA also enters Clip Mode, and leaving it captures the chain.
wm.cs2rig_clip = "viewmodel/rifle/rifle_ak/shoot1_ak"
wm.cs2rig_blend_frames = 4
assert bpy.ops.cs2rig.append_clip_nla() == {"FINISHED"}
assert fp_rig.clip_mode(armature), "appending to the NLA chain did not enter Clip Mode"
summary = nla.chain_summary(armature)
assert summary is not None and summary[0] == 2, summary
scene.frame_set(max(summary[1], summary[2] - 4))
context.view_layer.update()
chain_skin = all_skin()
assert bpy.ops.cs2rig.clip_mode(clip=False) == {"FINISHED"}
chain_captured = all_skin()
chain_shift = max((a - b).length for a, b in zip(chain_skin, chain_captured))
print("FP capture shift (NLA %s): %.4f mm" % (summary, chain_shift * 1000))
assert chain_shift < 0.0001, chain_shift
metrics["capture_nla_mm"] = round(chain_shift * 1000, 4)

# 10. Duplicate safety: removing the rig from one armature keeps the other's widgets.
bpy.ops.object.mode_set(mode="OBJECT")
duplicate = armature.copy()
duplicate.data = armature.data.copy()
duplicate.name = f"{armature.name}.duplicate"
for collection in armature.users_collection:
    collection.objects.link(duplicate)
duplicate.data.pose_position = "POSE"
duplicate_widgets = {pose_bone.custom_shape for pose_bone in duplicate.pose.bones if pose_bone.custom_shape}
assert duplicate_widgets

# 11. Removal gives the stock skeleton, twists, animation and mesh back.
first_chain_skin = chain_skin
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
assert not fp_rig.has_rig(armature)
assert len(armature.data.bones) == bones_before, "removing the controls left bones behind"
assert sorted(constraint.name for pose_bone in armature.pose.bones for constraint in pose_bone.constraints) == [
    "CS2 Rigs Twist"
] * 4
assert armature.animation_data is None or not armature.animation_data.drivers
assert not [pose_bone for pose_bone in armature.pose.bones if pose_bone.custom_shape]
assert duplicate_widgets <= {pose_bone.custom_shape for pose_bone in duplicate.pose.bones if pose_bone.custom_shape}, (
    "removing one rig deleted widgets a duplicated armature still uses"
)
assert armature.data.display_type == "STICK" and not armature.show_in_front
context.view_layer.update()
for name, (parent, head, matrix) in stock.items():
    bone = armature.data.bones[name]
    assert (bone.parent.name if bone.parent else None) == parent, name
    assert (bone.head_local - head).length < 1e-6, name
    assert max(abs(a - b) for row_a, row_b in zip(bone.matrix_local, matrix) for a, b in zip(row_a, row_b)) < 1e-6, name
assert pov_after() == pov_before, (pov_after(), pov_before)
after_remove = all_skin()
removal_delta = [(a - b).length for a, b in zip(first_chain_skin, after_remove)]
print("FP mesh vs stock after removal: max %.6f mm" % (max(removal_delta) * 1000))
assert max(removal_delta) < 0.0001, max(removal_delta)
metrics["removal_skin_mm"] = round(max(removal_delta) * 1000, 6)
bpy.data.objects.remove(duplicate, do_unlink=True)

# 12. Building twice is a no-op, and a second Removal is clean too.
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
fp_rig.build(armature)  # idempotent: the panel button is already disabled
context.view_layer.update()
assert len(armature.data.bones) == bones_before + 114
assert len(fp_rig.rigged_limbs(armature)) == 2
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
assert len(armature.data.bones) == bones_before
assert not [obj for obj in bpy.data.objects if obj.name.startswith(cs2_rigs.rig.rig_layout.WIDGET_PREFIX)], (
    "widget meshes left behind"
)
assert bpy.data.collections.get(cs2_rigs.rig.rig_layout.WIDGET_COLLECTION) is None
assert weapon is not None and weapon.name in bpy.data.objects

(Path(out_dir) / "fp_rig_metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
print("FP metrics:", metrics)
print("FP OK")
