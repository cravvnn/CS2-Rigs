"""CS2 sky HDRIs, curated inspect EXRs, and custom environments in Blender.

The world is a plain Blender environment setup that renders identically in
Cycles and Blender 5.x EEVEE and travels inside a saved .blend:

    TexCoord (Generated) -> Mapping -> Env Texture -> Tint -> Lighting Background
    Light Path (Is Camera Ray) -> Mix Shader (Lighting vs Camera/Blurred/Solid BG) -> World Output

The image is packed on apply so a reopened file keeps its sky even when the
cache is cleared. Strength, rotation, color temperature, and background mode
are read back from the nodes and world properties, working on standalone HDRIs
and on a loaded map's own `CS2 Sky <map>` world alike.
"""

from __future__ import annotations

import math
from pathlib import Path

import bpy
import numpy as np

from .core import hdri as hdri_core
from .core import png as png_core
from .core.hdri import Sky

HDRI_WORLD_PROP = "cs2rig_hdri"
HDRI_KEY_PROP = "cs2rig_hdri_key"
HDRI_LABEL_PROP = "cs2rig_hdri_label"
HDRI_MATERIAL_PROP = "cs2rig_hdri_material"
HDRI_TEXTURE_PROP = "cs2rig_hdri_texture"
HDRI_FILE_PROP = "cs2rig_hdri_file"
HDRI_CATEGORY_PROP = "cs2rig_hdri_category"
HDRI_SOURCE_KIND_PROP = "cs2rig_hdri_source_kind"
HDRI_BASE_STRENGTH_PROP = "cs2rig_hdri_base_strength"
HDRI_BASE_ROTATION_PROP = "cs2rig_hdri_base_rotation"
HDRI_PREV_WORLD_PROP = "cs2rig_hdri_prev_world"
HDRI_TEMPERATURE_PROP = "cs2rig_hdri_temperature"
HDRI_BG_MODE_PROP = "cs2rig_hdri_bg_mode"
HDRI_BG_BLUR_PROP = "cs2rig_hdri_bg_blur"
HDRI_BG_COLOR_PROP = "cs2rig_hdri_bg_color"
HDRI_PREV_FILM_TRANSPARENT_PROP = "cs2rig_hdri_prev_film_transparent"
SCENE_PREV_FILM_TRANSPARENT_PROP = "cs2rig_prev_film_transparent"
HDRI_BLUR_IMAGE_PROP = "cs2rig_hdri_blur_image"
HDRI_BLUR_SOURCE_PROP = "cs2rig_hdri_blur_source"

# The names a built map uses on its own sky world, which this module treats the same way.
MAP_NAME_PROP = "cs2rig_map"
MAP_MATERIAL_PROP = "cs2rig_sky_material"
MAP_TEXTURE_PROP = "cs2rig_sky_texture"
MAP_STRENGTH_PROP = "cs2rig_sky_strength"
MAP_ROTATION_PROP = "cs2rig_sky_rotation"

HDRI_WORLD_PREFIX = "CS2 HDRI "
MAP_WORLD_PREFIX = "CS2 Sky "
DEFAULT_STRENGTH = 1.0
DEFAULT_BG_MODE = "hdri"
DEFAULT_BG_BLUR = 0.35
DEFAULT_BG_COLOR: tuple[float, float, float] = (0.02, 0.024, 0.032)

_NODE_ROTATION = "CS2 HDRI Rotation"
_NODE_ENV_SHARP = "CS2 HDRI Env"
_NODE_ENV_BLUR_LIGHT = "CS2 HDRI Env Blur Light"
_NODE_ENV_BLUR = "CS2 HDRI Env Blur"
_NODE_BLUR_MIX_LIGHT = "CS2 HDRI Blur Mix Light"
_NODE_BLUR_MIX = "CS2 HDRI Blur Mix"
_NODE_TINT_LIGHT = "CS2 HDRI Tint"
_NODE_TINT_CAM = "CS2 HDRI Camera Tint"
_NODE_BG_LIGHT = "CS2 HDRI Lighting"
_NODE_BG_CAM = "CS2 HDRI Camera BG"
_NODE_BG_SOLID = "CS2 HDRI Solid BG"
_NODE_LIGHT_PATH = "CS2 HDRI Light Path"
_NODE_CAM_MIX = "CS2 HDRI Camera Mix"
_NODE_OUTPUT = "CS2 HDRI Output"

_BLUR_LIGHT_WIDTH = 128
_BLUR_LIGHT_HEIGHT = 64
_BLUR_WIDTH = 64
_BLUR_HEIGHT = 32


def world_name(label: str) -> str:
    return f"{HDRI_WORLD_PREFIX}{label}"


def is_standalone_hdri(world: bpy.types.World | None) -> bool:
    """True only for a standalone CS2/custom HDRI world created by this module (not map/live-map worlds)."""
    return bool(world is not None and world.get(HDRI_WORLD_PROP))


def _studio_wants_transparent(scene: bpy.types.Scene) -> bool:
    if scene is None:
        return False
    for col in scene.collection.children_recursive:
        if col.get("cs2rig_studio"):
            return str(col.get("cs2rig_studio_backdrop_mode", "")) == "shadow_catcher"
    return False


