"""How the control rig looks and is organised: collections and control shapes.

The game skeleton stays in a hidden collection, the mechanism bones in another,
and only ``CTL_`` controls are visible. Every control gets a wire shape drawn at
its own head, with the shape size set per bone. The widget meshes are shared by
all rigged agents in the file and are never linked into a scene, so they cannot
show up in a render or a view layer.
"""

from __future__ import annotations

import math

import bpy

from .core import rigdata

COLL_CTRL = "CS2 Controls"
COLL_DEFORM = "CS2 Deform"
COLL_MCH = "CS2 MCH"
COLLECTIONS = ((COLL_CTRL, True), (COLL_MCH, False), (COLL_DEFORM, False))
OLD_COLLECTIONS = (
    "Root",
    "Torso",
    "Arms FK",
    "Legs FK",
    "IK",
    "Fingers",
    "Weapon",
    "Secondary",
    "Mechanism",
)

WIDGET_COLLECTION = "CS2Rig Widgets"
WIDGET_PREFIX = "WGT_cs2_"
OLD_WIDGET_COLLECTION = "CS2 Rigs Widgets"
OLD_WIDGET_PREFIX = "WGT-"
WIDGET_NAMES = (
    "ring",
    "flat",
    "target",
    "gizmo",
    "sphere",
    "box",
    "diamond",
    "pad",
    "compass",
)

PALETTE = {
    "root": "THEME01",
    "pelvis": "THEME02",
    "centre": "THEME03",
    "left": "THEME04",
    "right": "THEME01",
    "ik": "THEME09",
}


def collection_for(name: str) -> str:
    """Which collection a bone belongs in, from its name alone."""
    if name.startswith(rigdata.CTL):
        return COLL_CTRL
    if rigdata.is_rig_bone(name):
        return COLL_MCH
    return COLL_DEFORM


def organise(armature: bpy.types.Object) -> None:
    """Put every bone in exactly one rig collection; a bone in none would always show."""
    data = armature.data
    collections = {}
    for name, visible in COLLECTIONS:
        collection = data.collections.get(name) or data.collections.new(name)
        collection.is_visible = visible
        collections[name] = collection
    for bone in data.bones:
        wanted = collections[collection_for(bone.name)]
        for collection in list(bone.collections):
            if collection != wanted:
                collection.unassign(bone)
        if not bone.collections:
            wanted.assign(bone)
    cleanup(armature)
    armature.show_in_front = True


def cleanup(armature: bpy.types.Object) -> None:
    """Remove our empty collections, and the collections 0.3.x used."""
    data = armature.data
    for name in (*[name for name, _ in COLLECTIONS], *OLD_COLLECTIONS):
        collection = data.collections.get(name)
        if collection is not None and not collection.bones and not collection.children:
            data.collections.remove(collection)


# --------------------------------------------------------------------------- #
# widget meshes
# --------------------------------------------------------------------------- #
def _widget_collection() -> bpy.types.Collection:
    collection = bpy.data.collections.get(WIDGET_COLLECTION)
    if collection is None:
        collection = bpy.data.collections.new(WIDGET_COLLECTION)
        collection.hide_viewport = True
        collection.hide_render = True
    return collection


def _mesh_widget(name: str, verts, edges) -> bpy.types.Object:
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type == "MESH":
        return obj
    if obj is not None:
        bpy.data.objects.remove(obj, do_unlink=True)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, edges, [])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    _widget_collection().objects.link(obj)
    return obj


def _circle(radius=1.0, segments=24, plane="XZ"):
    verts, edges = [], []
    for i in range(segments):
        angle = math.tau * i / segments
        cos, sin = math.cos(angle) * radius, math.sin(angle) * radius
        if plane == "XZ":
            verts.append((cos, 0.0, sin))
        elif plane == "XY":
            verts.append((cos, sin, 0.0))
        else:
            verts.append((0.0, cos, sin))
        edges.append((i, (i + 1) % segments))
    return verts, edges


