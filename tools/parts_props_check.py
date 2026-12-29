"""Check the weapon part controls and the utility props in a real Blender.

    blender --background --factory-startup --python tools/parts_props_check.py -- <out_dir>

Part controls: every moving part of the AK-47, the butterfly knife and the Dual
Berettas gets a control that leaves the game bones exactly where they were
(0.000 degrees at rest), moves only its own part, follows a weapon clip in Clip
Mode and hands that pose back to the controls, and comes off without a trace.
Props: C4, every grenade, the defuse kit, the Zeus x27 and the chicken import
upright with their lowest point on the floor, and the C4's LED shows its code,
updates live, and leaves nothing behind when the prop is removed.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import attachments, importer, props, rig, weapon_rig  # noqa: E402
from cs2_rigs.core import rigdata, targets  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
out_dir = Path(args[0]) if args else None
if out_dir is not None:
    out_dir.mkdir(parents=True, exist_ok=True)

REST_TOLERANCE = 1e-6
RIG_COLLECTIONS = ("CS2 Controls", "CS2 MCH", "CS2 Deform")
PARTS = {
    "ak47": ("clip", "bolt"),
    "knife_butterfly": ("blade", "front"),
    "elite": ("slide_l", "slide_r"),
}


def bone_state(armature):
    return {bone.name: bone.matrix_local.copy() for bone in armature.data.bones}


def state_error(before, armature):
    """The largest change in any of the armature's own bones, in degrees and metres."""
    worst_angle, worst_length = 0.0, 0.0
    for name, matrix in before.items():
        bone = armature.data.bones.get(name)
        assert bone is not None, f"{name} was removed from the skeleton"
        delta = matrix.to_quaternion().rotation_difference(bone.matrix_local.to_quaternion())
        worst_angle = max(worst_angle, math.degrees(abs(delta.angle)))
        worst_length = max(worst_length, (bone.matrix_local.translation - matrix.translation).length)
    return worst_angle, worst_length


def descendants(armature, name):
    bone = armature.data.bones[name]
    return {child.name for child in bone.children_recursive}


def world_matrices(armature):
    return {
        bone.name: bone.matrix.copy()
        for bone in armature.pose.bones
        if not bone.name.startswith((rigdata.CTL, rigdata.MCH, rigdata.IKB, rigdata.HELPER))
    }


def moved_bones(before, armature, ignore=()):
    """Which of the armature's game bones moved, by more than a micron."""
    moved = set()
    for name, matrix in before.items():
        if name in ignore or name not in armature.pose.bones:
            continue
        bone = armature.pose.bones[name]
        if (bone.matrix.translation - matrix.translation).length > 1e-6:
            moved.add(name)
        elif bone.matrix.to_quaternion().rotation_difference(matrix.to_quaternion()).angle > 1e-6:
            moved.add(name)
    return moved


