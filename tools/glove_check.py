"""Put glove finishes on agents in a real Blender and render a close-up of each hand.

    blender --background --factory-startup --python tools/glove_check.py -- <out_dir> [wear] [agent,agent] [kit,kit]

Applies each finish to each agent, at the given wear (default 0.15), and renders
the back of the left hand and the palm side of the right one at 512 px with
Eevee. Checks that each finish shows on exactly one set of gloves and that
removing it brings the default gloves back.
"""

import math
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import gloves, importer, rig  # noqa: E402
from cs2_rigs.core import gloves as gloves_mod  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
out_dir = Path(args[0])
wear = float(args[1]) if len(args) > 1 else 0.15
agent_keys = args[2].split(",") if len(args) > 2 else [
    "tm_professional/tm_professional_varj",
    "tm_jungle_raider/tm_jungle_raider_variantb",
    "ctm_diver/ctm_diver_variantb",
    "tm_professional/tm_professional_varf",
    "tm_professional/tm_professional_varh",
    "ctm_sas/ctm_sas_variantg",
]
kit_names = args[3].split(",") if len(args) > 3 else ["sporty_purple", "glove_driver_brocade_crane_red", "sporty_light_blue"]
out_dir.mkdir(parents=True, exist_ok=True)
SIZE = 512

SLEEVED_FACTIONS = {"ctm_fbi", "ctm_gendarmerie", "ctm_sas", "ctm_swat", "tm_balkan"}
SLEEVED_EXTRA = {"tm_professional/tm_professional_vari", "tm_professional/tm_professional_varj"}
NATIVE_HAND_ATTACH_BONES = {"attachHand_L", "attachHand_R", "weapon_hand_L", "weapon_hand_R"}