def sync_film_transparent(scene: bpy.types.Scene, *, studio_shadow_catcher: bool | None = None) -> None:
    """Single source of truth for scene.render.film_transparent across Studio shadow_catcher and HDRI transparent."""
    if scene is None:
        return
    studio_wants = _studio_wants_transparent(scene) if studio_shadow_catcher is None else bool(studio_shadow_catcher)
    hdri_wants = is_standalone_hdri(scene.world) and bg_mode(scene) == "transparent"
    if studio_wants or hdri_wants:
        if SCENE_PREV_FILM_TRANSPARENT_PROP not in scene.keys():
            scene[SCENE_PREV_FILM_TRANSPARENT_PROP] = bool(scene.render.film_transparent)
        scene.render.film_transparent = True
    elif SCENE_PREV_FILM_TRANSPARENT_PROP in scene.keys():
        scene.render.film_transparent = bool(scene[SCENE_PREV_FILM_TRANSPARENT_PROP])
        del scene[SCENE_PREV_FILM_TRANSPARENT_PROP]


def is_cs2_sky_world(world: bpy.types.World | None) -> bool:
    """True for a world this module made, or a loaded map's own sky world."""
    if world is None:
        return False
    if world.get(HDRI_WORLD_PROP) or world.get(MAP_NAME_PROP):
        return True
    return world.name.startswith(MAP_WORLD_PREFIX)


def has_hdri(scene: bpy.types.Scene) -> bool:
    """True when the scene's world is a CS2 sky this panel can drive."""
    if scene is None or not is_cs2_sky_world(scene.world):
        return False
    return _background(scene.world) is not None


def label(world: bpy.types.World | None) -> str:
    if world is None:
        return ""
    stored = str(world.get(HDRI_LABEL_PROP, ""))
    if stored:
        return stored
    if world.get("cs2rig_world_kind") == "probe":
        probe_label = str(world.get("cs2rig_probe_label", ""))
        if probe_label:
            return probe_label
    game_map = str(world.get(MAP_NAME_PROP, ""))
    if game_map:
        return hdri_core.label_for_map(game_map)
    return world.name.removeprefix(HDRI_WORLD_PREFIX).removeprefix(MAP_WORLD_PREFIX)


def key(world: bpy.types.World | None) -> str:
    """The catalogue key for this world's sky, or '' when it is not in the catalogue."""
    if world is None:
        return ""
    stored = str(world.get(HDRI_KEY_PROP, ""))
    if stored:
        return stored
    for prop in (HDRI_MATERIAL_PROP, MAP_MATERIAL_PROP):
        found = hdri_core.key_for_material(str(world.get(prop, "")))
        if found:
            return found
    return ""


def file_path(world: bpy.types.World | None) -> str:
    if world is None:
        return ""
    return str(world.get(HDRI_FILE_PROP, ""))


def strength(scene: bpy.types.Scene) -> float:
    """The Background node's strength, or the value the sky was made with."""
    background = _background(scene.world) if scene is not None else None
    if background is None:
        return base_strength(scene.world if scene is not None else None)
    return float(background.inputs["Strength"].default_value)


def base_strength(world: bpy.types.World | None) -> float:
    if world is None:
        return DEFAULT_STRENGTH
    stored = world.get(HDRI_BASE_STRENGTH_PROP)
    if stored is None:
        stored = world.get(MAP_STRENGTH_PROP)
    return float(stored) if stored is not None else DEFAULT_STRENGTH


def _ensure_world_tree(world: bpy.types.World) -> bpy.types.NodeTree | None:
    tree = world.node_tree
    if tree is None:
        try:
            world.use_nodes = True
        except AttributeError:
            pass
        tree = world.node_tree
    return tree


def _ensure_editable_world(scene: bpy.types.Scene) -> bpy.types.World | None:
    """Make a linked CS2 map/probe world local before mutating its nodes so edits survive save/reopen."""
    world = scene.world if scene is not None else None
    if world is None:
        return None
    if world.library is not None:
        local = world.make_local()
        local.use_fake_user = False
        scene.world = local
        return local
    return world


def set_strength(scene: bpy.types.Scene, value: float) -> bool:
    """Set the Background strength of the active CS2 sky world. True when it changed something."""
    world = _ensure_editable_world(scene)
    background = _background(world) if world is not None else None
    if background is None:
        return False
    val = max(0.0, float(value))
    background.inputs["Strength"].default_value = val
    tree = world.node_tree if world is not None else None
    if tree is not None:
        base_node = tree.nodes.get("CS2 Lightmap Sky Base")
        if base_node is not None and base_node.outputs:
            try:
                base_node.outputs[0].default_value = val
            except Exception:
                pass
        cam_bg = tree.nodes.get(_NODE_BG_CAM)
        if cam_bg is not None:
            cam_bg.inputs["Strength"].default_value = val
    return True


def rotation(scene: bpy.types.Scene) -> float:
    """The active CS2 sky's Mapping node Z rotation in degrees."""
    mapping = _mapping(scene.world) if scene is not None else None
    if mapping is None:
        return base_rotation(scene.world if scene is not None else None)
    return math.degrees(float(mapping.inputs["Rotation"].default_value[2]))