def check_parts(key):
    wm = bpy.context.window_manager
    wm.cs2rig_weapon = key
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    armature = importer.find_standalone_weapon(bpy.context)
    before = bone_state(armature)
    found = weapon_rig.parts(armature)
    print(f"PARTS {key}: {len(found)} moveable parts", [(part.bone, part.kind) for part in found])
    assert found, f"{key} has no moveable parts"
    assert bpy.ops.cs2rig.build_part_rig() == {"FINISHED"}
    assert weapon_rig.has_rig(armature)
    assert weapon_rig.part_count(armature) == len(found)
    angle, length = state_error(before, armature)
    print(f"PARTS {key}: skeleton changed by {angle:.6f}° and {length:.9f} m; rest error {weapon_rig.rest_error(armature):.6f}°, {weapon_rig.rest_offset(armature):.9f} m")
    assert angle < REST_TOLERANCE and length < REST_TOLERANCE
    assert weapon_rig.rest_error(armature) < REST_TOLERANCE
    assert weapon_rig.rest_offset(armature) < REST_TOLERANCE
    for part in found:
        assert part.control in armature.data.bones and part.mechanism in armature.data.bones

    # A control moves its own part and nothing else.
    rest = world_matrices(armature)
    for bone_name in PARTS[key]:
        control = armature.pose.bones[f"{rigdata.CTL}{bone_name}"]
        control.rotation_mode = "XYZ"
        control.rotation_euler = (math.radians(12.0), 0.0, 0.0)
    bpy.context.view_layer.update()
    moved = moved_bones(rest, armature)
    print(f"PARTS {key}: posing {PARTS[key]} moved {sorted(moved)}")
    allowed = set()
    for bone_name in PARTS[key]:
        assert bone_name in moved, f"{bone_name} did not move"
        allowed.add(bone_name)
        allowed |= descendants(armature, bone_name)
    assert moved <= allowed, f"posing one part moved something else: {sorted(moved - allowed)}"
    for bone_name in PARTS[key]:
        armature.pose.bones[f"{rigdata.CTL}{bone_name}"].matrix_basis.identity()
    bpy.context.view_layer.update()
    assert weapon_rig.rest_error(armature) < REST_TOLERANCE

    # Clip Mode plays a weapon clip on the raw bones; Rig Mode keeps the pose.
    action = bpy.data.actions.new(f"{key} test clip")
    action[importer.CLIP_KEY_PROP] = "animation/anims/world/rifle/rifle_ak/reload_ak"
    armature.animation_data_create().action = action
    part_bone = PARTS[key][0]
    armature.pose.bones[part_bone].location = (0.0, 0.0, 0.02)
    armature.pose.bones[part_bone].keyframe_insert("location", frame=1)
    armature.animation_data.action = action
    bpy.context.scene.frame_set(1)
    assert bpy.ops.cs2rig.part_clip_mode(clip=True) == {"FINISHED"}
    assert weapon_rig.clip_mode(armature)
    bpy.context.view_layer.update()
    clipped = armature.pose.bones[part_bone].matrix.copy()
    assert (clipped.translation - rest[part_bone].translation).length > 0.01, "the clip did not move the part"
    assert bpy.ops.cs2rig.part_clip_mode(clip=False) == {"FINISHED"}
    assert not weapon_rig.clip_mode(armature)
    bpy.context.view_layer.update()
    captured = armature.pose.bones[part_bone].matrix.copy()
    assert (captured.translation - clipped.translation).length < 1e-5, "the clip pose was not captured"
    print(f"PARTS {key}: clip pose captured onto CTL_{part_bone}, drift {(captured.translation - clipped.translation).length:.9f} m")
    armature.animation_data.action = None
    bpy.data.actions.remove(action)

    # Select Parts works from the panel.
    assert bpy.ops.cs2rig.select_parts() == {"FINISHED"}
    assert bpy.context.mode == "POSE"
    bpy.ops.object.mode_set(mode="OBJECT")
    assert bpy.ops.cs2rig.remove_part_rig() == {"FINISHED"}
    assert not weapon_rig.has_rig(armature)
    assert weapon_rig.part_count(armature) == len(found)  # the parts are still there, just unrigged
    assert not [bone.name for bone in armature.data.bones if bone.name.startswith((rigdata.CTL, rigdata.MCH))]
    assert not [constraint for bone in armature.pose.bones for constraint in bone.constraints if constraint.name == weapon_rig.PART_CONSTRAINT]
    assert not [collection.name for collection in armature.data.collections if collection.name in RIG_COLLECTIONS]
    assert weapon_rig.WEAPON_RIG_VERSION_PROP not in armature.keys() and rigdata.PROP_CLIP not in armature.keys()
    angle, length = state_error(before, armature)
    print(f"PARTS {key}: after removal the skeleton changed by {angle:.6f}° and {length:.9f} m")
    assert angle < REST_TOLERANCE and length < REST_TOLERANCE
    assert not armature.show_in_front
    assert bpy.ops.cs2rig.remove_weapon() == {"FINISHED"}