def _spokes(radius, count=4, inner=0.0, plane="XZ"):
    verts, edges = [], []
    for i in range(count):
        angle = math.tau * i / count
        cos, sin = math.cos(angle), math.sin(angle)
        base = len(verts)
        if plane == "XZ":
            verts.append((cos * inner, 0.0, sin * inner))
            verts.append((cos * radius, 0.0, sin * radius))
        else:
            verts.append((cos * inner, sin * inner, 0.0))
            verts.append((cos * radius, sin * radius, 0.0))
        edges.append((base, base + 1))
    return verts, edges


def _merge(*parts):
    verts, edges = [], []
    for part_verts, part_edges in parts:
        offset = len(verts)
        verts.extend(part_verts)
        edges.extend((a + offset, b + offset) for a, b in part_edges)
    return verts, edges


def _target(radius=1.0):
    """Concentric rings plus a dot: reads as an IK target."""
    return _merge(
        _circle(radius, 24, "XZ"),
        _circle(radius * 0.45, 16, "XZ"),
        _spokes(radius * 1.25, 4, radius * 1.05, "XZ"),
    )


def _gizmo(radius=1.0):
    """Three great circles: reads as a free-moving IK handle."""
    return _merge(
        _circle(radius, 20, "XZ"),
        _circle(radius, 20, "XY"),
        _circle(radius * 0.82, 20, "YZ"),
    )


def _sphere(radius=1.0, rings=4, segments=16):
    verts, edges = [], []
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        ring_radius = math.sin(phi) * radius
        y = math.cos(phi) * radius
        base = len(verts)
        for i in range(segments):
            angle = math.tau * i / segments
            verts.append((math.cos(angle) * ring_radius, y, math.sin(angle) * ring_radius))
            edges.append((base + i, base + (i + 1) % segments))
    return verts, edges


def _box(size=1.0):
    v = [
        (-size, -size, -size),
        (size, -size, -size),
        (size, size, -size),
        (-size, size, -size),
        (-size, -size, size),
        (size, -size, size),
        (size, size, size),
        (-size, size, size),
    ]
    e = [
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    ]
    return v, e


def _diamond(size=1.0):
    v = [
        (0, -size * 1.6, 0),
        (size, 0, size),
        (-size, 0, size),
        (-size, 0, -size),
        (size, 0, -size),
        (0, size * 1.6, 0),
    ]
    e = [
        (0, 1), (0, 2), (0, 3), (0, 4),
        (1, 2), (2, 3), (3, 4), (4, 1),
        (5, 1), (5, 2), (5, 3), (5, 4),
    ]
    return v, e


def _pad(width=1.0, length=1.7):
    """Rounded rectangle: reads as a foot pad for toes and the pelvis."""
    verts, edges = [], []
    points = 24
    for i in range(points):
        angle = math.tau * i / points
        cos, sin = math.cos(angle), math.sin(angle)
        px = math.copysign(abs(cos) ** 0.55, cos) * width
        pz = math.copysign(abs(sin) ** 0.55, sin) * length
        verts.append((px, 0.0, pz))
        edges.append((i, (i + 1) % points))
    return verts, edges


def _compass(radius=1.0):
    """Root: ring, four spikes and a small up arrow."""
    verts, edges = _merge(_circle(radius, 24, "XY"), _spokes(radius * 1.9, 4, radius, "XY"))
    base = len(verts)
    verts.extend(
        [
            (0.0, 0.0, radius * 0.15),
            (0.0, 0.0, radius * 1.35),
            (radius * 0.22, 0.0, radius),
            (-radius * 0.22, 0.0, radius),
        ]
    )
    edges.extend([(base, base + 1), (base + 1, base + 2), (base + 1, base + 3)])
    return verts, edges