def rotation_offset(scene: bpy.types.Scene) -> float:
    """How far the sky has been turned from the orientation its material gives it."""
    if scene is None:
        return 0.0
    return rotation(scene) - base_rotation(scene.world)


def base_rotation(world: bpy.types.World | None) -> float:
    if world is None:
        return hdri_core.DEFAULT_ROTATION
    stored = world.get(HDRI_BASE_ROTATION_PROP)
    if stored is None:
        stored = world.get(MAP_ROTATION_PROP)
    return float(stored) if stored is not None else hdri_core.DEFAULT_ROTATION


def set_rotation(scene: bpy.types.Scene, offset: float) -> bool:
    """Turn the active CS2 sky by `offset` degrees about Z, keeping its authored orientation."""
    world = _ensure_editable_world(scene)
    mapping = _mapping(world) if world is not None else None
    if mapping is None:
        return False
    angle = math.radians(base_rotation(world) + float(offset))
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, angle)
    return True


def temperature(scene: bpy.types.Scene) -> float:
    world = scene.world if scene is not None else None
    if world is None:
        return hdri_core.DEFAULT_TEMPERATURE
    stored = world.get(HDRI_TEMPERATURE_PROP)
    if stored is None:
        return hdri_core.DEFAULT_TEMPERATURE
    return float(stored)


def set_temperature(scene: bpy.types.Scene, kelvin: float) -> bool:
    """Apply a 6500K-normalized color temperature tint to standalone HDRI worlds."""
    world = _ensure_editable_world(scene)
    if not is_standalone_hdri(world):
        return False
    k = max(hdri_core.MIN_TEMPERATURE, min(hdri_core.MAX_TEMPERATURE, float(kelvin)))
    world[HDRI_TEMPERATURE_PROP] = k
    tint = hdri_core.temperature_tint(k)
    tree = world.node_tree
    if tree is None:
        return False
    changed = False
    for node_name in (_NODE_TINT_LIGHT, _NODE_TINT_CAM):
        node = tree.nodes.get(node_name)
        if node is not None:
            node.inputs[1].default_value = tint
            changed = True
    if not changed:
        _rebuild_world_nodes(world, scene)
        return True
    return changed


def bg_mode(scene: bpy.types.Scene) -> str:
    world = scene.world if scene is not None else None
    if world is None:
        return DEFAULT_BG_MODE
    stored = str(world.get(HDRI_BG_MODE_PROP, DEFAULT_BG_MODE))
    return stored if stored in hdri_core.BACKGROUND_MODES else DEFAULT_BG_MODE


def bg_blur(scene: bpy.types.Scene) -> float:
    world = scene.world if scene is not None else None
    if world is None:
        return DEFAULT_BG_BLUR
    stored = world.get(HDRI_BG_BLUR_PROP)
    return float(stored) if stored is not None else DEFAULT_BG_BLUR


def bg_color(scene: bpy.types.Scene) -> tuple[float, float, float]:
    world = scene.world if scene is not None else None
    if world is None:
        return DEFAULT_BG_COLOR
    stored = world.get(HDRI_BG_COLOR_PROP)
    if stored is not None and len(stored) >= 3:
        return (float(stored[0]), float(stored[1]), float(stored[2]))
    return DEFAULT_BG_COLOR


def _blur_weights(blur_val: float) -> tuple[float, float]:
    """Two-stage optical blur weights: 0..0.5 fades sharp->light, 0.5..1.0 fades light->heavy (zero ghosting)."""
    v = max(0.0, min(1.0, float(blur_val)))
    if v <= 0.5:
        return (v * 2.0, 0.0)
    return (1.0, (v - 0.5) * 2.0)


def set_bg_mode(scene: bpy.types.Scene, mode: str) -> bool:
    """Switch camera background mode ('hdri', 'blurred', 'solid', 'transparent') live on standalone HDRIs."""
    world = _ensure_editable_world(scene)
    if not is_standalone_hdri(world):
        return False
    chosen = mode if mode in hdri_core.BACKGROUND_MODES else DEFAULT_BG_MODE
    world[HDRI_BG_MODE_PROP] = chosen
    sync_film_transparent(scene)
    if world.node_tree is None:
        return False
    if world.node_tree.nodes.get(_NODE_CAM_MIX) is None or world.node_tree.nodes.get(_NODE_BLUR_MIX_LIGHT) is None:
        _rebuild_world_nodes(world, scene)
        return True
    _update_camera_branch(world)
    return True


def set_bg_blur(scene: bpy.types.Scene, blur: float) -> bool:
    """Adjust optical blur amount on camera rays (0..1) on standalone HDRIs."""
    world = _ensure_editable_world(scene)
    if not is_standalone_hdri(world):
        return False
    val = max(0.0, min(1.0, float(blur)))
    world[HDRI_BG_BLUR_PROP] = val
    tree = world.node_tree
    if tree is None:
        return False
    mix_light = tree.nodes.get(_NODE_BLUR_MIX_LIGHT)
    mix_heavy = tree.nodes.get(_NODE_BLUR_MIX)
    if mix_heavy is None:
        return False
    if bg_mode(scene) == "blurred":
        w_light, w_heavy = _blur_weights(val)
    else:
        w_light, w_heavy = (0.0, 0.0)
    if mix_light is not None:
        mix_light.inputs["Factor"].default_value = w_light
    mix_heavy.inputs["Factor"].default_value = w_heavy
    return True