def check_dual_berettas():
    wm = bpy.context.window_manager
    wm.cs2rig_agent = "ctm_sas/ctm_sas"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    agent = importer.find_agent_armature(bpy.context)
    wm.cs2rig_weapon = "elite"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    weapon = importer.held_weapon_root(agent)
    before = bone_state(weapon)
    assert bpy.ops.cs2rig.build_part_rig() == {"FINISHED"}
    constraints = [c for c in weapon.pose.bones["weapon_hand_l"].constraints if c.name == attachments.DUAL_WIELD_CONSTRAINT]
    assert constraints, "building part controls dropped the Dual Berettas grip constraint"
    rest = world_matrices(weapon)
    weapon.pose.bones["CTL_slide_l"].location = (0.0, -0.02, 0.0)
    bpy.context.view_layer.update()
    moved = moved_bones(rest, weapon)
    assert "slide_l" in moved and "slide_r" not in moved, moved
    print(f"PARTS elite: dual wield intact, left slide moved {sorted(moved)}")
    weapon.pose.bones["CTL_slide_l"].matrix_basis.identity()
    bpy.context.view_layer.update()
    assert bpy.ops.cs2rig.remove_part_rig() == {"FINISHED"}
    constraints = [c for c in weapon.pose.bones["weapon_hand_l"].constraints if c.name == attachments.DUAL_WIELD_CONSTRAINT]
    assert constraints and constraints[0].target is not None, "removing part controls dropped the dual wield constraint"
    angle, length = state_error(before, weapon)
    assert angle < REST_TOLERANCE and length < REST_TOLERANCE
    assert not [bone.name for bone in weapon.data.bones if bone.name.startswith((rigdata.CTL, rigdata.MCH))]
    print("PARTS elite: cleaned up with the grip constraint and the game skeleton untouched")
    assert bpy.ops.cs2rig.remove_weapon() == {"FINISHED"}
    agent = importer.find_agent_armature(bpy.context)
    bpy.data.objects.remove(agent, do_unlink=True)


def prop_bounds(root):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    points = []
    for obj in [root, *root.children_recursive]:
        if obj.type != "MESH" or obj.hide_render or obj.hide_get():
            continue
        evaluated = obj.evaluated_get(depsgraph)
        for corner in evaluated.bound_box:
            points.append(evaluated.matrix_world @ Vector(corner))
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    return low, high


def check_first_person_parts():
    """Part controls also work on a weapon held by the first-person arms."""
    wm = bpy.context.window_manager
    wm.cs2rig_agent = "ctm_sas/ctm_sas"
    assert bpy.ops.cs2rig.import_viewmodel() == {"FINISHED"}
    wm.cs2rig_weapon = "m4a1_silencer"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    arms = importer.find_viewmodel_arms(bpy.context)
    weapon = importer.held_weapon_root(arms)
    before = bone_state(weapon)
    assert bpy.ops.cs2rig.build_part_rig() == {"FINISHED"}
    assert weapon_rig.has_rig(weapon)
    assert weapon_rig.rest_error(weapon) < REST_TOLERANCE and weapon_rig.rest_offset(weapon) < REST_TOLERANCE
    names = [part.bone for part in weapon_rig.parts(weapon)]
    assert "silencer" in names and "clip" in names, names
    angle, length = state_error(before, weapon)
    assert angle < REST_TOLERANCE and length < REST_TOLERANCE
    print(f"PARTS first person: {len(names)} controls on the held M4A1-S ({', '.join(names)}), rest error 0")
    assert bpy.ops.cs2rig.remove_part_rig() == {"FINISHED"}
    assert not weapon_rig.has_rig(weapon)
    root = arms.parent if arms.parent is not None else arms
    bpy.data.batch_remove([root, *root.children_recursive])