def widgets() -> dict[str, bpy.types.Object]:
    return {
        "ring": _mesh_widget(WIDGET_PREFIX + "ring", *_circle(1.0, 24, "XZ")),
        "flat": _mesh_widget(WIDGET_PREFIX + "flat", *_circle(1.0, 24, "XY")),
        "target": _mesh_widget(WIDGET_PREFIX + "target", *_target(1.0)),
        "gizmo": _mesh_widget(WIDGET_PREFIX + "gizmo", *_gizmo(1.0)),
        "sphere": _mesh_widget(WIDGET_PREFIX + "sphere", *_sphere(1.0)),
        "box": _mesh_widget(WIDGET_PREFIX + "box", *_box(1.0)),
        "diamond": _mesh_widget(WIDGET_PREFIX + "diamond", *_diamond(1.0)),
        "pad": _mesh_widget(WIDGET_PREFIX + "pad", *_pad(0.85, 1.4)),
        "compass": _mesh_widget(WIDGET_PREFIX + "compass", *_compass(1.0)),
    }


def _shape_scale(pose_bone, scale: float) -> None:
    try:
        pose_bone.use_custom_shape_bone_size = False
    except Exception:
        pass
    try:
        pose_bone.custom_shape_scale_xyz = (scale, scale, scale)
    except Exception:
        try:
            pose_bone.custom_shape_scale = scale
        except Exception:
            pass


def _shape_for(name: str) -> tuple[str, float]:
    """The widget and its size for one control."""
    if name.startswith(rigdata.CTL + "finger"):
        return "diamond", 0.011
    if "pole" in name:
        return "target", 0.045
    if name == rigdata.CTL + "root_motion":
        return "compass", 0.10
    if name == rigdata.CTL + "wpn":
        return "box", 0.06
    if name == rigdata.CTL + "pelvis":
        return "pad", 0.07
    if name == rigdata.CTL + rigdata.EYE_TARGET:
        return "target", 0.045
    if name.endswith(("_ik_L", "_ik_R")):
        return "gizmo", 0.05
    if name.startswith(rigdata.CTL + "ball"):
        return "pad", 0.05
    return "ring", 0.05


def _palette_for(name: str) -> str:
    if name == rigdata.CTL + "root_motion":
        return PALETTE["root"]
    if name == rigdata.CTL + "pelvis":
        return PALETTE["pelvis"]
    if "pole" in name or name.endswith(("_ik_L", "_ik_R")):
        return PALETTE["ik"]
    if name.endswith("_L"):
        return PALETTE["left"]
    if name.endswith("_R"):
        return PALETTE["right"]
    return PALETTE["centre"]


def add_shapes(armature: bpy.types.Object) -> int:
    """Give every visible control its shape. Returns how many bones got one."""
    shapes = widgets()
    count = 0
    for pose_bone in armature.pose.bones:
        if not pose_bone.name.startswith(rigdata.CTL):
            continue
        key, scale = _shape_for(pose_bone.name)
        pose_bone.custom_shape = shapes[key]
        _shape_scale(pose_bone, scale)
        try:
            pose_bone.color.palette = _palette_for(pose_bone.name)
        except Exception:
            pass
        count += 1
    return count


def remove_shapes(armature: bpy.types.Object) -> None:
    """Clear this armature's control shapes and delete widgets nothing else uses.

    A duplicated agent shares its widget meshes with the original, so a widget
    that another armature still draws with is kept. Shapes from a 0.3.x rig are
    cleaned up too, so upgrading a file leaves no orphan widget objects.
    """
    for pose_bone in armature.pose.bones:
        shape = pose_bone.custom_shape
        if shape is not None and shape.name.startswith((WIDGET_PREFIX, OLD_WIDGET_PREFIX)):
            pose_bone.custom_shape = None
    in_use = {
        pose_bone.custom_shape
        for obj in bpy.data.objects
        if obj.type == "ARMATURE" and obj.pose is not None
        for pose_bone in obj.pose.bones
        if pose_bone.custom_shape is not None
    }
    doomed = [
        obj
        for obj in bpy.data.objects
        if obj.name.startswith((WIDGET_PREFIX, OLD_WIDGET_PREFIX)) and obj not in in_use
    ]
    for obj in doomed:
        bpy.data.objects.remove(obj, do_unlink=True)
    for name in (WIDGET_COLLECTION, OLD_WIDGET_COLLECTION):
        collection = bpy.data.collections.get(name)
        if collection is not None and not collection.objects and not collection.children:
            bpy.data.collections.remove(collection)