def set_bg_color(scene: bpy.types.Scene, color: tuple[float, float, float]) -> bool:
    """Set the solid camera backdrop RGB color while preserving HDRI lighting on standalone HDRIs."""
    world = _ensure_editable_world(scene)
    if not is_standalone_hdri(world):
        return False
    rgb = (
        max(0.0, min(1.0, float(color[0]))),
        max(0.0, min(1.0, float(color[1]))),
        max(0.0, min(1.0, float(color[2]))),
    )
    world[HDRI_BG_COLOR_PROP] = list(rgb)
    tree = world.node_tree
    if tree is None:
        return False
    solid = tree.nodes.get(_NODE_BG_SOLID)
    if solid is not None:
        solid.inputs["Color"].default_value = (*rgb, 1.0)
        return True
    return False


def _downsample_image(arr: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Resample an (H, W, 4) float32 image to (out_h, out_w, 4) with area-averaging when shrinking."""
    in_h, in_w, channels = arr.shape
    if in_h == out_h and in_w == out_w:
        return arr.copy()
    if in_h >= out_h and in_w >= out_w:
        y_edges = np.linspace(0, in_h, out_h + 1, dtype=np.int32)
        x_edges = np.linspace(0, in_w, out_w + 1, dtype=np.int32)
        # Fast exact block mean when divisible, otherwise slice-mean.
        if in_h % out_h == 0 and in_w % out_w == 0:
            ky = in_h // out_h
            kx = in_w // out_w
            return arr.reshape(out_h, ky, out_w, kx, channels).mean(axis=(1, 3), dtype=np.float32)
        out = np.empty((out_h, out_w, channels), dtype=np.float32)
        for yi in range(out_h):
            y0, y1 = int(y_edges[yi]), max(int(y_edges[yi]) + 1, int(y_edges[yi + 1]))
            row_band = arr[y0:y1].mean(axis=0, dtype=np.float32)
            for xi in range(out_w):
                x0, x1 = int(x_edges[xi]), max(int(x_edges[xi]) + 1, int(x_edges[xi + 1]))
                out[yi, xi] = row_band[x0:x1].mean(axis=0, dtype=np.float32)
        return out
    ys = np.clip((np.arange(out_h, dtype=np.float32) + 0.5) * (in_h / out_h) - 0.5, 0, in_h - 1).astype(np.int32)
    xs = np.clip((np.arange(out_w, dtype=np.float32) + 0.5) * (in_w / out_w) - 0.5, 0, in_w - 1).astype(np.int32)
    return arr[np.ix_(ys, xs)].copy()


def _gaussian_blur_equirect(arr: np.ndarray, passes: int = 4) -> np.ndarray:
    """Separable 5-tap Gaussian blur with seamless horizontal wrap and clamped poles."""
    cur = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=True)
    np.maximum(cur, 0.0, out=cur)
    w0, w1, w2 = np.float32(1.0 / 16.0), np.float32(4.0 / 16.0), np.float32(6.0 / 16.0)
    for _ in range(passes):
        # Horizontal pass (wrap around 360 degrees).
        horiz = (
            w0 * np.roll(cur, -2, axis=1)
            + w1 * np.roll(cur, -1, axis=1)
            + w2 * cur
            + w1 * np.roll(cur, 1, axis=1)
            + w0 * np.roll(cur, 2, axis=1)
        )
        # Vertical pass (clamp at zenith/nadir poles).
        padded = np.pad(horiz, ((2, 2), (0, 0), (0, 0)), mode="edge")
        cur = (
            w0 * padded[:-4]
            + w1 * padded[1:-3]
            + w2 * padded[2:-2]
            + w1 * padded[3:-1]
            + w0 * padded[4:]
        )
    return cur


def _blur_source_sig(sharp_img: bpy.types.Image) -> str:
    return f"{sharp_img.filepath or sharp_img.name}|{int(sharp_img.size[0])}x{int(sharp_img.size[1])}"


def _ensure_blur_image(
    sharp_img: bpy.types.Image,
    sky_label: str,
    *,
    width: int = _BLUR_WIDTH,
    height: int = _BLUR_HEIGHT,
    passes: int = 5,
    suffix: str = "Blur",
) -> bpy.types.Image | None:
    """Create or refresh a packed smoothly blurred linear float copy of `sharp_img`."""
    if sharp_img is None:
        return None
    src_w, src_h = int(sharp_img.size[0]), int(sharp_img.size[1])
    if src_w <= 0 or src_h <= 0:
        return None
    sig = _blur_source_sig(sharp_img)
    blur_name = f"CS2 HDRI {sky_label} {suffix}"
    existing = bpy.data.images.get(blur_name)
    if (
        existing is not None
        and existing.get(HDRI_BLUR_IMAGE_PROP)
        and tuple(existing.size) == (width, height)
        and str(existing.get(HDRI_BLUR_SOURCE_PROP, "")) == sig
    ):
        return existing

    buf = np.empty(src_w * src_h * 4, dtype=np.float32)
    sharp_img.pixels.foreach_get(buf)
    arr = buf.reshape(src_h, src_w, 4)
    small = _downsample_image(arr, height, width)
    blurred = _gaussian_blur_equirect(small, passes=passes)
    blurred[:, :, 3] = 1.0

    if existing is not None and existing.get(HDRI_BLUR_IMAGE_PROP) and tuple(existing.size) == (width, height):
        blur_img = existing
    else:
        blur_img = bpy.data.images.new(
            blur_name,
            width=width,
            height=height,
            alpha=False,
            float_buffer=True,
        )
        blur_img[HDRI_BLUR_IMAGE_PROP] = True
    blur_img[HDRI_BLUR_SOURCE_PROP] = sig
    try:
        blur_img.colorspace_settings.name = "Linear Rec.709"
    except TypeError:
        pass
    blur_img.pixels.foreach_set(blurred.ravel())
    blur_img.pack()
    return blur_img


def _update_camera_branch(world: bpy.types.World) -> None:
    """Wire the camera-ray shader branch for the world's current `bg_mode`, `bg_blur`, and `bg_color`."""
    tree = world.node_tree
    if tree is None:
        return
    nodes = tree.nodes
    links = tree.links
    cam_mix = nodes.get(_NODE_CAM_MIX)
    bg_light = nodes.get(_NODE_BG_LIGHT)
    bg_cam = nodes.get(_NODE_BG_CAM)
    bg_solid = nodes.get(_NODE_BG_SOLID)
    blur_mix_light = nodes.get(_NODE_BLUR_MIX_LIGHT)
    blur_mix = nodes.get(_NODE_BLUR_MIX)
    env_sharp = nodes.get(_NODE_ENV_SHARP)
    env_blur_light = nodes.get(_NODE_ENV_BLUR_LIGHT)
    env_blur = nodes.get(_NODE_ENV_BLUR)
    if cam_mix is None or bg_light is None or bg_cam is None or bg_solid is None:
        return

    mode = str(world.get(HDRI_BG_MODE_PROP, DEFAULT_BG_MODE))
    blur_val = float(world.get(HDRI_BG_BLUR_PROP, DEFAULT_BG_BLUR))
    stored_color = world.get(HDRI_BG_COLOR_PROP)
    rgb = (
        (float(stored_color[0]), float(stored_color[1]), float(stored_color[2]))
        if stored_color is not None and len(stored_color) >= 3
        else DEFAULT_BG_COLOR
    )
    bg_solid.inputs["Color"].default_value = (*rgb, 1.0)

    for link in list(cam_mix.inputs[2].links):
        links.remove(link)

    if mode == "solid":
        if blur_mix_light is not None:
            blur_mix_light.inputs["Factor"].default_value = 0.0
        if blur_mix is not None:
            blur_mix.inputs["Factor"].default_value = 0.0
        links.new(bg_solid.outputs["Background"], cam_mix.inputs[2])
    elif mode == "blurred":
        if env_sharp is not None and env_sharp.image is not None:
            if env_blur_light is not None:
                env_blur_light.image = _ensure_blur_image(
                    env_sharp.image,
                    label(world),
                    width=_BLUR_LIGHT_WIDTH,
                    height=_BLUR_LIGHT_HEIGHT,
                    passes=2,
                    suffix="BlurLight",
                )
            if env_blur is not None:
                env_blur.image = _ensure_blur_image(
                    env_sharp.image,
                    label(world),
                    width=_BLUR_WIDTH,
                    height=_BLUR_HEIGHT,
                    passes=5,
                    suffix="Blur",
                )
        w_light, w_heavy = _blur_weights(blur_val)
        if blur_mix_light is not None:
            blur_mix_light.inputs["Factor"].default_value = w_light
        if blur_mix is not None:
            blur_mix.inputs["Factor"].default_value = w_heavy
        links.new(bg_cam.outputs["Background"], cam_mix.inputs[2])
    else:
        if blur_mix_light is not None:
            blur_mix_light.inputs["Factor"].default_value = 0.0
        if blur_mix is not None:
            blur_mix.inputs["Factor"].default_value = 0.0
        links.new(bg_light.outputs["Background"], cam_mix.inputs[2])


def _build_world_nodes(
    world: bpy.types.World,
    image: bpy.types.Image,
    *,
    strength_val: float,
    rotation_deg: float,
    temperature_k: float,
    mode: str,
    blur_val: float,
    color_rgb: tuple[float, float, float],
) -> None:
    tree = _ensure_world_tree(world)
    if tree is None:
        return
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    coord = nodes.new("ShaderNodeTexCoord")
    coord.location = (-1140.0, 0.0)

    mapping = nodes.new("ShaderNodeMapping")
    mapping.name = _NODE_ROTATION
    mapping.label = "Rotation"
    mapping.location = (-940.0, 0.0)
    mapping.vector_type = "VECTOR"
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(rotation_deg))
    links.new(coord.outputs["Generated"], mapping.inputs["Vector"])

    env_sharp = nodes.new("ShaderNodeTexEnvironment")
    env_sharp.name = _NODE_ENV_SHARP
    env_sharp.location = (-680.0, 160.0)
    env_sharp.projection = "EQUIRECTANGULAR"
    env_sharp.interpolation = "Linear"
    env_sharp.image = image
    links.new(mapping.outputs["Vector"], env_sharp.inputs["Vector"])

    env_blur_light = nodes.new("ShaderNodeTexEnvironment")
    env_blur_light.name = _NODE_ENV_BLUR_LIGHT
    env_blur_light.location = (-680.0, -80.0)
    env_blur_light.projection = "EQUIRECTANGULAR"
    env_blur_light.interpolation = "Cubic"
    if mode == "blurred":
        env_blur_light.image = _ensure_blur_image(
            image,
            label(world),
            width=_BLUR_LIGHT_WIDTH,
            height=_BLUR_LIGHT_HEIGHT,
            passes=2,
            suffix="BlurLight",
        )
    links.new(mapping.outputs["Vector"], env_blur_light.inputs["Vector"])

    env_blur = nodes.new("ShaderNodeTexEnvironment")
    env_blur.name = _NODE_ENV_BLUR
    env_blur.location = (-680.0, -320.0)
    env_blur.projection = "EQUIRECTANGULAR"
    env_blur.interpolation = "Cubic"
    if mode == "blurred":
        env_blur.image = _ensure_blur_image(
            image,
            label(world),
            width=_BLUR_WIDTH,
            height=_BLUR_HEIGHT,
            passes=5,
            suffix="Blur",
        )
    links.new(mapping.outputs["Vector"], env_blur.inputs["Vector"])

    tint = hdri_core.temperature_tint(temperature_k)

    tint_light = nodes.new("ShaderNodeVectorMath")
    tint_light.name = _NODE_TINT_LIGHT
    tint_light.operation = "MULTIPLY"
    tint_light.location = (-360.0, 180.0)
    tint_light.inputs[1].default_value = tint
    links.new(env_sharp.outputs["Color"], tint_light.inputs[0])

    bg_light = nodes.new("ShaderNodeBackground")
    bg_light.name = _NODE_BG_LIGHT
    bg_light.location = (-140.0, 180.0)
    bg_light.inputs["Strength"].default_value = max(0.0, float(strength_val))
    links.new(tint_light.outputs["Vector"], bg_light.inputs["Color"])

    w_light, w_heavy = _blur_weights(blur_val) if mode == "blurred" else (0.0, 0.0)

    blur_mix_light = nodes.new("ShaderNodeMix")
    blur_mix_light.name = _NODE_BLUR_MIX_LIGHT
    blur_mix_light.data_type = "RGBA"
    blur_mix_light.blend_type = "MIX"
    blur_mix_light.clamp_factor = True
    blur_mix_light.clamp_result = False
    blur_mix_light.location = (-440.0, -40.0)
    blur_mix_light.inputs["Factor"].default_value = w_light
    links.new(env_sharp.outputs["Color"], blur_mix_light.inputs["A"])
    links.new(env_blur_light.outputs["Color"], blur_mix_light.inputs["B"])

    blur_mix = nodes.new("ShaderNodeMix")
    blur_mix.name = _NODE_BLUR_MIX
    blur_mix.data_type = "RGBA"
    blur_mix.blend_type = "MIX"
    blur_mix.clamp_factor = True
    blur_mix.clamp_result = False
    blur_mix.location = (-300.0, -140.0)
    blur_mix.inputs["Factor"].default_value = w_heavy
    links.new(blur_mix_light.outputs["Result"], blur_mix.inputs["A"])
    links.new(env_blur.outputs["Color"], blur_mix.inputs["B"])

    tint_cam = nodes.new("ShaderNodeVectorMath")
    tint_cam.name = _NODE_TINT_CAM
    tint_cam.operation = "MULTIPLY"
    tint_cam.location = (-140.0, -140.0)
    tint_cam.inputs[1].default_value = tint
    links.new(blur_mix.outputs["Result"], tint_cam.inputs[0])

    bg_cam = nodes.new("ShaderNodeBackground")
    bg_cam.name = _NODE_BG_CAM
    bg_cam.location = (40.0, -140.0)
    bg_cam.inputs["Strength"].default_value = max(0.0, float(strength_val))
    links.new(tint_cam.outputs["Vector"], bg_cam.inputs["Color"])

    bg_solid = nodes.new("ShaderNodeBackground")
    bg_solid.name = _NODE_BG_SOLID
    bg_solid.location = (40.0, -300.0)
    bg_solid.inputs["Color"].default_value = (*color_rgb, 1.0)
    bg_solid.inputs["Strength"].default_value = 1.0

    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = _NODE_LIGHT_PATH
    light_path.location = (40.0, 380.0)

    cam_mix = nodes.new("ShaderNodeMixShader")
    cam_mix.name = _NODE_CAM_MIX
    cam_mix.location = (260.0, 120.0)
    links.new(light_path.outputs["Is Camera Ray"], cam_mix.inputs["Fac"])
    links.new(bg_light.outputs["Background"], cam_mix.inputs[1])

    output = nodes.new("ShaderNodeOutputWorld")
    output.name = _NODE_OUTPUT
    output.location = (480.0, 120.0)
    links.new(cam_mix.outputs["Shader"], output.inputs["Surface"])

    _update_camera_branch(world)