def check_props():
    wm = bpy.context.window_manager
    keys = [item[0] for item in cs2_rigs._prop_items]
    print("PROPS available:", keys)
    assert set(keys) == {
        "c4",
        "hegrenade",
        "flashbang",
        "smokegrenade",
        "molotov",
        "incendiarygrenade",
        "decoy",
        "defuser",
        "defuser_multimeter",
        "taser",
        "chicken",
        "chicken_polish",
        "chicken_silkie",
        "chick",
        "chicken_roasted",
        "chicken_egg",
    }, keys
    for key in keys:
        arms_before = len(bpy.data.armatures)
        wm.cs2rig_prop = key
        assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
        root = props.find_prop(bpy.context)
        assert root is not None and root.get(targets.ROLE_PROP) == "prop" and root.get(props.PROP_KEY_PROP) == key
        assert root.get(props.PROP_ROOT_PROP)
        collections = [collection.name for collection in root.users_collection]
        assert collections, "the prop has no collection of its own"
        low, high = prop_bounds(root)
        assert abs(low.z) < 1e-6, f"{key} is not grounded: {low.z}"
        legacy = [obj.name for obj in [root, *root.children_recursive] if obj.type == "MESH" and "legacy" in obj.name and not obj.hide_get()]
        assert not legacy, f"{key} shows its low-detail body: {legacy}"
        print(f"PROP {key}: collection {collections[0]}, {len(getattr(root.data, 'bones', []))} bones, size {tuple(round(v, 3) for v in (high - low))}, grounded at {low.z:.6f}")
        if key == "c4":
            check_c4(root)
        assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
        assert props.find_prop(bpy.context) is None
        assert not [obj for obj in bpy.data.objects if obj.get(props.PROP_ROOT_PROP)]
        assert len(bpy.data.armatures) == arms_before, f"{key} leaked an armature datablock"
        assert collections[0] not in [collection.name for collection in bpy.data.collections], "the prop collection was left behind"


def check_c4(root):
    wm = bpy.context.window_manager
    led = next((obj for obj in root.children_recursive if obj.get(props.PROP_LED_PROP)), None)
    assert led is not None, "the C4 has no LED mesh"
    image = led.data.materials[0].node_tree.nodes["Image Texture"].image
    bright = sum(1 for index in range(0, len(image.pixels), 4) if image.pixels[index] > 0.9)
    assert tuple(image.size) == (512, 108), tuple(image.size)
    assert bright > 1000, f"the LED image is not drawing digits: {bright}"
    assert props.c4_code(root) == "7355608"
    emission = next(node for node in led.data.materials[0].node_tree.nodes if node.type == "EMISSION")
    assert emission.inputs["Strength"].default_value > 1.0
    # The four corners lie on the C4's real screen, 0.25 mm above it, facing up.
    corners = [led.matrix_world @ vertex.co for vertex in led.data.vertices]
    assert max(abs(corner.z - corners[0].z) for corner in corners) < 1e-6
    to_root = root.matrix_world.inverted() @ led.matrix_world
    local = [to_root @ vertex.co for vertex in led.data.vertices]
    width = (local[1] - local[0]).length
    height = (local[3] - local[0]).length
    assert width > height, "the LED is not wider than it is tall"
    screen = next(obj for obj in root.children_recursive if "screen" in obj.name.casefold())
    slot = next(i for i, material in enumerate(screen.data.materials) if "digits" in material.name or "digits" in str(material.get("vmat", {}).get("Name", "")))
    assert "led_backing" in screen.data.materials[slot].name
    # The LED quad's +u and +v directions must agree with c4.c4_screen's real UVs (right-side-up above keypad).
    _low, _high, _normal, screen_u, screen_v = props._face_bounds(root, screen, slot)
    led_u = (local[1] - local[0]).normalized()
    led_v = (local[3] - local[0]).normalized()
    assert led_u.dot(screen_u.normalized()) > 0.9, (led_u, screen_u.normalized())
    assert led_v.dot(screen_v.normalized()) > 0.9, (led_v, screen_v.normalized())
    print(f"C4: LED {width:.4f} x {height:.4f} m on the screen (UV aligned), {bright} lit pixels, code {props.c4_code(root)}")
    before = image.pixels[:]
    wm.cs2rig_c4_code = "1337"
    assert props.c4_code(root) == "1337"
    assert image.pixels[:] != before, "the LED did not update"
    wm.cs2rig_c4_code = "7355608"
    assert props.c4_code(root) == "7355608"


