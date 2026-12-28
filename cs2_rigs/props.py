"""Import CS2's utility models - C4, grenades, defuse kit, Zeus x27, chicken - as props.

A prop is a standalone model placed on the floor at the world origin, in a
collection of its own, tagged so the panel can find it again after a reopen.
The C4 additionally gets a crisp LED readout on its real screen: a 5x7 bitmap
of CS2's bomb code, drawn as emission on a plane flush with the model's own
display, which ``update_c4_code`` rewrites live.
"""

from __future__ import annotations

import uuid

import bpy
from mathutils import Matrix, Vector

from . import importer
from .core import eyes as eyes_core
from .core import props as props_mod
from .core import targets
from .session import Session, WEAPON_RIG_CLIP

ROLE_PROP = targets.ROLE_PROP
PROP_ROLE = props_mod.PROP_ROLE
PROP_KEY_PROP = props_mod.PROP_KEY_PROP
PROP_STATE_PROP = props_mod.PROP_STATE_PROP
PROP_ROOT_PROP = props_mod.PROP_ROOT_PROP
PROP_LED_PROP = props_mod.PROP_LED_PROP

C4_DISPLAY_MATERIAL = "weapon_c4_digits"
C4_CODE_PROP = "cs2rig_c4_code"
LED_IMAGE_PROP = "cs2rig_c4_image"
LED_MATERIAL_PROP = "cs2rig_c4_material"
LED_BACKING_PROP = "cs2rig_c4_backing"
LED_NAME = "CS2 C4 LED"
C4_SCREEN_OFFSET = 0.00025  # metres the LED sits above the screen, so it cannot z-fight
C4_LED_STRENGTH = 4.0


# --------------------------------------------------------------------------- #
# finding things
# --------------------------------------------------------------------------- #
def _prop_root_above(obj) -> bpy.types.Object | None:
    while obj is not None:
        if obj.get(PROP_ROOT_PROP):
            return obj
        if obj.get(ROLE_PROP) == PROP_ROLE and obj.get(PROP_KEY_PROP):
            return obj  # an older prop, or a root whose marker was lost
        obj = obj.parent
    return None


def prop_root(target) -> bpy.types.Object | None:
    """The prop root for a prop object, one of its parts, or a holder of either."""
    if target is None:
        return None
    return _prop_root_above(target)


def prop_roots() -> list[bpy.types.Object]:
    return [obj for obj in bpy.data.objects if obj.get(PROP_ROOT_PROP) and obj.get(ROLE_PROP) == PROP_ROLE]


def find_prop(context: bpy.types.Context) -> bpy.types.Object | None:
    """The prop the panel acts on: the active one, else a selected one, else the only one."""
    root = _prop_root_above(context.active_object)
    if root is not None:
        return root
    for obj in context.selected_objects:
        root = _prop_root_above(obj)
        if root is not None:
            return root
    roots = prop_roots()
    return roots[0] if len(roots) == 1 else None


def prop_state(target) -> props_mod.PropState | None:
    root = prop_root(target)
    if root is None:
        return None
    return props_mod.deserialize_state(str(root.get(PROP_STATE_PROP, "")))


def prop_key(target) -> str:
    root = prop_root(target)
    return str(root.get(PROP_KEY_PROP, "")) if root is not None else ""


def prop_label(target) -> str:
    state = prop_state(target)
    if state is not None:
        return state.label
    root = prop_root(target)
    return root.name.removesuffix(".prop") if root is not None else ""


def _held_c4_root(target) -> bpy.types.Object | None:
    """The held or standalone C4 weapon root for a weapon target, or None."""
    if target is None:
        return None
    root = importer.weapon_root(target)
    if root is not None and root.get(targets.WEAPON_KEY_PROP) == "c4":
        return root
    return None


def c4_code(target) -> str:
    root = prop_root(target)
    if root is not None:
        state = prop_state(root)
        if state is not None and state.is_c4:
            return state.code
    held = _held_c4_root(target)
    if held is not None:
        return props_mod.format_c4_code(held.get(C4_CODE_PROP, ""))
    return ""