def _rebuild_world_nodes(world: bpy.types.World, scene: bpy.types.Scene) -> None:
    """Upgrade a legacy standalone HDRI world in-place to support tint and camera background modes."""
    if not is_standalone_hdri(world):
        return
    img = _image(world)
    if img is None:
        return
    cur_strength = strength(scene)
    cur_rot = rotation(scene)
    cur_temp = temperature(scene)
    cur_mode = bg_mode(scene)
    cur_blur = bg_blur(scene)
    cur_color = bg_color(scene)
    _build_world_nodes(
        world,
        img,
        strength_val=cur_strength,
        rotation_deg=cur_rot,
        temperature_k=cur_temp,
        mode=cur_mode,
        blur_val=cur_blur,
        color_rgb=cur_color,
    )


def apply(scene: bpy.types.Scene, sky: Sky) -> bpy.types.World:
    """Put this sky on the scene, packed and ready to render."""
    previous = scene.world

    world = bpy.data.worlds.get(world_name(sky.label))
    if world is None or not world.get(HDRI_WORLD_PROP):
        world = bpy.data.worlds.new(world_name(sky.label))
    if previous is not None and previous is not world:
        if previous.get(HDRI_WORLD_PROP):
            world[HDRI_PREV_WORLD_PROP] = str(previous.get(HDRI_PREV_WORLD_PROP, ""))
        else:
            world[HDRI_PREV_WORLD_PROP] = previous.name
    elif previous is None:
        world[HDRI_PREV_WORLD_PROP] = ""

    world[HDRI_WORLD_PROP] = True
    world[HDRI_KEY_PROP] = sky.key
    world[HDRI_LABEL_PROP] = sky.label
    world[HDRI_MATERIAL_PROP] = sky.material
    world[HDRI_TEXTURE_PROP] = sky.texture
    world[HDRI_FILE_PROP] = sky.file
    world[HDRI_CATEGORY_PROP] = sky.category
    world[HDRI_SOURCE_KIND_PROP] = sky.source_kind
    world[HDRI_BASE_STRENGTH_PROP] = float(sky.strength)
    world[HDRI_BASE_ROTATION_PROP] = float(sky.rotation)
    world[HDRI_TEMPERATURE_PROP] = hdri_core.DEFAULT_TEMPERATURE
    world[HDRI_BG_MODE_PROP] = DEFAULT_BG_MODE
    world[HDRI_BG_BLUR_PROP] = DEFAULT_BG_BLUR
    world[HDRI_BG_COLOR_PROP] = list(DEFAULT_BG_COLOR)
    if HDRI_PREV_FILM_TRANSPARENT_PROP in world.keys():
        del world[HDRI_PREV_FILM_TRANSPARENT_PROP]
    # The same names a built map's sky world carries, so both read alike.
    world[MAP_MATERIAL_PROP] = sky.material
    world[MAP_TEXTURE_PROP] = sky.texture
    world[MAP_STRENGTH_PROP] = float(sky.strength)
    world[MAP_ROTATION_PROP] = float(sky.rotation)

    image = _load_image(sky)
    _build_world_nodes(
        world,
        image,
        strength_val=sky.strength,
        rotation_deg=sky.rotation,
        temperature_k=hdri_core.DEFAULT_TEMPERATURE,
        mode=DEFAULT_BG_MODE,
        blur_val=DEFAULT_BG_BLUR,
        color_rgb=DEFAULT_BG_COLOR,
    )

    scene.world = world
    sync_film_transparent(scene)
    if previous is not None and previous is not world and previous.get(HDRI_WORLD_PROP) and previous.users == 0:
        old_images = _all_images(previous)
        bpy.data.worlds.remove(previous)
        for old_img in old_images:
            if old_img.users == 0:
                bpy.data.images.remove(old_img)
    return world


