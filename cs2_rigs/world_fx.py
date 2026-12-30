"""Blender 5.3 World FX (Utility FX & Weather System) runtime with Cycles + EEVEE parity.

Pure-Python specifications, envelopes, and procedural layouts live in
cs2_rigs/core/world_fx.py; this module builds and manages the Blender objects,
Cycles + Blender 5.3 EEVEE shaders, Geometry Nodes weather systems, keyframes,
and zero-orphan teardown without ever altering the user's active mode.
"""

from __future__ import annotations

import math
import random
import uuid

import bpy
from mathutils import Euler, Matrix, Vector

from . import vfx_pool
from .core import targets
from .core import world_fx as wf_core
from .session import Session

WORLD_FX_ROLE = wf_core.WORLD_FX_ROLE
WEATHER_ROLE = wf_core.WEATHER_ROLE
WORLD_FX_OWNER_PROP = wf_core.WORLD_FX_OWNER_PROP
WORLD_FX_STATE_PROP = wf_core.WORLD_FX_STATE_PROP
WORLD_FX_PART_PROP = wf_core.WORLD_FX_PART_PROP
WEATHER_STATE_PROP = wf_core.WEATHER_STATE_PROP
WEATHER_OWNER_PROP = wf_core.WEATHER_OWNER_PROP
WEATHER_PART_PROP = wf_core.WEATHER_PART_PROP

_EMISSION_NODE_NAME = "WFX_EMISSION"
_EMISSION_BASE_NODE_NAME = "WFX_EMISSION_BASE"
_OPACITY_NODE_NAME = "WFX_OPACITY"
_VOL_DENSITY_NODE_NAME = "WFX_VOL_DENSITY"
_INTENSITY_MULT_NODE_NAME = "WFX_INTENSITY_MULT"
_TINT_NODE_NAME = "WFX_TINT"
_WEATHER_COLOR_NODE = "WFX_COLOR"
_WEATHER_EMISSION_NODE = "WFX_EMISSION"
_FOG_COLOR_NODE = "WFX_FOG_COLOR"
_FOG_DENSITY_NODE = "WFX_FOG_DENSITY"
_FOG_ANISO_NODE = "WFX_FOG_ANISO"
_FOG_RADIUS_NODE = "WFX_FOG_RADIUS"
_FOG_HEIGHT_NODE = "WFX_FOG_HEIGHT"
_WEATHER_OWNER_FIXED = "cs2_scene_weather"


# ---------------------------------------------------------------------------
# General Helpers (Mode-Safe, Blender 5.3 Layered Action Safe)
# ---------------------------------------------------------------------------


def _unique_name(base: str, collection) -> str:
    if base not in collection:
        return base
    idx = 1
    while f"{base}.{idx:03d}" in collection:
        idx += 1
    return f"{base}.{idx:03d}"


def _scene_fps(scene: bpy.types.Scene) -> float:
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    return max(1.0, fps)


def _iter_action_fcurves(action: bpy.types.Action | None):
    """Yield every FCurve on `action`, supporting Blender 5.3 layered actions and legacy actions."""
    if action is None:
        return
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    for fc in getattr(bag, "fcurves", ()):
                        yield fc
        return
    for fc in getattr(action, "fcurves", ()):
        yield fc


def _set_constant_interpolation(id_block, data_paths: set[str]) -> None:
    anim = getattr(id_block, "animation_data", None)
    action = anim.action if anim is not None else None
    if action is None:
        return
    for fc in _iter_action_fcurves(action):
        if fc.data_path in data_paths:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"


def _tag_action(id_block, prop_name: str, owner: str) -> None:
    anim = getattr(id_block, "animation_data", None)
    if anim is not None and anim.action is not None:
        anim.action[prop_name] = owner


def _ensure_cycles_transparent_bounces(scene: bpy.types.Scene, minimum: int) -> None:
    if hasattr(scene, "cycles") and scene.cycles.transparent_max_bounces < minimum:
        scene.cycles.transparent_max_bounces = minimum


def _ensure_cycles_volume_bounces(scene: bpy.types.Scene, minimum: int = 2) -> None:
    if hasattr(scene, "cycles") and scene.cycles.volume_bounces < minimum:
        scene.cycles.volume_bounces = minimum


def _ensure_eevee_volume_settings(scene: bpy.types.Scene) -> None:
    """Safely ensure EEVEE volumetric range & quality cover the scene without breaking user settings."""
    eevee = getattr(scene, "eevee", None)
    if eevee is None:
        return
    if hasattr(eevee, "volumetric_end") and float(eevee.volumetric_end) < 100.0:
        eevee.volumetric_end = 100.0
    if hasattr(eevee, "volumetric_start") and float(eevee.volumetric_start) > 0.2:
        eevee.volumetric_start = 0.1
    if hasattr(eevee, "volumetric_tile_size") and str(eevee.volumetric_tile_size) in ("16", "8"):
        try:
            eevee.volumetric_tile_size = "4"
        except Exception:
            pass


def _load_vfx_image(
    sess: Session | None,
    vtex_path: str,
    owner_prop: str,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    frame: int = 0,
) -> bpy.types.Image | None:
    if sess is None:
        return None
    key = (vtex_path, frame)
    if key in image_cache:
        return image_cache[key]
    img = vfx_pool.get_vfx_image(sess, vtex_path, frame=frame)
    if img is not None:
        image_cache[key] = img
    return img


# ---------------------------------------------------------------------------
# Ownership, Query & Shift+D Isolation Helpers
# ---------------------------------------------------------------------------


def is_utility_fx_root(obj: bpy.types.Object | None) -> bool:
    return (
        obj is not None
        and obj.type == "EMPTY"
        and obj.get(targets.ROLE_PROP) == WORLD_FX_ROLE
        and WORLD_FX_STATE_PROP in obj.keys()
    )


def utility_fx_root(target: bpy.types.Object | None) -> bpy.types.Object | None:
    """Resolve the Utility FX root Empty from `target` (itself or an ancestor)."""
    cur = target
    while cur is not None:
        if is_utility_fx_root(cur):
            return cur
        cur = cur.parent
    return None


def utility_fx_state(target: bpy.types.Object | None) -> wf_core.UtilityFxState | None:
    root = utility_fx_root(target)
    if root is None:
        return None
    return wf_core.UtilityFxState.from_json(str(root.get(WORLD_FX_STATE_PROP, "")))


def list_utility_fx_roots(scene: bpy.types.Scene | None = None) -> list[bpy.types.Object]:
    objs = scene.objects if scene is not None else bpy.data.objects
    return [obj for obj in objs if is_utility_fx_root(obj)]


def _utility_child_count(root: bpy.types.Object, owner_id: str) -> int:
    return sum(
        1
        for child in root.children_recursive
        if child.get(targets.ROLE_PROP) == WORLD_FX_ROLE and child.get(WORLD_FX_OWNER_PROP) == owner_id
    )


def _retag_utility_children(root: bpy.types.Object, old_owner: str, new_owner: str) -> None:
    for child in root.children_recursive:
        if child.get(targets.ROLE_PROP) == WORLD_FX_ROLE and child.get(WORLD_FX_OWNER_PROP) == old_owner:
            child[WORLD_FX_OWNER_PROP] = new_owner


def _resolve_utility_owner(root: bpy.types.Object) -> str:
    """Return a unique owner ID for `root`, isolating Shift+D duplicates cleanly from the original."""
    old = str(root.get(WORLD_FX_OWNER_PROP, "") or "")
    if old:
        peers = [
            obj
            for obj in bpy.data.objects
            if obj is not root
            and obj.library is None
            and is_utility_fx_root(obj)
            and str(obj.get(WORLD_FX_OWNER_PROP, "")) == old
        ]
        if peers:
            candidates = [root, *peers]
            owned_cols = [col for col in bpy.data.collections if col.get(WORLD_FX_OWNER_PROP) == old]
            col_names = [col.name for col in owned_cols]

            def _score(obj: bpy.types.Object) -> tuple[int, int, int]:
                c_count = _utility_child_count(obj, old)
                col_match = 1 if any(cn == obj.name or cn.startswith(obj.name) for cn in col_names) else 0
                no_dup = 0 if (len(obj.name) > 4 and obj.name[-4] == "." and obj.name[-3:].isdigit()) else 1
                return (c_count, col_match, no_dup)

            keeper = max(candidates, key=_score)
            scene_root = None
            if owned_cols:
                for sc in bpy.data.scenes:
                    if owned_cols[0].name in sc.collection.children:
                        scene_root = sc.collection
                        break
            if scene_root is None and bpy.context.scene is not None:
                scene_root = bpy.context.scene.collection

            for other in candidates:
                if other is keeper:
                    continue
                fresh = uuid.uuid4().hex
                other[WORLD_FX_OWNER_PROP] = fresh
                other_kids = [
                    child
                    for child in other.children_recursive
                    if child.get(targets.ROLE_PROP) == WORLD_FX_ROLE and child.get(WORLD_FX_OWNER_PROP) == old
                ]
                for child in other_kids:
                    child[WORLD_FX_OWNER_PROP] = fresh
                # Move the separated duplicate (root + children) into its own collection so deleting the original never unlinks it.
                dup_col = bpy.data.collections.new(_unique_name(f"{other.name} Col", bpy.data.collections))
                dup_col[WORLD_FX_OWNER_PROP] = fresh
                dup_col[targets.ROLE_PROP] = WORLD_FX_ROLE
                if scene_root is not None:
                    scene_root.children.link(dup_col)
                for obj in (other, *other_kids):
                    for old_c in list(obj.users_collection):
                        if old_c in owned_cols:
                            old_c.objects.unlink(obj)
                    if obj.name not in dup_col.objects:
                        dup_col.objects.link(obj)
            return str(root.get(WORLD_FX_OWNER_PROP, ""))
        return old

    fresh = uuid.uuid4().hex
    root[WORLD_FX_OWNER_PROP] = fresh
    return fresh


def weather_root(scene: bpy.types.Scene | None = None) -> bpy.types.Object | None:
    objs = scene.objects if scene is not None else bpy.data.objects
    for obj in objs:
        if obj.type == "EMPTY" and obj.get(targets.ROLE_PROP) == WEATHER_ROLE and WEATHER_STATE_PROP in obj.keys():
            return obj
    return None


def weather_state(scene: bpy.types.Scene | None = None) -> wf_core.WeatherState | None:
    root = weather_root(scene)
    if root is None:
        return None
    return wf_core.WeatherState.from_json(str(root.get(WEATHER_STATE_PROP, "")))


def has_weather(scene: bpy.types.Scene | None = None) -> bool:
    return weather_root(scene) is not None


# ---------------------------------------------------------------------------
# Procedural Mesh Helpers (Zero bpy.ops, Mode-Safe)
# ---------------------------------------------------------------------------


def _append_quad(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    p0: Vector,
    p1: Vector,
    p2: Vector,
    p3: Vector,
    mat_idx: int,
    quad_uvs: tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]] = (
        (0.0, 0.0),
        (1.0, 0.0),
        (1.0, 1.0),
        (0.0, 1.0),
    ),
) -> None:
    base = len(verts)
    verts.extend(
        [
            (p0.x, p0.y, p0.z),
            (p1.x, p1.y, p1.z),
            (p2.x, p2.y, p2.z),
            (p3.x, p3.y, p3.z),
        ]
    )
    faces.append((base, base + 1, base + 2, base + 3))
    uvs.extend(quad_uvs)
    mat_indices.append(mat_idx)


def _append_crossed_ribbon(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    p_start: Vector,
    p_end: Vector,
    half_width: float,
    mat_idx: int,
) -> None:
    axis = p_end - p_start
    if axis.length < 1e-6:
        return
    d = axis.normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    side1 = d.cross(ref).normalized() * half_width
    side2 = d.cross(side1).normalized() * half_width
    for side in (side1, side2):
        _append_quad(
            verts,
            faces,
            uvs,
            mat_indices,
            p_start - side,
            p_start + side,
            p_end + side,
            p_end - side,
            mat_idx,
        )


def _append_3axis_puff(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    center: Vector,
    radius: float,
    yaw: float,
    roll: float,
    mat_idx: int,
    *,
    planes: int = 2,
) -> None:
    """Append 2 or 3 crossed angled billboard quads centered at `center`."""
    rot = Euler((0.0, 0.0, yaw), "XYZ").to_matrix()
    r = float(radius)
    # Plane 1: vertical angled with roll.
    cr, sr = math.cos(roll), math.sin(roll)
    u1 = rot @ Vector((cr * r, 0.0, sr * r))
    v1 = rot @ Vector((-sr * r, 0.0, cr * r))
    _append_quad(verts, faces, uvs, mat_indices, center - u1 - v1, center + u1 - v1, center + u1 + v1, center - u1 + v1, mat_idx)

    # Plane 2: perpendicular vertical.
    u2 = rot @ Vector((0.0, cr * r, sr * r))
    v2 = rot @ Vector((0.0, -sr * r, cr * r))
    _append_quad(verts, faces, uvs, mat_indices, center - u2 - v2, center + u2 - v2, center + u2 + v2, center - u2 + v2, mat_idx)

    if planes >= 3:
        # Plane 3: tilted horizontal cap so top-down angles also read full and puffy.
        u3 = rot @ Vector((r, 0.0, 0.18 * r))
        v3 = rot @ Vector((0.0, r, -0.18 * r))
        _append_quad(verts, faces, uvs, mat_indices, center - u3 - v3, center + u3 - v3, center + u3 + v3, center - u3 + v3, mat_idx)


def _finalize_mesh(
    name: str,
    owner_prop: str,
    owner: str,
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    materials: list[bpy.types.Material],
) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(_unique_name(name, bpy.data.meshes))
    mesh[owner_prop] = owner
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    for mat in materials:
        mesh.materials.append(mat)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop_idx, uv in enumerate(uvs):
        uv_layer.data[loop_idx].uv = uv
    for poly_idx, mat_idx in enumerate(mat_indices):
        mesh.polygons[poly_idx].material_index = mat_idx
    return mesh


def _build_dome_volume_mesh(
    name: str,
    owner: str,
    radius: float,
    height: float,
    seed: int,
) -> bpy.types.Mesh:
    """Build a smooth organic billowing CS2 smoke dome mesh flattened cleanly onto z = 0."""
    lobes = wf_core.smoke_dome_lobe_offsets(seed)
    rings = 18
    segs = 28
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []

    # Build a UV dome from bottom rim (just above floor to prevent coplanar Z-fighting) up to crown pole.
    # Bottom center vertex (index 0).
    verts.append((0.0, 0.0, 0.02))

    # Ring vertices: ring 0 sits cleanly just above floor at r=0.86*R, then arches out and over the dome.
    ring_indices: list[list[int]] = []
    for ri in range(rings):
        # Elevation t from 0 (floor rim) to 1 (near crown).
        t = ri / float(rings)
        theta = t * (math.pi * 0.5)
        # Ground-hugging CS2 silhouette: slight flare near base, full shoulders, rounded crown.
        r_base = math.cos(theta) ** 0.78
        if ri == 0:
            z_base = 0.02
            r_base = 0.86
        else:
            z_base = math.sin(theta) ** 0.92

        row: list[int] = []
        for si in range(segs):
            phi = si * (math.tau / segs)
            ux = math.cos(phi) * r_base
            uy = math.sin(phi) * r_base
            uz = z_base

            # Organic multi-lobe cauliflower displacement.
            disp = 0.0
            for lx, ly, lz, lw in lobes:
                dx = ux - lx
                dy = uy - ly
                dz = uz - lz
                d2 = dx * dx + dy * dy + dz * dz
                disp += lw * math.exp(-d2 * 4.2)
            # Secondary subtle billowing undulation.
            disp += 0.06 * math.sin(phi * 5.0 + uz * 4.5 + seed) * math.sin(theta * math.pi)
            disp_scale = 1.0 + disp * 0.62

            px = ux * radius * disp_scale
            py = uy * radius * disp_scale
            pz = 0.02 if ri == 0 else max(0.03, uz * height * (1.0 + disp * 0.42))
            row.append(len(verts))
            verts.append((px, py, pz))
        ring_indices.append(row)

    # Crown pole vertex.
    top_idx = len(verts)
    top_disp = sum(lw * math.exp(-((0.0 - lx) ** 2 + (0.0 - ly) ** 2 + (1.0 - lz) ** 2) * 4.2) for lx, ly, lz, lw in lobes)
    verts.append((0.0, 0.0, height * (1.0 + top_disp * 0.32)))

    # Floor cap (triangles grouped as degenerate-free quads or tris; Blender from_pydata accepts tris & quads).
    poly_list: list[tuple[int, ...]] = []
    first_ring = ring_indices[0]
    for si in range(segs):
        nxt = (si + 1) % segs
        poly_list.append((0, first_ring[nxt], first_ring[si]))

    # Side quads between consecutive rings.
    for ri in range(rings - 1):
        r0 = ring_indices[ri]
        r1 = ring_indices[ri + 1]
        for si in range(segs):
            nxt = (si + 1) % segs
            poly_list.append((r0[si], r0[nxt], r1[nxt], r1[si]))

    # Crown cap.
    last_ring = ring_indices[-1]
    for si in range(segs):
        nxt = (si + 1) % segs
        poly_list.append((last_ring[si], last_ring[nxt], top_idx))

    mesh = bpy.data.meshes.new(_unique_name(name, bpy.data.meshes))
    mesh[WORLD_FX_OWNER_PROP] = owner
    mesh.from_pydata(verts, [], poly_list)
    for poly in mesh.polygons:
        poly.use_smooth = True
    mesh.update()
    return mesh


def _build_box_mesh(
    name: str,
    owner_prop: str,
    owner: str,
    half_x: float,
    half_y: float,
    z_min: float,
    z_max: float,
) -> bpy.types.Mesh:
    verts = [
        (-half_x, -half_y, z_min),
        (half_x, -half_y, z_min),
        (half_x, half_y, z_min),
        (-half_x, half_y, z_min),
        (-half_x, -half_y, z_max),
        (half_x, -half_y, z_max),
        (half_x, half_y, z_max),
        (-half_x, half_y, z_max),
    ]
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    mesh = bpy.data.meshes.new(_unique_name(name, bpy.data.meshes))
    mesh[owner_prop] = owner
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    return mesh


def _build_disc_mesh(
    name: str,
    owner_prop: str,
    owner: str,
    radius: float,
    z_height: float,
    material: bpy.types.Material,
) -> bpy.types.Mesh:
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    r = float(radius)
    _append_quad(
        verts,
        faces,
        uvs,
        mat_indices,
        Vector((-r, -r, z_height)),
        Vector((r, -r, z_height)),
        Vector((r, r, z_height)),
        Vector((-r, r, z_height)),
        0,
    )
    return _finalize_mesh(name, owner_prop, owner, verts, faces, uvs, mat_indices, [material])


# ---------------------------------------------------------------------------
# Cycles + Blender 5.3 EEVEE Parity Shaders
# ---------------------------------------------------------------------------