def verify_cuff_invariants(armature, glove_obj, agent_key: str) -> None:
    """Assert Valve twist shares, bone-weight hygiene, sleeve protection, and watch/bracelet preservation."""
    for side in ("L", "R"):
        c1 = armature.pose.bones[f"arm_lower_{side}_TWIST1"].constraints.get(rig.TWIST_CONSTRAINT)
        assert c1 is not None and abs(abs(c1.to_max_x_rot) - math.pi) < 1e-3, (
            f"{agent_key} [{side}]: expected arm_lower_{side}_TWIST1 share 1.0 (pi rad), got {c1.to_max_x_rot if c1 else None}"
        )
    for v in glove_obj.data.vertices:
        for g in v.groups:
            if g.weight <= 1e-4:
                continue
            bn = glove_obj.vertex_groups[g.group].name
            ok = (
                gloves_mod.is_arm_hand_bone(bn, "L")
                or gloves_mod.is_arm_hand_bone(bn, "R")
                or bn in NATIVE_HAND_ATTACH_BONES
            )
            assert ok, f"{agent_key}: non-arm bone {bn!r} (w={g.weight:.3f}) written onto glove vertex {v.index}"
    # Forearm repair must be 100% idempotent after import + apply_gloves.
    assert gloves.clean_stray_forearm_weights(armature) == 0, (
        f"{agent_key}: clean_stray_forearm_weights() was not idempotent on second call"
    )
    body = next((o for o in armature.children_recursive if o.type == "MESH" and "thirdperson_body" in o.name), None)
    if body is not None:
        arm_inv = armature.matrix_world.inverted()
        pts = gloves._mesh_coords_in_space(body.data, arm_inv @ body.matrix_world)
        for side in ("L", "R"):
            frame = gloves._arm_frame(armature, side)
            if frame is None:
                continue
            elbow, axis, length, _u, _v = frame
            e_np = np.asarray(elbow, dtype=np.float64)
            ax_np = np.asarray(axis, dtype=np.float64)
            sign = 1.0 if side == "L" else -1.0
            rel = pts - e_np
            proj = rel @ ax_np
            t_arr = proj / length
            r_arr = np.linalg.norm(rel - proj[:, None] * ax_np[None, :], axis=1)
            prox_idx = np.flatnonzero((pts[:, 0] * sign >= 0.04) & (t_arr >= 0.15) & (t_arr <= 0.50) & (r_arr <= 0.095))
            if len(prox_idx) >= 10:
                t1_vals = []
                for vi in prox_idx:
                    wmap = {body.vertex_groups[g.group].name: g.weight for g in body.data.vertices[int(vi)].groups if g.weight > 1e-4}
                    if wmap.get(f"arm_lower_{side}", 0.0) + wmap.get(f"arm_lower_{side}_TWIST", 0.0) + wmap.get(f"arm_lower_{side}_TWIST1", 0.0) >= 0.5:
                        t1_vals.append(wmap.get(f"arm_lower_{side}_TWIST1", 0.0))
                if len(t1_vals) >= 10:
                    assert float(np.mean(t1_vals)) < 0.35, (
                        f"{agent_key} [{side}]: proximal elbow still over-weighted to arm_lower_{side}_TWIST1 ({np.mean(t1_vals):.2f})"
                    )
            mid_idx = np.flatnonzero((pts[:, 0] * sign >= 0.04) & (t_arr >= 0.55) & (t_arr <= 0.80) & (r_arr <= 0.095))
            if len(mid_idx) >= 10:
                t0_vals = []
                for vi in mid_idx:
                    wmap = {body.vertex_groups[g.group].name: g.weight for g in body.data.vertices[int(vi)].groups if g.weight > 1e-4}
                    if wmap.get(f"arm_lower_{side}", 0.0) + wmap.get(f"arm_lower_{side}_TWIST", 0.0) + wmap.get(f"arm_lower_{side}_TWIST1", 0.0) >= 0.5:
                        t0_vals.append(wmap.get(f"arm_lower_{side}_TWIST", 0.0))
                if len(t0_vals) >= 10:
                    assert float(np.mean(t0_vals)) >= 0.05, (
                        f"{agent_key} [{side}]: mid-forearm has zero arm_lower_{side}_TWIST ({np.mean(t0_vals):.3f})"
                    )
    faction = agent_key.split("/")[0]
    if faction in SLEEVED_FACTIONS or agent_key in SLEEVED_EXTRA:
        for obj in armature.children_recursive:
            if obj.type == "MESH" and obj.data and obj.data.shape_keys:
                assert gloves.GLOVE_TUCK_KEY not in obj.data.shape_keys.key_blocks, (
                    f"{agent_key}: sleeved agent mesh {obj.name} unexpectedly received {gloves.GLOVE_TUCK_KEY}"
                )
    elif agent_key.startswith("tm_professional/tm_professional_varf"):
        body = next((o for o in armature.children_recursive if o.type == "MESH" and "thirdperson_body" in o.name), None)
        if body is not None and body.data.shape_keys and gloves.GLOVE_TUCK_KEY in body.data.shape_keys.key_blocks:
            basis = body.data.shape_keys.key_blocks["Basis"]
            tuck = body.data.shape_keys.key_blocks[gloves.GLOVE_TUCK_KEY]
            arm_inv = armature.matrix_world.inverted()
            pts = gloves._mesh_coords_in_space(body.data, arm_inv @ body.matrix_world)
            islands = gloves._mesh_islands(body.data)
            for side in ("L", "R"):
                frame = gloves._arm_frame(armature, side)
                if frame is None:
                    continue
                elbow, axis, length, _u, _v = frame
                elbow_np = np.asarray(elbow, dtype=np.float64)
                axis_np = np.asarray(axis, dtype=np.float64)
                sign = 1.0 if side == "L" else -1.0
                for isl in islands:
                    sm = pts[isl, 0] * sign >= 0.05
                    if not sm.any():
                        continue
                    sidx = isl[sm]
                    rel = pts[sidx] - elbow_np
                    proj = rel @ axis_np
                    t_vals = proj / length
                    r_vals = np.linalg.norm(rel - proj[:, None] * axis_np[None, :], axis=1)
                    if not ((t_vals >= 0.70) & (t_vals <= 1.25) & (r_vals <= 0.10)).any():
                        continue
                    if float(t_vals.min()) > gloves_mod.BARE_ARM_ISLAND_T_MIN:
                        max_d = max((tuck.data[int(vi)].co - basis.data[int(vi)].co).length for vi in sidx)
                        assert max_d < 1e-7, f"{agent_key} [{side}]: watch/bracelet deformed by {max_d * 1000:.3f} mm"

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
wm = context.window_manager
wm.cs2rig_auto_rig = False  # these checks drive the skeleton themselves
scene = context.scene