def remove(scene: bpy.types.Scene) -> bool:
    """Take the active standalone CS2/custom HDRI off the scene and restore what was there before."""
    world = scene.world if scene is not None else None
    if not is_standalone_hdri(world):
        return False
    if HDRI_PREV_FILM_TRANSPARENT_PROP in world.keys():
        del world[HDRI_PREV_FILM_TRANSPARENT_PROP]
    previous_name = str(world.get(HDRI_PREV_WORLD_PROP, ""))
    previous = bpy.data.worlds.get(previous_name) if previous_name else None
    scene.world = previous if previous is not None and previous is not world else None
    sync_film_transparent(scene)
    if world.users == 0:
        images = _all_images(world)
        bpy.data.worlds.remove(world)
        for img in images:
            if img.users == 0:
                bpy.data.images.remove(img)
    return True


def ensure_thumbnail(
    src_path: Path,
    thumb_path: Path,
    width: int = 256,
    height: int = 128,
) -> Path | None:
    """Generate a tonemapped sRGB PNG preview of an EXR/HDR file, leaving zero orphan Blender images."""
    src = Path(src_path)
    dst = Path(thumb_path)
    if not src.is_file():
        return None
    try:
        if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime:
            return dst
    except OSError:
        pass

    temp_img = None
    try:
        temp_img = bpy.data.images.load(str(src), check_existing=False)
        img_w, img_h = int(temp_img.size[0]), int(temp_img.size[1])
        if img_w <= 0 or img_h <= 0:
            return None
        buf = np.empty(img_w * img_h * 4, dtype=np.float32)
        temp_img.pixels.foreach_get(buf)
        arr = buf.reshape(img_h, img_w, 4)
        # Flip vertically: Blender stores row 0 at bottom, PNG expects row 0 at top.
        arr = arr[::-1]
        small = _downsample_image(arr, height, width)
        rgb = np.nan_to_num(small[:, :, :3], nan=0.0, posinf=0.0, neginf=0.0)
        np.maximum(rgb, 0.0, out=rgb)
        # Gentle exposure normalization + Reinhard tonemap + sRGB transfer.
        lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
        median_lum = float(np.percentile(lum, 60)) if lum.size else 0.0
        scale = 0.35 / max(median_lum, 0.05)
        scale = max(0.25, min(4.0, scale))
        mapped = (rgb * scale) / (1.0 + rgb * scale)
        srgb = np.where(
            mapped <= 0.0031308,
            12.92 * mapped,
            1.055 * np.power(np.maximum(mapped, 0.0), 1.0 / 2.4) - 0.055,
        )
        rgba = np.empty((height, width, 4), dtype=np.float32)
        rgba[:, :, :3] = np.clip(srgb, 0.0, 1.0)
        rgba[:, :, 3] = 1.0
        dst.parent.mkdir(parents=True, exist_ok=True)
        png_core.write(dst, rgba)
        return dst
    except (RuntimeError, OSError, ValueError):
        return None
    finally:
        if temp_img is not None:
            try:
                bpy.data.images.remove(temp_img)
            except ReferenceError:
                pass