def _build_radial_uv_mask(tree, uv_socket, *, inner: float = 0.25, outer: float = 0.49, x_base: float = -600, y_base: float = -220):
    """Smooth radial circular mask in UV space (1 at center, 0 at border) so square cards never clip."""
    sub = tree.nodes.new("ShaderNodeVectorMath")
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (0.5, 0.5, 0.0)
    sub.location = (x_base, y_base)
    tree.links.new(uv_socket, sub.inputs[0])

    length = tree.nodes.new("ShaderNodeVectorMath")
    length.operation = "LENGTH"
    length.location = (x_base + 180, y_base)
    tree.links.new(sub.outputs["Vector"], length.inputs[0])

    ramp = tree.nodes.new("ShaderNodeMapRange")
    ramp.interpolation_type = "SMOOTHSTEP"
    ramp.clamp = True
    ramp.inputs["From Min"].default_value = float(inner)
    ramp.inputs["From Max"].default_value = float(outer)
    ramp.inputs["To Min"].default_value = 1.0
    ramp.inputs["To Max"].default_value = 0.0
    ramp.location = (x_base + 360, y_base)
    tree.links.new(length.outputs["Value"], ramp.inputs["Value"])
    return ramp.outputs["Result"]


def _make_additive_material(
    name: str,
    owner_prop: str,
    owner: str,
    role: str,
    image: bpy.types.Image | None,
    color_rgb: tuple[float, float, float],
    base_strength: float,
    *,
    intensity: float = 1.0,
    alpha_power: float = 1.0,
    desaturate: bool = False,
    radial_mask: bool = False,
    bottom_taper: bool = False,
) -> bpy.types.Material:
    """Additive VFX shader (Cycles + Blender 5.3 EEVEE parity, RGB*Alpha, shadow-ray gated)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[owner_prop] = owner
    mat[targets.ROLE_PROP] = role
    mat["cs2rig_wfx_driver"] = "intensity"
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-1000, 120)

    if image is not None:
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.extension = "CLIP"
        tex.location = (-680, 220)
        tree.links.new(coord.outputs["UV"], tex.inputs["Vector"])

        alpha_sock = tex.outputs["Alpha"]
        if abs(alpha_power - 1.0) > 1e-4:
            p_node = tree.nodes.new("ShaderNodeMath")
            p_node.operation = "POWER"
            p_node.use_clamp = True
            p_node.inputs[1].default_value = float(alpha_power)
            p_node.location = (-440, 60)
            tree.links.new(alpha_sock, p_node.inputs[0])
            alpha_sock = p_node.outputs["Value"]

        color_sock = tex.outputs["Color"]
        if desaturate:
            bw = tree.nodes.new("ShaderNodeRGBToBW")
            bw.location = (-440, 260)
            tree.links.new(color_sock, bw.inputs["Color"])
            comb = tree.nodes.new("ShaderNodeCombineXYZ")
            comb.location = (-320, 260)
            tree.links.new(bw.outputs["Val"], comb.inputs["X"])
            tree.links.new(bw.outputs["Val"], comb.inputs["Y"])
            tree.links.new(bw.outputs["Val"], comb.inputs["Z"])
            color_sock = comb.outputs["Vector"]

        # Mandatory: RGB * Alpha so both alpha-masked and RGB-only CS2 textures work cleanly.
        premul = tree.nodes.new("ShaderNodeVectorMath")
        premul.operation = "SCALE"
        premul.location = (-180, 220)
        tree.links.new(color_sock, premul.inputs[0])
        tree.links.new(alpha_sock, premul.inputs["Scale"])
        base_vec = premul.outputs["Vector"]
    else:
        # Procedural radial fallback if texture is absent.
        rad = _build_radial_uv_mask(tree, coord.outputs["UV"], inner=0.05, outer=0.48, x_base=-680, y_base=180)
        comb = tree.nodes.new("ShaderNodeCombineXYZ")
        comb.location = (-180, 220)
        tree.links.new(rad, comb.inputs["X"])
        tree.links.new(rad, comb.inputs["Y"])
        tree.links.new(rad, comb.inputs["Z"])
        base_vec = comb.outputs["Vector"]

    tint = tree.nodes.new("ShaderNodeVectorMath")
    tint.operation = "MULTIPLY"
    tint.inputs[1].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]))
    tint.location = (0, 220)
    tree.links.new(base_vec, tint.inputs[0])
    emissive_rgb = tint.outputs["Vector"]

    if radial_mask:
        rmask = _build_radial_uv_mask(tree, coord.outputs["UV"], inner=0.20, outer=0.48, x_base=-640, y_base=-220)
        rscale = tree.nodes.new("ShaderNodeVectorMath")
        rscale.operation = "SCALE"
        rscale.location = (160, 140)
        tree.links.new(emissive_rgb, rscale.inputs[0])
        tree.links.new(rmask, rscale.inputs["Scale"])
        emissive_rgb = rscale.outputs["Vector"]

    if bottom_taper:
        sep = tree.nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (-640, -420)
        tree.links.new(coord.outputs["UV"], sep.inputs["Vector"])
        # Soft side edges (U) and soft top/bottom edges (V) so fire cards never show hard borders.
        u_in = tree.nodes.new("ShaderNodeMapRange")
        u_in.interpolation_type = "SMOOTHSTEP"
        u_in.clamp = True
        u_in.inputs["From Min"].default_value = 0.0
        u_in.inputs["From Max"].default_value = 0.16
        u_in.location = (-440, -340)
        tree.links.new(sep.outputs["X"], u_in.inputs["Value"])

        u_out = tree.nodes.new("ShaderNodeMapRange")
        u_out.interpolation_type = "SMOOTHSTEP"
        u_out.clamp = True
        u_out.inputs["From Min"].default_value = 1.0
        u_out.inputs["From Max"].default_value = 0.84
        u_out.location = (-440, -520)
        tree.links.new(sep.outputs["X"], u_out.inputs["Value"])

        v_top = tree.nodes.new("ShaderNodeMapRange")
        v_top.interpolation_type = "SMOOTHSTEP"
        v_top.clamp = True
        v_top.inputs["From Min"].default_value = 1.0
        v_top.inputs["From Max"].default_value = 0.84
        v_top.location = (-440, -700)
        tree.links.new(sep.outputs["Y"], v_top.inputs["Value"])

        m1 = tree.nodes.new("ShaderNodeMath")
        m1.operation = "MULTIPLY"
        m1.location = (-240, -420)
        tree.links.new(u_in.outputs["Result"], m1.inputs[0])
        tree.links.new(u_out.outputs["Result"], m1.inputs[1])

        m2 = tree.nodes.new("ShaderNodeMath")
        m2.operation = "MULTIPLY"
        m2.location = (-60, -480)
        tree.links.new(m1.outputs["Value"], m2.inputs[0])
        tree.links.new(v_top.outputs["Result"], m2.inputs[1])

        bscale = tree.nodes.new("ShaderNodeVectorMath")
        bscale.operation = "SCALE"
        bscale.location = (220, 40)
        tree.links.new(emissive_rgb, bscale.inputs[0])
        tree.links.new(m2.outputs["Value"], bscale.inputs["Scale"])
        emissive_rgb = bscale.outputs["Vector"]

    em_base = tree.nodes.new("ShaderNodeValue")
    em_base.name = _EMISSION_BASE_NODE_NAME
    em_base.outputs[0].default_value = max(0.0, float(base_strength))
    em_base.location = (100, -40)

    em_mult = tree.nodes.new("ShaderNodeMath")
    em_mult.name = _INTENSITY_MULT_NODE_NAME
    em_mult.operation = "MULTIPLY"
    em_mult.inputs[1].default_value = max(0.0, float(intensity))
    em_mult.location = (240, -40)
    tree.links.new(em_base.outputs[0], em_mult.inputs[0])

    emission = tree.nodes.new("ShaderNodeEmission")
    emission.name = _EMISSION_NODE_NAME
    emission.location = (380, 140)
    tree.links.new(emissive_rgb, emission.inputs["Color"])
    tree.links.new(em_mult.outputs["Value"], emission.inputs["Strength"])

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (380, 320)

    add_sh = tree.nodes.new("ShaderNodeAddShader")
    add_sh.location = (580, 220)
    tree.links.new(transp.outputs["BSDF"], add_sh.inputs[0])
    tree.links.new(emission.outputs["Emission"], add_sh.inputs[1])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (580, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (800, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(add_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1000, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_lit_smoke_material(
    name: str,
    owner_prop: str,
    owner: str,
    role: str,
    image: bpy.types.Image | None,
    color_rgb: tuple[float, float, float],
    base_opacity: float,
    *,
    density_mult: float = 1.0,
    driver: str = "density",
    tintable: bool = False,
    self_lit: float = 0.04,
    radial_mask: bool = True,
    alpha_power: float = 1.0,
    facing_fade: bool = True,
) -> bpy.types.Material:
    """Alpha-blended lit smoke / sprite puff shader (Cycles + Blender 5.3 EEVEE parity)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[owner_prop] = owner
    mat[targets.ROLE_PROP] = role
    mat["cs2rig_wfx_driver"] = driver
    mat["cs2rig_wfx_tintable"] = bool(tintable)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-960, 120)

    tint_rgb = tree.nodes.new("ShaderNodeRGB")
    tint_rgb.name = _TINT_NODE_NAME
    tint_rgb.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    tint_rgb.location = (-560, 440)

    if image is not None:
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.extension = "CLIP"
        tex.location = (-640, 240)
        tree.links.new(coord.outputs["UV"], tex.inputs["Vector"])

        tint = tree.nodes.new("ShaderNodeVectorMath")
        tint.operation = "MULTIPLY"
        tint.location = (-300, 260)
        tree.links.new(tex.outputs["Color"], tint.inputs[0])
        tree.links.new(tint_rgb.outputs[0], tint.inputs[1])
        base_col_sock = tint.outputs["Vector"]

        alpha_sock = tex.outputs["Alpha"]
        if abs(alpha_power - 1.0) > 1e-4:
            ap = tree.nodes.new("ShaderNodeMath")
            ap.operation = "POWER"
            ap.use_clamp = True
            ap.inputs[1].default_value = float(alpha_power)
            ap.location = (-400, 40)
            tree.links.new(alpha_sock, ap.inputs[0])
            alpha_sock = ap.outputs["Value"]
    else:
        base_col_sock = tint_rgb.outputs[0]
        alpha_sock = _build_radial_uv_mask(tree, coord.outputs["UV"], inner=0.10, outer=0.48, x_base=-640, y_base=60)

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.94
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.04
    tree.links.new(base_col_sock, bsdf.inputs["Base Color"])
    if self_lit > 0.0 and "Emission Strength" in bsdf.inputs:
        tree.links.new(tint_rgb.outputs[0], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = float(self_lit)
    bsdf.location = (60, 200)

    op_val = tree.nodes.new("ShaderNodeValue")
    op_val.name = _OPACITY_NODE_NAME
    op_val.outputs[0].default_value = max(0.0, min(1.0, float(base_opacity)))
    op_val.location = (-420, -40)

    op_mult = tree.nodes.new("ShaderNodeMath")
    op_mult.name = _INTENSITY_MULT_NODE_NAME
    op_mult.operation = "MULTIPLY"
    op_mult.use_clamp = True
    op_mult.inputs[1].default_value = max(0.0, float(density_mult))
    op_mult.location = (-240, -40)
    tree.links.new(op_val.outputs[0], op_mult.inputs[0])

    alpha_mul = tree.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.use_clamp = True
    alpha_mul.location = (-60, 20)
    tree.links.new(alpha_sock, alpha_mul.inputs[0])
    tree.links.new(op_mult.outputs["Value"], alpha_mul.inputs[1])
    fac_sock = alpha_mul.outputs["Value"]

    if radial_mask:
        rmask = _build_radial_uv_mask(tree, coord.outputs["UV"], inner=0.22, outer=0.48, x_base=-640, y_base=-260)
        fmul = tree.nodes.new("ShaderNodeMath")
        fmul.operation = "MULTIPLY"
        fmul.use_clamp = True
        fmul.location = (160, -80)
        tree.links.new(fac_sock, fmul.inputs[0])
        tree.links.new(rmask, fmul.inputs[1])
        fac_sock = fmul.outputs["Value"]

    if facing_fade:
        # Smooth grazing-angle cutoff so crossed billboard cards never show vertical edge seams!
        lw = tree.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.5
        lw.location = (-260, -420)
        inv_f = tree.nodes.new("ShaderNodeMath")
        inv_f.operation = "SUBTRACT"
        inv_f.use_clamp = True
        inv_f.inputs[0].default_value = 1.0
        inv_f.location = (-80, -420)
        tree.links.new(lw.outputs["Facing"], inv_f.inputs[1])
        f_ramp = tree.nodes.new("ShaderNodeMapRange")
        f_ramp.interpolation_type = "SMOOTHSTEP"
        f_ramp.clamp = True
        f_ramp.inputs["From Min"].default_value = 0.34
        f_ramp.inputs["From Max"].default_value = 0.72
        f_ramp.inputs["To Min"].default_value = 0.0
        f_ramp.inputs["To Max"].default_value = 1.0
        f_ramp.location = (100, -420)
        tree.links.new(inv_f.outputs["Value"], f_ramp.inputs["Value"])
        f_mul = tree.nodes.new("ShaderNodeMath")
        f_mul.operation = "MULTIPLY"
        f_mul.use_clamp = True
        f_mul.location = (300, -140)
        tree.links.new(fac_sock, f_mul.inputs[0])
        tree.links.new(f_ramp.outputs["Result"], f_mul.inputs[1])
        fac_sock = f_mul.outputs["Value"]

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (360, 340)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (560, 220)
    tree.links.new(fac_sock, mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (560, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (780, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (980, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_volumetric_smoke_material(
    name: str,
    owner: str,
    color_rgb: tuple[float, float, float],
    radius: float,
    height: float,
    base_density: float,
    seed: int,
    *,
    density_mult: float = 1.0,
) -> bpy.types.Material:
    """Fast multi-octave 3D Noise Principled Volume CS2 smoke dome shader (Cycles + EEVEE)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WORLD_FX_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WORLD_FX_ROLE
    mat["cs2rig_wfx_driver"] = "density"
    mat["cs2rig_wfx_tintable"] = True
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-1300, 100)

    # Shift object coords so dome center is near (0, 0, 0.36 * height) and normalize to unit sphere.
    shift = tree.nodes.new("ShaderNodeVectorMath")
    shift.operation = "SUBTRACT"
    shift.inputs[1].default_value = (0.0, 0.0, float(height) * 0.36)
    shift.location = (-1080, 260)
    tree.links.new(coord.outputs["Object"], shift.inputs[0])

    inv_scale = tree.nodes.new("ShaderNodeVectorMath")
    inv_scale.operation = "MULTIPLY"
    inv_r = 1.0 / max(0.25, float(radius) * 1.06)
    inv_h = 1.0 / max(0.25, float(height) * 0.72)
    inv_scale.inputs[1].default_value = (inv_r, inv_r, inv_h)
    inv_scale.location = (-880, 260)
    tree.links.new(shift.outputs["Vector"], inv_scale.inputs[0])

    rad_len = tree.nodes.new("ShaderNodeVectorMath")
    rad_len.operation = "LENGTH"
    rad_len.location = (-680, 260)
    tree.links.new(inv_scale.outputs["Vector"], rad_len.inputs[0])

    rad_falloff = tree.nodes.new("ShaderNodeMapRange")
    rad_falloff.interpolation_type = "SMOOTHSTEP"
    rad_falloff.clamp = True
    rad_falloff.inputs["From Min"].default_value = 0.22
    rad_falloff.inputs["From Max"].default_value = 1.02
    rad_falloff.inputs["To Min"].default_value = 1.0
    rad_falloff.inputs["To Max"].default_value = 0.0
    rad_falloff.location = (-460, 280)
    tree.links.new(rad_len.outputs["Value"], rad_falloff.inputs["Value"])

    # Multi-scale 3D noise + Voronoi cellular billows for lush puffy cauliflower CS2 smoke!
    seed_off = tree.nodes.new("ShaderNodeVectorMath")
    seed_off.operation = "ADD"
    seed_off.inputs[1].default_value = (float(seed % 37) * 3.1, float((seed * 7) % 41) * 2.3, float((seed * 13) % 29) * 1.7)
    seed_off.location = (-1080, -80)
    tree.links.new(coord.outputs["Object"], seed_off.inputs[0])

    r_norm = max(0.4, float(radius) / 3.4)
    noise_macro = tree.nodes.new("ShaderNodeTexNoise")
    noise_macro.noise_dimensions = "3D"
    noise_macro.inputs["Scale"].default_value = 1.45 / r_norm
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.65
    noise_macro.inputs["Distortion"].default_value = 0.35
    noise_macro.location = (-860, -80)
    tree.links.new(seed_off.outputs["Vector"], noise_macro.inputs["Vector"])

    # Inverted 3D Voronoi F1 creates unmistakable puffy cauliflower cloud lobes!
    voro = tree.nodes.new("ShaderNodeTexVoronoi")
    voro.voronoi_dimensions = "3D"
    voro.feature = "F1"
    voro.inputs["Scale"].default_value = 0.95 / r_norm
    voro.location = (-860, -340)
    tree.links.new(seed_off.outputs["Vector"], voro.inputs["Vector"])

    voro_puff = tree.nodes.new("ShaderNodeMapRange")
    voro_puff.interpolation_type = "SMOOTHSTEP"
    voro_puff.clamp = True
    voro_puff.inputs["From Min"].default_value = 0.0
    voro_puff.inputs["From Max"].default_value = 0.88
    voro_puff.inputs["To Min"].default_value = 1.0
    voro_puff.inputs["To Max"].default_value = 0.0
    voro_puff.location = (-660, -340)
    tree.links.new(voro.outputs["Distance"], voro_puff.inputs["Value"])

    # Blend Voronoi puffs + multi-octave Noise into rich billowing volume density.
    n_mix = tree.nodes.new("ShaderNodeMix")
    n_mix.data_type = "FLOAT"
    n_mix.inputs["Factor"].default_value = 0.45
    n_mix.location = (-480, -140)
    tree.links.new(noise_macro.outputs["Fac"], n_mix.inputs["A"])
    tree.links.new(voro_puff.outputs["Result"], n_mix.inputs["B"])

    # Carve silhouette edges strongly so outer billows sculpt into distinct puffs!
    inv_noise = tree.nodes.new("ShaderNodeMath")
    inv_noise.operation = "SUBTRACT"
    inv_noise.inputs[0].default_value = 1.0
    inv_noise.location = (-320, -140)
    tree.links.new(n_mix.outputs["Result"], inv_noise.inputs[1])

    erode_amt = tree.nodes.new("ShaderNodeMath")
    erode_amt.operation = "MULTIPLY"
    erode_amt.inputs[1].default_value = 0.92
    erode_amt.location = (-160, -140)
    tree.links.new(inv_noise.outputs["Value"], erode_amt.inputs[0])

    carved = tree.nodes.new("ShaderNodeMath")
    carved.operation = "SUBTRACT"
    carved.use_clamp = True
    carved.location = (0, 120)
    tree.links.new(rad_falloff.outputs["Result"], carved.inputs[0])
    tree.links.new(erode_amt.outputs["Value"], carved.inputs[1])

    # Crisp billowing transition so puffs read solid and sculpted in both Cycles & EEVEE.
    shaper = tree.nodes.new("ShaderNodeMapRange")
    shaper.interpolation_type = "SMOOTHSTEP"
    shaper.clamp = True
    shaper.inputs["From Min"].default_value = 0.08
    shaper.inputs["From Max"].default_value = 0.36
    shaper.inputs["To Min"].default_value = 0.0
    shaper.inputs["To Max"].default_value = 1.0
    shaper.location = (180, 120)
    tree.links.new(carved.outputs["Value"], shaper.inputs["Value"])

    # Density driver node (keyframeable in Animated mode!) + live density multiplier.
    dens_val = tree.nodes.new("ShaderNodeValue")
    dens_val.name = _VOL_DENSITY_NODE_NAME
    dens_val.outputs[0].default_value = max(0.0, float(base_density) * 4.4)
    dens_val.location = (60, -140)

    dens_live = tree.nodes.new("ShaderNodeMath")
    dens_live.name = _INTENSITY_MULT_NODE_NAME
    dens_live.operation = "MULTIPLY"
    dens_live.inputs[1].default_value = max(0.0, float(density_mult))
    dens_live.location = (220, -140)
    tree.links.new(dens_val.outputs[0], dens_live.inputs[0])

    dens_mul = tree.nodes.new("ShaderNodeMath")
    dens_mul.operation = "MULTIPLY"
    dens_mul.location = (380, 40)
    tree.links.new(shaper.outputs["Result"], dens_mul.inputs[0])
    tree.links.new(dens_live.outputs["Value"], dens_mul.inputs[1])

    tint_rgb = tree.nodes.new("ShaderNodeRGB")
    tint_rgb.name = _TINT_NODE_NAME
    tint_rgb.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    tint_rgb.location = (380, 260)

    vol = tree.nodes.new("ShaderNodeVolumePrincipled")
    vol.inputs["Anisotropy"].default_value = 0.28
    if "Emission Strength" in vol.inputs:
        vol.inputs["Emission Strength"].default_value = 0.0
    vol.location = (580, 100)
    tree.links.new(tint_rgb.outputs[0], vol.inputs["Color"])
    tree.links.new(dens_mul.outputs["Value"], vol.inputs["Density"])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (860, 100)
    tree.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    return mat


def _make_char_ground_material(name: str, owner: str, *, is_incendiary: bool = False) -> bpy.types.Material:
    """Subtle scorched soot ground char disc (Cycles + EEVEE blended, shadow-free)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WORLD_FX_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WORLD_FX_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-900, 100)

    rmask = _build_radial_uv_mask(tree, coord.outputs["UV"], inner=0.14, outer=0.48, x_base=-680, y_base=-140)

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 5.5
    noise.inputs["Detail"].default_value = 5.0
    noise.inputs["Roughness"].default_value = 0.65
    noise.location = (-680, 160)
    tree.links.new(coord.outputs["UV"], noise.inputs["Vector"])

    n_mod = tree.nodes.new("ShaderNodeMapRange")
    n_mod.clamp = True
    n_mod.inputs["From Min"].default_value = 0.25
    n_mod.inputs["From Max"].default_value = 0.78
    n_mod.inputs["To Min"].default_value = 0.35
    n_mod.inputs["To Max"].default_value = 0.82
    n_mod.location = (-440, 160)
    tree.links.new(noise.outputs["Fac"], n_mod.inputs["Value"])

    fac_mul = tree.nodes.new("ShaderNodeMath")
    fac_mul.operation = "MULTIPLY"
    fac_mul.use_clamp = True
    fac_mul.location = (-160, -40)
    tree.links.new(rmask, fac_mul.inputs[0])
    tree.links.new(n_mod.outputs["Result"], fac_mul.inputs[1])

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.018, 0.018, 0.020, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.96
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.05
    # Subtle ember/chemical heat glow in the very center of the scorch mark.
    if "Emission Strength" in bsdf.inputs:
        if is_incendiary:
            bsdf.inputs["Emission Color"].default_value = (0.12, 0.45, 0.95, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 0.35
        else:
            bsdf.inputs["Emission Color"].default_value = (0.85, 0.22, 0.03, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 0.28
    bsdf.location = (80, 160)

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (80, 340)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (380, 220)
    tree.links.new(fac_mul.outputs["Value"], mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (380, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (600, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (800, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_shockwave_ring_material(name: str, owner: str, opacity: float) -> bpy.types.Material:
    """Expanding radial ground dust shockwave ring for HE Grenade blast."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WORLD_FX_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WORLD_FX_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-960, 100)

    sub = tree.nodes.new("ShaderNodeVectorMath")
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (0.5, 0.5, 0.0)
    sub.location = (-760, 100)
    tree.links.new(coord.outputs["UV"], sub.inputs[0])

    rad = tree.nodes.new("ShaderNodeVectorMath")
    rad.operation = "LENGTH"
    rad.location = (-580, 100)
    tree.links.new(sub.outputs["Vector"], rad.inputs[0])

    # Ring band peaking around r = 0.36..0.42, zero inside 0.24 and outside 0.49.
    inner_r = tree.nodes.new("ShaderNodeMapRange")
    inner_r.interpolation_type = "SMOOTHSTEP"
    inner_r.clamp = True
    inner_r.inputs["From Min"].default_value = 0.22
    inner_r.inputs["From Max"].default_value = 0.36
    inner_r.location = (-380, 200)
    tree.links.new(rad.outputs["Value"], inner_r.inputs["Value"])

    outer_r = tree.nodes.new("ShaderNodeMapRange")
    outer_r.interpolation_type = "SMOOTHSTEP"
    outer_r.clamp = True
    outer_r.inputs["From Min"].default_value = 0.49
    outer_r.inputs["From Max"].default_value = 0.38
    outer_r.location = (-380, -40)
    tree.links.new(rad.outputs["Value"], outer_r.inputs["Value"])

    band = tree.nodes.new("ShaderNodeMath")
    band.operation = "MULTIPLY"
    band.use_clamp = True
    band.location = (-160, 80)
    tree.links.new(inner_r.outputs["Result"], band.inputs[0])
    tree.links.new(outer_r.outputs["Result"], band.inputs[1])

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 9.0
    noise.inputs["Detail"].default_value = 4.0
    noise.location = (-580, -240)
    tree.links.new(coord.outputs["UV"], noise.inputs["Vector"])

    n_mul = tree.nodes.new("ShaderNodeMath")
    n_mul.operation = "MULTIPLY"
    n_mul.location = (20, 40)
    tree.links.new(band.outputs["Value"], n_mul.inputs[0])
    tree.links.new(noise.outputs["Fac"], n_mul.inputs[1])

    op_val = tree.nodes.new("ShaderNodeValue")
    op_val.name = _OPACITY_NODE_NAME
    op_val.outputs[0].default_value = max(0.0, min(1.0, float(opacity)))
    op_val.location = (20, -140)

    fac_mul = tree.nodes.new("ShaderNodeMath")
    fac_mul.operation = "MULTIPLY"
    fac_mul.use_clamp = True
    fac_mul.location = (200, 0)
    tree.links.new(n_mul.outputs["Value"], fac_mul.inputs[0])
    tree.links.new(op_val.outputs[0], fac_mul.inputs[1])

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.48, 0.44, 0.39, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.95
    bsdf.location = (340, 180)

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (340, 340)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (580, 220)
    tree.links.new(fac_mul.outputs["Value"], mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (580, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (780, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (980, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# Utility FX Builders
# ---------------------------------------------------------------------------


def _link_utility_child(
    obj: bpy.types.Object,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    owner: str,
    part: str,
    *,
    shadow: bool = False,
) -> None:
    col.objects.link(obj)
    obj.parent = root
    obj[targets.ROLE_PROP] = WORLD_FX_ROLE
    obj[WORLD_FX_OWNER_PROP] = owner
    obj[WORLD_FX_PART_PROP] = part
    if obj.data is not None:
        obj.data[WORLD_FX_OWNER_PROP] = owner
    if obj.type == "MESH":
        obj.visible_shadow = bool(shadow)


def _build_smoke_grenade(
    context: bpy.types.Context,
    sess: Session | None,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    state: wf_core.UtilityFxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
) -> None:
    spec = wf_core.UTILITY_SPECS["smoke_grenade"]
    tint = wf_core.smoke_tint_rgb(state.team_tint)
    radius = state.radius
    height = spec.default_height * (state.radius / spec.default_radius)
    fps = _scene_fps(context.scene)

    rad_env, dens_env = wf_core.smoke_bloom_envelope(state.phase, dissipate=state.dissipate)
    if state.mode == wf_core.MODE_ANIMATED:
        rad_env, dens_env = 1.0, 1.0

    if state.smoke_style == wf_core.SMOKE_STYLE_SPRITE:
        # Authentic CS2 Sprite Cloud mode (~148 varied-frame smokeloop billboard puffs).
        _ensure_cycles_transparent_bounces(context.scene, 32)
        puffs = wf_core.smoke_sprite_puffs(radius, height, count=148, seed=state.seed)
        frame_bins = [0, 8, 16, 24, 32, 40, 48, 56]
        materials: list[bpy.types.Material] = []
        base_opacity = max(0.08, min(0.88, 0.44 * dens_env))
        for f_idx in frame_bins:
            img = _load_vfx_image(sess, wf_core.TEX_SMOKELOOP, WORLD_FX_OWNER_PROP, owner, image_cache, frame=f_idx)
            mat = _make_lit_smoke_material(
                f"{root.name} Sprite F{f_idx}",
                WORLD_FX_OWNER_PROP,
                owner,
                WORLD_FX_ROLE,
                img,
                tint,
                base_opacity,
                density_mult=state.density,
                driver="density",
                tintable=True,
                self_lit=0.06,
                radial_mask=True,
                alpha_power=0.88,
            )
            materials.append(mat)

        verts: list[tuple[float, float, float]] = []
        faces: list[tuple[int, int, int, int]] = []
        uvs: list[tuple[float, float]] = []
        mat_indices: list[int] = []
        for puff in puffs:
            px, py, pz = puff["pos"]
            m_idx = puff["frame"] % len(materials)
            _append_3axis_puff(
                verts,
                faces,
                uvs,
                mat_indices,
                Vector((px, py, pz)),
                puff["size"],
                puff["yaw"],
                puff["roll"],
                m_idx,
                planes=2,
            )
        mesh = _finalize_mesh(f"{root.name} Sprite Cloud", WORLD_FX_OWNER_PROP, owner, verts, faces, uvs, mat_indices, materials)
        cloud_obj = bpy.data.objects.new(_unique_name(f"{root.name} Sprite Cloud", bpy.data.objects), mesh)
        _link_utility_child(cloud_obj, col, root, owner, "smoke_sprite_cloud", shadow=False)

        if state.mode == wf_core.MODE_FREEZE:
            cloud_obj.scale = Vector((rad_env, rad_env, rad_env))
        else:
            _keyframe_smoke_bloom(cloud_obj, materials, state, fps, owner, is_volume=False)
    else:
        # Default Volumetric Dome mode (fast Principled Volume + CS2 silhouette wisps).
        _ensure_eevee_volume_settings(context.scene)
        _ensure_cycles_transparent_bounces(context.scene, 24)
        _ensure_cycles_volume_bounces(context.scene, 2)
        dome_mesh = _build_dome_volume_mesh(f"{root.name} Volume Dome", owner, radius, height, state.seed)
        vol_mat = _make_volumetric_smoke_material(
            f"{root.name} Volume Mat",
            owner,
            tint,
            radius,
            height,
            dens_env,
            state.seed,
            density_mult=state.density,
        )
        dome_mesh.materials.append(vol_mat)
        dome_obj = bpy.data.objects.new(_unique_name(f"{root.name} Volume Dome", bpy.data.objects), dome_mesh)
        _link_utility_child(dome_obj, col, root, owner, "smoke_volume", shadow=True)

        # Subtle CS2 surface wisp cards hugging the dome silhouette.
        wisps = wf_core.smoke_wisp_cards(radius, height, count=24, seed=state.seed)
        wisp_frames = [4, 20, 36, 52]
        wisp_mats: list[bpy.types.Material] = []
        wisp_op = max(0.04, min(0.45, 0.16 * dens_env))
        for f_idx in wisp_frames:
            img = _load_vfx_image(sess, wf_core.TEX_SMOKELOOP, WORLD_FX_OWNER_PROP, owner, image_cache, frame=f_idx)
            if img is None:
                img = _load_vfx_image(sess, wf_core.TEX_SMOKE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
            wisp_mats.append(
                _make_lit_smoke_material(
                    f"{root.name} Wisp F{f_idx}",
                    WORLD_FX_OWNER_PROP,
                    owner,
                    WORLD_FX_ROLE,
                    img,
                    tint,
                    wisp_op,
                    density_mult=state.density,
                    driver="density",
                    tintable=True,
                    self_lit=0.05,
                    radial_mask=True,
                )
            )
        w_verts: list[tuple[float, float, float]] = []
        w_faces: list[tuple[int, int, int, int]] = []
        w_uvs: list[tuple[float, float]] = []
        w_mids: list[int] = []
        for w in wisps:
            wx, wy, wz = w["pos"]
            _append_3axis_puff(
                w_verts,
                w_faces,
                w_uvs,
                w_mids,
                Vector((wx, wy, wz)),
                w["size"],
                w["yaw"],
                w["roll"],
                w["frame"] % len(wisp_mats),
                planes=2,
            )
        wisp_mesh = _finalize_mesh(f"{root.name} Silhouette Wisps", WORLD_FX_OWNER_PROP, owner, w_verts, w_faces, w_uvs, w_mids, wisp_mats)
        wisp_obj = bpy.data.objects.new(_unique_name(f"{root.name} Silhouette Wisps", bpy.data.objects), wisp_mesh)
        _link_utility_child(wisp_obj, col, root, owner, "smoke_wisps", shadow=False)

        if state.mode == wf_core.MODE_FREEZE:
            dome_obj.scale = Vector((rad_env, rad_env, rad_env))
            wisp_obj.scale = Vector((rad_env, rad_env, rad_env))
        else:
            _keyframe_smoke_bloom(dome_obj, [vol_mat], state, fps, owner, is_volume=True)
            _keyframe_smoke_bloom(wisp_obj, wisp_mats, state, fps, owner, is_volume=False)


def _keyframe_smoke_bloom(
    obj: bpy.types.Object,
    materials: list[bpy.types.Material],
    state: wf_core.UtilityFxState,
    fps: float,
    owner: str,
    *,
    is_volume: bool,
) -> None:
    spec = wf_core.UTILITY_SPECS["smoke_grenade"]
    start_f = max(1, int(state.start_frame))
    dur_f = max(18, int(round(spec.duration_s * fps)))
    end_f = start_f + dur_f

    obj.hide_viewport = True
    obj.hide_render = True
    obj.keyframe_insert("hide_viewport", frame=start_f - 1)
    obj.keyframe_insert("hide_render", frame=start_f - 1)
    obj.hide_viewport = False
    obj.hide_render = False
    obj.keyframe_insert("hide_viewport", frame=start_f)
    obj.keyframe_insert("hide_render", frame=start_f)
    if state.dissipate:
        obj.hide_viewport = True
        obj.hide_render = True
        obj.keyframe_insert("hide_viewport", frame=end_f + 1)
        obj.keyframe_insert("hide_render", frame=end_f + 1)
    _set_constant_interpolation(obj, {"hide_viewport", "hide_render"})

    # Sample bloom curve at 10 control points across duration.
    base_vals: list[tuple[bpy.types.Material, bpy.types.Node, float]] = []
    node_name = _VOL_DENSITY_NODE_NAME if is_volume else _OPACITY_NODE_NAME
    for mat in materials:
        nd = mat.node_tree.nodes.get(node_name) if mat.node_tree else None
        if nd is not None:
            base_vals.append((mat, nd, float(nd.outputs[0].default_value)))

    steps = 10
    for i in range(steps + 1):
        p = i / float(steps)
        frame = start_f + int(round(p * dur_f))
        r_s, d_s = wf_core.smoke_bloom_envelope(p, dissipate=state.dissipate)
        obj.scale = Vector((r_s, r_s, r_s))
        obj.keyframe_insert("scale", frame=frame)
        for mat, nd, base_v in base_vals:
            nd.outputs[0].default_value = base_v * d_s
            nd.outputs[0].keyframe_insert("default_value", frame=frame)

    _tag_action(obj, WORLD_FX_OWNER_PROP, owner)
    for mat, _nd, _bv in base_vals:
        if mat.node_tree is not None:
            _tag_action(mat.node_tree, WORLD_FX_OWNER_PROP, owner)


def _build_fire_carpet(
    context: bpy.types.Context,
    sess: Session | None,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    state: wf_core.UtilityFxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    is_incendiary: bool,
) -> None:
    _ensure_cycles_transparent_bounces(context.scene, 28)
    radius = state.radius
    fps = _scene_fps(context.scene)

    # 1. Scorched ground char disc (z = +0.004 m).
    char_mat = _make_char_ground_material(f"{root.name} Char Mat", owner, is_incendiary=is_incendiary)
    char_mesh = _build_disc_mesh(f"{root.name} Ground Char", WORLD_FX_OWNER_PROP, owner, radius * 1.18, 0.004, char_mat)
    char_obj = bpy.data.objects.new(_unique_name(f"{root.name} Ground Char", bpy.data.objects), char_mesh)
    _link_utility_child(char_obj, col, root, owner, "fire_char", shadow=False)

    # 2. Multi-axis crossed flame plumes (16 organic clusters).
    clusters = wf_core.fire_cluster_layout(radius=radius, count=16, seed=state.seed)
    flame_mats: list[bpy.types.Material] = []
    # 4 varied fire_onsurface frames + 2 fire_particle_2 frames.
    surf_frames = [8, 28, 52, 74]
    part_frames = [4, 12]
    flame_strength = 9.5
    warm_tint = (1.0, 0.78, 0.42) if not is_incendiary else (1.0, 0.72, 0.34)
    for fi in surf_frames:
        img = _load_vfx_image(sess, wf_core.TEX_FIRE_SURFACE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=fi)
        flame_mats.append(
            _make_additive_material(
                f"{root.name} Flame S{fi}",
                WORLD_FX_OWNER_PROP,
                owner,
                WORLD_FX_ROLE,
                img,
                warm_tint,
                flame_strength,
                intensity=state.intensity,
                bottom_taper=True,
            )
        )
    for fi in part_frames:
        img = _load_vfx_image(sess, wf_core.TEX_FIRE_PARTICLE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=fi)
        flame_mats.append(
            _make_additive_material(
                f"{root.name} Flame P{fi}",
                WORLD_FX_OWNER_PROP,
                owner,
                WORLD_FX_ROLE,
                img,
                (1.0, 0.84, 0.46),
                flame_strength * 1.15,
                intensity=state.intensity,
                bottom_taper=True,
            )
        )

    blue_mat_idx = -1
    if is_incendiary:
        # CT signature cool electric-blue chemical base core right along the ground layer!
        img_blue = _load_vfx_image(sess, wf_core.TEX_FIRE_SURFACE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=18)
        blue_mat = _make_additive_material(
            f"{root.name} CT Blue Core",
            WORLD_FX_OWNER_PROP,
            owner,
            WORLD_FX_ROLE,
            img_blue,
            (0.18, 0.62, 1.0),
            flame_strength * 1.35,
            intensity=state.intensity,
            desaturate=True,
            bottom_taper=True,
        )
        blue_mat_idx = len(flame_mats)
        flame_mats.append(blue_mat)

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []

    for idx, cl in enumerate(clusters):
        cx, cy, cz = cl["pos"]
        hw = cl["width"] * 0.5
        h = cl["height"]
        yaw = cl["yaw"]
        m_idx = (idx % len(surf_frames)) if cl["tex"] == wf_core.TEX_FIRE_SURFACE else (len(surf_frames) + (idx % len(part_frames)))

        # 3-axis crossed vertical planes (0, 60, 120 deg) so fire looks dense from every angle.
        for plane_i in range(3):
            ang = yaw + plane_i * (math.pi / 3.0)
            ux = math.cos(ang) * hw
            uy = math.sin(ang) * hw
            p0 = Vector((cx - ux, cy - uy, cz + 0.01))
            p1 = Vector((cx + ux, cy + uy, cz + 0.01))
            p2 = Vector((cx + ux, cy + uy, cz + h))
            p3 = Vector((cx - ux, cy - uy, cz + h))
            _append_quad(verts, faces, uvs, mat_indices, p0, p1, p2, p3, m_idx)

        if is_incendiary and blue_mat_idx >= 0:
            # Low electric-blue chemical base flame hugging the ground under the orange tips.
            bh = h * (0.44 if cl["is_core"] else 0.34)
            bhw = hw * 0.92
            for plane_i in range(2):
                ang = yaw + 0.5 + plane_i * (math.pi * 0.5)
                ux = math.cos(ang) * bhw
                uy = math.sin(ang) * bhw
                _append_quad(
                    verts,
                    faces,
                    uvs,
                    mat_indices,
                    Vector((cx - ux, cy - uy, cz + 0.015)),
                    Vector((cx + ux, cy + uy, cz + 0.015)),
                    Vector((cx + ux, cy + uy, cz + bh)),
                    Vector((cx - ux, cy - uy, cz + bh)),
                    blue_mat_idx,
                )

    flame_mesh = _finalize_mesh(f"{root.name} Flames", WORLD_FX_OWNER_PROP, owner, verts, faces, uvs, mat_indices, flame_mats)
    flame_obj = bpy.data.objects.new(_unique_name(f"{root.name} Flames", bpy.data.objects), flame_mesh)
    _link_utility_child(flame_obj, col, root, owner, "fire_flames", shadow=False)

    # 3. Rising glowing ember streaks (spark.vtex_c).
    img_spark = _load_vfx_image(sess, wf_core.TEX_SPARK, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    ember_mat = _make_additive_material(
        f"{root.name} Embers Mat",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_spark,
        (1.0, 0.62, 0.16),
        14.0,
        intensity=state.intensity,
    )
    e_verts: list[tuple[float, float, float]] = []
    e_faces: list[tuple[int, int, int, int]] = []
    e_uvs: list[tuple[float, float]] = []
    e_mids: list[int] = []
    for emb in wf_core.fire_ember_streaks(radius=radius, count=30, seed=state.seed):
        p_s = Vector(emb["start"])
        p_e = Vector(emb["end"])
        _append_crossed_ribbon(e_verts, e_faces, e_uvs, e_mids, p_s, p_e, emb["width"], 0)
    ember_mesh = _finalize_mesh(f"{root.name} Embers", WORLD_FX_OWNER_PROP, owner, e_verts, e_faces, e_uvs, e_mids, [ember_mat])
    ember_obj = bpy.data.objects.new(_unique_name(f"{root.name} Embers", bpy.data.objects), ember_mesh)
    _link_utility_child(ember_obj, col, root, owner, "fire_embers", shadow=False)

    # 4. Translucent dark heat-smoke wisps rising above.
    img_smoke = _load_vfx_image(sess, wf_core.TEX_SMOKE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    smoke_mat = _make_lit_smoke_material(
        f"{root.name} Heat Smoke Mat",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_smoke,
        (0.14, 0.13, 0.13),
        0.24,
        density_mult=state.density,
        driver="density",
        self_lit=0.01,
        radial_mask=True,
    )
    s_verts: list[tuple[float, float, float]] = []
    s_faces: list[tuple[int, int, int, int]] = []
    s_uvs: list[tuple[float, float]] = []
    s_mids: list[int] = []
    for w in wf_core.fire_smoke_wisps(radius=radius, count=10, seed=state.seed):
        wx, wy, wz = w["pos"]
        _append_3axis_puff(
            s_verts,
            s_faces,
            s_uvs,
            s_mids,
            Vector((wx, wy, wz)),
            w["size"],
            w["yaw"],
            0.35,
            0,
            planes=2,
        )
    smoke_mesh = _finalize_mesh(f"{root.name} Heat Smoke", WORLD_FX_OWNER_PROP, owner, s_verts, s_faces, s_uvs, s_mids, [smoke_mat])
    smoke_obj = bpy.data.objects.new(_unique_name(f"{root.name} Heat Smoke", bpy.data.objects), smoke_mesh)
    _link_utility_child(smoke_obj, col, root, owner, "fire_smoke", shadow=False)

    # 5. Two warm flickering POINT lights illuminating nearby agents/maps.
    lights: list[tuple[bpy.types.Object, float]] = []
    if state.light_on:
        light_defs = (
            ("Fire Light Main", Vector((0.35, -0.25, 0.72)), (1.0, 0.46, 0.12), 420.0, 0.45),
            (
                "Fire Light Fill",
                Vector((-0.45, 0.35, 0.48)),
                (0.24, 0.64, 1.0) if is_incendiary else (1.0, 0.56, 0.18),
                260.0,
                0.35,
            ),
        )
        for lname, lpos, lcol, base_pow, base_rad in light_defs:
            ldata = bpy.data.lights.new(_unique_name(f"{root.name} {lname}", bpy.data.lights), type="POINT")
            ldata[WORLD_FX_OWNER_PROP] = owner
            ldata["cs2rig_base_energy"] = float(base_pow)
            ldata["cs2rig_base_radius"] = float(base_rad)
            ldata["cs2rig_min_radius"] = 0.05
            ldata.energy = base_pow * state.intensity
            ldata.color = lcol
            ldata.shadow_soft_size = max(0.05, base_rad * state.scale)
            ldata.use_shadow = True
            lobj = bpy.data.objects.new(_unique_name(f"{root.name} {lname}", bpy.data.objects), ldata)
            lobj.location = lpos
            _link_utility_child(lobj, col, root, owner, "fire_light", shadow=True)
            lights.append((lobj, base_pow * state.intensity))

    # 6. Animated flicker keyframes.
    if state.mode == wf_core.MODE_ANIMATED:
        start_f = max(1, int(state.start_frame))
        dur_f = max(24, int(round(wf_core.UTILITY_SPECS[state.fx_type].duration_s * fps)))
        step = 2
        for frame in range(start_f, start_f + dur_f + 1, step):
            t_s = (frame - start_f) / fps
            fl = wf_core.fire_flicker_envelope(t_s, seed=state.seed)
            flame_obj.scale = Vector((1.0 + (fl - 1.0) * 0.12, 1.0 - (fl - 1.0) * 0.10, 0.96 + (fl - 1.0) * 0.32))
            flame_obj.keyframe_insert("scale", frame=frame)
            ember_obj.location = Vector((0.0, 0.0, (t_s * 0.65) % 0.65))
            ember_obj.keyframe_insert("location", frame=frame)
            for l_idx, (lobj, base_p) in enumerate(lights):
                fl_l = wf_core.fire_flicker_envelope(t_s, seed=state.seed + l_idx * 17)
                lobj.data.energy = max(0.0, base_p * fl_l)
                lobj.data.keyframe_insert("energy", frame=frame)
        _tag_action(flame_obj, WORLD_FX_OWNER_PROP, owner)
        _tag_action(ember_obj, WORLD_FX_OWNER_PROP, owner)
        for lobj, _bp in lights:
            _tag_action(lobj.data, WORLD_FX_OWNER_PROP, owner)


def _build_he_explosion(
    context: bpy.types.Context,
    sess: Session | None,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    state: wf_core.UtilityFxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
) -> None:
    _ensure_cycles_transparent_bounces(context.scene, 28)
    radius = state.radius
    fps = _scene_fps(context.scene)
    env = wf_core.he_explosion_envelopes(state.phase if state.mode == wf_core.MODE_FREEZE else 0.25)

    # 1. Expanding multi-axis fireball (explosion_fireball_01_flame.vtex_c).
    flame_frame_base = int(round(state.phase * (wf_core.HE_FLAME_FRAMES - 10))) if state.mode == wf_core.MODE_FREEZE else 18
    fb_mats: list[bpy.types.Material] = []
    for off in (0, 6, 12):
        f_idx = max(0, min(wf_core.HE_FLAME_FRAMES - 1, flame_frame_base + off))
        img = _load_vfx_image(sess, wf_core.TEX_HE_FLAME, WORLD_FX_OWNER_PROP, owner, image_cache, frame=f_idx)
        fb_mats.append(
            _make_additive_material(
                f"{root.name} Fireball F{f_idx}",
                WORLD_FX_OWNER_PROP,
                owner,
                WORLD_FX_ROLE,
                img,
                (1.0, 0.50, 0.12),
                26.0 * max(0.0, env["fireball_strength"]),
                intensity=state.intensity,
                radial_mask=True,
            )
        )
    fb_verts: list[tuple[float, float, float]] = []
    fb_faces: list[tuple[int, int, int, int]] = []
    fb_uvs: list[tuple[float, float]] = []
    fb_mids: list[int] = []
    rng = random.Random(state.seed * 193 + 11)
    # 5 clustered 3-axis fireball cores forming a roaring 3D blast sphere.
    fb_centers = (
        (Vector((0.0, 0.0, 1.05)), radius * 0.78),
        (Vector((0.48, 0.30, 1.25)), radius * 0.58),
        (Vector((-0.44, -0.34, 0.92)), radius * 0.56),
        (Vector((-0.28, 0.44, 1.55)), radius * 0.52),
        (Vector((0.32, -0.40, 1.42)), radius * 0.54),
    )
    for idx, (ctr, rad) in enumerate(fb_centers):
        _append_3axis_puff(
            fb_verts,
            fb_faces,
            fb_uvs,
            fb_mids,
            ctr,
            rad,
            rng.uniform(0.0, math.tau),
            rng.uniform(0.0, math.tau),
            idx % len(fb_mats),
            planes=3,
        )
    fb_mesh = _finalize_mesh(f"{root.name} Fireball", WORLD_FX_OWNER_PROP, owner, fb_verts, fb_faces, fb_uvs, fb_mids, fb_mats)
    fb_obj = bpy.data.objects.new(_unique_name(f"{root.name} Fireball", bpy.data.objects), fb_mesh)
    _link_utility_child(fb_obj, col, root, owner, "he_fireball", shadow=False)

    # 2. Ignition core flare (particle_flare_001 + particle_glow_04).
    img_fl = _load_vfx_image(sess, wf_core.TEX_FLARE_001, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    img_gl = _load_vfx_image(sess, wf_core.TEX_GLOW_04, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    core_mat = _make_additive_material(
        f"{root.name} Core Flare",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_fl,
        (1.0, 0.88, 0.60),
        22.0 * max(0.0, env["flash_strength"]),
        intensity=state.intensity,
        radial_mask=True,
    )
    glow_mat = _make_additive_material(
        f"{root.name} Core Glow",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_gl,
        (1.0, 0.66, 0.24),
        8.5 * max(0.0, env["flash_strength"]),
        intensity=state.intensity,
        alpha_power=2.0,
    )
    c_verts: list[tuple[float, float, float]] = []
    c_faces: list[tuple[int, int, int, int]] = []
    c_uvs: list[tuple[float, float]] = []
    c_mids: list[int] = []
    core_ctr = Vector((0.0, 0.0, 0.85))
    _append_3axis_puff(c_verts, c_faces, c_uvs, c_mids, core_ctr, radius * 0.72, 0.2, 0.15, 0, planes=3)
    _append_3axis_puff(c_verts, c_faces, c_uvs, c_mids, core_ctr, radius * 0.95, 0.7, 0.4, 1, planes=3)
    core_mesh = _finalize_mesh(f"{root.name} Core Flash", WORLD_FX_OWNER_PROP, owner, c_verts, c_faces, c_uvs, c_mids, [core_mat, glow_mat])
    core_obj = bpy.data.objects.new(_unique_name(f"{root.name} Core Flash", bpy.data.objects), core_mesh)
    _link_utility_child(core_obj, col, root, owner, "he_core", shadow=False)

    # 3. Towering dark billowing blast smoke (explosion_fireball_01_smoke.vtex_c).
    smoke_frame_base = int(round(state.phase * (wf_core.HE_SMOKE_FRAMES - 24))) if state.mode == wf_core.MODE_FREEZE else 40
    sm_mats: list[bpy.types.Material] = []
    for off in (0, 10, 20):
        f_idx = max(0, min(wf_core.HE_SMOKE_FRAMES - 1, smoke_frame_base + off))
        img = _load_vfx_image(sess, wf_core.TEX_HE_SMOKE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=f_idx)
        sm_mats.append(
            _make_lit_smoke_material(
                f"{root.name} Blast Smoke F{f_idx}",
                WORLD_FX_OWNER_PROP,
                owner,
                WORLD_FX_ROLE,
                img,
                (0.22, 0.20, 0.19),
                max(0.0, min(0.92, 0.68 * env["smoke_opacity"])),
                density_mult=state.density,
                driver="density",
                self_lit=0.03,
                radial_mask=True,
            )
        )
    sm_verts: list[tuple[float, float, float]] = []
    sm_faces: list[tuple[int, int, int, int]] = []
    sm_uvs: list[tuple[float, float]] = []
    sm_mids: list[int] = []
    # Base blast skirt + rising mushroom column.
    for i in range(14):
        frac = i / 14.0
        ang = i * 2.39996 + rng.uniform(-0.2, 0.2)
        r_xy = radius * (0.25 + 0.52 * (1.0 - abs(frac - 0.35))) * rng.uniform(0.75, 1.15)
        z = 0.35 + frac * 2.2
        p_rad = radius * (0.42 + 0.28 * frac)
        _append_3axis_puff(
            sm_verts,
            sm_faces,
            sm_uvs,
            sm_mids,
            Vector((math.cos(ang) * r_xy, math.sin(ang) * r_xy, z)),
            p_rad,
            rng.uniform(0.0, math.tau),
            rng.uniform(0.0, math.tau),
            i % len(sm_mats),
            planes=2,
        )
    sm_mesh = _finalize_mesh(f"{root.name} Blast Smoke", WORLD_FX_OWNER_PROP, owner, sm_verts, sm_faces, sm_uvs, sm_mids, sm_mats)
    sm_obj = bpy.data.objects.new(_unique_name(f"{root.name} Blast Smoke", bpy.data.objects), sm_mesh)
    _link_utility_child(sm_obj, col, root, owner, "he_smoke", shadow=False)

    # 4. Radial flying shrapnel sparks (spark.vtex_c).
    img_spark = _load_vfx_image(sess, wf_core.TEX_SPARK, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    spark_mat = _make_additive_material(
        f"{root.name} Shrapnel Sparks",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_spark,
        (1.0, 0.74, 0.32),
        18.0 * max(0.0, env["spark_strength"]),
        intensity=state.intensity,
    )
    sp_verts: list[tuple[float, float, float]] = []
    sp_faces: list[tuple[int, int, int, int]] = []
    sp_uvs: list[tuple[float, float]] = []
    sp_mids: list[int] = []
    origin = Vector((0.0, 0.0, 0.45))
    dist_mult = env["spark_dist"]
    for sh in wf_core.he_shrapnel_layout(count=26, seed=state.seed):
        d = Vector(sh["dir"]).normalized()
        head_d = dist_mult * sh["speed"]
        tail_d = max(0.08, head_d - sh["length"])
        p_s = origin + d * tail_d
        p_e = origin + d * head_d
        _append_crossed_ribbon(sp_verts, sp_faces, sp_uvs, sp_mids, p_s, p_e, sh["width"], 0)
    sp_mesh = _finalize_mesh(f"{root.name} Shrapnel", WORLD_FX_OWNER_PROP, owner, sp_verts, sp_faces, sp_uvs, sp_mids, [spark_mat])
    sp_obj = bpy.data.objects.new(_unique_name(f"{root.name} Shrapnel", bpy.data.objects), sp_mesh)
    _link_utility_child(sp_obj, col, root, owner, "he_sparks", shadow=False)

    # 5. Ground shockwave dust ring.
    ring_mat = _make_shockwave_ring_material(f"{root.name} Shockwave Mat", owner, 0.65 * env["ring_opacity"])
    ring_mesh = _build_disc_mesh(f"{root.name} Shockwave Ring", WORLD_FX_OWNER_PROP, owner, radius * 1.15, 0.015, ring_mat)
    ring_obj = bpy.data.objects.new(_unique_name(f"{root.name} Shockwave Ring", bpy.data.objects), ring_mesh)
    _link_utility_child(ring_obj, col, root, owner, "he_shockwave", shadow=False)

    # 6. Intense orange-white blast POINT light.
    light_obj = None
    base_light_power = 1800.0 * state.intensity
    if state.light_on:
        ldata = bpy.data.lights.new(_unique_name(f"{root.name} Blast Light", bpy.data.lights), type="POINT")
        ldata[WORLD_FX_OWNER_PROP] = owner
        ldata["cs2rig_base_energy"] = float(1800.0 * env["light_strength"])
        ldata["cs2rig_base_radius"] = 0.35
        ldata.energy = base_light_power * env["light_strength"]
        ldata.color = (1.0, 0.66, 0.28)
        ldata.shadow_soft_size = 0.35 * state.scale
        ldata.use_shadow = True
        light_obj = bpy.data.objects.new(_unique_name(f"{root.name} Blast Light", bpy.data.objects), ldata)
        light_obj.location = Vector((0.0, 0.0, 1.05))
        _link_utility_child(light_obj, col, root, owner, "he_light", shadow=True)

    # Apply freeze scales or animated keyframes.
    if state.mode == wf_core.MODE_FREEZE:
        fb_obj.scale = Vector((env["fireball_scale"], env["fireball_scale"], env["fireball_scale"]))
        sm_obj.scale = Vector((env["smoke_scale"], env["smoke_scale"], env["smoke_scale"]))
        sm_obj.location = Vector((0.0, 0.0, (env["smoke_rise"] - 0.35) * 0.45))
        ring_obj.scale = Vector((env["ring_scale"], env["ring_scale"], 1.0))
        fb_obj.hide_viewport = fb_obj.hide_render = env["fireball_strength"] < 0.01
        core_obj.hide_viewport = core_obj.hide_render = env["flash_strength"] < 0.01
        sp_obj.hide_viewport = sp_obj.hide_render = env["spark_strength"] < 0.01
    else:
        start_f = max(1, int(state.start_frame))
        dur_f = max(18, int(round(wf_core.UTILITY_SPECS["he_explosion"].duration_s * fps)))
        for obj in (fb_obj, core_obj, sm_obj, sp_obj, ring_obj):
            obj.hide_viewport = True
            obj.hide_render = True
            obj.keyframe_insert("hide_viewport", frame=start_f - 1)
            obj.keyframe_insert("hide_render", frame=start_f - 1)
            obj.hide_viewport = False
            obj.hide_render = False
            obj.keyframe_insert("hide_viewport", frame=start_f)
            obj.keyframe_insert("hide_render", frame=start_f)
            _set_constant_interpolation(obj, {"hide_viewport", "hide_render"})

        steps = 12
        for i in range(steps + 1):
            p = i / float(steps)
            frame = start_f + int(round(p * dur_f))
            e = wf_core.he_explosion_envelopes(p)
            fb_obj.scale = Vector((e["fireball_scale"], e["fireball_scale"], e["fireball_scale"]))
            fb_obj.keyframe_insert("scale", frame=frame)
            sm_obj.scale = Vector((e["smoke_scale"], e["smoke_scale"], e["smoke_scale"]))
            sm_obj.location = Vector((0.0, 0.0, (e["smoke_rise"] - 0.35) * 0.45))
            sm_obj.keyframe_insert("scale", frame=frame)
            sm_obj.keyframe_insert("location", frame=frame)
            sp_s = max(0.25, e["spark_dist"] / max(0.25, env["spark_dist"]))
            sp_obj.scale = Vector((sp_s, sp_s, sp_s))
            sp_obj.keyframe_insert("scale", frame=frame)
            ring_obj.scale = Vector((e["ring_scale"], e["ring_scale"], 1.0))
            ring_obj.keyframe_insert("scale", frame=frame)

            for m in fb_mats:
                emb = m.node_tree.nodes.get(_EMISSION_BASE_NODE_NAME)
                if emb is not None:
                    emb.outputs[0].default_value = 16.0 * e["fireball_strength"]
                    emb.outputs[0].keyframe_insert("default_value", frame=frame)
            for m, mult in ((core_mat, 22.0), (glow_mat, 8.5)):
                emb = m.node_tree.nodes.get(_EMISSION_BASE_NODE_NAME)
                if emb is not None:
                    emb.outputs[0].default_value = mult * e["flash_strength"]
                    emb.outputs[0].keyframe_insert("default_value", frame=frame)
            emb_sp = spark_mat.node_tree.nodes.get(_EMISSION_BASE_NODE_NAME)
            if emb_sp is not None:
                emb_sp.outputs[0].default_value = 18.0 * e["spark_strength"]
                emb_sp.outputs[0].keyframe_insert("default_value", frame=frame)
            for m in sm_mats:
                op = m.node_tree.nodes.get(_OPACITY_NODE_NAME)
                if op is not None:
                    op.outputs[0].default_value = max(0.0, min(0.92, 0.68 * e["smoke_opacity"]))
                    op.outputs[0].keyframe_insert("default_value", frame=frame)
            op_r = ring_mat.node_tree.nodes.get(_OPACITY_NODE_NAME)
            if op_r is not None:
                op_r.outputs[0].default_value = 0.65 * e["ring_opacity"]
                op_r.outputs[0].keyframe_insert("default_value", frame=frame)
            if light_obj is not None:
                light_obj.data.energy = max(0.0, base_light_power * e["light_strength"])
                light_obj.data.keyframe_insert("energy", frame=frame)

        for obj in (fb_obj, core_obj, sm_obj, sp_obj, ring_obj):
            _tag_action(obj, WORLD_FX_OWNER_PROP, owner)
        for m in (*fb_mats, core_mat, glow_mat, spark_mat, *sm_mats, ring_mat):
            if m.node_tree is not None:
                _tag_action(m.node_tree, WORLD_FX_OWNER_PROP, owner)
        if light_obj is not None:
            _tag_action(light_obj.data, WORLD_FX_OWNER_PROP, owner)


def _build_flashbang(
    context: bpy.types.Context,
    sess: Session | None,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    state: wf_core.UtilityFxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
) -> None:
    _ensure_cycles_transparent_bounces(context.scene, 24)
    radius = state.radius
    fps = _scene_fps(context.scene)
    env = wf_core.flashbang_envelopes(state.phase if state.mode == wf_core.MODE_FREEZE else 0.14)

    img_f1 = _load_vfx_image(sess, wf_core.TEX_FLARE_001, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    img_f4 = _load_vfx_image(sess, wf_core.TEX_FLARE_004, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    img_gl = _load_vfx_image(sess, wf_core.TEX_GLOW_04, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)
    img_sm = _load_vfx_image(sess, wf_core.TEX_SMOKE, WORLD_FX_OWNER_PROP, owner, image_cache, frame=0)

    # Pure blinding white-cyan desaturated starbursts.
    mat_f1 = _make_additive_material(
        f"{root.name} Flare 001",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_f1,
        (0.92, 0.98, 1.0),
        34.0 * env["star_strength"],
        intensity=state.intensity,
        desaturate=True,
        radial_mask=True,
    )
    mat_f4 = _make_additive_material(
        f"{root.name} Flare 004",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_f4,
        (0.76, 0.94, 1.0),
        28.0 * env["star_strength"],
        intensity=state.intensity,
        desaturate=True,
        radial_mask=True,
    )
    mat_gl = _make_additive_material(
        f"{root.name} Glow Halo",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_gl,
        (0.70, 0.92, 1.0),
        6.2 * env["core_strength"],
        intensity=state.intensity,
        alpha_power=2.5,
        desaturate=True,
    )

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    ctr = Vector((0.0, 0.0, 1.0))

    # Multi-angle crossed starbursts (orthogonal + 45-deg rotated) so flash dazzles from every camera angle.
    _append_3axis_puff(verts, faces, uvs, mat_indices, ctr, radius * 0.95, 0.0, 0.0, 0, planes=3)
    _append_3axis_puff(verts, faces, uvs, mat_indices, ctr, radius * 0.85, math.pi * 0.25, math.pi * 0.25, 1, planes=3)
    _append_3axis_puff(verts, faces, uvs, mat_indices, ctr, radius * 1.25, 0.3, 0.2, 2, planes=3)

    star_mesh = _finalize_mesh(f"{root.name} Starburst", WORLD_FX_OWNER_PROP, owner, verts, faces, uvs, mat_indices, [mat_f1, mat_f4, mat_gl])
    star_obj = bpy.data.objects.new(_unique_name(f"{root.name} Starburst", bpy.data.objects), star_mesh)
    _link_utility_child(star_obj, col, root, owner, "flash_starburst", shadow=False)

    # Faint smoke halo ring around detonation point.
    halo_mat = _make_lit_smoke_material(
        f"{root.name} Smoke Halo Mat",
        WORLD_FX_OWNER_PROP,
        owner,
        WORLD_FX_ROLE,
        img_sm,
        (0.84, 0.88, 0.92),
        0.22 * env["halo_opacity"],
        density_mult=state.density,
        driver="density",
        self_lit=0.14,
        radial_mask=True,
    )
    h_verts: list[tuple[float, float, float]] = []
    h_faces: list[tuple[int, int, int, int]] = []
    h_uvs: list[tuple[float, float]] = []
    h_mids: list[int] = []
    for i in range(6):
        ang = i * (math.tau / 6.0)
        p = ctr + Vector((math.cos(ang) * radius * 0.42, math.sin(ang) * radius * 0.42, 0.0))
        _append_3axis_puff(h_verts, h_faces, h_uvs, h_mids, p, radius * 0.38, ang, 0.4 * i, 0, planes=2)
    halo_mesh = _finalize_mesh(f"{root.name} Smoke Halo", WORLD_FX_OWNER_PROP, owner, h_verts, h_faces, h_uvs, h_mids, [halo_mat])
    halo_obj = bpy.data.objects.new(_unique_name(f"{root.name} Smoke Halo", bpy.data.objects), halo_mesh)
    _link_utility_child(halo_obj, col, root, owner, "flash_halo", shadow=False)

    # Ultra-intense cool-white POINT light.
    light_obj = None
    base_light_power = 2600.0 * state.intensity
    if state.light_on:
        ldata = bpy.data.lights.new(_unique_name(f"{root.name} Flash Light", bpy.data.lights), type="POINT")
        ldata[WORLD_FX_OWNER_PROP] = owner
        ldata["cs2rig_base_energy"] = float(2600.0 * env["light_strength"])
        ldata["cs2rig_base_radius"] = 0.25
        ldata.energy = base_light_power * env["light_strength"]
        ldata.color = (0.88, 0.96, 1.0)
        ldata.shadow_soft_size = 0.25 * state.scale
        ldata.use_shadow = True
        light_obj = bpy.data.objects.new(_unique_name(f"{root.name} Flash Light", bpy.data.objects), ldata)
        light_obj.location = ctr
        _link_utility_child(light_obj, col, root, owner, "flash_light", shadow=True)

    if state.mode == wf_core.MODE_FREEZE:
        star_obj.scale = Vector((env["scale"], env["scale"], env["scale"]))
        halo_obj.scale = Vector((env["halo_scale"], env["halo_scale"], env["halo_scale"]))
    else:
        start_f = max(1, int(state.start_frame))
        dur_f = max(10, int(round(wf_core.UTILITY_SPECS["flashbang"].duration_s * fps)))
        for obj in (star_obj, halo_obj):
            obj.hide_viewport = True
            obj.hide_render = True
            obj.keyframe_insert("hide_viewport", frame=start_f - 1)
            obj.keyframe_insert("hide_render", frame=start_f - 1)
            obj.hide_viewport = False
            obj.hide_render = False
            obj.keyframe_insert("hide_viewport", frame=start_f)
            obj.keyframe_insert("hide_render", frame=start_f)
            obj.hide_viewport = True
            obj.hide_render = True
            obj.keyframe_insert("hide_viewport", frame=start_f + dur_f + 1)
            obj.keyframe_insert("hide_render", frame=start_f + dur_f + 1)
            _set_constant_interpolation(obj, {"hide_viewport", "hide_render"})

        steps = 8
        for i in range(steps + 1):
            p = i / float(steps)
            frame = start_f + int(round(p * dur_f))
            e = wf_core.flashbang_envelopes(p)
            star_obj.scale = Vector((e["scale"], e["scale"], e["scale"]))
            star_obj.keyframe_insert("scale", frame=frame)
            halo_obj.scale = Vector((e["halo_scale"], e["halo_scale"], e["halo_scale"]))
            halo_obj.keyframe_insert("scale", frame=frame)
            for m, mult, k in ((mat_f1, 28.0, "star_strength"), (mat_f4, 24.0, "star_strength"), (mat_gl, 10.5, "core_strength")):
                emb = m.node_tree.nodes.get(_EMISSION_BASE_NODE_NAME)
                if emb is not None:
                    emb.outputs[0].default_value = mult * e[k]
                    emb.outputs[0].keyframe_insert("default_value", frame=frame)
            op = halo_mat.node_tree.nodes.get(_OPACITY_NODE_NAME)
            if op is not None:
                op.outputs[0].default_value = 0.22 * e["halo_opacity"]
                op.outputs[0].keyframe_insert("default_value", frame=frame)
            if light_obj is not None:
                light_obj.data.energy = max(0.0, base_light_power * e["light_strength"])
                light_obj.data.keyframe_insert("energy", frame=frame)

        _tag_action(star_obj, WORLD_FX_OWNER_PROP, owner)
        _tag_action(halo_obj, WORLD_FX_OWNER_PROP, owner)
        for m in (mat_f1, mat_f4, mat_gl, halo_mat):
            if m.node_tree is not None:
                _tag_action(m.node_tree, WORLD_FX_OWNER_PROP, owner)
        if light_obj is not None:
            _tag_action(light_obj.data, WORLD_FX_OWNER_PROP, owner)


# ---------------------------------------------------------------------------
# Public Utility FX API
# ---------------------------------------------------------------------------


def _cleanup_utility_children(owner: str, *, keep_root: bpy.types.Object | None = None, keep_col: bpy.types.Collection | None = None) -> bool:
    objects = [
        obj
        for obj in bpy.data.objects
        if obj is not keep_root and obj.get(targets.ROLE_PROP) == WORLD_FX_ROLE and obj.get(WORLD_FX_OWNER_PROP) == owner
    ]
    cols = {
        col
        for col in bpy.data.collections
        if col is not keep_col and col.get(WORLD_FX_OWNER_PROP) == owner
    }
    had_any = bool(objects or cols)

    direct_meshes: set[bpy.types.Mesh] = set()
    direct_lights: set[bpy.types.Light] = set()
    direct_mats: set[bpy.types.Material] = set()
    direct_imgs: set[bpy.types.Image] = set()
    direct_actions: set[bpy.types.Action] = set()
    direct_groups: set[bpy.types.NodeTree] = set()

    for obj in objects:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            direct_actions.add(obj.animation_data.action)
        for mod in getattr(obj, "modifiers", ()):
            if mod.type == "NODES" and mod.node_group is not None:
                direct_groups.add(mod.node_group)
        data = obj.data
        if isinstance(data, bpy.types.Mesh):
            direct_meshes.add(data)
            for mat in data.materials:
                if mat is None:
                    continue
                direct_mats.add(mat)
                if mat.node_tree is not None:
                    if mat.node_tree.animation_data is not None and mat.node_tree.animation_data.action is not None:
                        direct_actions.add(mat.node_tree.animation_data.action)
                    for node in mat.node_tree.nodes:
                        if node.type == "TEX_IMAGE" and node.image is not None:
                            direct_imgs.add(node.image)
        elif isinstance(data, bpy.types.Light):
            direct_lights.add(data)
            if data.animation_data is not None and data.animation_data.action is not None:
                direct_actions.add(data.animation_data.action)

    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)

    scene_roots = {sc.collection for sc in bpy.data.scenes}
    for col in cols:
        if col not in scene_roots and not col.objects and not col.children:
            try:
                bpy.data.collections.remove(col)
            except ReferenceError:
                pass

    for mesh in list(direct_meshes | {m for m in bpy.data.meshes if m.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except ReferenceError:
            pass
    for light in list(direct_lights | {l for l in bpy.data.lights if l.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if light.users == 0:
                bpy.data.lights.remove(light)
        except ReferenceError:
            pass
    for mat in list(direct_mats | {m for m in bpy.data.materials if m.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if mat.users == 0:
                bpy.data.materials.remove(mat)
        except ReferenceError:
            pass
    for img in list(direct_imgs | {i for i in bpy.data.images if i.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if img.users == 0:
                bpy.data.images.remove(img)
        except ReferenceError:
            pass
    for ng in list(direct_groups | {g for g in bpy.data.node_groups if g.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        except ReferenceError:
            pass
    for act in list(direct_actions | {a for a in bpy.data.actions if a.get(WORLD_FX_OWNER_PROP) == owner}):
        try:
            if act.users == 0:
                bpy.data.actions.remove(act)
        except ReferenceError:
            pass

    return had_any


def _can_fast_update_utility(
    old_state: wf_core.UtilityFxState | None,
    new_state: wf_core.UtilityFxState,
    root: bpy.types.Object,
    owner: str,
) -> bool:
    """True when Utility FX `intensity`, `density`, `scale`, or `team_tint` can update live with 0 rebuild."""
    if old_state is None or _utility_child_count(root, owner) == 0:
        return False
    if (
        old_state.fx_type != new_state.fx_type
        or old_state.mode != new_state.mode
        or old_state.smoke_style != new_state.smoke_style
        or old_state.seed != new_state.seed
        or old_state.start_frame != new_state.start_frame
        or old_state.dissipate != new_state.dissipate
        or old_state.light_on != new_state.light_on
        or abs(old_state.radius - new_state.radius) > 1e-6
    ):
        return False
    if new_state.mode == wf_core.MODE_FREEZE and abs(old_state.phase - new_state.phase) > 1e-6:
        return False
    if (
        new_state.mode == wf_core.MODE_ANIMATED
        and new_state.light_on
        and abs(old_state.intensity - new_state.intensity) > 1e-6
        and old_state.intensity <= 1e-6
    ):
        return False
    return True


def _fast_update_utility(
    old_state: wf_core.UtilityFxState,
    new_state: wf_core.UtilityFxState,
    root: bpy.types.Object,
    owner: str,
    location: tuple[float, float, float] | Vector | None,
    frame_current: float = 1.0,
) -> None:
    """In-place live update of Utility FX intensity, density, scale, and smoke tint with 0 rebuild."""
    if location is not None:
        root.location = Vector(location)
    root.scale = Vector((new_state.scale, new_state.scale, new_state.scale))

    new_int = max(0.0, float(new_state.intensity))
    new_dens = max(0.0, float(new_state.density))
    int_changed = abs(old_state.intensity - new_int) > 1e-6
    dens_changed = abs(old_state.density - new_dens) > 1e-6
    scale_changed = abs(old_state.scale - new_state.scale) > 1e-6
    tint_changed = old_state.team_tint != new_state.team_tint
    tint_rgb = wf_core.smoke_tint_rgb(new_state.team_tint)
    int_ratio = (new_int / old_state.intensity) if old_state.intensity > 1e-6 else 1.0

    seen_mats: set[bpy.types.Material] = set()
    for child in root.children_recursive:
        if child.get(targets.ROLE_PROP) != WORLD_FX_ROLE or child.get(WORLD_FX_OWNER_PROP) != owner:
            continue
        data = child.data
        if isinstance(data, bpy.types.Mesh):
            for mat in data.materials:
                if mat is None or mat in seen_mats or mat.node_tree is None:
                    continue
                seen_mats.add(mat)
                driver = mat.get("cs2rig_wfx_driver")
                mult = mat.node_tree.nodes.get(_INTENSITY_MULT_NODE_NAME)
                if mult is not None:
                    if driver == "intensity" and int_changed:
                        mult.inputs[1].default_value = new_int
                    elif driver == "density" and dens_changed:
                        mult.inputs[1].default_value = new_dens
                if tint_changed and mat.get("cs2rig_wfx_tintable"):
                    tint_node = mat.node_tree.nodes.get(_TINT_NODE_NAME)
                    if tint_node is not None:
                        tint_node.outputs[0].default_value = (tint_rgb[0], tint_rgb[1], tint_rgb[2], 1.0)
        elif isinstance(data, bpy.types.Light):
            if scale_changed:
                base_r = data.get("cs2rig_base_radius")
                if base_r is not None:
                    min_r = float(data.get("cs2rig_min_radius", 0.01))
                    data.shadow_soft_size = max(min_r, float(base_r) * new_state.scale)
            if int_changed:
                if new_state.mode == wf_core.MODE_FREEZE:
                    base_e = data.get("cs2rig_base_energy")
                    if base_e is not None:
                        data.energy = max(0.0, float(base_e) * new_int)
                else:
                    anim = data.animation_data
                    action = anim.action if anim is not None else None
                    if action is not None:
                        for fc in _iter_action_fcurves(action):
                            if fc.data_path == "energy":
                                for kp in fc.keyframe_points:
                                    kp.co.y *= int_ratio
                                    kp.handle_left.y *= int_ratio
                                    kp.handle_right.y *= int_ratio
                                fc.update()
                                data.energy = max(0.0, float(fc.evaluate(frame_current)))
                        data.update_tag()
                    else:
                        base_e = data.get("cs2rig_base_energy")
                        if base_e is not None:
                            data.energy = max(0.0, float(base_e) * new_int)


def spawn_utility_fx(
    context: bpy.types.Context,
    sess: Session | None,
    state: wf_core.UtilityFxState,
    *,
    location: tuple[float, float, float] | Vector | None = None,
    root: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Spawn a new Utility FX (or update/rebuild `root` in-place) with full Cycles + EEVEE parity.

    Never changes the active object or mode (safe in POSE / EDIT / OBJECT mode).
    """
    persisted = wf_core.UtilityFxState.from_json(state.to_json())
    spec = wf_core.UTILITY_SPECS[persisted.fx_type]

    if root is not None:
        owner = _resolve_utility_owner(root)
        old_state = utility_fx_state(root)
        if _can_fast_update_utility(old_state, persisted, root, owner):
            _fast_update_utility(old_state, persisted, root, owner, location, frame_current=float(context.scene.frame_current))
            root[WORLD_FX_STATE_PROP] = persisted.to_json()
            return root
        col = next((c for c in bpy.data.collections if c.get(WORLD_FX_OWNER_PROP) == owner), None)
        if col is None:
            col = bpy.data.collections.new(_unique_name(f"{spec.label} FX", bpy.data.collections))
            col[WORLD_FX_OWNER_PROP] = owner
            col[targets.ROLE_PROP] = WORLD_FX_ROLE
            context.scene.collection.children.link(col)
            if root.name not in col.objects:
                col.objects.link(root)
        _cleanup_utility_children(owner, keep_root=root, keep_col=col)
        if location is not None:
            root.location = Vector(location)
        root.scale = Vector((persisted.scale, persisted.scale, persisted.scale))
    else:
        owner = uuid.uuid4().hex
        col = bpy.data.collections.new(_unique_name(f"{spec.label} FX", bpy.data.collections))
        col[WORLD_FX_OWNER_PROP] = owner
        col[targets.ROLE_PROP] = WORLD_FX_ROLE
        context.scene.collection.children.link(col)

        root = bpy.data.objects.new(_unique_name(f"{spec.label} FX", bpy.data.objects), None)
        root.empty_display_type = "PLAIN_AXES"
        root.empty_display_size = 0.45
        root.location = Vector(location) if location is not None else context.scene.cursor.location.copy()
        root.scale = Vector((persisted.scale, persisted.scale, persisted.scale))
        root[targets.ROLE_PROP] = WORLD_FX_ROLE
        root[WORLD_FX_OWNER_PROP] = owner
        root[WORLD_FX_PART_PROP] = "root"
        col.objects.link(root)

    root[WORLD_FX_STATE_PROP] = persisted.to_json()
    image_cache: dict[tuple[str, int], bpy.types.Image] = {}

    if persisted.fx_type == "smoke_grenade":
        _build_smoke_grenade(context, sess, col, root, persisted, owner, image_cache)
    elif persisted.fx_type == "molotov":
        _build_fire_carpet(context, sess, col, root, persisted, owner, image_cache, is_incendiary=False)
    elif persisted.fx_type == "incendiary":
        _build_fire_carpet(context, sess, col, root, persisted, owner, image_cache, is_incendiary=True)
    elif persisted.fx_type == "he_explosion":
        _build_he_explosion(context, sess, col, root, persisted, owner, image_cache)
    elif persisted.fx_type == "flashbang":
        _build_flashbang(context, sess, col, root, persisted, owner, image_cache)

    vfx_pool.sync_vfx_asset_library(sess)
    return root


def update_utility_fx(
    context: bpy.types.Context,
    sess: Session | None,
    target: bpy.types.Object,
    state: wf_core.UtilityFxState,
) -> bpy.types.Object:
    """Update or rebuild an existing Utility FX root in-place with updated `state`."""
    root = utility_fx_root(target)
    if root is None:
        raise RuntimeError("Select a CS2 Utility FX object first.")
    return spawn_utility_fx(context, sess, state, root=root)


def remove_utility_fx(target: bpy.types.Object | None) -> bool:
    """Remove a Utility FX root and all owned datablocks with 0 orphans (Shift+D safe)."""
    root = utility_fx_root(target)
    if root is None:
        return False
    owner = _resolve_utility_owner(root)
    had_children = _cleanup_utility_children(owner, keep_root=None, keep_col=None)
    # Remove root itself if still present.
    try:
        if root.name in bpy.data.objects:
            bpy.data.objects.remove(root, do_unlink=True)
    except ReferenceError:
        pass
    # Final sweep on any remaining 0-user datablocks tagged with owner.
    _cleanup_utility_children(owner, keep_root=None, keep_col=None)
    vfx_pool.purge_unused_pool_datablocks()
    return True or had_children


# ---------------------------------------------------------------------------
# Weather System: Shaders, Instance Meshes & Pure Blender 5.3 Geometry Nodes
# ---------------------------------------------------------------------------


def _make_rain_material(name: str, owner: str, color_rgb: tuple[float, float, float], intensity: float) -> bpy.types.Material:
    """Translucent glossy/Fresnel water-streak shader catching lights in BOTH Cycles & EEVEE."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WEATHER_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WEATHER_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-860, 120)
    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-660, 120)
    tree.links.new(coord.outputs["UV"], sep.inputs["Vector"])

    # Taper streak opacity smoothly along V (brighter droplet head, fading tail).
    v_fade = tree.nodes.new("ShaderNodeMapRange")
    v_fade.interpolation_type = "SMOOTHSTEP"
    v_fade.clamp = True
    v_fade.inputs["From Min"].default_value = 0.0
    v_fade.inputs["From Max"].default_value = 0.85
    v_fade.inputs["To Min"].default_value = 0.04
    v_fade.inputs["To Max"].default_value = 0.56
    v_fade.location = (-440, 160)
    tree.links.new(sep.outputs["Y"], v_fade.inputs["Value"])

    # Soft horizontal edges across U so streaks are crisp needles, never harsh ribbons.
    u_center = tree.nodes.new("ShaderNodeMath")
    u_center.operation = "SUBTRACT"
    u_center.inputs[1].default_value = 0.5
    u_center.location = (-440, -60)
    tree.links.new(sep.outputs["X"], u_center.inputs[0])

    u_abs = tree.nodes.new("ShaderNodeMath")
    u_abs.operation = "ABSOLUTE"
    u_abs.location = (-260, -60)
    tree.links.new(u_center.outputs["Value"], u_abs.inputs[0])

    u_mask = tree.nodes.new("ShaderNodeMapRange")
    u_mask.interpolation_type = "SMOOTHSTEP"
    u_mask.clamp = True
    u_mask.inputs["From Min"].default_value = 0.0
    u_mask.inputs["From Max"].default_value = 0.5
    u_mask.inputs["To Min"].default_value = 1.0
    u_mask.inputs["To Max"].default_value = 0.0
    u_mask.location = (-80, -60)
    tree.links.new(u_abs.outputs["Value"], u_mask.inputs["Value"])

    fac_mul = tree.nodes.new("ShaderNodeMath")
    fac_mul.operation = "MULTIPLY"
    fac_mul.use_clamp = True
    fac_mul.location = (120, 40)
    tree.links.new(v_fade.outputs["Result"], fac_mul.inputs[0])
    tree.links.new(u_mask.outputs["Result"], fac_mul.inputs[1])

    # Glossy + subtle self-lit rim glint so raindrops read crisply even in moody dark scenes.
    col_node = tree.nodes.new("ShaderNodeRGB")
    col_node.name = _WEATHER_COLOR_NODE
    col_node.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    col_node.location = (-20, 320)

    em_node = tree.nodes.new("ShaderNodeValue")
    em_node.name = _WEATHER_EMISSION_NODE
    em_node.outputs[0].default_value = 0.48 * max(0.3, float(intensity))
    em_node.location = (-20, 140)

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.08
    tree.links.new(col_node.outputs[0], bsdf.inputs["Base Color"])
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.95
    if "Emission Strength" in bsdf.inputs:
        tree.links.new(col_node.outputs[0], bsdf.inputs["Emission Color"])
        tree.links.new(em_node.outputs[0], bsdf.inputs["Emission Strength"])
    bsdf.location = (220, 260)

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (220, 420)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (520, 260)
    tree.links.new(fac_mul.outputs["Value"], mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (520, 460)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (740, 280)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (940, 280)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_splash_material(name: str, owner: str, color_rgb: tuple[float, float, float]) -> bpy.types.Material:
    """Translucent expanding ground splash ring material for Rain / Heavy Storm."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WEATHER_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WEATHER_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-860, 100)
    sub = tree.nodes.new("ShaderNodeVectorMath")
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (0.5, 0.5, 0.0)
    sub.location = (-660, 100)
    tree.links.new(coord.outputs["UV"], sub.inputs[0])

    rad = tree.nodes.new("ShaderNodeVectorMath")
    rad.operation = "LENGTH"
    rad.location = (-480, 100)
    tree.links.new(sub.outputs["Vector"], rad.inputs[0])

    rin = tree.nodes.new("ShaderNodeMapRange")
    rin.interpolation_type = "SMOOTHSTEP"
    rin.clamp = True
    rin.inputs["From Min"].default_value = 0.24
    rin.inputs["From Max"].default_value = 0.36
    rin.location = (-280, 180)
    tree.links.new(rad.outputs["Value"], rin.inputs["Value"])

    rout = tree.nodes.new("ShaderNodeMapRange")
    rout.interpolation_type = "SMOOTHSTEP"
    rout.clamp = True
    rout.inputs["From Min"].default_value = 0.49
    rout.inputs["From Max"].default_value = 0.38
    rout.location = (-280, -40)
    tree.links.new(rad.outputs["Value"], rout.inputs["Value"])

    ring = tree.nodes.new("ShaderNodeMath")
    ring.operation = "MULTIPLY"
    ring.location = (-60, 60)
    tree.links.new(rin.outputs["Result"], ring.inputs[0])
    tree.links.new(rout.outputs["Result"], ring.inputs[1])

    atten = tree.nodes.new("ShaderNodeMath")
    atten.operation = "MULTIPLY"
    atten.inputs[1].default_value = 0.45
    atten.location = (120, 60)
    tree.links.new(ring.outputs["Value"], atten.inputs[0])

    col_node = tree.nodes.new("ShaderNodeRGB")
    col_node.name = _WEATHER_COLOR_NODE
    col_node.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    col_node.location = (-20, 320)

    em_node = tree.nodes.new("ShaderNodeValue")
    em_node.name = _WEATHER_EMISSION_NODE
    em_node.outputs[0].default_value = 0.35
    em_node.location = (-20, 140)

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.12
    tree.links.new(col_node.outputs[0], bsdf.inputs["Base Color"])
    if "Emission Strength" in bsdf.inputs:
        tree.links.new(col_node.outputs[0], bsdf.inputs["Emission Color"])
        tree.links.new(em_node.outputs[0], bsdf.inputs["Emission Strength"])
    bsdf.location = (220, 260)

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (220, 420)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (520, 260)
    tree.links.new(atten.outputs["Value"], mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (520, 460)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (740, 280)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (940, 280)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_snow_material(name: str, owner: str, color_rgb: tuple[float, float, float]) -> bpy.types.Material:
    """Soft lit 3D snowflake shader (Cycles + EEVEE parity, shadow-ray gated, UV-free)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WEATHER_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WEATHER_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    lw = tree.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.45
    lw.location = (-520, -40)

    soft = tree.nodes.new("ShaderNodeMapRange")
    soft.interpolation_type = "SMOOTHSTEP"
    soft.clamp = True
    soft.inputs["From Min"].default_value = 0.0
    soft.inputs["From Max"].default_value = 0.85
    soft.inputs["To Min"].default_value = 0.92
    soft.inputs["To Max"].default_value = 0.08
    soft.location = (-280, -40)
    tree.links.new(lw.outputs["Facing"], soft.inputs["Value"])

    col_node = tree.nodes.new("ShaderNodeRGB")
    col_node.name = _WEATHER_COLOR_NODE
    col_node.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    col_node.location = (-100, 300)

    em_node = tree.nodes.new("ShaderNodeValue")
    em_node.name = _WEATHER_EMISSION_NODE
    em_node.outputs[0].default_value = 0.42
    em_node.location = (-100, 120)

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.82
    tree.links.new(col_node.outputs[0], bsdf.inputs["Base Color"])
    if "Emission Strength" in bsdf.inputs:
        tree.links.new(col_node.outputs[0], bsdf.inputs["Emission Color"])
        tree.links.new(em_node.outputs[0], bsdf.inputs["Emission Strength"])
    bsdf.location = (120, 220)

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (120, 380)

    mix_sh = tree.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (440, 240)
    tree.links.new(soft.outputs["Result"], mix_sh.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (440, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (660, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(mix_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (860, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_ember_material(name: str, owner: str, color_rgb: tuple[float, float, float], intensity: float) -> bpy.types.Material:
    """Glowing orange-gold 3D drifting battle ember shader (Cycles + EEVEE parity, UV-free)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WEATHER_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WEATHER_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"

    tree = mat.node_tree
    tree.nodes.clear()

    col_node = tree.nodes.new("ShaderNodeRGB")
    col_node.name = _WEATHER_COLOR_NODE
    col_node.outputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    col_node.location = (-60, 240)

    em_val = tree.nodes.new("ShaderNodeValue")
    em_val.name = _WEATHER_EMISSION_NODE
    em_val.outputs[0].default_value = 14.0 * max(0.2, float(intensity))
    em_val.location = (-60, 60)

    em = tree.nodes.new("ShaderNodeEmission")
    em.location = (180, 180)
    tree.links.new(col_node.outputs[0], em.inputs["Color"])
    tree.links.new(em_val.outputs[0], em.inputs["Strength"])

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (180, 340)

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (380, 420)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (560, 240)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(em.outputs["Emission"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (760, 240)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_fog_volume_material(
    name: str,
    owner: str,
    state: wf_core.WeatherState,
) -> bpy.types.Material:
    """Bounded atmospheric Principled Volume fog/haze with soft 6-face edge fade and 3D noise wisps."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[WEATHER_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = WEATHER_ROLE
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-1300, 120)

    # Generated coords run 0..1 on all 3 axes of the bounding box -> soft edge fade so box edges never show.
    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-1080, 240)
    tree.links.new(coord.outputs["Generated"], sep.inputs["Vector"])

    axis_fades = []
    for idx, ch in enumerate(("X", "Y", "Z")):
        y_off = 320 - idx * 240
        f_lo = tree.nodes.new("ShaderNodeMapRange")
        f_lo.interpolation_type = "SMOOTHSTEP"
        f_lo.clamp = True
        f_lo.inputs["From Min"].default_value = 0.0
        f_lo.inputs["From Max"].default_value = 0.18 if ch != "Z" else 0.06
        f_lo.location = (-860, y_off)
        tree.links.new(sep.outputs[ch], f_lo.inputs["Value"])

        f_hi = tree.nodes.new("ShaderNodeMapRange")
        f_hi.interpolation_type = "SMOOTHSTEP"
        f_hi.clamp = True
        f_hi.inputs["From Min"].default_value = 1.0
        f_hi.inputs["From Max"].default_value = 0.80 if ch != "Z" else 0.55
        f_hi.location = (-860, y_off - 110)
        tree.links.new(sep.outputs[ch], f_hi.inputs["Value"])

        mul = tree.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        mul.location = (-640, y_off - 50)
        tree.links.new(f_lo.outputs["Result"], mul.inputs[0])
        tree.links.new(f_hi.outputs["Result"], mul.inputs[1])
        axis_fades.append(mul.outputs["Value"])

    m_xy = tree.nodes.new("ShaderNodeMath")
    m_xy.operation = "MULTIPLY"
    m_xy.location = (-440, 200)
    tree.links.new(axis_fades[0], m_xy.inputs[0])
    tree.links.new(axis_fades[1], m_xy.inputs[1])

    box_fade = tree.nodes.new("ShaderNodeMath")
    box_fade.operation = "MULTIPLY"
    box_fade.location = (-260, 120)
    tree.links.new(m_xy.outputs["Value"], box_fade.inputs[0])
    tree.links.new(axis_fades[2], box_fade.inputs[1])

    # Gentle 3D noise haze wisps scaled by (bounds_radius, bounds_radius, bounds_height) for unit-box parity.
    fog_r = tree.nodes.new("ShaderNodeValue")
    fog_r.name = _FOG_RADIUS_NODE
    fog_r.outputs[0].default_value = float(state.bounds_radius)
    fog_r.location = (-1240, -340)

    fog_h = tree.nodes.new("ShaderNodeValue")
    fog_h.name = _FOG_HEIGHT_NODE
    fog_h.outputs[0].default_value = float(state.bounds_height)
    fog_h.location = (-1240, -480)

    fog_scale_vec = tree.nodes.new("ShaderNodeCombineXYZ")
    fog_scale_vec.location = (-1040, -400)
    tree.links.new(fog_r.outputs[0], fog_scale_vec.inputs["X"])
    tree.links.new(fog_r.outputs[0], fog_scale_vec.inputs["Y"])
    tree.links.new(fog_h.outputs[0], fog_scale_vec.inputs["Z"])

    world_obj_coord = tree.nodes.new("ShaderNodeVectorMath")
    world_obj_coord.operation = "MULTIPLY"
    world_obj_coord.location = (-840, -340)
    tree.links.new(coord.outputs["Object"], world_obj_coord.inputs[0])
    tree.links.new(fog_scale_vec.outputs["Vector"], world_obj_coord.inputs[1])

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "3D"
    noise.inputs["Scale"].default_value = 0.22
    noise.inputs["Detail"].default_value = 4.0
    noise.inputs["Roughness"].default_value = 0.58
    noise.location = (-640, -340)
    tree.links.new(world_obj_coord.outputs["Vector"], noise.inputs["Vector"])

    n_map = tree.nodes.new("ShaderNodeMapRange")
    n_map.clamp = True
    n_map.inputs["From Min"].default_value = 0.28
    n_map.inputs["From Max"].default_value = 0.78
    n_map.inputs["To Min"].default_value = 0.45
    n_map.inputs["To Max"].default_value = 1.25
    n_map.location = (-420, -340)
    tree.links.new(noise.outputs["Fac"], n_map.inputs["Value"])

    n_fade = tree.nodes.new("ShaderNodeMath")
    n_fade.operation = "MULTIPLY"
    n_fade.location = (-60, 40)
    tree.links.new(box_fade.outputs["Value"], n_fade.inputs[0])
    tree.links.new(n_map.outputs["Result"], n_fade.inputs[1])

    fog_dens = tree.nodes.new("ShaderNodeValue")
    fog_dens.name = _FOG_DENSITY_NODE
    fog_dens.outputs[0].default_value = max(0.001, 0.042 * state.density * state.intensity)
    fog_dens.location = (-60, -140)

    dens_scale = tree.nodes.new("ShaderNodeMath")
    dens_scale.operation = "MULTIPLY"
    dens_scale.location = (140, 40)
    tree.links.new(n_fade.outputs["Value"], dens_scale.inputs[0])
    tree.links.new(fog_dens.outputs[0], dens_scale.inputs[1])

    fog_col = tree.nodes.new("ShaderNodeRGB")
    fog_col.name = _FOG_COLOR_NODE
    fog_col.outputs[0].default_value = (float(state.color[0]), float(state.color[1]), float(state.color[2]), 1.0)
    fog_col.location = (140, 260)

    fog_aniso = tree.nodes.new("ShaderNodeValue")
    fog_aniso.name = _FOG_ANISO_NODE
    fog_aniso.outputs[0].default_value = float(state.anisotropy)
    fog_aniso.location = (140, -140)

    vol = tree.nodes.new("ShaderNodeVolumePrincipled")
    if "Emission Strength" in vol.inputs:
        vol.inputs["Emission Strength"].default_value = 0.0
    vol.location = (380, 100)
    tree.links.new(fog_col.outputs[0], vol.inputs["Color"])
    tree.links.new(dens_scale.outputs["Value"], vol.inputs["Density"])
    tree.links.new(fog_aniso.outputs[0], vol.inputs["Anisotropy"])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (660, 100)
    tree.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    return mat


def _build_rain_streak_mesh(owner: str, size_mult: float, material: bpy.types.Material) -> bpy.types.Mesh:
    """Two crossed thin elongated quads forming a 3D raindrop streak visible from every angle."""
    hw = 0.0045 * size_mult
    length = 0.44 * size_mult
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    _append_crossed_ribbon(
        verts,
        faces,
        uvs,
        mat_indices,
        Vector((0.0, 0.0, -length * 0.5)),
        Vector((0.0, 0.0, length * 0.5)),
        hw,
        0,
    )
    return _finalize_mesh("CS2_Rain_Streak_Proto", WEATHER_OWNER_PROP, owner, verts, faces, uvs, mat_indices, [material])


def _build_flake_mesh(name: str, owner: str, radius: float, material: bpy.types.Material) -> bpy.types.Mesh:
    """Low-poly smooth 3D icosahedron flake/ember so particles never show flat edge-on crosses."""
    phi = (1.0 + math.sqrt(5.0)) * 0.5
    raw = [
        (-1, phi, 0), (1, phi, 0), (-1, -phi, 0), (1, -phi, 0),
        (0, -1, phi), (0, 1, phi), (0, -1, -phi), (0, 1, -phi),
        (phi, 0, -1), (phi, 0, 1), (-phi, 0, -1), (-phi, 0, 1),
    ]
    scale = float(radius) / math.sqrt(1.0 + phi * phi)
    verts = [(x * scale, y * scale, z * scale) for x, y, z in raw]
    faces = [
        (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
        (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
        (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
        (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
    ]
    mesh = bpy.data.meshes.new(_unique_name(name, bpy.data.meshes))
    mesh[WEATHER_OWNER_PROP] = owner
    mesh.from_pydata(verts, [], faces)
    for poly in mesh.polygons:
        poly.use_smooth = True
    mesh.materials.append(material)
    mesh.update()
    return mesh


def _set_gn_inputs(mod: bpy.types.Modifier, values: dict[str, object]) -> None:
    """Assign Geometry Nodes modifier inputs by socket name (Blender 5.3 `properties.inputs` + legacy fallback)."""
    ng = getattr(mod, "node_group", None)
    if ng is None:
        return
    props = getattr(mod, "properties", None)
    inps = getattr(props, "inputs", None) if props is not None else None
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", None) == "SOCKET" and item.in_out == "INPUT" and item.name in values:
            val = values[item.name]
            if inps is not None:
                sock = getattr(inps, item.identifier, None)
                if sock is not None and hasattr(sock, "value"):
                    sock.value = val
                    continue
            mod[item.identifier] = val


def _weather_gn_values(spec: wf_core.WeatherSpec, state: wf_core.WeatherState) -> dict[str, object]:
    wind_vx, wind_vy, _ = wf_core.weather_wind_vector(state.wind_angle, state.wind_speed)
    fall_speed = float(spec.default_fall_speed) * (0.75 + 0.25 * float(state.intensity))
    vals: dict[str, object] = {
        "Count": int(wf_core.weather_particle_count(spec, state.density, state.intensity, state.bounds_radius)),
        "Bounds Radius": float(state.bounds_radius),
        "Bounds Height": float(state.bounds_height),
        "Velocity": (float(wind_vx), float(wind_vy), float(-fall_speed)),
        "Particle Scale": float(state.particle_size),
        "Seed": int(state.seed),
        "Freeze Mode": bool(state.freeze_mode),
        "Freeze Time": float(state.phase) * 4.0,
    }
    if spec.kind == "rain":
        rx, ry, rz = wf_core.weather_streak_tilt_euler(wind_vx, wind_vy, fall_speed)
        vals["Tilt Rotation"] = (float(rx), float(ry), float(rz))
    return vals


def _splash_gn_values(state: wf_core.WeatherState) -> dict[str, object]:
    return {
        "Count": int(max(80, min(1400, int(round(360 * state.density * state.intensity))))),
        "Bounds Radius": float(state.bounds_radius),
        "Particle Scale": float(state.particle_size),
        "Seed": int(state.seed),
        "Freeze Mode": bool(state.freeze_mode),
        "Freeze Time": float(state.phase) * 3.0,
    }


def _build_weather_gn_tree(
    name: str,
    owner: str,
    spec: wf_core.WeatherSpec,
    state: wf_core.WeatherState,
    instance_obj: bpy.types.Object,
) -> bpy.types.NodeTree:
    """Build a parameterized Blender 5.3 Geometry Nodes tree with live Group Inputs and wrap-around motion."""
    ng = bpy.data.node_groups.new(_unique_name(name, bpy.data.node_groups), "GeometryNodeTree")
    ng[WEATHER_OWNER_PROP] = owner
    ng[targets.ROLE_PROP] = WEATHER_ROLE

    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Count", in_out="INPUT", socket_type="NodeSocketInt")
    ng.interface.new_socket(name="Bounds Radius", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Bounds Height", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Velocity", in_out="INPUT", socket_type="NodeSocketVector")
    ng.interface.new_socket(name="Particle Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Seed", in_out="INPUT", socket_type="NodeSocketInt")
    ng.interface.new_socket(name="Freeze Mode", in_out="INPUT", socket_type="NodeSocketBool")
    ng.interface.new_socket(name="Freeze Time", in_out="INPUT", socket_type="NodeSocketFloat")
    if spec.kind == "rain":
        ng.interface.new_socket(name="Tilt Rotation", in_out="INPUT", socket_type="NodeSocketVector")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes = ng.nodes
    links = ng.links

    gin = nodes.new("NodeGroupInput")
    gin.location = (-1620, 80)

    out_node = nodes.new("NodeGroupOutput")
    out_node.location = (1380, 120)

    # Derived bounds: -R and 2R.
    neg_r = nodes.new("ShaderNodeMath")
    neg_r.operation = "MULTIPLY"
    neg_r.inputs[1].default_value = -1.0
    neg_r.location = (-1360, 180)
    links.new(gin.outputs["Bounds Radius"], neg_r.inputs[0])

    two_r = nodes.new("ShaderNodeMath")
    two_r.operation = "MULTIPLY"
    two_r.inputs[1].default_value = 2.0
    two_r.location = (-1360, 20)
    links.new(gin.outputs["Bounds Radius"], two_r.inputs[0])

    min_vec = nodes.new("ShaderNodeCombineXYZ")
    min_vec.location = (-1180, 160)
    links.new(neg_r.outputs["Value"], min_vec.inputs["X"])
    links.new(neg_r.outputs["Value"], min_vec.inputs["Y"])

    max_vec = nodes.new("ShaderNodeCombineXYZ")
    max_vec.location = (-1180, 20)
    links.new(gin.outputs["Bounds Radius"], max_vec.inputs["X"])
    links.new(gin.outputs["Bounds Radius"], max_vec.inputs["Y"])
    links.new(gin.outputs["Bounds Height"], max_vec.inputs["Z"])

    seed_pos = nodes.new("ShaderNodeMath")
    seed_pos.operation = "ADD"
    seed_pos.inputs[1].default_value = 17.0
    seed_pos.location = (-1180, -120)
    links.new(gin.outputs["Seed"], seed_pos.inputs[0])

    # 1. Generate N points.
    pts = nodes.new("GeometryNodePoints")
    pts.location = (-1000, 320)
    links.new(gin.outputs["Count"], pts.inputs["Count"])

    # 2. Random base position inside [-R, R] x [-R, R] x [0, H].
    rand_pos = nodes.new("FunctionNodeRandomValue")
    rand_pos.data_type = "FLOAT_VECTOR"
    rand_pos.location = (-1000, 60)
    links.new(min_vec.outputs["Vector"], rand_pos.inputs["Min"])
    links.new(max_vec.outputs["Vector"], rand_pos.inputs["Max"])
    links.new(seed_pos.outputs["Value"], rand_pos.inputs["Seed"])

    # 3. Live Freeze Mode switch between Scene Time (Seconds) and Freeze Time!
    scene_time = nodes.new("GeometryNodeInputSceneTime")
    scene_time.location = (-1220, -300)

    time_sw = nodes.new("GeometryNodeSwitch")
    time_sw.input_type = "FLOAT"
    time_sw.location = (-980, -240)
    links.new(gin.outputs["Freeze Mode"], time_sw.inputs["Switch"])
    links.new(scene_time.outputs["Seconds"], time_sw.inputs["False"])
    links.new(gin.outputs["Freeze Time"], time_sw.inputs["True"])
    time_sock = time_sw.outputs["Output"]

    # 4. Velocity displacement: Velocity * time.
    vel_scale = nodes.new("ShaderNodeVectorMath")
    vel_scale.operation = "SCALE"
    vel_scale.location = (-740, -180)
    links.new(gin.outputs["Velocity"], vel_scale.inputs[0])
    links.new(time_sock, vel_scale.inputs["Scale"])

    raw_pos = nodes.new("ShaderNodeVectorMath")
    raw_pos.operation = "ADD"
    raw_pos.location = (-520, 40)
    links.new(rand_pos.outputs["Value"], raw_pos.inputs[0])
    links.new(vel_scale.outputs["Vector"], raw_pos.inputs[1])
    moved_sock = raw_pos.outputs["Vector"]

    # Optional 3D swirl turbulence for snow and rising embers!
    if spec.kind in ("snow", "embers"):
        swirl_amp = 0.85 if spec.kind == "snow" else 0.55
        if state.weather_type == "blizzard":
            swirl_amp = 1.35
        t_vec = nodes.new("ShaderNodeCombineXYZ")
        t_vec.location = (-740, -400)
        links.new(time_sock, t_vec.inputs["Z"])

        n_coord = nodes.new("ShaderNodeVectorMath")
        n_coord.operation = "ADD"
        n_coord.location = (-520, -340)
        links.new(rand_pos.outputs["Value"], n_coord.inputs[0])
        links.new(t_vec.outputs["Vector"], n_coord.inputs[1])

        turb = nodes.new("ShaderNodeTexNoise")
        turb.noise_dimensions = "3D"
        turb.inputs["Scale"].default_value = 0.28
        turb.inputs["Detail"].default_value = 2.0
        turb.location = (-320, -340)
        links.new(n_coord.outputs["Vector"], turb.inputs["Vector"])

        center_n = nodes.new("ShaderNodeVectorMath")
        center_n.operation = "SUBTRACT"
        center_n.inputs[1].default_value = (0.5, 0.5, 0.5)
        center_n.location = (-120, -340)
        links.new(turb.outputs["Color"], center_n.inputs[0])

        scale_n = nodes.new("ShaderNodeVectorMath")
        scale_n.operation = "SCALE"
        scale_n.inputs["Scale"].default_value = swirl_amp
        scale_n.location = (60, -340)
        links.new(center_n.outputs["Vector"], scale_n.inputs[0])

        add_swirl = nodes.new("ShaderNodeVectorMath")
        add_swirl.operation = "ADD"
        add_swirl.location = (-300, 40)
        links.new(moved_sock, add_swirl.inputs[0])
        links.new(scale_n.outputs["Vector"], add_swirl.inputs[1])
        moved_sock = add_swirl.outputs["Vector"]

    # 5. Seamless FLOORED_MODULO wrap-around in X, Y, Z!
    sep = nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-80, 80)
    links.new(moved_sock, sep.inputs["Vector"])

    # X: FlooredModulo(x + R, 2R) - R
    x_shift = nodes.new("ShaderNodeMath")
    x_shift.operation = "ADD"
    x_shift.location = (120, 260)
    links.new(sep.outputs["X"], x_shift.inputs[0])
    links.new(gin.outputs["Bounds Radius"], x_shift.inputs[1])

    x_mod = nodes.new("ShaderNodeMath")
    x_mod.operation = "FLOORED_MODULO"
    x_mod.location = (300, 260)
    links.new(x_shift.outputs["Value"], x_mod.inputs[0])
    links.new(two_r.outputs["Value"], x_mod.inputs[1])

    x_out = nodes.new("ShaderNodeMath")
    x_out.operation = "SUBTRACT"
    x_out.location = (480, 260)
    links.new(x_mod.outputs["Value"], x_out.inputs[0])
    links.new(gin.outputs["Bounds Radius"], x_out.inputs[1])

    # Y: FlooredModulo(y + R, 2R) - R
    y_shift = nodes.new("ShaderNodeMath")
    y_shift.operation = "ADD"
    y_shift.location = (120, 60)
    links.new(sep.outputs["Y"], y_shift.inputs[0])
    links.new(gin.outputs["Bounds Radius"], y_shift.inputs[1])

    y_mod = nodes.new("ShaderNodeMath")
    y_mod.operation = "FLOORED_MODULO"
    y_mod.location = (300, 60)
    links.new(y_shift.outputs["Value"], y_mod.inputs[0])
    links.new(two_r.outputs["Value"], y_mod.inputs[1])

    y_out = nodes.new("ShaderNodeMath")
    y_out.operation = "SUBTRACT"
    y_out.location = (480, 60)
    links.new(y_mod.outputs["Value"], y_out.inputs[0])
    links.new(gin.outputs["Bounds Radius"], y_out.inputs[1])

    # Z: FlooredModulo(z, H)
    z_mod = nodes.new("ShaderNodeMath")
    z_mod.operation = "FLOORED_MODULO"
    z_mod.location = (300, -120)
    links.new(sep.outputs["Z"], z_mod.inputs[0])
    links.new(gin.outputs["Bounds Height"], z_mod.inputs[1])

    comb_pos = nodes.new("ShaderNodeCombineXYZ")
    comb_pos.location = (680, 100)
    links.new(x_out.outputs["Value"], comb_pos.inputs["X"])
    links.new(y_out.outputs["Value"], comb_pos.inputs["Y"])
    links.new(z_mod.outputs["Value"], comb_pos.inputs["Z"])

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (880, 220)
    links.new(pts.outputs["Points"], set_pos.inputs["Geometry"])
    links.new(comb_pos.outputs["Vector"], set_pos.inputs["Position"])

    # 6. Instance prototype object onto points.
    obj_info = nodes.new("GeometryNodeObjectInfo")
    obj_info.inputs["Object"].default_value = instance_obj
    obj_info.location = (860, -40)

    inst = nodes.new("GeometryNodeInstanceOnPoints")
    inst.location = (1120, 140)
    links.new(set_pos.outputs["Geometry"], inst.inputs["Points"])
    links.new(obj_info.outputs["Geometry"], inst.inputs["Instance"])

    # Per-point scale variation multiplied by live Particle Scale input!
    seed_scale = nodes.new("ShaderNodeMath")
    seed_scale.operation = "ADD"
    seed_scale.inputs[1].default_value = 53.0
    seed_scale.location = (520, -240)
    links.new(gin.outputs["Seed"], seed_scale.inputs[0])

    rand_scale = nodes.new("FunctionNodeRandomValue")
    rand_scale.data_type = "FLOAT"
    rand_scale.inputs["Min"].default_value = 0.65
    rand_scale.inputs["Max"].default_value = 1.45
    rand_scale.location = (700, -240)
    links.new(seed_scale.outputs["Value"], rand_scale.inputs["Seed"])

    scale_mul = nodes.new("ShaderNodeMath")
    scale_mul.operation = "MULTIPLY"
    scale_mul.location = (900, -240)
    links.new(rand_scale.outputs["Value"], scale_mul.inputs[0])
    links.new(gin.outputs["Particle Scale"], scale_mul.inputs[1])
    links.new(scale_mul.outputs["Value"], inst.inputs["Scale"])

    # Rotation: rain tilts accurately along wind vector; snow/embers tumble in 3D!
    if spec.kind == "rain":
        links.new(gin.outputs["Tilt Rotation"], inst.inputs["Rotation"])
    else:
        seed_rot = nodes.new("ShaderNodeMath")
        seed_rot.operation = "ADD"
        seed_rot.inputs[1].default_value = 91.0
        seed_rot.location = (480, -380)
        links.new(gin.outputs["Seed"], seed_rot.inputs[0])

        rand_rot = nodes.new("FunctionNodeRandomValue")
        rand_rot.data_type = "FLOAT_VECTOR"
        rand_rot.inputs["Min"].default_value = (0.0, 0.0, 0.0)
        rand_rot.inputs["Max"].default_value = (math.tau, math.tau, math.tau)
        rand_rot.location = (660, -340)
        links.new(seed_rot.outputs["Value"], rand_rot.inputs["Seed"])

        spin_vec = nodes.new("ShaderNodeVectorMath")
        spin_vec.operation = "SCALE"
        spin_vec.inputs[0].default_value = (0.9, 1.1, 0.7)
        spin_vec.location = (660, -520)
        links.new(time_sock, spin_vec.inputs["Scale"])

        rot_add = nodes.new("ShaderNodeVectorMath")
        rot_add.operation = "ADD"
        rot_add.location = (860, -400)
        links.new(rand_rot.outputs["Value"], rot_add.inputs[0])
        links.new(spin_vec.outputs["Vector"], rot_add.inputs[1])
        links.new(rot_add.outputs["Vector"], inst.inputs["Rotation"])

    links.new(inst.outputs["Instances"], out_node.inputs["Geometry"])
    return ng


def _build_splash_gn_tree(
    name: str,
    owner: str,
    state: wf_core.WeatherState,
    splash_obj: bpy.types.Object,
) -> bpy.types.NodeTree:
    """Parameterized Geometry Nodes ground splash ripples pulsing continuously at z = +0.008 m."""
    ng = bpy.data.node_groups.new(_unique_name(name, bpy.data.node_groups), "GeometryNodeTree")
    ng[WEATHER_OWNER_PROP] = owner
    ng[targets.ROLE_PROP] = WEATHER_ROLE

    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Count", in_out="INPUT", socket_type="NodeSocketInt")
    ng.interface.new_socket(name="Bounds Radius", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Particle Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Seed", in_out="INPUT", socket_type="NodeSocketInt")
    ng.interface.new_socket(name="Freeze Mode", in_out="INPUT", socket_type="NodeSocketBool")
    ng.interface.new_socket(name="Freeze Time", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes = ng.nodes
    links = ng.links

    gin = nodes.new("NodeGroupInput")
    gin.location = (-1040, 40)

    out_node = nodes.new("NodeGroupOutput")
    out_node.location = (920, 100)

    neg_r = nodes.new("ShaderNodeMath")
    neg_r.operation = "MULTIPLY"
    neg_r.inputs[1].default_value = -1.0
    neg_r.location = (-820, 100)
    links.new(gin.outputs["Bounds Radius"], neg_r.inputs[0])

    min_vec = nodes.new("ShaderNodeCombineXYZ")
    min_vec.inputs["Z"].default_value = 0.008
    min_vec.location = (-640, 80)
    links.new(neg_r.outputs["Value"], min_vec.inputs["X"])
    links.new(neg_r.outputs["Value"], min_vec.inputs["Y"])

    max_vec = nodes.new("ShaderNodeCombineXYZ")
    max_vec.inputs["Z"].default_value = 0.008
    max_vec.location = (-640, -60)
    links.new(gin.outputs["Bounds Radius"], max_vec.inputs["X"])
    links.new(gin.outputs["Bounds Radius"], max_vec.inputs["Y"])

    seed_pos = nodes.new("ShaderNodeMath")
    seed_pos.operation = "ADD"
    seed_pos.inputs[1].default_value = 211.0
    seed_pos.location = (-640, -180)
    links.new(gin.outputs["Seed"], seed_pos.inputs[0])

    pts = nodes.new("GeometryNodePoints")
    pts.location = (-460, 220)
    links.new(gin.outputs["Count"], pts.inputs["Count"])

    rand_pos = nodes.new("FunctionNodeRandomValue")
    rand_pos.data_type = "FLOAT_VECTOR"
    rand_pos.location = (-460, 0)
    links.new(min_vec.outputs["Vector"], rand_pos.inputs["Min"])
    links.new(max_vec.outputs["Vector"], rand_pos.inputs["Max"])
    links.new(seed_pos.outputs["Value"], rand_pos.inputs["Seed"])

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (-180, 160)
    links.new(pts.outputs["Points"], set_pos.inputs["Geometry"])
    links.new(rand_pos.outputs["Value"], set_pos.inputs["Position"])

    st = nodes.new("GeometryNodeInputSceneTime")
    st.location = (-680, -320)

    time_sw = nodes.new("GeometryNodeSwitch")
    time_sw.input_type = "FLOAT"
    time_sw.location = (-460, -260)
    links.new(gin.outputs["Freeze Mode"], time_sw.inputs["Switch"])
    links.new(st.outputs["Seconds"], time_sw.inputs["False"])
    links.new(gin.outputs["Freeze Time"], time_sw.inputs["True"])
    time_sock = time_sw.outputs["Output"]

    t_speed = nodes.new("ShaderNodeMath")
    t_speed.operation = "MULTIPLY"
    t_speed.inputs[1].default_value = 3.2
    t_speed.location = (-240, -240)
    links.new(time_sock, t_speed.inputs[0])

    seed_ph = nodes.new("ShaderNodeMath")
    seed_ph.operation = "ADD"
    seed_ph.inputs[1].default_value = 307.0
    seed_ph.location = (-460, -420)
    links.new(gin.outputs["Seed"], seed_ph.inputs[0])

    rand_ph = nodes.new("FunctionNodeRandomValue")
    rand_ph.data_type = "FLOAT"
    rand_ph.inputs["Min"].default_value = 0.0
    rand_ph.inputs["Max"].default_value = 1.0
    rand_ph.location = (-240, -400)
    links.new(seed_ph.outputs["Value"], rand_ph.inputs["Seed"])

    ph_add = nodes.new("ShaderNodeMath")
    ph_add.operation = "ADD"
    ph_add.location = (-40, -280)
    links.new(t_speed.outputs["Value"], ph_add.inputs[0])
    links.new(rand_ph.outputs["Value"], ph_add.inputs[1])

    ph_mod = nodes.new("ShaderNodeMath")
    ph_mod.operation = "FLOORED_MODULO"
    ph_mod.inputs[1].default_value = 1.0
    ph_mod.location = (160, -280)
    links.new(ph_add.outputs["Value"], ph_mod.inputs[0])

    to_max = nodes.new("ShaderNodeMath")
    to_max.operation = "MULTIPLY"
    to_max.inputs[1].default_value = 1.35
    to_max.location = (160, -440)
    links.new(gin.outputs["Particle Scale"], to_max.inputs[0])

    sc_map = nodes.new("ShaderNodeMapRange")
    sc_map.clamp = True
    sc_map.inputs["From Min"].default_value = 0.0
    sc_map.inputs["From Max"].default_value = 1.0
    sc_map.inputs["To Min"].default_value = 0.15
    sc_map.location = (360, -280)
    links.new(ph_mod.outputs["Value"], sc_map.inputs["Value"])
    links.new(to_max.outputs["Value"], sc_map.inputs["To Max"])

    obj_info = nodes.new("GeometryNodeObjectInfo")
    obj_info.inputs["Object"].default_value = splash_obj
    obj_info.location = (360, -40)

    inst = nodes.new("GeometryNodeInstanceOnPoints")
    inst.location = (640, 120)
    links.new(set_pos.outputs["Geometry"], inst.inputs["Points"])
    links.new(obj_info.outputs["Geometry"], inst.inputs["Instance"])
    links.new(sc_map.outputs["Result"], inst.inputs["Scale"])

    links.new(inst.outputs["Instances"], out_node.inputs["Geometry"])
    return ng


def _apply_auto_wetness(scene: bpy.types.Scene, state: wf_core.WeatherState) -> bool:
    """Optionally dial active Live Map wetness when rain weather is applied with `auto_wetness=True`."""
    target_wet = wf_core.weather_wetness_for_state(state)
    if target_wet is None:
        return False
    try:
        from . import maplive, maps as maps_mod

        if not maps_mod.maps_in_scene(scene):
            return False
        maplive.set_wetness(scene, target_wet)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Public Weather API & Global Teardown
# ---------------------------------------------------------------------------


def remove_weather(scene: bpy.types.Scene | None = None) -> bool:
    """Remove the scene Weather system and all owned datablocks (including NodeGroups) with 0 orphans."""
    owner = _WEATHER_OWNER_FIXED
    objects = [
        obj
        for obj in bpy.data.objects
        if obj.get(targets.ROLE_PROP) == WEATHER_ROLE or obj.get(WEATHER_OWNER_PROP) == owner
    ]
    cols = {
        col
        for col in bpy.data.collections
        if col.get(WEATHER_OWNER_PROP) == owner or col.get(targets.ROLE_PROP) == WEATHER_ROLE
    }
    had_any = bool(objects or cols)

    direct_meshes: set[bpy.types.Mesh] = set()
    direct_mats: set[bpy.types.Material] = set()
    direct_imgs: set[bpy.types.Image] = set()
    direct_groups: set[bpy.types.NodeTree] = set()
    direct_actions: set[bpy.types.Action] = set()

    for obj in objects:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            direct_actions.add(obj.animation_data.action)
        for mod in getattr(obj, "modifiers", ()):
            if mod.type == "NODES" and mod.node_group is not None:
                direct_groups.add(mod.node_group)
        if isinstance(obj.data, bpy.types.Mesh):
            direct_meshes.add(obj.data)
            for mat in obj.data.materials:
                if mat is None:
                    continue
                direct_mats.add(mat)
                if mat.node_tree is not None:
                    for node in mat.node_tree.nodes:
                        if node.type == "TEX_IMAGE" and node.image is not None:
                            direct_imgs.add(node.image)

    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)

    scene_roots = {sc.collection for sc in bpy.data.scenes}
    for col in cols:
        if col not in scene_roots and not col.objects and not col.children:
            try:
                bpy.data.collections.remove(col)
            except ReferenceError:
                pass

    for mesh in list(direct_meshes | {m for m in bpy.data.meshes if m.get(WEATHER_OWNER_PROP) == owner}):
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except ReferenceError:
            pass
    for mat in list(direct_mats | {m for m in bpy.data.materials if m.get(WEATHER_OWNER_PROP) == owner}):
        try:
            if mat.users == 0:
                bpy.data.materials.remove(mat)
        except ReferenceError:
            pass
    for img in list(direct_imgs | {i for i in bpy.data.images if i.get(WEATHER_OWNER_PROP) == owner}):
        try:
            if img.users == 0:
                bpy.data.images.remove(img)
        except ReferenceError:
            pass
    for ng in list(direct_groups | {g for g in bpy.data.node_groups if g.get(WEATHER_OWNER_PROP) == owner}):
        try:
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        except ReferenceError:
            pass
    for act in list(direct_actions | {a for a in bpy.data.actions if a.get(WEATHER_OWNER_PROP) == owner}):
        try:
            if act.users == 0:
                bpy.data.actions.remove(act)
        except ReferenceError:
            pass

    vfx_pool.purge_unused_pool_datablocks()
    return had_any


def _try_fast_update_weather(
    context: bpy.types.Context,
    existing: bpy.types.Object,
    spec: wf_core.WeatherSpec,
    state: wf_core.WeatherState,
    anchor: Vector,
) -> bool:
    """Update an existing Weather system of the same type in-place (< 0.4 ms, zero GN/object teardown)."""
    old_state = weather_state(context.scene)
    if old_state is None or old_state.weather_type != state.weather_type:
        return False
    if spec.kind == "rain" and old_state.splashes != state.splashes:
        return False

    by_part = {str(ch.get(WEATHER_PART_PROP, "")): ch for ch in existing.children}

    if spec.kind == "fog":
        fog_obj = by_part.get("fog_volume")
        if fog_obj is None or not isinstance(fog_obj.data, bpy.types.Mesh) or not fog_obj.data.materials:
            return False
        mat = fog_obj.data.materials[0]
        if mat is None or mat.node_tree is None:
            return False
        nodes = mat.node_tree.nodes
        if _FOG_DENSITY_NODE not in nodes or _FOG_COLOR_NODE not in nodes:
            return False
        existing.location = anchor
        fog_obj.scale = Vector((float(state.bounds_radius), float(state.bounds_radius), float(state.bounds_height)))
        nodes[_FOG_COLOR_NODE].outputs[0].default_value = (float(state.color[0]), float(state.color[1]), float(state.color[2]), 1.0)
        nodes[_FOG_DENSITY_NODE].outputs[0].default_value = max(0.001, 0.042 * state.density * state.intensity)
        if _FOG_ANISO_NODE in nodes:
            nodes[_FOG_ANISO_NODE].outputs[0].default_value = float(state.anisotropy)
        if _FOG_RADIUS_NODE in nodes:
            nodes[_FOG_RADIUS_NODE].outputs[0].default_value = float(state.bounds_radius)
        if _FOG_HEIGHT_NODE in nodes:
            nodes[_FOG_HEIGHT_NODE].outputs[0].default_value = float(state.bounds_height)
        fog_obj.update_tag()
        existing[WEATHER_STATE_PROP] = state.to_json()
        return True

    emitter = by_part.get(f"weather_{spec.kind}")
    proto = by_part.get("proto")
    if emitter is None or proto is None:
        return False
    mod = emitter.modifiers.get("CS2WeatherGN")
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return False

    sp_emitter = by_part.get("rain_splashes") if (spec.kind == "rain" and state.splashes) else None
    sp_proto = by_part.get("splash_proto") if (spec.kind == "rain" and state.splashes) else None
    sp_mod = sp_emitter.modifiers.get("CS2RainSplashesGN") if sp_emitter is not None else None
    if spec.kind == "rain" and state.splashes:
        if sp_emitter is None or sp_proto is None or sp_mod is None or sp_mod.node_group is None:
            return False

    existing.location = anchor
    _set_gn_inputs(mod, _weather_gn_values(spec, state))
    emitter.update_tag()

    # Update live shader color & emission on prototype material.
    if isinstance(proto.data, bpy.types.Mesh) and proto.data.materials:
        mat = proto.data.materials[0]
        if mat is not None and mat.node_tree is not None:
            cn = mat.node_tree.nodes.get(_WEATHER_COLOR_NODE)
            if cn is not None:
                cn.outputs[0].default_value = (float(state.color[0]), float(state.color[1]), float(state.color[2]), 1.0)
            en = mat.node_tree.nodes.get(_WEATHER_EMISSION_NODE)
            if en is not None:
                if spec.kind == "rain":
                    en.outputs[0].default_value = 0.48 * max(0.3, float(state.intensity))
                elif spec.kind == "embers":
                    en.outputs[0].default_value = 14.0 * max(0.2, float(state.intensity))

    if sp_emitter is not None and sp_mod is not None:
        _set_gn_inputs(sp_mod, _splash_gn_values(state))
        sp_emitter.update_tag()
        if sp_proto is not None and isinstance(sp_proto.data, bpy.types.Mesh) and sp_proto.data.materials:
            smat = sp_proto.data.materials[0]
            if smat is not None and smat.node_tree is not None:
                cn = smat.node_tree.nodes.get(_WEATHER_COLOR_NODE)
                if cn is not None:
                    cn.outputs[0].default_value = (float(state.color[0]), float(state.color[1]), float(state.color[2]), 1.0)

    _apply_auto_wetness(context.scene, state)
    existing[WEATHER_STATE_PROP] = state.to_json()
    return True


def apply_weather(
    context: bpy.types.Context,
    state: wf_core.WeatherState,
    *,
    location: tuple[float, float, float] | Vector | None = None,
) -> bpy.types.Object:
    """Create or update the scene-level Weather system cleanly with Cycles + EEVEE parity.

    Never alters the user's active object or mode (safe in POSE / EDIT / OBJECT mode).
    """
    persisted = wf_core.WeatherState.from_json(state.to_json())
    spec = wf_core.WEATHER_SPECS[persisted.weather_type]
    owner = _WEATHER_OWNER_FIXED

    # Preserve existing root XY position if updating live and no explicit location was passed.
    existing = weather_root(context.scene)
    if location is not None:
        anchor = Vector(location)
    elif existing is not None:
        anchor = Vector((existing.location.x, existing.location.y, persisted.floor_z))
    else:
        cur = context.scene.cursor.location
        anchor = Vector((cur.x, cur.y, persisted.floor_z))

    # Zero-rebuild live slider fast path when weather type (and splash toggle) match!
    if existing is not None and _try_fast_update_weather(context, existing, spec, persisted, anchor):
        return existing

    remove_weather(context.scene)

    col = bpy.data.collections.new(_unique_name(wf_core.WEATHER_COLLECTION_NAME, bpy.data.collections))
    col[WEATHER_OWNER_PROP] = owner
    col[targets.ROLE_PROP] = WEATHER_ROLE
    context.scene.collection.children.link(col)

    root = bpy.data.objects.new(_unique_name(wf_core.WEATHER_ROOT_NAME, bpy.data.objects), None)
    root.empty_display_type = "SPHERE"
    root.empty_display_size = 0.65
    root.location = anchor
    root[targets.ROLE_PROP] = WEATHER_ROLE
    root[WEATHER_OWNER_PROP] = owner
    root[WEATHER_PART_PROP] = "root"
    root[WEATHER_STATE_PROP] = persisted.to_json()
    col.objects.link(root)

    if spec.kind == "fog":
        _ensure_eevee_volume_settings(context.scene)
        box_mesh = _build_box_mesh(
            "CS2_Weather_Fog_Box",
            WEATHER_OWNER_PROP,
            owner,
            1.0,
            1.0,
            0.0,
            1.0,
        )
        fog_mat = _make_fog_volume_material("CS2_Weather_Fog_Mat", owner, persisted)
        box_mesh.materials.append(fog_mat)
        fog_obj = bpy.data.objects.new(_unique_name("CS2 Atmospheric Fog", bpy.data.objects), box_mesh)
        fog_obj.scale = Vector((float(persisted.bounds_radius), float(persisted.bounds_radius), float(persisted.bounds_height)))
        col.objects.link(fog_obj)
        fog_obj.parent = root
        fog_obj[targets.ROLE_PROP] = WEATHER_ROLE
        fog_obj[WEATHER_OWNER_PROP] = owner
        fog_obj[WEATHER_PART_PROP] = "fog_volume"
        fog_obj.display_type = "WIRE"
        return root

    # Particle weather via pure Blender 5.3 Geometry Nodes (rain / heavy_storm / snow / blizzard / embers).
    _ensure_cycles_transparent_bounces(context.scene, 24)

    if spec.kind == "rain":
        mat = _make_rain_material("CS2_Weather_Rain_Mat", owner, persisted.color, persisted.intensity)
        proto_mesh = _build_rain_streak_mesh(owner, 1.0, mat)
        proto_name = "CS2 Rain Streak Proto"
        emitter_name = "CS2 Rain System"
    elif spec.kind == "snow":
        mat = _make_snow_material("CS2_Weather_Snow_Mat", owner, persisted.color)
        proto_mesh = _build_flake_mesh("CS2_Snow_Flake_Proto", owner, 0.022, mat)
        proto_name = "CS2 Snow Flake Proto"
        emitter_name = "CS2 Snow System"
    else:
        mat = _make_ember_material("CS2_Weather_Ember_Mat", owner, persisted.color, persisted.intensity)
        proto_mesh = _build_flake_mesh("CS2_Ember_Proto", owner, 0.016, mat)
        proto_name = "CS2 Ember Proto"
        emitter_name = "CS2 Ember System"

    proto_obj = bpy.data.objects.new(_unique_name(proto_name, bpy.data.objects), proto_mesh)
    col.objects.link(proto_obj)
    proto_obj.parent = root
    proto_obj.hide_viewport = True
    proto_obj.hide_render = True
    proto_obj.visible_shadow = False
    proto_obj[targets.ROLE_PROP] = WEATHER_ROLE
    proto_obj[WEATHER_OWNER_PROP] = owner
    proto_obj[WEATHER_PART_PROP] = "proto"

    empty_mesh = bpy.data.meshes.new(_unique_name(f"{emitter_name}_Mesh", bpy.data.meshes))
    empty_mesh[WEATHER_OWNER_PROP] = owner
    emitter = bpy.data.objects.new(_unique_name(emitter_name, bpy.data.objects), empty_mesh)
    col.objects.link(emitter)
    emitter.parent = root
    emitter.visible_shadow = False
    if spec.kind == "embers" and hasattr(emitter, "visible_volume_scatter"):
        emitter.visible_volume_scatter = False
    emitter[targets.ROLE_PROP] = WEATHER_ROLE
    emitter[WEATHER_OWNER_PROP] = owner
    emitter[WEATHER_PART_PROP] = f"weather_{spec.kind}"

    ng = _build_weather_gn_tree(f"CS2_Weather_{spec.key}_GN", owner, spec, persisted, proto_obj)
    mod = emitter.modifiers.new(name="CS2WeatherGN", type="NODES")
    mod.node_group = ng
    _set_gn_inputs(mod, _weather_gn_values(spec, persisted))

    # Optional rain ground splashes.
    if spec.kind == "rain" and persisted.splashes:
        sp_mat = _make_splash_material("CS2_Weather_Splash_Mat", owner, persisted.color)
        sp_proto_mesh = _build_disc_mesh("CS2_Rain_Splash_Proto", WEATHER_OWNER_PROP, owner, 0.085, 0.0, sp_mat)
        sp_proto = bpy.data.objects.new(_unique_name("CS2 Rain Splash Proto", bpy.data.objects), sp_proto_mesh)
        col.objects.link(sp_proto)
        sp_proto.parent = root
        sp_proto.hide_viewport = True
        sp_proto.hide_render = True
        sp_proto.visible_shadow = False
        sp_proto[targets.ROLE_PROP] = WEATHER_ROLE
        sp_proto[WEATHER_OWNER_PROP] = owner
        sp_proto[WEATHER_PART_PROP] = "splash_proto"

        sp_em_mesh = bpy.data.meshes.new(_unique_name("CS2_Rain_Splashes_Mesh", bpy.data.meshes))
        sp_em_mesh[WEATHER_OWNER_PROP] = owner
        sp_emitter = bpy.data.objects.new(_unique_name("CS2 Rain Splashes", bpy.data.objects), sp_em_mesh)
        col.objects.link(sp_emitter)
        sp_emitter.parent = root
        sp_emitter.visible_shadow = False
        sp_emitter[targets.ROLE_PROP] = WEATHER_ROLE
        sp_emitter[WEATHER_OWNER_PROP] = owner
        sp_emitter[WEATHER_PART_PROP] = "rain_splashes"

        sp_ng = _build_splash_gn_tree("CS2_Weather_Splashes_GN", owner, persisted, sp_proto)
        sp_mod = sp_emitter.modifiers.new(name="CS2RainSplashesGN", type="NODES")
        sp_mod.node_group = sp_ng
        _set_gn_inputs(sp_mod, _splash_gn_values(persisted))

    # Optional auto-wetness hook for Live Maps.
    _apply_auto_wetness(context.scene, persisted)

    return root


def remove_all_world_fx(scene: bpy.types.Scene | None = None) -> int:
    """Remove every Utility FX and Weather system in the scene, leaving 0 orphan datablocks."""
    removed = 0
    for root in list(list_utility_fx_roots(scene)):
        if remove_utility_fx(root):
            removed += 1
    if remove_weather(scene):
        removed += 1
    return removed