def is_c4(target) -> bool:
    root = prop_root(target)
    if root is not None:
        state = prop_state(root)
        if state is not None and state.is_c4:
            return True
    return _held_c4_root(target) is not None


def available_props(session: Session) -> list[props_mod.Prop]:
    """Every utility model in the installed game, read from the package listing once."""
    return props_mod.load_or_build_props(
        session.converter,
        session.install.main_package,
        session.cache.props_file,
        session.entries,
    )


def _export(session: Session, prop: props_mod.Prop):
    out_dir = session.cache.model_dir(f"prop/{prop.key}")
    return session.export_model(prop.model, out_dir, [WEAPON_RIG_CLIP], materials=True)


def _unique_collection(name: str) -> bpy.types.Collection:
    base = name
    index = 1
    while name in bpy.data.collections:
        index += 1
        name = f"{base}.{index:03d}"
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    return collection


def _prop_part(obj_name: str) -> str:
    """The mesh part an imported object holds: 'weapon_c4.vmdl_c.body_hd' -> 'body_hd'."""
    part = importer._part_name(obj_name)
    if "." in part and ".vmdl_c" not in obj_name:
        part = part.rsplit(".", 1)[-1]
    return part.strip() or "mesh"


def _import_group(context: bpy.types.Context, glb, label: str):
    actions_before = set(bpy.data.actions)
    objects = importer._import_glb(context, glb)
    for action in [action for action in bpy.data.actions if action not in actions_before]:
        bpy.data.actions.remove(action)
    collection = _unique_collection(label)
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
    roots = [obj for obj in objects if obj.parent is None]
    if len(roots) != 1:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
        raise RuntimeError(f"Expected one root object in {glb.name}, found {len(roots)}.")
    root = roots[0]
    pose = getattr(root, "pose", None)
    for pose_bone in pose.bones if pose is not None else []:
        pose_bone.matrix_basis.identity()
    return objects, root, collection


def _hide_unwanted(meshes: list[bpy.types.Object]) -> None:
    """Hide the old low-detail body when there is a current one, and the Dual Berettas' block."""
    has_hd = any("body_hd" in obj.name.casefold() or _prop_part(obj.name).endswith("_hd") for obj in meshes)
    for obj in meshes:
        part = _prop_part(obj.name).casefold()
        if (has_hd and "legacy" in part) or "eholster" in part:
            obj.hide_set(True)
            obj.hide_render = True


def _visible_meshes(objects) -> list[bpy.types.Object]:
    return [obj for obj in objects if obj.type == "MESH" and not obj.hide_render and not obj.hide_get()]


def _bounds(objects, context: bpy.types.Context) -> tuple[Vector, Vector] | None:
    """World-space low and high corners of the prop's visible meshes."""
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    points = []
    for obj in _visible_meshes(objects):
        evaluated = obj.evaluated_get(depsgraph)
        for corner in evaluated.bound_box:
            points.append(evaluated.matrix_world @ Vector(corner))
    if not points:
        return None
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    return low, high


def _ground(context: bpy.types.Context, root: bpy.types.Object, objects) -> None:
    """Stand the prop on the floor, centred on the origin: its lowest point is exactly z = 0."""
    found = _bounds(objects, context)
    if found is None:
        return
    low, high = found
    offset = Vector((-(low.x + high.x) * 0.5, -(low.y + high.y) * 0.5, -low.z))
    root.matrix_world = Matrix.Translation(offset) @ root.matrix_world
    root.update_tag()
    context.view_layer.update()


# --------------------------------------------------------------------------- #
# character detail layer (chicken combs, wattles, beaks and eye rings)
# --------------------------------------------------------------------------- #
def _load_colour_texture(session: Session, texture_path: str) -> bpy.types.Image:
    path = session.texture(texture_path)
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "CHANNEL_PACKED"
    if image.packed_file is None:
        image.pack()
    return image