def _load_image(sky: Sky) -> bpy.types.Image:
    """The sky's EXR/HDR, packed so the .blend keeps it without the cache."""
    image = bpy.data.images.load(sky.file, check_existing=True)
    if int(image.size[0]) <= 0 or int(image.size[1]) <= 0:
        if image.users == 0:
            bpy.data.images.remove(image)
        raise hdri_core.SkyError(f"Could not decode HDRI image: {sky.file}")
    image.name = f"CS2 HDRI {sky.label}"
    try:
        image.colorspace_settings.name = "Linear Rec.709"
    except TypeError:
        pass
    if image.packed_file is None:
        image.pack()
    return image


def _image(world: bpy.types.World) -> bpy.types.Image | None:
    tree = world.node_tree
    if tree is None:
        return None
    sharp = tree.nodes.get(_NODE_ENV_SHARP)
    if sharp is not None and sharp.image is not None:
        return sharp.image
    return next((node.image for node in tree.nodes if node.type == "TEX_ENVIRONMENT" and node.image is not None), None)


def _all_images(world: bpy.types.World) -> list[bpy.types.Image]:
    tree = world.node_tree
    if tree is None:
        return []
    found: list[bpy.types.Image] = []
    seen: set[int] = set()
    for node in tree.nodes:
        if node.type == "TEX_ENVIRONMENT" and node.image is not None:
            ptr = node.image.as_pointer()
            if ptr not in seen:
                seen.add(ptr)
                found.append(node.image)
    return found


