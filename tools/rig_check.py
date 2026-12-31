"""Check the full-body control rig against a real agent and game clip in Blender.

    blender --background --factory-startup --python tools/rig_check.py -- <out_dir>

Covers what the panel exposes: the 71 controls and their widgets, rest-pose
accuracy, arm and leg IK, FK/IK snapping without skin jumps, pelvis and foot
planting, toes, fingers, wrist twist, eye tracking, Clip Mode and switching back
to Rig Mode without moving the character, the weapon-follow switches, duplicate
safety, and Remove Pose Controls returning the stock skeleton and mesh.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import rig  # noqa: E402
from cs2_rigs.core import rigdata  # noqa: E402

out_dir = Path(sys.argv[sys.argv.index("--") + 1])
out_dir.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
wm = bpy.context.window_manager
wm.cs2rig_auto_rig = False  # this check builds and removes the rig itself
context = bpy.context
scene = context.scene

assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
armature = context.active_object
body = next(
    obj for obj in armature.children_recursive if obj.type == "MESH" and obj.name.endswith("thirdperson_body")
)

bones_before = len(armature.data.bones)
stock = {
    bone.name: (bone.parent.name if bone.parent else None, bone.head_local.copy(), bone.matrix_local.copy())
    for bone in armature.data.bones
}


def skin():
    context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = body.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    points = [vertex.co.copy() for vertex in mesh.vertices]
    evaluated.to_mesh_clear()
    return points


def joints(limb, side):
    context.view_layer.update()
    names = rig.limb_bones(limb, side)
    pose_bones = armature.pose.bones
    return [pose_bones[names[key]].head.copy() for key in ("upper", "lower", "end")], pose_bones[names["end"]].matrix.copy()


def rotation_error(first, second):
    return first.to_quaternion().rotation_difference(second.to_quaternion()).angle


def local_twist(name, axis):
    context.view_layer.update()
    pose_bone = armature.pose.bones[name]
    parent_rest = pose_bone.bone.parent.matrix_local.inverted() @ pose_bone.bone.matrix_local
    local = parent_rest.inverted() @ pose_bone.parent.matrix.inverted() @ pose_bone.matrix
    return math.degrees(local.to_quaternion().to_swing_twist(axis)[1])


def reset_controls():
    for pose_bone in armature.pose.bones:
        if pose_bone.name.startswith(rig.CTL):
            pose_bone.matrix_basis.identity()
    context.view_layer.update()


# The stock agent playing the raw clip, before any control rig exists. This is
# what Remove Pose Controls must give back.
wm.cs2rig_clip = "world/rifle/_default_rifle/run_n_rifle"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
action = armature.animation_data.action
scene.frame_set((scene.frame_start + scene.frame_end) // 2)
stock_skin = skin()
animation = armature.animation_data
animation.action = None
for pose_bone in armature.pose.bones:
    pose_bone.matrix_basis.identity()
context.view_layer.update()

assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
limbs = rig.rigged_limbs(armature)
controls = [bone.name for bone in armature.data.bones if bone.name.startswith(rig.CTL)]
print("RIG limbs:", limbs, "bones:", bones_before, "->", len(armature.data.bones), "controls:", len(controls))
assert len(limbs) == 4
assert len(controls) == 71, len(controls)
assert len(controls) == len(set(controls))

scene.frame_set(scene.frame_start)
context.view_layer.update()


# 1. Structure: game bones untouched, controls in their own collections.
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
assert collections["CS2 Deform"].bones and all(
    len(bone.collections) == 1 and bone.collections[0].name == "CS2 Deform"
    for bone in armature.data.bones
    if not rig.is_rig_bone(bone.name)
), "game bones are not isolated in CS2 Deform"
assert armature.show_in_front
shaped = [bone for bone in armature.pose.bones if bone.name.startswith(rig.CTL) and bone.custom_shape]
print("RIG controls with widgets:", len(shaped))
assert len(shaped) == 71

# 2. Rest pose: every game bone except the eyes reproduces the import exactly.
worst = ("", 0.0, 0.0)
for name, (_parent, head, matrix) in stock.items():
    if name.startswith("eyeball"):
        continue
    pose_bone = armature.pose.bones[name]
    translation = (pose_bone.matrix.translation - matrix.translation).length
    angle = pose_bone.matrix.to_quaternion().rotation_difference(matrix.to_quaternion()).angle
    angle = min(abs(angle), abs(abs(angle) - 2 * math.pi))
    if math.degrees(angle) > worst[1]:
        worst = (name, math.degrees(angle), translation)
print("RIG rest pose worst: %s %.3f deg, %.6f m" % worst)
assert worst[1] < 0.25 and worst[2] < 5e-4, worst

# 3. Arm and leg IK are true two-bone solves.
wm.cs2rig_clip = "world/rifle/_default_rifle/run_n_rifle"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
assert rig.clip_mode(armature), "loading a clip did not enter Clip Mode"
rig.enter_rig_mode(armature)  # capture the clip's first frame on the controls
context.view_layer.update()
reset_controls()
target = Vector((0.30, -0.30, 1.25))
matrix = armature.pose.bones["CTL_hand_ik_L"].matrix.copy()
matrix.translation = target
armature.pose.bones["CTL_hand_ik_L"].matrix = matrix
context.view_layer.update()
shoulder, elbow, tip = (armature.pose.bones[name].head.copy() for name in ("arm_upper_L", "arm_lower_L", "hand_L"))
assert (tip - target).length < 1e-4, (tip - target).length
upper_length = (stock["arm_lower_L"][1] - stock["arm_upper_L"][1]).length
lower_length = (stock["hand_L"][1] - stock["arm_lower_L"][1]).length
assert abs((elbow - shoulder).length - upper_length) < 1e-4
assert abs((tip - elbow).length - lower_length) < 1e-4
assert 0.02 < (elbow - shoulder).cross(tip - shoulder).length / (tip - shoulder).length < 0.25
print("RIG arm IK error: %.6f m" % (tip - target).length)

reset_controls()
target = Vector((0.14, -0.30, 0.25))
matrix = armature.pose.bones["CTL_foot_ik_L"].matrix.copy()
matrix.translation = target
armature.pose.bones["CTL_foot_ik_L"].matrix = matrix
context.view_layer.update()
shoulder, elbow, tip = (armature.pose.bones[name].head.copy() for name in ("leg_upper_L", "leg_lower_L", "ankle_L"))
assert (tip - target).length < 1e-4, (tip - target).length
assert abs((elbow - shoulder).length - (stock["leg_lower_L"][1] - stock["leg_upper_L"][1]).length) < 1e-4
assert abs((tip - elbow).length - (stock["ankle_L"][1] - stock["leg_lower_L"][1]).length) < 1e-4
print("RIG leg IK error: %.6f m" % (tip - target).length)

# 4. Pelvis moves the body, feet stay planted under IK.
reset_controls()
matrix = armature.pose.bones["CTL_pelvis"].matrix.copy()
matrix.translation += Vector((0, 0, 0.15))
armature.pose.bones["CTL_pelvis"].matrix = matrix
context.view_layer.update()
lift = armature.pose.bones["pelvis"].head.z - stock["pelvis"][1].z
head_up = armature.pose.bones["head_0"].head.z - stock["head_0"][1].z
plant = (armature.pose.bones["ankle_L"].head - stock["ankle_L"][1]).length
print("RIG pelvis lift %.3f m, head %.3f m, foot drift %.6f m" % (lift, head_up, plant))
assert abs(lift - 0.15) < 1e-4 and abs(head_up - 0.15) < 1e-4 and plant < 1e-4

# 5. Foot and toe controls.
reset_controls()
ankle_rest = armature.pose.bones["ankle_L"].matrix.copy()
foot = armature.pose.bones["CTL_foot_ik_L"]
foot.rotation_mode = "XYZ"
foot.rotation_euler = (0.35, 0, 0)
context.view_layer.update()
roll = math.degrees(ankle_rest.to_quaternion().rotation_difference(armature.pose.bones["ankle_L"].matrix.to_quaternion()).angle)
moved = (armature.pose.bones["ankle_L"].head - ankle_rest.translation).length
print("RIG foot roll %.1f deg, ankle moved %.6f m" % (roll, moved))
assert roll > 15 and moved < 1e-4

reset_controls()
ball_rest = armature.pose.bones["ball_L"].matrix.copy()
toe = armature.pose.bones["CTL_ball_L"]
toe.rotation_mode = "XYZ"
toe.rotation_euler = (0.5, 0, 0)
context.view_layer.update()
bend = math.degrees(ball_rest.to_quaternion().rotation_difference(armature.pose.bones["ball_L"].matrix.to_quaternion()).angle)
print("RIG ball bend %.1f deg" % bend)
assert bend > 20

# 6. Fingers curl with +X on the control.
reset_controls()
tip_rest = armature.pose.bones["finger_middle_2_L"].head.copy()
finger = armature.pose.bones["CTL_finger_middle_0_L"]
finger.rotation_mode = "XYZ"
finger.rotation_euler = (0.9, 0, 0)
context.view_layer.update()
moved = (armature.pose.bones["finger_middle_2_L"].head - tip_rest).length
print("RIG finger tip %.1f mm" % (moved * 1000))
assert moved > 0.01

# 7. FK <-> IK snaps hold the limb (and the skin, in the mean) still.
reset_controls()
for name, rotation in (
    ("CTL_arm_upper_L", (0.5, 0.0, 0.0)),
    ("CTL_arm_lower_L", (0.7, 0.0, 0.0)),
    ("CTL_leg_upper_R", (0.3, 0.0, 0.0)),
    ("CTL_leg_lower_R", (-0.6, 0.0, 0.0)),
):
    pose_bone = armature.pose.bones[name]
    pose_bone.rotation_mode = "XYZ"
    pose_bone.rotation_euler = rotation
context.view_layer.update()
worst_joint = worst_mean = worst_skin = 0.0
for limb, side in limbs:
    rig.snap_fk_to_ik(context, armature, limb, side)
    fk_points, fk_end = joints(limb, side)
    before = skin()
    rig.snap_ik_to_fk(context, armature, limb, side)
    ik_points, _ = joints(limb, side)
    after = skin()
    joint_shift = max((a - b).length for a, b in zip(fk_points, ik_points))
    distances = [(a - b).length for a, b in zip(before, after)]
    worst_joint = max(worst_joint, joint_shift)
    worst_mean = max(worst_mean, sum(distances) / len(distances))
    worst_skin = max(worst_skin, max(distances))
    print("RIG snap %s %s: joint %.3f mm, skin mean %.3f mm, max %.1f mm" % (
        limb, side, joint_shift * 1000, sum(distances) / len(distances) * 1000, max(distances) * 1000))

    # Moving the IK control moves the end by the same amount; switching back
    # keeps that new pose.
    names = rig.limb_bones(limb, side)
    _, end_before = joints(limb, side)
    control = armature.pose.bones[names["ctl"]]
    offset = Vector((0.0, -0.05, 0.05)) if limb == "arm" else Vector((0.0, -0.05, 0.03))
    matrix = control.matrix.copy()
    matrix.translation += offset
    control.matrix = matrix
    context.view_layer.update()
    points, end_after = joints(limb, side)
    end_error = (points[2] - control.head).length
    assert end_error < 0.002, (limb, side, end_error)
    assert rotation_error(end_before, end_after) < 0.05, (limb, side)
    moved = skin()
    rig.snap_fk_to_ik(context, armature, limb, side)
    context.view_layer.update()
    back_points, _ = joints(limb, side)
    back_shift = max((a - b).length for a, b in zip(points, back_points))
    after_back = skin()
    distances = [(a - b).length for a, b in zip(moved, after_back)]
    worst_joint = max(worst_joint, back_shift)
    worst_mean = max(worst_mean, sum(distances) / len(distances))
    worst_skin = max(worst_skin, max(distances))
assert worst_joint < 0.002, worst_joint
assert worst_mean < 0.0015, worst_mean
assert worst_skin < 0.06, worst_skin
print("RIG worst on snaps: joint %.3f mm, skin mean %.3f mm, max %.1f mm" % (
    worst_joint * 1000, worst_mean * 1000, worst_skin * 1000))

# 8. Twist bones share the wrist twist (Valve's exact AnimConstraintTiltTwist shares: 0.5 / 1.0).
reset_controls()
rig.snap_fk_to_ik(context, armature, "arm", "L")
wrist = armature.pose.bones["CTL_hand_L"]
wrist.rotation_mode = "XYZ"
wrist.rotation_euler = (0.0, 1.0, 0.0)
context.view_layer.update()
hand = local_twist("hand_L", "X")
shares = {name: local_twist(name, "X") for name in ("arm_lower_L_TWIST", "arm_lower_L_TWIST1")}
print("RIG wrist twist: hand %.1f -> %s" % (hand, {key: round(value, 1) for key, value in shares.items()}))
assert hand > 20
for name, share in (("arm_lower_L_TWIST", 0.5), ("arm_lower_L_TWIST1", 1.0)):
    assert abs(shares[name] - hand * share) < 2.0, (name, shares[name], hand * share)

# 9. Eyes track the target exactly.
reset_controls()
rest_gaze = {
    eye: armature.data.bones[eye].matrix_local.to_3x3().inverted() @ Vector((0, -1, 0))
    for eye in ("eyeball_l", "eyeball_r")
}
matrix = armature.pose.bones["CTL_eye_target"].matrix.copy()
matrix.translation = Vector((-0.9, -2.0, 1.75))
armature.pose.bones["CTL_eye_target"].matrix = matrix
context.view_layer.update()
track = []
for eye in ("eyeball_l", "eyeball_r"):
    pose_bone = armature.pose.bones[eye]
    gaze = (pose_bone.matrix.to_3x3() @ rest_gaze[eye]).normalized()
    to_target = (armature.pose.bones["eye_target"].head - pose_bone.head).normalized()
    track.append(math.degrees(gaze.angle(to_target)))
print("RIG eye tracking error: %.3f deg" % max(track))
assert max(track) < 0.5

# 9b. Eye world-lock: unlocked follows head yaw, locked stays pinned through head yaw/pitch/pelvis/root.
reset_controls()
eye_target = armature.pose.bones["CTL_eye_target"]
head = armature.pose.bones["CTL_head_0"]
pelvis = armature.pose.bones["CTL_pelvis"]
locked_at = eye_target.matrix.translation.copy()
# Prove unlocked eye target actually rides head Y yaw (left/right turn).
head.rotation_mode = "XYZ"
head.rotation_euler = (0.0, math.radians(20.0), 0.0)
context.view_layer.update()
unlocked_move = (eye_target.matrix.translation - locked_at).length
assert unlocked_move > 0.15, f"unlocked eye target barely moved on 20 deg head yaw: {unlocked_move:.4f} m"
head.rotation_euler = (0.0, 0.0, 0.0)
context.view_layer.update()
assert (eye_target.matrix.translation - locked_at).length < 0.0001

assert bpy.ops.cs2rig.set_follow(prop="eye_world_lock", on=True) == {"FINISHED"}
context.view_layer.update()
toggle_pop = (eye_target.matrix.translation - locked_at).length
assert toggle_pop < 0.0001, toggle_pop
worst_drift = 0.0
worst_gaze = 0.0
for euler in (
    (0.0, math.radians(20.0), 0.0),
    (0.0, math.radians(-20.0), 0.0),
    (math.radians(15.0), 0.0, 0.0),
    (math.radians(-15.0), 0.0, 0.0),
    (0.0, 0.0, math.radians(20.0)),
):
    head.rotation_euler = euler
    context.view_layer.update()
    worst_drift = max(worst_drift, (eye_target.matrix.translation - locked_at).length)
    for eye in ("eyeball_l", "eyeball_r"):
        pose_bone = armature.pose.bones[eye]
        gaze = (pose_bone.matrix.to_3x3() @ rest_gaze[eye]).normalized()
        to_target = (armature.pose.bones["eye_target"].head - pose_bone.head).normalized()
        worst_gaze = max(worst_gaze, math.degrees(gaze.angle(to_target)))
pelvis.location = (0.3, 0.2, 0.1)
context.view_layer.update()
worst_drift = max(worst_drift, (eye_target.matrix.translation - locked_at).length)
pelvis.location = (0.0, 0.0, 0.0)
head.rotation_euler = (0.0, 0.0, 0.0)
context.view_layer.update()
# Non-zero armature world position must also toggle on/off without popping.
saved_loc = armature.location.copy()
armature.location = Vector((69.76, -20.12, 2.44))
context.view_layer.update()
assert bpy.ops.cs2rig.set_follow(prop="eye_world_lock", on=False) == {"FINISHED"}
context.view_layer.update()
unlock_pop = (eye_target.matrix.translation - locked_at).length
assert bpy.ops.cs2rig.set_follow(prop="eye_world_lock", on=True) == {"FINISHED"}
context.view_layer.update()
relock_pop = (eye_target.matrix.translation - locked_at).length
assert bpy.ops.cs2rig.set_follow(prop="eye_world_lock", on=False) == {"FINISHED"}
armature.location = saved_loc
context.view_layer.update()
print(
    "RIG eye world-lock: unlocked yaw %.3f m, toggle %.4f mm, head/pelvis drift %.4f mm, gaze %.3f deg, unlock %.4f mm, relock %.4f mm"
    % (unlocked_move, toggle_pop * 1000, worst_drift * 1000, worst_gaze, unlock_pop * 1000, relock_pop * 1000)
)
assert toggle_pop < 0.0001 and worst_drift < 0.0001 and worst_gaze < 0.5 and unlock_pop < 0.0001 and relock_pop < 0.0001

# 10. Clip Mode plays the clip raw; Rig Mode takes the pose back without moving it.
scene.frame_set((scene.frame_start + scene.frame_end) // 2)
rig.set_clip_mode(armature, True)
clip_skin = skin()
rig.enter_rig_mode(armature)
rig_skin = skin()
capture_shift = max((a - b).length for a, b in zip(clip_skin, rig_skin))
print("RIG capture shift: %.3f mm" % (capture_shift * 1000))
assert capture_shift < 0.005, capture_shift
assert not rig.clip_mode(armature)
rig.set_clip_mode(armature, True)
assert rig.clip_mode(armature)
again = skin()
assert max((a - b).length for a, b in zip(clip_skin, again)) < 1e-5
assert all(
    constraint.mute
    for pose_bone in armature.pose.bones
    for constraint in pose_bone.constraints
    if constraint.name.startswith(rig.RIG_CON) and not constraint.name.startswith(rig.RIG_CON + "EYE")
)
rig.set_eye_override(armature, False)
assert all(
    constraint.mute
    for pose_bone in armature.pose.bones
    for constraint in pose_bone.constraints
    if constraint.name.startswith(rig.RIG_CON)
)
rig.set_eye_override(armature, True)
rig.enter_rig_mode(armature)

# 11. Weapon follow switches move nothing when toggled and carry the follower.
assert rig.follows(armature) == list(rig.FOLLOWS)
for prop, (owner_name, leader_name, _label) in rig.FOLLOWS.items():
    if owner_name == f"{rig.CTL}hand_ik_L" and armature[rig.switch_prop("arm", "L")] < 0.5:
        # the hand control is stale until its arm is under IK; snap first, then measure the toggle
        rig.snap_ik_to_fk(context, armature, "arm", "L")
    owner = armature.pose.bones[owner_name]
    before = owner.matrix.copy()
    assert bpy.ops.cs2rig.set_follow(prop=prop, on=True) == {"FINISHED"}
    context.view_layer.update()
    shift = (owner.matrix.translation - before.translation).length + rotation_error(owner.matrix, before)
    if prop == rig.EYE_LOCK_PROP:
        # The eye lock releases CTL_eye_target from CTL_head_0: no head, pelvis or root control motion may move it.
        ctl_root = armature.pose.bones["CTL_root_motion"]
        saved_root = ctl_root.matrix.copy()
        ctl_root.matrix = ctl_root.matrix @ Matrix.Rotation(math.radians(35), 4, "Y") @ Matrix.Translation((0.1, 0.05, 0.03))
        context.view_layer.update()
        drift = (owner.matrix.translation - before.translation).length
        ctl_root.matrix = saved_root
        context.view_layer.update()
        assert bpy.ops.cs2rig.set_follow(prop=prop, on=False) == {"FINISHED"}
        context.view_layer.update()
        print("RIG follow %s: shift %.3f, bone drift %.3f mm" % (prop, shift, drift * 1000))
        assert shift < 0.002 and drift < 0.0001
        continue
    leader = armature.pose.bones[leader_name]
    gap = leader.matrix.inverted() @ owner.matrix
    leader.matrix = leader.matrix @ Matrix.Rotation(math.radians(35), 4, "Z") @ Matrix.Translation((0.05, 0.02, 0.0))
    context.view_layer.update()
    carried = (leader.matrix.inverted() @ owner.matrix).translation - gap.translation
    assert bpy.ops.cs2rig.set_follow(prop=prop, on=False) == {"FINISHED"}
    context.view_layer.update()
    print("RIG follow %s: shift %.3f, slip %.3f mm" % (prop, shift, carried.length * 1000))
    assert shift < 0.002 and carried.length < 0.002

# Put the root back after the weapon follow checks moved it.
armature.pose.bones["root_motion"].matrix_basis.identity()
context.view_layer.update()

# 12. Duplicate safety: removing the rig from one agent keeps the other's widgets.
bpy.ops.object.mode_set(mode="OBJECT")
duplicate = armature.copy()
duplicate.data = armature.data.copy()
duplicate.name = f"{armature.name}.duplicate"
for collection in armature.users_collection:
    collection.objects.link(duplicate)
duplicate.data.pose_position = "POSE"
duplicate_widgets = {pose_bone.custom_shape for pose_bone in duplicate.pose.bones if pose_bone.custom_shape}
assert duplicate_widgets

# 13. Remove Pose Controls restores the stock skeleton, meshes and morphs.
scene.frame_set((scene.frame_start + scene.frame_end) // 2)
rig.set_clip_mode(armature, True)
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
assert not rig.has_rig(armature)
assert len(armature.data.bones) == bones_before, "removing the controls left bones behind"
assert sorted(constraint.name for pose_bone in armature.pose.bones for constraint in pose_bone.constraints) == [
    rig.TWIST_CONSTRAINT
] * 12
assert armature.animation_data is None or not armature.animation_data.drivers
assert not [pose_bone for pose_bone in armature.pose.bones if pose_bone.custom_shape]
assert duplicate_widgets <= {pose_bone.custom_shape for pose_bone in duplicate.pose.bones if pose_bone.custom_shape}, (
    "removing one rig deleted widgets a duplicated agent still uses"
)
context.view_layer.update()
after_remove = skin()
removal_delta = [(a - b).length for a, b in zip(stock_skin, after_remove)]
worst_index = max(range(len(removal_delta)), key=removal_delta.__getitem__)
print("RIG mesh vs stock after removal: max %.6f m at vertex %d (groups: %s)" % (
    removal_delta[worst_index],
    worst_index,
    [body.vertex_groups[group.group].name for group in body.data.vertices[worst_index].groups if group.weight > 0.5],
))
assert max(removal_delta) < 1e-4, "the mesh did not return to the stock deformation"
morphs = [
    key.mute
    for mesh in bpy.data.objects
    if mesh.type == "MESH" and mesh.data.shape_keys
    for key in mesh.data.shape_keys.key_blocks
    if key.name.lower().startswith("look")
]
assert not any(morphs), morphs
bpy.data.objects.remove(duplicate, do_unlink=True)

# 14. It can be built again, and Removal is clean every time.
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
assert len(rig.rigged_limbs(armature)) == 4
bpy.ops.object.mode_set(mode="OBJECT")
assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
assert len(armature.data.bones) == bones_before
# With no duplicate left, the shared widget meshes go too.
assert not [obj for obj in bpy.data.objects if obj.name.startswith(rig.rig_layout.WIDGET_PREFIX)], "widget meshes left behind"
assert bpy.data.collections.get(rig.rig_layout.WIDGET_COLLECTION) is None

# Picture: the captured run pose with one arm and one leg pulled away by IK.
assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
rig.set_clip_mode(armature, True)
scene.frame_set((scene.frame_start + scene.frame_end) // 2)
rig.enter_rig_mode(armature)
for limb, side, offset in (("arm", "L", Vector((0.15, -0.1, 0.35))), ("leg", "R", Vector((-0.1, -0.35, 0.3)))):
    control = armature.pose.bones[rig.limb_bones(limb, side)["ctl"]]
    matrix = control.matrix.copy()
    matrix.translation += offset
    control.matrix = matrix
context.view_layer.update()

camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(camera)
centre = Vector((0.0, 0.0, 1.0))
camera.location = centre + Vector((2.2, -3.0, 0.3))
camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
scene.camera = camera
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 4
sun.rotation_euler = (0.9, 0.2, 0.6)
scene.collection.objects.link(sun)
world = bpy.data.worlds.new("w")
world.color = (0.25, 0.27, 0.3)
scene.world = world
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 900, 1100
scene.render.filepath = str(out_dir / "rig.png")
bpy.ops.render.render(write_still=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "rig.blend"))

# Clean up so the file is left with the stock agent again.
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.cs2rig.remove_rig()
print("RIG OK")
