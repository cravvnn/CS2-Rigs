"""Headless Blender check for v0.7.0 Track A: animated map props, live wetness and fog.

    blender --background --factory-startup --python tools/mapbuild_live_check.py -- [out_dir]

Uses the real CS2 install, Source2Viewer-CLI and map_build.py:
- fog extraction on de_dust2.vpk / de_mirage.vpk / de_inferno.vpk and a fog.json cache round-trip;
- real animated `prop_dynamic` extraction from de_mirage, clip export of the ceiling fan,
  map_build.build() creating `<map>_animated` with Blender 5.3 channelbag CYCLES modifiers,
  then linked-library save/reopen bone motion and looping past the clip end;
- a zero-prop map build creating no empty `_animated` collection;
- the shared `CS2_Live_Wetness` node group on a Principled material, exact identity at
  cs2_wetness = 0.0 and wet roughness + world-space upward normal flattening at 1.0,
  rendered through Cycles from a linked library material.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from pathlib import Path

import bpy

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "cs2_rigs"))
import map_build  # noqa: E402
from core import cache as cache_mod  # noqa: E402
from core import converter as converter_mod  # noqa: E402
from core import download, maplib, maplights, maplive, steam  # noqa: E402
from core.converter import Converter  # noqa: E402

FAN_MODEL = "models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl"
CLOTH_MODEL = "models/props/gg_vietnam/cloth03.vmdl"

args = [arg for arg in sys.argv[sys.argv.index("--") + 1 :] if not arg.startswith("--")]
out_dir = Path(args[0]) if args else Path(tempfile.gettempdir()) / "cs2rig_mapbuild_live_check"
out_dir.mkdir(parents=True, exist_ok=True)


def section(title: str) -> None:
    print(f"\n== {title} ==")


def quat_angle(a, b) -> float:
    length_a = math.sqrt(sum(x * x for x in a))
    length_b = math.sqrt(sum(y * y for y in b))
    if length_a <= 1e-12 or length_b <= 1e-12:
        return 0.0
    dot = abs(sum(x * y for x, y in zip(a, b)) / (length_a * length_b))
    dot = max(-1.0, min(1.0, dot))
    return 2.0 * math.acos(dot)


def bone_quat(scene, armature, bone_name: str, frame: float):
    whole = int(math.floor(frame))
    scene.frame_set(whole, subframe=float(frame - whole))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = armature.evaluated_get(depsgraph)
    return tuple(evaluated.pose.bones[bone_name].rotation_quaternion)


def layer_collection_for(view_layer, collection):
    pending = [view_layer.layer_collection]
    while pending:
        layer = pending.pop()
        if layer.collection == collection:
            return layer
        pending.extend(layer.children)
    return None


def find_install():
    install = steam.find_install(os.environ.get("CS2RIG_GAME_DIR") or None)
    assert install is not None and install.is_valid(), "Counter-Strike 2 was not found"
    return install


def find_converter(install) -> Converter:
    cli = converter_mod.find_cli(os.environ.get("CS2RIG_S2V_CLI") or None)
    if cli is None:
        root = Path(os.environ.get("CS2RIG_CACHE_DIR") or cache_mod.default_cache_root())
        cli = download.installed_cli(cache_mod.Cache(root, install.version()).tools_dir)
    assert cli is not None and Path(cli).is_file(), "Source2Viewer-CLI was not found"
    return Converter(cli)


def check_fog(install, converter: Converter) -> dict:
    section("Fog extraction (real map VPKs)")
    dust2_pkg = install.maps_dir / "de_dust2.vpk"
    mirage_pkg = install.maps_dir / "de_mirage.vpk"
    inferno_pkg = install.maps_dir / "de_inferno.vpk"
    for package in (dust2_pkg, mirage_pkg, inferno_pkg):
        assert package.is_file(), f"missing {package}"

    dust2 = maplive.extract_fog(converter, dust2_pkg, "de_dust2")
    assert dust2 is not None and dust2.source == "env_cubemap_fog", dust2
    assert abs(dust2.start - 13.0048) < 0.01, dust2
    assert abs(dust2.end - 228.6) < 0.05, dust2
    assert abs(dust2.max_opacity - 0.5) < 1e-6 and abs(dust2.falloff - 1.3) < 1e-6 and dust2.color is None
    print(f"FOG de_dust2: {dust2}")

    mirage = maplive.extract_fog(converter, mirage_pkg, "de_mirage")
    assert mirage is not None and mirage.source == "env_cubemap_fog", mirage
    assert abs(mirage.start - 9.7536) < 0.01 and abs(mirage.end - 203.2) < 0.05, mirage
    assert abs(mirage.max_opacity - 1.0) < 1e-6 and abs(mirage.falloff - 1.6) < 1e-6 and mirage.color is None
    print(f"FOG de_mirage: {mirage}")

    inferno = maplive.extract_fog(converter, inferno_pkg, "de_inferno")
    assert inferno is not None and inferno.source == "env_gradient_fog", inferno
    assert inferno.color is not None and len(inferno.color) == 3
    assert abs(inferno.start - 12.7) < 0.01 and abs(inferno.end - 381.0) < 0.05, inferno
    assert inferno.color[2] > inferno.color[1] > inferno.color[0]
    print(f"FOG de_inferno: {inferno}")

    cache_path = out_dir / "fog.json"
    maplive.write_fog_cache(cache_path, mirage, mirage_pkg, "check-game")
    assert maplive.read_fog_cache(cache_path, mirage_pkg, "check-game") == mirage
    assert maplive.read_fog_cache(cache_path, mirage_pkg, "other-game") is None
    assert maplive.load_fog_cache(cache_path) == mirage
    print("FOG cache round-trip ok:", cache_path)
    return {"de_dust2": dust2, "de_mirage": mirage, "de_inferno": inferno}


def check_animated_props(install, converter: Converter, fog: dict) -> Path:
    section("Animated prop extraction + map_build animation library")
    mirage_pkg = install.maps_dir / "de_mirage.vpk"

    text = converter.dump(mirage_pkg, "maps/de_mirage/entities/default_ents.vents_c")
    entities = maplights.parse_entities(text)
    props = maplive.animated_props_from_entities(entities)
    assert len(props) == 4, [(prop.model, prop.clip) for prop in props]
    assert [prop.base for prop in props] == ["inferno_ceiling_fan"] * 3 + ["cloth03"]
    assert [prop.clip for prop in props] == ["idle", "idle", "idle", "sway"]
    assert all(prop.loop for prop in props)
    assert maplive.unique_prop_models(props) == [FAN_MODEL, CLOTH_MODEL]
    print("PROPS entities:", [(prop.base, prop.clip, prop.loop, [round(v, 2) for v in prop.blender_origin]) for prop in props])

    dust2_entities = maplights.parse_entities(
        converter.dump(install.maps_dir / "de_dust2.vpk", "maps/de_dust2/entities/default_ents.vents_c")
    )
    assert maplive.animated_props_from_entities(dust2_entities) == []

    extract_dir = out_dir / "extract"
    extras = maplights.extract(converter, mirage_pkg, install.main_package, "de_mirage", extract_dir / "sky", None)
    manifest = extras.as_dict()
    assert manifest["version"] == maplights.MANIFEST_VERSION, manifest["version"]
    assert manifest["fog"] is not None and manifest["fog"]["source"] == "env_cubemap_fog"
    assert len(manifest["animated_props"]) == 4
    fan_entry = next(item for item in manifest["animated_props"] if item["model"] == FAN_MODEL)
    cloth_entry = next(item for item in manifest["animated_props"] if item["model"] == CLOTH_MODEL)
    fan_glb = Path(fan_entry["file"])
    cloth_glb = Path(cloth_entry["file"])
    assert fan_glb.is_file() and cloth_glb.is_file(), (fan_glb, cloth_glb)
    assert out_dir / "extract" / "props" in fan_glb.parents and out_dir / "extract" / "props" in cloth_glb.parents
    print("PROPS exported clips:", fan_glb.name, fan_glb.stat().st_size, "bytes;", cloth_glb.name, cloth_glb.stat().st_size, "bytes")

    # A map-like glb of the fan without animations (as the real map glb carries no actions).
    map_glb_dir = out_dir / "fan_map_glb"
    map_glb = converter.export(install.main_package, FAN_MODEL, map_glb_dir, clips=(), materials=False)
    extras_path = out_dir / "check_fan_extras.json"
    extras_data = {
        "version": 3,
        "sky": None,
        "lights": [],
        "probes": [],
        "fog": fog["de_mirage"].as_dict(),
        "animated_props": [
            {
                "model": FAN_MODEL,
                "clip": "idle",
                "loop": True,
                "origin": [0.0, 0.0, 0.0],
                "blender_origin": [0.0, 0.0, 0.0],
                "angles": [0.0, 0.0, 0.0],
                "scales": [1.0, 1.0, 1.0],
                "file": str(fan_glb),
            }
        ],
    }
    extras_path.write_text(json.dumps(extras_data), encoding="utf-8")

    # v2 extras files still load; v1 files are rejected.
    v2_path = out_dir / "v2_extras.json"
    v2_path.write_text(json.dumps({"version": 2}), encoding="utf-8")
    v1_path = out_dir / "v1_extras.json"
    v1_path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert map_build._read_extras(v2_path) is not None
    assert map_build._read_extras(extras_path) is not None
    assert map_build._read_extras(v1_path) is None

    lib_path = out_dir / "check_fan.blend"
    counts = map_build.build(map_glb, lib_path, "check_fan", extras_path)
    print("PROPS build counts:", counts)

    bpy.ops.wm.open_mainfile(filepath=str(lib_path))
    assert maplib.STAMP_VERSION >= 6 and maplights.MANIFEST_VERSION >= 4
    top = bpy.data.collections["check_fan"]
    assert int(top[map_build.ANIMATED_COUNT_PROP]) == 1, top[map_build.ANIMATED_COUNT_PROP]
    assert top[map_build.WETNESS_READY_PROP] is True
    assert json.loads(top[map_build.FOG_PROP])["source"] == "env_cubemap_fog"
    summaries = json.loads(top[map_build.ANIMATED_PROPS_PROP])
    assert len(summaries) == 1 and summaries[0]["action"] == "idle"
    animated = bpy.data.collections.get("check_fan_animated")
    assert animated is not None and maplive.is_animated_collection(animated)
    assert animated.get(map_build.ANIMATED_COLLECTION_PROP) is True
    assert "check_fan_animated" in {child.name for child in top.children}
    armature = next(obj for obj in animated.objects if obj.type == "ARMATURE")
    assert armature[map_build.PROP_MODEL_PROP] == FAN_MODEL
    assert armature[map_build.PROP_CLIP_PROP] == "idle"
    assert bool(armature[map_build.PROP_LOOP_PROP]) is True
    child_meshes = [obj for obj in animated.objects if obj.type == "MESH"]
    assert child_meshes and all(obj.parent == armature for obj in child_meshes)
    animation = armature.animation_data
    assert animation is not None and animation.action is not None and animation.action.name == "idle"
    slot = animation.action_slot
    assert slot is not None and slot.target_id_type == "OBJECT"
    action = animation.action
    strip = action.layers[0].strips[0]
    channelbag = strip.channelbag(slot)
    assert channelbag is not None and len(channelbag.fcurves) > 0
    assert all(any(mod.type == "CYCLES" for mod in fc.modifiers) for fc in channelbag.fcurves)
    print(f"PROPS action {action.name}: {len(channelbag.fcurves)} fcurves, all CYCLES, range {tuple(action.curve_frame_range)}")

    scene = bpy.context.scene
    q1 = bone_quat(scene, armature, "joint2", 1.0)
    q11 = bone_quat(scene, armature, "joint2", 11.0)
    q12 = bone_quat(scene, armature, "joint2", 12.0)
    q21 = bone_quat(scene, armature, "joint2", 21.0)
    assert quat_angle(q1, q12) > 0.15, (q1, q12)
    assert quat_angle(q1, q11) > 0.15 and quat_angle(q11, q21) > 0.15
    period = float(action.curve_frame_range[1] - action.curve_frame_range[0])
    assert period > 10.0
    q_loop = bone_quat(scene, armature, "joint2", 1.0 + period)
    q_end = bone_quat(scene, armature, "joint2", 42.0)
    q_after = bone_quat(scene, armature, "joint2", 43.0)
    assert quat_angle(q1, q_loop) < 0.01, (q1, q_loop, period)
    assert quat_angle(q_end, q_after) > 0.15
    print(
        f"PROPS local motion: frame 1->12 {math.degrees(quat_angle(q1, q12)):.1f} deg, "
        f"looped at frame 1+{period:.3f} delta {math.degrees(quat_angle(q1, q_loop)):.4f} deg"
    )

    # Link the saved map library into a fresh scene, save, reopen and animate.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    with bpy.data.libraries.load(str(lib_path), link=True) as (source, target):
        assert "check_fan" in source.collections, list(source.collections)
        target.collections = ["check_fan"]
    linked_top = target.collections[0]
    assert linked_top.library is not None
    scene.collection.children.link(linked_top)
    linked_animated = next(
        (child for child in linked_top.children_recursive if maplive.is_animated_collection(child)), None
    )
    assert linked_animated is not None and linked_animated.library is not None
    linked_arm = next(obj for obj in linked_animated.objects if obj.type == "ARMATURE")
    assert linked_arm.library is not None
    linked_action = linked_arm.animation_data.action
    assert linked_action is not None and linked_action.name == "idle"
    linked_slot = linked_arm.animation_data.action_slot
    linked_bag = linked_action.layers[0].strips[0].channelbag(linked_slot)
    assert linked_bag is not None and all(
        any(mod.type == "CYCLES" for mod in fc.modifiers) for fc in linked_bag.fcurves
    )
    lq1 = bone_quat(scene, linked_arm, "joint2", 1.0)
    lq12 = bone_quat(scene, linked_arm, "joint2", 12.0)
    lq_loop = bone_quat(scene, linked_arm, "joint2", 1.0 + period)
    assert quat_angle(lq1, lq12) > 0.15 and quat_angle(lq1, lq_loop) < 0.01
    scene_path = out_dir / "check_fan_scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(scene_path), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(scene_path))
    scene = bpy.context.scene
    linked_top = bpy.data.collections["check_fan"]
    linked_animated = next(
        child for child in linked_top.children_recursive if maplive.is_animated_collection(child)
    )
    linked_arm = next(obj for obj in linked_animated.objects if obj.type == "ARMATURE")
    assert linked_arm.library is not None and linked_arm.animation_data.action is not None
    rq1 = bone_quat(scene, linked_arm, "joint2", 1.0)
    rq12 = bone_quat(scene, linked_arm, "joint2", 12.0)
    rq11 = bone_quat(scene, linked_arm, "joint2", 11.0)
    rq_loop = bone_quat(scene, linked_arm, "joint2", 1.0 + period)
    assert quat_angle(rq1, rq12) > 0.15 and quat_angle(rq1, rq11) > 0.15
    assert quat_angle(rq1, rq_loop) < 0.01
    print(
        f"PROPS linked reopen: frame 1->12 {math.degrees(quat_angle(rq1, rq12)):.1f} deg, "
        f"loop delta {math.degrees(quat_angle(rq1, rq_loop)):.4f} deg"
    )
    return lib_path


def check_zero_prop_build() -> Path:
    section("Zero-prop map build (no empty _animated collection, wetness injected)")
    cube_glb = out_dir / "cube.glb"
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    cube = bpy.context.active_object
    cube.name = "Cube"
    material = bpy.data.materials.new("Plain Concrete")
    cube.data.materials.append(material)
    bpy.ops.export_scene.gltf(filepath=str(cube_glb), export_format="GLB")
    assert cube_glb.is_file()

    extras_path = out_dir / "check_empty_extras.json"
    extras_path.write_text(
        json.dumps(
            {"version": 3, "sky": None, "lights": [], "probes": [], "fog": None, "animated_props": []}
        ),
        encoding="utf-8",
    )
    lib_path = out_dir / "check_empty.blend"
    map_build.build(cube_glb, lib_path, "check_empty", extras_path)
    bpy.ops.wm.open_mainfile(filepath=str(lib_path))
    top = bpy.data.collections["check_empty"]
    assert "check_empty_animated" not in bpy.data.collections
    assert [child for child in top.children if maplive.is_animated_collection(child)] == []
    assert int(top[map_build.ANIMATED_COUNT_PROP]) == 0
    assert json.loads(top[map_build.ANIMATED_PROPS_PROP]) == []
    assert map_build.FOG_PROP not in top.keys()
    assert top[map_build.WETNESS_READY_PROP] is True
    group = bpy.data.node_groups.get(maplive.WETNESS_GROUP_NAME)
    assert group is not None
    injected = [mat for mat in bpy.data.materials if mat.get(maplive.WETNESS_MATERIAL_PROP)]
    assert injected, "wetness was not injected into the cube material"
    for mat in injected:
        assert any(node.type == "GROUP" and node.node_tree == group for node in mat.node_tree.nodes)
    print("EMPTY build ok: no _animated collection, wetness injected into", len(injected), "material(s)")
    return lib_path


def _make_probe_material(name: str, group, mode: str):
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    tree.nodes.clear()
    nodes, links = tree.nodes, tree.links
    output = nodes.new("ShaderNodeOutputMaterial")
    emission = nodes.new("ShaderNodeEmission")
    probe = nodes.new("ShaderNodeGroup")
    probe.node_tree = group
    probe.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    probe.inputs["Roughness"].default_value = 0.9
    probe.inputs["Normal"].default_value = (0.2, 0.3, 0.93)
    probe.inputs["Coat Weight"].default_value = 0.0
    combine = nodes.new("ShaderNodeCombineXYZ")
    if mode == "normal_rough":
        links.new(probe.outputs["Roughness"], combine.inputs["X"])
        split = nodes.new("ShaderNodeSeparateXYZ")
        links.new(probe.outputs["Normal"], split.inputs["Vector"])
        links.new(split.outputs["X"], combine.inputs["Y"])
        links.new(split.outputs["Z"], combine.inputs["Z"])
    elif mode == "base_coat":
        split = nodes.new("ShaderNodeSeparateColor")
        links.new(probe.outputs["Base Color"], split.inputs["Color"])
        links.new(split.outputs["Red"], combine.inputs["X"])
        links.new(probe.outputs["Coat Weight"], combine.inputs["Y"])
    else:
        raise ValueError(mode)
    links.new(combine.outputs[0], emission.inputs["Color"])
    links.new(emission.outputs[0], output.inputs["Surface"])
    return mat


def _plane_object(name: str, material, wall: bool = False, size: float = 20.0):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(-size, -size, 0.0), (size, -size, 0.0), (size, size, 0.0), (-size, size, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(material)
    if wall:
        obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    return obj


def _principled(name: str):
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    node = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    return mat, tree, node


def _render_pixels(path: Path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    margin = max(2, min(width, height) // 16)
    samples = []
    for y in range(margin, height - margin):
        for x in range(margin, width - margin):
            base = (y * width + x) * 4
            samples.append((pixels[base], pixels[base + 1], pixels[base + 2]))
    return samples


def _close(value: float, expected: float, tolerance: float = 1e-3) -> bool:
    return abs(value - expected) <= tolerance


def check_wetness() -> Path:
    section("CS2_Live_Wetness node group (linked library, Cycles)")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    top = bpy.data.collections.new("Wetness Test")
    bpy.context.scene.collection.children.link(top)

    concrete, concrete_tree, concrete_bsdf = _principled("Concrete Floor")
    concrete_bsdf.inputs["Base Color"].default_value = (0.8, 0.8, 0.8, 1.0)
    concrete_bsdf.inputs["Roughness"].default_value = 0.9
    bump = concrete_tree.nodes.new("ShaderNodeCombineXYZ")
    bump.inputs["X"].default_value = 0.2
    bump.inputs["Y"].default_value = 0.3
    bump.inputs["Z"].default_value = 0.93
    concrete_tree.links.new(bump.outputs[0], concrete_bsdf.inputs["Normal"])

    unlinked, unlinked_tree, unlinked_bsdf = _principled("Floor Normal Unlinked")
    unlinked_bsdf.inputs["Roughness"].default_value = 0.8
    assert not unlinked_bsdf.inputs["Normal"].is_linked

    skipped = {}
    for name in ("Glass Panel", "Overlay Decal", "Transparent Film", "Water Surface", "Sky Dome"):
        skipped[name] = _principled(name)[0]
    blended = _principled("Blended Mist")[0]
    blended.surface_render_method = "BLENDED"
    skipped["Blended Mist"] = blended
    crystal, _crystal_tree, crystal_bsdf = _principled("Transmission Crystal")
    crystal_bsdf.inputs["Transmission Weight"].default_value = 0.5
    skipped["Transmission Crystal"] = crystal
    foliage, foliage_tree, foliage_bsdf = _principled("Alpha Foliage")
    alpha = foliage_tree.nodes.new("ShaderNodeValue")
    alpha.outputs[0].default_value = 0.5
    foliage_tree.links.new(alpha.outputs[0], foliage_bsdf.inputs["Alpha"])
    skipped["Alpha Foliage"] = foliage
    plain = bpy.data.materials.new("No Principled")
    plain.node_tree.nodes.clear()
    plain_out = plain.node_tree.nodes.new("ShaderNodeOutputMaterial")
    plain_em = plain.node_tree.nodes.new("ShaderNodeEmission")
    plain.node_tree.links.new(plain_em.outputs[0], plain_out.inputs["Surface"])
    skipped["No Principled"] = plain

    injected_count = map_build._add_wetness(top)
    assert injected_count == 2, injected_count
    assert top[map_build.WETNESS_READY_PROP] is True
    group = bpy.data.node_groups[maplive.WETNESS_GROUP_NAME]
    assert group.name == "CS2_Live_Wetness"
    assert [socket.name for socket in group.interface.items_tree if socket.in_out == "INPUT"] == [
        "Base Color",
        "Roughness",
        "Normal",
        "Coat Weight",
        "Specular IOR Level",
    ]
    assert [socket.name for socket in group.interface.items_tree if socket.in_out == "OUTPUT"] == [
        "Base Color",
        "Roughness",
        "Normal",
        "Coat Weight",
        "Specular IOR Level",
    ]
    for mat in (concrete, unlinked):
        assert mat.get(maplive.WETNESS_MATERIAL_PROP) == 1
        node = next(node for node in mat.node_tree.nodes if node.type == "GROUP")
        assert node.node_tree == group and node.name == maplive.WETNESS_GROUP_NAME
        bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        for socket_name in ("Base Color", "Roughness", "Normal", "Coat Weight"):
            assert bsdf.inputs[socket_name].is_linked, (mat.name, socket_name)
            assert bsdf.inputs[socket_name].links[0].from_node == node
            assert node.inputs[socket_name].is_linked, (mat.name, socket_name)
    concrete_group = next(node for node in concrete.node_tree.nodes if node.type == "GROUP")
    assert concrete_group.inputs["Normal"].links[0].from_node.bl_idname == "ShaderNodeCombineXYZ"
    unlinked_group = next(node for node in unlinked.node_tree.nodes if node.type == "GROUP")
    assert unlinked_group.inputs["Normal"].links[0].from_node.bl_idname == "ShaderNodeNewGeometry"
    # Injecting a second time is a no-op.
    assert map_build._inject_wetness(concrete, group) is False
    for name, mat in skipped.items():
        assert not mat.get(maplive.WETNESS_MATERIAL_PROP), name
        assert not any(node.type == "GROUP" for node in mat.node_tree.nodes), name
    print("WETNESS injected:", concrete.name, "/", unlinked.name, "; skipped", len(skipped), "materials")

    probe_a = _make_probe_material("Wetness Probe A", group, "normal_rough")
    probe_b = _make_probe_material("Wetness Probe B", group, "base_coat")
    floor_rough = _plane_object("Floor Rough Normal", probe_a)
    floor_base = _plane_object("Floor Base Coat", probe_b)
    # Keep the injected Principled materials saved/loaded through a linked mesh slot.
    floor_base.data.materials.append(concrete)
    floor_base.data.materials.append(unlinked)
    wall_rough = _plane_object("Wall Rough Normal", probe_a, wall=True)
    probes = (
        ("Wetness Floor Rough Normal", floor_rough),
        ("Wetness Floor Base Coat", floor_base),
        ("Wetness Wall Rough Normal", wall_rough),
    )
    for collection_name, obj in probes:
        collection = bpy.data.collections.new(collection_name)
        collection.objects.link(obj)
        top.children.link(collection)
    library_path = out_dir / "wetness_library.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(library_path), compress=True)

    # Fresh scene: everything comes from the linked library.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    with bpy.data.libraries.load(str(library_path), link=True) as (source, target):
        assert "Wetness Test" in source.collections
        target.collections = ["Wetness Test"]
    linked_top = target.collections[0]
    assert linked_top.library is not None
    scene.collection.children.link(linked_top)
    linked_concrete = bpy.data.materials["Concrete Floor"]
    assert linked_concrete.library is not None
    assert linked_concrete.get(maplive.WETNESS_MATERIAL_PROP) == 1
    linked_group = bpy.data.node_groups[maplive.WETNESS_GROUP_NAME]
    assert linked_group.library is not None
    assert any(node.type == "GROUP" and node.node_tree == linked_group for node in linked_concrete.node_tree.nodes)

    camera_data = bpy.data.cameras.new("Probe Camera")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 30.0
    camera_data.clip_start = 0.1
    camera_data.clip_end = 100.0
    camera = bpy.data.objects.new("Probe Camera", camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.cycles.device = "CPU"
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "32"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "Standard"
    view_layer = scene.view_layers[0]
    child_collections = {child.name: child for child in linked_top.children}

    def render(collection_name: str, wetness, label: str):
        for name, collection in child_collections.items():
            layer = layer_collection_for(view_layer, collection)
            assert layer is not None, name
            layer.exclude = name != collection_name
        wall = "Wall" in collection_name
        camera.location = (0.0, -10.0, 0.0) if wall else (0.0, 0.0, 10.0)
        camera.rotation_euler = (math.radians(90.0), 0.0, 0.0) if wall else (0.0, 0.0, 0.0)
        if wetness is None:
            if maplive.WETNESS_ATTR in view_layer.keys():
                del view_layer[maplive.WETNESS_ATTR]
        else:
            view_layer[maplive.WETNESS_ATTR] = float(wetness)
        path = out_dir / f"wetness_{label}.exr"
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        return _render_pixels(path)

    # Exact identity at wetness 0 (and when the view layer property is absent).
    for wetness, label in ((None, "absent_floor"), (0.0, "zero_floor")):
        pixels = render("Wetness Floor Rough Normal", wetness, label)
        for r, g, b in pixels:
            assert _close(r, 0.9) and _close(g, 0.2) and _close(b, 0.93), (label, r, g, b)
    base_pixels = render("Wetness Floor Base Coat", 0.0, "zero_base")
    for r, g, _b in base_pixels:
        assert _close(r, 0.5) and _close(g, 0.0), (r, g)
    print("WETNESS 0.0 exact identity: roughness 0.9, normal (0.2, 0.3, 0.93), base 0.5, coat 0.0")

    # Wetness 1.0: wet roughness, VRF DarkenWetAlbedo, coat and world-space puddle flattening.
    floor_pixels = render("Wetness Floor Rough Normal", 1.0, "one_floor")
    dry_rough = 0.9 * 0.15 + 0.08 * 0.85  # 0.203 = wet mix without puddles
    puddle_rough = 0.02
    rough_values = [r for r, _g, _b in floor_pixels]
    assert min(rough_values) < 0.05, min(rough_values)
    assert max(rough_values) > 0.19, max(rough_values)
    for r, g, b in floor_pixels:
        assert puddle_rough - 0.005 <= r <= dry_rough + 0.005, r
        puddle = (dry_rough - r) / (dry_rough - puddle_rough)
        # World-space Geometry.Normal on an upward face is (0, 0, 1), not tangent (0.5, 0.5, 1).
        expected_x = 0.2 * (1.0 - puddle)
        expected_z = 0.93 * (1.0 - puddle) + puddle
        assert abs(g - expected_x) < 0.01, (r, g, expected_x)
        assert abs(b - expected_z) < 0.01, (r, b, expected_z)
    core = min(floor_pixels, key=lambda pixel: pixel[0])
    assert core[1] < 0.02 and core[2] > 0.98, core
    base_wet = render("Wetness Floor Base Coat", 1.0, "one_base")
    # VRF wetness.slang DarkenWetAlbedo: mix(0.5, pow(0.5, 1.3) * 0.8, clamp(pow(0.5, 0.25) * 1 * 0.9 * 8, 0, 1))
    expected_wet_base = (0.5 ** 1.3) * 0.8
    for r, g, _b in base_wet:
        assert _close(r, expected_wet_base, 3e-3), (r, expected_wet_base)
        assert _close(g, 0.35, 2e-3), g
    print(
        f"WETNESS 1.0 floor: roughness {min(rough_values):.3f}..{max(rough_values):.3f}; "
        f"puddle core normal x={core[1]:.3f} z={core[2]:.3f} (world space); base {expected_wet_base:.4f}, coat 0.35"
    )

    # Vertical wall: wetter roughness but no puddles and no normal flattening.
    wall_pixels = render("Wetness Wall Rough Normal", 1.0, "one_wall")
    for r, g, b in wall_pixels:
        assert _close(r, dry_rough, 0.01), r
        assert _close(g, 0.2, 0.01) and _close(b, 0.93, 0.01), (g, b)
    assert not any(r < 0.05 for r, _g, _b in wall_pixels)
    print("WETNESS 1.0 wall: no puddles, normal stays (0.2, 0.3, 0.93)")

    # Wetness 0.8 shows a clear delta from dry.
    mid_pixels = render("Wetness Floor Rough Normal", 0.8, "point8_floor")
    mid_r = [r for r, _g, _b in mid_pixels]
    expected_dry = 0.9 * 0.32 + 0.08 * 0.68
    assert _close(max(mid_r), expected_dry, 0.01), max(mid_r)
    assert min(mid_r) < 0.12 and max(mid_r) - min(mid_r) > 0.15, (min(mid_r), max(mid_r))
    print(f"WETNESS 0.8 floor roughness range: {min(mid_r):.3f}..{max(mid_r):.3f}")
    return library_path


def main() -> None:
    install = find_install()
    converter = find_converter(install)
    print(f"MAPBUILD live check: game {install.version()}, output {out_dir}")
    fog = check_fog(install, converter)
    check_animated_props(install, converter, fog)
    check_zero_prop_build()
    check_wetness()
    print("\nMAPBUILD LIVE CHECK OK")


main()