def _apply_detail_layer(session: Session, material: bpy.types.Material | None) -> bool:
    """Multiply a `csgo_character` material's `g_tDetail` colour atlas over its base colour.

    Source2Viewer's glTF export only carries `g_tColor`; `g_tDetail` (which
    holds the real red comb, yellow beak, eye rings and feet of the chicken)
    is dropped. The game shader samples it through the material's detail UV
    transform and multiplies it over the neutral base colour.
    """
    vmat = material.get("vmat") if material is not None else None
    if vmat is None or material.node_tree is None:
        return False
    try:
        flat = eyes_core.flatten_vmat_prop(vmat)[2]
    except Exception:
        return False
    layer = props_mod.detail_layer(flat)
    if layer is None or layer.blend <= 0.0:
        return False
    tree = material.node_tree
    shader = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if shader is None or not shader.inputs["Base Color"].is_linked:
        return False
    if any(node.get("cs2rig_detail_layer") for node in tree.nodes):
        return False
    base_socket = shader.inputs["Base Color"].links[0].from_socket
    x, y = shader.location.x, shader.location.y
    uv = tree.nodes.new("ShaderNodeTexCoord")
    uv.location = (x - 920, y + 340)
    # Explicit uv * scale + offset (Mapping node ordering differs between modes).
    mapping = tree.nodes.new("ShaderNodeVectorMath")
    mapping.operation = "MULTIPLY_ADD"
    mapping.location = (x - 720, y + 340)
    mapping.inputs[1].default_value = (layer.scale[0], layer.scale[1], 1.0)
    mapping.inputs[2].default_value = (layer.location[0], layer.location[1], 0.0)
    detail = tree.nodes.new("ShaderNodeTexImage")
    detail.location = (x - 460, y + 340)
    detail.image = _load_colour_texture(session, layer.texture)
    detail.extension = "REPEAT"
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.clamp_result = True
    mix.location = (x - 180, y + 320)
    mix.label = "Detail"
    mix.inputs[0].default_value = layer.blend
    tree.links.new(uv.outputs["UV"], mapping.inputs[0])
    tree.links.new(mapping.outputs["Vector"], detail.inputs["Vector"])
    tree.links.new(base_socket, mix.inputs[6])
    tree.links.new(detail.outputs["Color"], mix.inputs[7])
    tree.links.new(mix.outputs[2], shader.inputs["Base Color"])
    for node in (uv, mapping, detail, mix):
        node["cs2rig_detail_layer"] = True
    return True


def _apply_detail_layers(session: Session, objects) -> int:
    seen: set[int] = set()
    applied = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or id(material) in seen:
                continue
            seen.add(id(material))
            if _apply_detail_layer(session, material):
                applied += 1
    return applied


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #
def import_prop(context: bpy.types.Context, session: Session, prop_key: str) -> bpy.types.Object:
    """Bring one CS2 utility model into the scene, upright, on the floor, in its own collection."""
    prop = next((item for item in available_props(session) if item.key == prop_key), None)
    if prop is None:
        raise RuntimeError(f"The game files do not hold the {prop_key} model.")
    glb = _export(session, prop)
    objects, root, collection = _import_group(context, glb, prop.label)
    _apply_detail_layers(session, objects)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    _hide_unwanted(meshes)
    for obj in meshes:
        part = _prop_part(obj.name)
        obj.name = f"{prop.key}.{part}"
        obj[ROLE_PROP] = PROP_ROLE
        obj[PROP_KEY_PROP] = prop.key
        obj[targets.BODY_KIND_PROP] = targets.weapon_body_kind(part)
    root.name = f"{prop.key}.prop"
    root[ROLE_PROP] = PROP_ROLE
    root[PROP_KEY_PROP] = prop.key
    root[PROP_ROOT_PROP] = True
    root[importer.INSTANCE_PROP] = uuid.uuid4().hex
    collection[PROP_KEY_PROP] = prop.key

    _ground(context, root, objects)

    state = props_mod.state_for(prop)
    root[PROP_STATE_PROP] = props_mod.serialize_state(state)
    if prop.is_c4:
        _build_c4_led(context, root, prop.key, state.code)

    importer._make_active(context, root)
    context.view_layer.update()
    return root


