"""Check welded-eye agents keep moving their eyes and lids in Rig Mode.

    blender --background --factory-startup --python tools/eyes_check.py

Eight CS2 agents have their eye surface welded into the face mesh, so
`bind_eyes()` finds no separate eyeball island. Their look-up/down morphs used
to stay muted in Rig Mode, freezing the eyes and lids. This check builds rigs on
one welded agent (`ctm_diver_variantb`), one agent whose eye is a tiny speck
island (`ctm_gendarmerie_varianta`) and a normal eyeball-island agent
(`ctm_diver_varianta`): look morphs must be driven from the eye aim bone on the
welded agents, muted on the normal one, muted again in Clip Mode, and removed
with everything reset by Remove Pose Controls.
"""

import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import rig  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
wm = context.window_manager
wm.cs2rig_auto_rig = False
scene = context.scene
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}


def body_skin(body, evaluated=False):
    if not evaluated:
        return [vertex.co.copy() for vertex in body.data.vertices]
    depsgraph = context.evaluated_depsgraph_get()
    evaluated_body = body.evaluated_get(depsgraph)
    mesh = evaluated_body.to_mesh()
    points = [vertex.co.copy() for vertex in mesh.vertices]
    evaluated_body.to_mesh_clear()
    return points


def look_keys(body):
    return {key.name: key for key in body.data.shape_keys.key_blocks if key.name.lower().startswith("look")}


def check_agent(key, driven):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    wm.cs2rig_agent = key
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    armature = context.active_object
    body = next(obj for obj in armature.children_recursive if obj.type == "MESH" and obj.name.endswith("thirdperson_body"))
    assert body.data.shape_keys is not None
    stock_bones = len(armature.data.bones)
    rest = body_skin(body)
    assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
    wm.cs2rig_agent = key
    armature = context.active_object
    keys = look_keys(body)
    animation = body.data.shape_keys.animation_data
    drivers = [fcurve for fcurve in (animation.drivers if animation else []) if rig._is_look_driver(fcurve)]
    assert len(drivers) == (2 if driven else 0), (key, len(drivers))
    assert all(key.mute == (not driven) for key in keys.values()), (key, [(k.name, k.mute) for k in keys.values()])
    ctl = armature.pose.bones["CTL_eye_target"]
    base = ctl.matrix.copy()
    for dz, wanted in ((0.9, "up"), (-0.9, "down")):
        ctl.matrix = base.copy()
        ctl.matrix.translation = base.translation + Vector((0.0, 0.0, dz))
        context.view_layer.update()
        if driven:
            values = {name: round(key.value, 3) for name, key in keys.items()}
            active = next((value for name, value in values.items() if wanted in name.lower()), 0.0)
            other = max((value for name, value in values.items() if wanted not in name.lower()), default=0.0)
            assert active > 0.5 and other < 0.05, (key, wanted, values)
            # the morph moves the welded eye and lids on the face mesh
            moved = max((a - b).length for a, b in zip(rest, body_skin(body, evaluated=True)))
            assert moved > 0.0005, (key, wanted, moved)
        else:
            assert all(key.value == 0.0 for key in keys.values())
    ctl.matrix = base.copy()
    context.view_layer.update()
    rig.set_clip_mode(armature, True)
    if driven:
        animation = body.data.shape_keys.animation_data
        # Default eye_override=True keeps eye posing live even in Clip Mode.
        assert not any(fcurve.mute for fcurve in animation.drivers if rig._is_look_driver(fcurve))
        wm.cs2rig_eye_override = False
        assert not rig.eye_override(armature)
        assert all(fcurve.mute for fcurve in animation.drivers if rig._is_look_driver(fcurve))
        wm.cs2rig_eye_override = True
        assert rig.eye_override(armature)
        assert not any(fcurve.mute for fcurve in animation.drivers if rig._is_look_driver(fcurve))
    rig.set_clip_mode(armature, False)
    if driven:
        animation = body.data.shape_keys.animation_data
        assert not any(fcurve.mute for fcurve in animation.drivers if rig._is_look_driver(fcurve))
        assert all(not key.mute for key in keys.values()), [(k.name, k.mute) for k in keys.values()]
    else:
        assert all(key.mute for key in keys.values()), [(k.name, k.mute) for k in keys.values()]
    bpy.ops.object.mode_set(mode="OBJECT")
    assert bpy.ops.cs2rig.remove_rig() == {"FINISHED"}
    assert not rig.has_rig(armature)
    assert len(armature.data.bones) == stock_bones
    assert sorted(constraint.name for pose_bone in armature.pose.bones for constraint in pose_bone.constraints) == [
        rig.TWIST_CONSTRAINT
    ] * 12
    animation = body.data.shape_keys.animation_data
    assert not [fcurve for fcurve in (animation.drivers if animation else []) if rig._is_look_driver(fcurve)]
    assert all(not key.mute and key.value == 0.0 for key in keys.values()), [(k.name, k.mute, k.value) for k in keys.values()]
    print(f"EYES {key}: look morphs {'driven from MCH_eye_aim_r' if driven else 'muted beside bound eyeballs'}, removed cleanly")


check_agent("ctm_diver/ctm_diver_variantb", True)  # welded eye, no island
check_agent("ctm_gendarmerie/ctm_gendarmerie_varianta", True)  # welded eye, only a 3-vertex speck
check_agent("ctm_diver/ctm_diver_varianta", True)  # CS2 shader-eye agent: cap stays seated, look morphs driven
print("EYES OK")