started = time.time()
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
print(f"GLOVES refresh took {time.time() - started:.1f} s")
offered = [kit for kit in cs2_rigs._kits.values() if gloves_mod.is_glove_kit(kit)]
usable = [kit for kit in offered if kit.name in cs2_rigs._paintable]
print(f"GLOVES {len(offered)} glove finishes, {len(usable)} with a recipe; panel lists {len(cs2_rigs._glove_items)}")
assert len(cs2_rigs._glove_items) == len(usable)

world = bpy.data.worlds.new("w")
scene.world = world
for node in world.node_tree.nodes:
    if node.type == "BACKGROUND":
        node.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
for index, turn in enumerate(((0.9, -0.6, -1.2), (1.1, 0.4, 1.9))):
    sun = bpy.data.objects.new(f"sun{index}", bpy.data.lights.new(f"sun{index}", "SUN"))
    sun.data.energy = 3
    sun.rotation_euler = turn
    scene.collection.objects.link(sun)
camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
camera.data.type = "ORTHO"
scene.collection.objects.link(camera)
scene.camera = camera
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x = scene.render.resolution_y = SIZE


def hand_points(mesh, left):
    """Vertices of one hand, in world space, as the skeleton deforms them."""
    evaluated = mesh.evaluated_get(context.evaluated_depsgraph_get())
    data = evaluated.to_mesh()
    try:
        points = [evaluated.matrix_world @ v.co for v in data.vertices]
    finally:
        evaluated.to_mesh_clear()
    return [p for p in points if (p.x > 0) == left]


def render_hand(mesh, left, path):
    points = hand_points(mesh, left)
    low = Vector((min(p[i] for p in points) for i in range(3)))
    high = Vector((max(p[i] for p in points) for i in range(3)))
    middle = (low + high) / 2
    camera.data.ortho_scale = max(high.x - low.x, high.y - low.y) * 1.4
    # The arms are out sideways: look down on the back of the left hand, up at the palm of the right.
    direction = Vector((0.0, 0.0, -1.0 if left else 1.0))
    camera.location = middle - direction * 2.0
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


finished = []
for agent_key in agent_keys:
    for earlier in finished:  # agents stand on the same spot, so the one before must not show
        for obj in earlier.children_recursive:
            obj.hide_render = True
    wm.cs2rig_agent = agent_key
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    armature = context.active_object
    scene.frame_set(1)
    stock = gloves._default_gloves(armature)
    assert stock is not None and not stock.hide_render
    label = agent_key.split("/")[-1]
    for name in kit_names:
        kit = cs2_rigs._kits[name]
        wm.cs2rig_glove = name
        wm.cs2rig_glove_wear = wear
        wm.cs2rig_glove_seed = 7
        started = time.time()
        assert bpy.ops.cs2rig.apply_gloves() == {"FINISHED"}
        shown = [o for o in gloves._glove_meshes(armature) if not o.hide_render]
        print(f"GLOVES applied {gloves_mod.label(kit)} ({name}) on {label} in {time.time() - started:.1f} s")
        assert len(shown) == 1 and stock.hide_render and gloves.worn_gloves(armature) == name
        verify_cuff_invariants(armature, shown[0], agent_key)
        for other in armature.children_recursive:
            if other.type == "MESH" and other not in shown:
                other.hide_render = True
        for left in (True, False):
            render_hand(shown[0], left, out_dir / f"{label}_{name}_w{round(wear * 100):03d}_{'L' if left else 'R'}.png")
    assert bpy.ops.cs2rig.remove_gloves() == {"FINISHED"}
    assert not gloves.worn_gloves(armature) and not stock.hide_render and not stock.hide_get()
    assert not [o for o in bpy.data.objects if gloves.GLOVE_PROP in o.keys()]
    for obj in armature.children_recursive:
        if obj.type == "MESH" and obj.data and obj.data.shape_keys:
            assert gloves.GLOVE_TUCK_KEY not in obj.data.shape_keys.key_blocks, f"{agent_key}: tuck key left behind"
    print(f"GLOVES removed on {label}")
    finished.append(armature)
print("GLOVES OK")