# --------------------------------------------------------------------------- #
# C4 LED
# --------------------------------------------------------------------------- #
def _vmat_name(material: bpy.types.Material | None) -> str:
    if material is None:
        return ""
    try:
        return str(material["vmat"]["Name"])
    except (TypeError, KeyError):
        return ""


def _screen_slot(obj: bpy.types.Object, material_mark: str) -> int | None:
    for index, material in enumerate(obj.data.materials):
        if material_mark in _vmat_name(material) or material_mark in (material.name if material else ""):
            return index
    return None


def _c4_screen(root: bpy.types.Object) -> tuple[bpy.types.Object | None, int | None]:
    """The C4's own display mesh: the separate screen part, or whatever uses the digits material."""
    meshes = [obj for obj in [root, *root.children_recursive] if obj.type == "MESH"]
    for obj in meshes:
        if "screen" in obj.name.casefold():
            slot = _screen_slot(obj, C4_DISPLAY_MATERIAL)
            return obj, slot if slot is not None else (0 if obj.data.materials else None)
    for obj in meshes:
        slot = _screen_slot(obj, C4_DISPLAY_MATERIAL)
        if slot is not None:
            return obj, slot
    return None, None


def _face_bounds(root, screen, slot):
    """Low, high, outward normal, and UV +u/+v directions of the screen's faces, in the root's space."""
    mesh = screen.data
    indices = [poly.index for poly in mesh.polygons if slot is None or poly.material_index == slot]
    if not indices:
        return None
    to_root = root.matrix_world.inverted() @ screen.matrix_world
    points = [to_root @ mesh.vertices[index].co for poly in indices for index in mesh.polygons[poly].vertices]
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    normal = Vector((0.0, 0.0, 0.0))
    uv_u = Vector((0.0, 0.0, 0.0))
    uv_v = Vector((0.0, 0.0, 0.0))
    uv_layer = mesh.uv_layers.active
    for poly_index in indices:
        poly = mesh.polygons[poly_index]
        normal += to_root.to_3x3() @ poly.normal
        if uv_layer is None or len(poly.loop_indices) < 3:
            continue
        loops = poly.loop_indices
        l0 = loops[0]
        p0 = to_root @ mesh.vertices[mesh.loops[l0].vertex_index].co
        t0 = uv_layer.data[l0].uv
        for step in range(1, len(loops) - 1):
            l1, l2 = loops[step], loops[step + 1]
            p1 = to_root @ mesh.vertices[mesh.loops[l1].vertex_index].co
            p2 = to_root @ mesh.vertices[mesh.loops[l2].vertex_index].co
            t1, t2 = uv_layer.data[l1].uv, uv_layer.data[l2].uv
            dp1, dp2 = p1 - p0, p2 - p0
            du1, dv1 = t1.x - t0.x, t1.y - t0.y
            du2, dv2 = t2.x - t0.x, t2.y - t0.y
            det = du1 * dv2 - du2 * dv1
            if abs(det) <= 1e-10:
                continue
            sign = 1.0 if det > 0.0 else -1.0
            uv_u += (dp1 * dv2 - dp2 * dv1) * sign
            uv_v += (dp2 * du1 - dp1 * du2) * sign
    if normal.length < 1e-8:
        normal = Vector((0.0, 0.0, 1.0))
    return low, high, normal.normalized(), uv_u, uv_v