def check_reopen(directory):
    """A rigged weapon and a lit C4 must survive a save and reopen."""
    if directory is None:
        return
    wm = bpy.context.window_manager
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    assert bpy.ops.cs2rig.build_part_rig() == {"FINISHED"}
    wm.cs2rig_prop = "c4"
    assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
    path = directory / "parts_props_reopen.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    armature = next(obj for obj in bpy.data.objects if obj.get(targets.WEAPON_KEY_PROP) == "ak47")
    assert weapon_rig.has_rig(armature), "the part controls did not survive the reopen"
    assert weapon_rig.part_count(armature) == 4
    assert weapon_rig.rest_error(armature) < REST_TOLERANCE
    c4 = props.find_prop(bpy.context)
    assert c4 is not None and props.c4_code(c4) == "7355608", "the C4 LED did not survive the reopen"
    led = next(obj for obj in c4.children_recursive if obj.get(props.PROP_LED_PROP))
    assert led.data.materials[0].node_tree.nodes["Image Texture"].image.packed_file is not None
    print("REOPEN: part controls and the lit C4 survived a save and reopen")
    assert props.remove_prop(c4)
    assert weapon_rig.remove(armature)


def make_active(obj):
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def defuser_ring(root, side, index):
    return root.matrix_world @ root.pose.bones[f"cable_{side}{index:03d}"].matrix.translation


def defuser_port(root, side):
    return props._defuser_part(root, f"port_{side}").matrix_world.translation.copy()


def curve_mid_dip(root, side):
    """How far the evaluated cable curve's middle hangs below its straight chord."""
    curve_obj = props._defuser_part(root, f"curve_{side}")
    curve_obj_eval = curve_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = curve_obj_eval.to_mesh()
    points = [vertex.co.copy() for vertex in mesh.vertices]
    curve_obj_eval.to_mesh_clear()
    start = defuser_port(root, side)
    end = props.defuser_target(root).matrix_world.translation
    dx, dy, dz = end.x - start.x, end.y - start.y, end.z - start.z
    flat = dx * dx + dy * dy
    best = 0.0
    for point in points:
        s = ((point.x - start.x) * dx + (point.y - start.y) * dy) / flat
        if 0.0 <= s <= 1.0:
            best = max(best, start.z + s * dz - point.z)
    return best


def defuser_bounds(root):
    context = bpy.context
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    points = []
    for obj in [root, *root.children_recursive]:
        if obj.type != "MESH" or obj.hide_render or obj.hide_get():
            continue
        evaluated = obj.evaluated_get(depsgraph)
        points.extend(evaluated.matrix_world @ vertex.co for vertex in evaluated.data.vertices)
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    return low, high