def _background(world: bpy.types.World | None) -> bpy.types.ShaderNodeBackground | None:
    tree = world.node_tree if world is not None else None
    if tree is None:
        return None
    named = tree.nodes.get(_NODE_BG_LIGHT)
    if named is not None:
        return named
    output = next((node for node in tree.nodes if node.type == "OUTPUT_WORLD"), None)
    node = None
    if output is not None and output.inputs["Surface"].is_linked:
        node = _upstream(output.inputs["Surface"], ("BACKGROUND",))
    if node is not None:
        return node
    return next((node for node in tree.nodes if node.type == "BACKGROUND"), None)


def _mapping(world: bpy.types.World | None) -> bpy.types.ShaderNodeMapping | None:
    tree = world.node_tree if world is not None else None
    if tree is None:
        return None
    named = tree.nodes.get(_NODE_ROTATION)
    if named is not None:
        return named
    environment = next((node for node in tree.nodes if node.type == "TEX_ENVIRONMENT"), None)
    if environment is not None and environment.inputs["Vector"].is_linked:
        node = _upstream(environment.inputs["Vector"], ("MAPPING",))
        if node is not None:
            return node
    return next((node for node in tree.nodes if node.type == "MAPPING"), None)


def _upstream(socket, wanted: tuple[str, ...], depth: int = 8):
    """Follow a linked input back through shader nodes until one of `wanted` types is found."""
    node = socket.links[0].from_node if socket.links else None
    while node is not None and depth > 0:
        if node.type in wanted:
            return node
        following = None
        for entry in node.inputs:
            if entry.is_linked:
                following = entry.links[0].from_node
                break
        node = following
        depth -= 1
    return None