def _led_image(owner: str, code: str) -> bpy.types.Image:
    name = f"CS2 C4 LED {owner[:8]}"
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.new(name, props_mod.C4_LED_WIDTH, props_mod.C4_LED_HEIGHT, alpha=False, float_buffer=False)
        image[LED_IMAGE_PROP] = owner
        image.colorspace_settings.name = "sRGB"
    image.pixels[:] = props_mod.c4_led_pixels(code)
    image.update()
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _led_material(owner: str, image: bpy.types.Image) -> bpy.types.Material:
    name = f"CS2 C4 LED {owner[:6]}"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material[LED_MATERIAL_PROP] = owner
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (100, 0)
    emission.inputs["Strength"].default_value = C4_LED_STRENGTH
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Closest"
    texture.location = (-250, 0)
    tree.links.new(texture.outputs["Color"], emission.inputs["Color"])
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return material


def _black_backing(material: bpy.types.Material | None, owner: str) -> bpy.types.Material:
    """A matte black copy of the game display, so the model's own digits never show through."""
    backing = bpy.data.materials.new(f"{material.name if material else 'C4 display'}.led_backing")
    backing[LED_BACKING_PROP] = owner
    backing.use_nodes = True
    tree = backing.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (0.004, 0.004, 0.005, 1.0)
    shader.inputs["Roughness"].default_value = 0.35
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return backing


def _build_c4_led(context: bpy.types.Context, root: bpy.types.Object, key: str, code: str) -> bpy.types.Object | None:
    """Put a crisp, glowing 5x7 LCD of the bomb code on the C4's own screen surface."""
    screen, slot = _c4_screen(root)
    if screen is None:
        print("[cs2rig] the C4 model has no screen, so no LED was added")
        return None
    found = _face_bounds(root, screen, slot)
    if found is None:
        print("[cs2rig] the C4 screen has no faces, so no LED was added")
        return None
    low, high, normal, uv_u, uv_v = found
    size = high - low
    normal_axis = max(range(3), key=lambda axis: abs(normal[axis]))
    others = [axis for axis in range(3) if axis != normal_axis]
    long_axis, short_axis = sorted(others, key=lambda axis: size[axis], reverse=True)

    u = Vector((0.0, 0.0, 0.0))
    u[long_axis] = 1.0
    v = Vector((0.0, 0.0, 0.0))
    v[short_axis] = 1.0
    if uv_u.length > 1e-8 or uv_v.length > 1e-8:
        if uv_u.length > 1e-8 and u.dot(uv_u) < 0.0:
            u.negate()
        if uv_v.length > 1e-8 and v.dot(uv_v) < 0.0:
            v.negate()
    elif u.cross(v).dot(normal) < 0.0:
        u.negate()
    centre = (low + high) * 0.5
    centre[normal_axis] = (
        high[normal_axis] + C4_SCREEN_OFFSET
        if normal[normal_axis] >= 0.0
        else low[normal_axis] - C4_SCREEN_OFFSET
    )
    half_u = size[long_axis] * 0.47
    half_v = size[short_axis] * 0.45

    owner = importer.instance_id(root)
    mesh = bpy.data.meshes.new(LED_NAME)
    vertices = [
        centre - u * half_u - v * half_v,
        centre + u * half_u - v * half_v,
        centre + u * half_u + v * half_v,
        centre - u * half_u + v * half_v,
    ]
    if u.cross(v).dot(normal) < 0.0:
        face = (0, 3, 2, 1)
        uvs = ((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0))
    else:
        face = (0, 1, 2, 3)
        uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    mesh.from_pydata([tuple(vertex) for vertex in vertices], [], [face])
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop, (uu, vv) in zip(mesh.loops, uvs):
        uv_layer.data[loop.index].uv = (uu, vv)

    image = _led_image(owner, code)
    mesh.materials.append(_led_material(owner, image))
    if slot is not None:
        screen.data.materials[slot] = _black_backing(screen.data.materials[slot], owner)

    led = bpy.data.objects.new(LED_NAME, mesh)
    (root.users_collection or [context.scene.collection])[0].objects.link(led)
    led.parent = root
    led.matrix_parent_inverse.identity()
    led.matrix_basis.identity()
    led[ROLE_PROP] = PROP_ROLE
    led[PROP_KEY_PROP] = key
    led[PROP_LED_PROP] = owner
    return led