def check_defuser(directory):
    """In-hand attach, live sagging Spline IK cables to C4, detach/attach, save/reopen, clean removal."""
    wm = bpy.context.window_manager
    wm.cs2rig_auto_rig = False
    wm.cs2rig_agent = "ctm_sas/ctm_sas"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    agent = importer.find_agent_armature(bpy.context)
    wm.cs2rig_prop = "c4"
    assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
    c4 = next(obj for obj in bpy.data.objects if obj.get(props.PROP_ROOT_PROP) and obj.get(props.PROP_KEY_PROP) == "c4")
    c4.location = (0.30, -0.72, c4.location.z)
    bpy.context.view_layer.update()

    # The real defuse_multimeter skeleton: 22 bones, the body on `multimeter`, two 10-bone cables.
    wm.cs2rig_prop = "defuser_multimeter"
    assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
    root = props.find_prop(bpy.context)
    assert root is not None and root.type == "ARMATURE"
    bone_names = {bone.name for bone in root.data.bones}
    assert bone_names == {
        "multimeter",
        "cable_floor",
        *{f"cable_{side}{index:03d}" for side in ("a", "b") for index in range(10)},
    }, sorted(bone_names)
    assert len(root.data.bones) == 22
    for side in ("a", "b"):
        for index in range(10):
            bone = root.data.bones[f"cable_{side}{index:03d}"]
            expected_parent = "multimeter" if index == 0 else f"cable_{side}{index - 1:03d}"
            assert bone.parent is not None and bone.parent.name == expected_parent
    print("DEFUSER skeleton: 22 bones, body `multimeter`, cables cable_a000..009 and cable_b000..009")

    # Importing with an agent present attaches to hand_L and snaps the cable target onto the C4.
    assert props.defuser_attached(root), "importing the defuser with an agent did not attach it to hand_L"
    assert root.parent is agent and root.parent_type == "BONE" and root.parent_bone == "hand_L"
    assert props.defuser_c4(root) is c4
    target = props.defuser_target(root)
    assert target is not None and target.parent is c4
    helper = props._defuser_part(root, "rig")
    assert helper is not None and helper.type == "ARMATURE"
    curves = {side: props._defuser_part(root, f"curve_{side}") for side in ("a", "b")}
    assert all(curve is not None and curve.type == "CURVE" for curve in curves.values())
    for side, curve in curves.items():
        hooks = {mod.name: mod for mod in curve.modifiers if mod.type == "HOOK"}
        assert set(hooks) == {"Start", "Mid 1", "End"}, hooks
        assert hooks["Start"].object is root and list(hooks["Start"].vertex_indices) == [0, 1, 2]
        assert hooks["End"].object is target and list(hooks["End"].vertex_indices) == [6, 7, 8]
        assert hooks["Mid 1"].object == props._defuser_part(root, f"mid_{side}_1")
        spline = helper.pose.bones[f"ik_{side}_009"].constraints.get("Cable Spline IK")
        assert spline is not None and spline.type == "SPLINE_IK" and spline.target is curve and spline.chain_count == 10
        for index in range(10):
            copy = root.pose.bones[f"cable_{side}{index:03d}"].constraints.get("CS2 Defuser Cable")
            assert copy is not None and copy.type == "COPY_TRANSFORMS"
            assert copy.target is helper and copy.subtarget == f"frame_{side}_{index:03d}"
    print("DEFUSER rig: 2 Bezier curves with Start/Mid/End hooks, 2 Spline IK chains, 20 bone copies")

    # Cables start at the real ports, end at the target, and hang sag = 0.2 m below the chord.
    for side in ("a", "b"):
        assert (defuser_ring(root, side, 0) - defuser_port(root, side)).length < 1e-4
        assert (defuser_ring(root, side, 9) - target.matrix_world.translation).length < 0.03
        dip = curve_mid_dip(root, side)
        print(f"DEFUSER cable {side}: ring0 at port, ring9 at target, sag {dip:.3f} m")
        assert 0.15 < dip < 0.26, dip

    # Cable Sag slider: live re-hang, stored on the prop.
    assert abs(props.defuser_sag(root) - 0.2) < 1e-5
    wm.cs2rig_cable_sag = 0.36
    bpy.context.view_layer.update()
    deep = curve_mid_dip(root, "a")
    assert abs(props.defuser_sag(root) - 0.36) < 1e-5 and deep > 0.3, (props.defuser_sag(root), deep)
    wm.cs2rig_cable_sag = 0.2
    bpy.context.view_layer.update()
    assert 0.15 < curve_mid_dip(root, "a") < 0.26

    # Live following: the C4 moves, the cable ends follow it.
    before_end = defuser_ring(root, "a", 9).copy()
    c4.location.x += 0.12
    bpy.context.view_layer.update()
    moved_end = (defuser_ring(root, "a", 9) - before_end).length
    assert moved_end > 0.09, f"cables did not follow the C4: {moved_end}"
    print(f"DEFUSER live: moving the C4 moved the cable ends {moved_end:.3f} m")

    # Live following: dragging the cable target onto a new spot drags both cable ends there.
    custom = Matrix.Translation((0.18, -0.92, 0.05))
    target.matrix_world = custom
    bpy.context.view_layer.update()
    for side in ("a", "b"):
        assert (defuser_ring(root, side, 9) - custom.translation).length < 0.03, side
    print("DEFUSER live: moving defuser.cable_target drags both cable ends with it")

    # Live following: a crouching clip moves hand_L; the defuser rides the hand and stays plugged into the C4.
    wm.cs2rig_clip = "world/equipment/c4/planting_crouch"
    assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
    positions = []
    for frame in (10, 30, 45):
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()
        positions.append(root.matrix_world.translation.copy())
        for side in ("a", "b"):
            assert (defuser_ring(root, side, 0) - defuser_port(root, side)).length < 1e-4, (frame, side)
            assert (defuser_ring(root, side, 9) - target.matrix_world.translation).length < 0.03, (frame, side)
    assert (positions[0] - positions[1]).length > 0.05, "defuser did not follow the clip's hand_L"
    print(f"DEFUSER live: scrubbing planting_crouch moved the held defuser {(positions[0] - positions[1]).length:.3f} m, cables anchored")
    bpy.context.scene.frame_set(10)
    bpy.context.view_layer.update()

    # Detach / Attach operators: on the floor the defuser stands grounded with its cables lying flat.
    make_active(root)
    assert bpy.ops.cs2rig.detach_defuser() == {"FINISHED"}
    assert not props.defuser_attached(root) and root.parent is None and props.defuser_c4(root) is None
    low, high = defuser_bounds(root)
    assert abs(low.z) < 1e-3, f"detached defuser is not on the floor: {low.z}"
    assert high.z < 0.08, f"detached cables are not lying flat: {high.z}"
    print(f"DEFUSER detach: on the floor at z {low.z:.5f}, cables flat (max z {high.z:.3f})")
    make_active(root)
    assert bpy.ops.cs2rig.attach_defuser() == {"FINISHED"}
    bpy.context.view_layer.update()
    assert props.defuser_attached(root) and props.defuser_c4(root) is c4
    make_active(root)
    assert bpy.ops.cs2rig.disconnect_defuser_c4() == {"FINISHED"}
    assert props.defuser_c4(root) is None and target.parent is None
    assert bpy.ops.cs2rig.connect_defuser_c4() == {"FINISHED"}
    assert props.defuser_c4(root) is c4 and target.parent is c4

    # Save + reopen with the clip, attached defuser, and C4 all live.
    if directory is not None:
        path = directory / "defuser_reopen.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
        bpy.ops.wm.open_mainfile(filepath=str(path))
        wm = bpy.context.window_manager
        wm.cs2rig_cable_sag = 0.27
        bpy.context.view_layer.update()
        root = next(obj for obj in bpy.data.objects if obj.get(props.PROP_ROOT_PROP) and obj.get(props.PROP_KEY_PROP) == "defuser_multimeter")
        agent = importer.find_agent_armature(bpy.context)
        c4 = next(obj for obj in bpy.data.objects if obj.get(props.PROP_ROOT_PROP) and obj.get(props.PROP_KEY_PROP) == "c4")
        target = props.defuser_target(root)
        helper = props._defuser_part(root, "rig")
        assert props.defuser_attached(root) and props.defuser_c4(root) is c4 and target.parent is c4
        assert helper is not None and len(helper.data.bones) == 40, len(helper.data.bones) if helper else 0
        for side in ("a", "b"):
            curve = props._defuser_part(root, f"curve_{side}")
            assert curve is not None and [mod.name for mod in curve.modifiers] == ["Start", "End", "Mid 1"]
            assert helper.pose.bones[f"ik_{side}_009"].constraints.get("Cable Spline IK").target is curve
            for index in range(10):
                assert root.pose.bones[f"cable_{side}{index:03d}"].constraints.get("CS2 Defuser Cable").target is helper
            assert 0.2 < curve_mid_dip(root, side) < 0.32, curve_mid_dip(root, side)
        old_end = defuser_ring(root, "a", 9).copy()
        c4.location.y -= 0.1
        bpy.context.view_layer.update()
        assert (defuser_ring(root, "a", 9) - old_end).length > 0.08, "reopened cable no longer follows the C4"
        old_root = root.matrix_world.translation.copy()
        bpy.context.scene.frame_set(32)
        bpy.context.view_layer.update()
        assert (root.matrix_world.translation - old_root).length > 0.05, "reopened defuser no longer follows the clip"
        print("DEFUSER reopen: hand attach, hooks, Spline IK, sag and live updates all survived save + reopen")

    # Removing the C4 releases the cable target without breaking the defuser.
    make_active(c4)
    assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
    bpy.context.view_layer.update()
    assert props.defuser_target(root).parent is None and props.defuser_c4(root) is None
    assert props.defuser_attached(root) and root.name in bpy.data.objects
    # No C4: re-attaching puts the cable target on the floor in front of the agent, still sagging.
    make_active(root)
    assert bpy.ops.cs2rig.detach_defuser() == {"FINISHED"}
    make_active(root)
    assert bpy.ops.cs2rig.attach_defuser() == {"FINISHED"}
    bpy.context.view_layer.update()
    target = props.defuser_target(root)
    assert target.parent is None and props.defuser_c4(root) is None
    ground = target.matrix_world.translation
    assert abs(ground.z - 0.03) < 1e-3 and ground.y < agent.matrix_world.translation.y - 0.3, tuple(ground)
    for side in ("a", "b"):
        assert (defuser_ring(root, side, 0) - defuser_port(root, side)).length < 1e-4
        assert (defuser_ring(root, side, 9) - ground).length < 0.03
        assert 0.1 < curve_mid_dip(root, side) < 0.3, curve_mid_dip(root, side)
    print(f"DEFUSER no C4: target rests on the floor in front of the agent at {tuple(round(v, 3) for v in ground)}")

    # Importing a fresh C4 auto-connects the attached defuser again.
    wm.cs2rig_prop = "c4"
    assert bpy.ops.cs2rig.import_prop() == {"FINISHED"}
    c4 = next(obj for obj in bpy.data.objects if obj.get(props.PROP_ROOT_PROP) and obj.get(props.PROP_KEY_PROP) == "c4")
    bpy.context.view_layer.update()
    assert props.defuser_c4(root) is c4 and target.parent is c4
    print("DEFUSER auto-connect: a newly imported C4 picks up the attached defuser's cables")

    # Remove the defuser: armature, mesh, helper armature, curves, empties, materials and images all go.
    arms_before = len(bpy.data.armatures)
    curves_before = len(bpy.data.curves)
    meshes_before = len(bpy.data.meshes)
    make_active(root)
    assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
    assert props.find_prop(bpy.context) is c4, "removing the defuser disturbed the C4 prop"
    assert not [obj for obj in bpy.data.objects if obj.get(props.DEFUSER_RIG_PROP)], "defuser helper objects leaked"
    assert not [obj for obj in bpy.data.objects if obj.get(props.PROP_KEY_PROP) == "defuser_multimeter"], "defuser objects leaked"
    assert len(bpy.data.armatures) == arms_before - 2, (len(bpy.data.armatures), arms_before)
    assert len(bpy.data.curves) == curves_before - 2
    assert len(bpy.data.meshes) == meshes_before - 1
    assert not [material for material in bpy.data.materials if "defuse_multimeter" in material.name], "defuser materials leaked"
    assert not [image for image in bpy.data.images if "defuse_multimeter" in image.name], "defuser images leaked"
    assert "Defuser (Handheld)" not in bpy.data.collections
    print("DEFUSER removal: armature, mesh, helper rig, 2 curves, materials and empties removed with no orphans")

    # Clean up the C4 and agent too.
    make_active(c4)
    assert bpy.ops.cs2rig.remove_prop() == {"FINISHED"}
    agent = importer.find_agent_armature(bpy.context)
    assert agent is not None
    for other in list(bpy.context.view_layer.objects):
        other.select_set(False)
    collection = agent.users_collection[0] if agent.users_collection else None
    root_objects = [agent, *agent.children_recursive]
    for obj in root_objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    if collection is not None and not collection.objects and not collection.children:
        bpy.data.collections.remove(collection)


bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
bpy.context.window_manager.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
print("CHECK clips in the catalogue:", len([label for label in cs2_rigs._clip_labels if label.startswith("chicken/")]))

for key in ("ak47", "knife_butterfly", "elite"):
    check_parts(key)
check_dual_berettas()
check_first_person_parts()
check_props()
check_reopen(out_dir)
check_defuser(out_dir)

assert not [image for image in bpy.data.images if image.get("cs2rig_c4_image")], "a C4 LED image was left behind"
assert not [material for material in bpy.data.materials if material.get("cs2rig_c4_material") or material.get("cs2rig_c4_backing")], "a C4 LED material was left behind"
print("PARTS PROPS OK")