def setup_c4_weapon(context: bpy.types.Context, root: bpy.types.Object) -> bpy.types.Object | None:
    """Give a held or standalone C4 weapon the same live LED readout as the C4 prop.

    The model's screen material is a dynamic in-game display that exports blank;
    the LED mesh sits flush on its screen and shows CS2's 7355608 code, kept on
    the weapon root so removing or saving the weapon preserves it.
    """
    if root is None or root.get(targets.WEAPON_KEY_PROP) != "c4":
        return None
    if root.get(C4_CODE_PROP) in (None, ""):
        root[C4_CODE_PROP] = props_mod.DEFAULT_C4_CODE
    code = props_mod.format_c4_code(root.get(C4_CODE_PROP, ""))
    owner = importer.instance_id(root)
    existing = next(
        (obj for obj in root.children_recursive if obj.type == "MESH" and obj.get(PROP_LED_PROP) == owner),
        None,
    )
    if existing is not None:
        return existing
    return _build_c4_led(context, root, "c4", code)


def update_c4_code(target, text: str) -> bool:
    """Rewrite the C4's LED with a new code, live, and remember it on the prop or held weapon."""
    root = prop_root(target)
    held = _held_c4_root(target) if root is None else None
    if root is not None and root.get(PROP_KEY_PROP) != "c4":
        return False
    if root is None and held is None:
        return False
    source = root if root is not None else held
    owner = importer.instance_id(source)
    code = props_mod.format_c4_code(text)
    images = [image for image in bpy.data.images if image.get(LED_IMAGE_PROP) == owner]
    for image in images:
        image.pixels[:] = props_mod.c4_led_pixels(code)
        image.update()
    if root is not None:
        state = prop_state(root)
        if state is not None:
            root[PROP_STATE_PROP] = props_mod.serialize_state(props_mod.PropState(key=state.key, label=state.label, model=state.model, code=code))
    else:
        source[C4_CODE_PROP] = code
    return bool(images)


def cleanup_c4_led(root: bpy.types.Object | None) -> None:
    """Remove a weapon C4's LED material and image when the weapon goes away."""
    if root is None:
        return
    owner = importer.instance_id(root)
    _clean_led(owner)


# --------------------------------------------------------------------------- #
# removal
# --------------------------------------------------------------------------- #
def _clean_led(owner: str) -> None:
    for material in [m for m in bpy.data.materials if m.get(LED_MATERIAL_PROP) == owner or m.get(LED_BACKING_PROP) == owner]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in [i for i in bpy.data.images if i.get(LED_IMAGE_PROP) == owner]:
        if image.users == 0:
            bpy.data.images.remove(image)


def remove_prop(target) -> bool:
    """Remove a prop, its LED mesh, material and image, and its now-empty collection."""
    root = prop_root(target)
    if root is None:
        return False
    owner = importer.instance_id(root)
    group = [root, *root.children_recursive]
    collections = {collection for obj in group for collection in obj.users_collection}
    meshes = {obj.data for obj in group if obj.type == "MESH" and obj.data is not None}
    armatures = {obj.data for obj in group if obj.type == "ARMATURE" and obj.data is not None}
    materials = {
        slot.material
        for obj in group
        if obj.type == "MESH"
        for slot in obj.material_slots
        if slot.material is not None
    }
    images = {
        node.image
        for material in materials
        if material.node_tree is not None
        for node in material.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image is not None
    }
    for obj in group:
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for armature in armatures:
        if armature.users == 0:
            bpy.data.armatures.remove(armature)
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in images:
        if image.users == 0:
            bpy.data.images.remove(image)
    _clean_led(owner)
    scene_collection = bpy.context.scene.collection if bpy.context.scene is not None else None
    for collection in collections:
        if collection == scene_collection:
            continue
        if collection.users == 0 or (not collection.objects and not collection.children):
            bpy.data.collections.remove(collection)
    bpy.context.view_layer.update()
    return True
