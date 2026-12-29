"""Read node transforms straight from a .glb file. No Blender imports here.

Used where the exact game transform of a bone is needed: Blender's glTF importer
reorients bones, so a bone's Blender rest matrix is not its game transform.
All matrices are 4x4 row-major nested lists in glTF space (Y up).
"""

from __future__ import annotations

import json
import os
import struct
import threading
from pathlib import Path

import numpy as np

from . import proc

Matrix4 = list[list[float]]
IDENTITY: Matrix4 = [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def read_json(path: Path) -> dict:
    with open(path, "rb") as handle:
        magic, _version, _length = struct.unpack("<4sII", handle.read(12))
        if magic != b"glTF":
            raise ValueError(f"{path.name} is not a .glb file.")
        chunk_length, chunk_type = struct.unpack("<I4s", handle.read(8))
        if chunk_type != b"JSON":
            raise ValueError(f"{path.name} does not start with a JSON chunk.")
        return json.loads(handle.read(chunk_length))


def multiply(a: Matrix4, b: Matrix4) -> Matrix4:
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def local_matrix(node: dict) -> Matrix4:
    if "matrix" in node:
        m = node["matrix"]  # column-major in the file
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", (0.0, 0.0, 0.0))
    x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    sx, sy, sz = node.get("scale", (1.0, 1.0, 1.0))
    return [
        [(1 - 2 * (y * y + z * z)) * sx, (2 * (x * y - z * w)) * sy, (2 * (x * z + y * w)) * sz, tx],
        [(2 * (x * y + z * w)) * sx, (1 - 2 * (x * x + z * z)) * sy, (2 * (y * z - x * w)) * sz, ty],
        [(2 * (x * z - y * w)) * sx, (2 * (y * z + x * w)) * sy, (1 - 2 * (x * x + y * y)) * sz, tz],
        [0.0, 0.0, 0.0, 1.0],
    ]


def root_joint_name(data: dict, preferred: str = "") -> str:
    """Name of the skeleton's root bone: the skin joint whose parent is not a joint.

    Some models have extra root bones (the Dual Berettas carry a holster bone);
    `preferred` picks the right one by name when there are several.
    """
    nodes = data.get("nodes", [])
    skins = data.get("skins", [])
    if not skins:
        raise ValueError("The file has no skeleton.")
    joints = set(skins[0]["joints"])
    children = {child for index in joints for child in nodes[index].get("children", [])}
    roots = [index for index in skins[0]["joints"] if index not in children]
    names = [nodes[index]["name"] for index in roots]
    if len(names) == 1:
        return names[0]
    if preferred in names:
        return preferred
    raise ValueError(f"Expected one root bone, found {len(names)}.")


def node_world_matrix(data: dict, name: str) -> Matrix4:
    """World rest matrix of the named node, following its parents to the scene root.

    The exporter capitalises bone sides (``leg_upper_R``) where the game's own
    attachment list writes them lower case, so a case-insensitive match is the
    useful one. An exact match still wins when a model has both spellings.
    """
    nodes = data.get("nodes", [])
    parent = {child: index for index, node in enumerate(nodes) for child in node.get("children", [])}
    index = next((i for i, node in enumerate(nodes) if node.get("name") == name), None)
    if index is None:
        folded = name.casefold()
        index = next(
            (i for i, node in enumerate(nodes) if (node.get("name") or "").casefold() == folded),
            None,
        )
    if index is None:
        raise KeyError(name)
    matrix = IDENTITY
    while index is not None:
        matrix = multiply(local_matrix(nodes[index]), matrix)
        index = parent.get(index)
    return matrix


_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_FLOAT = 5126


def read_glb(path: Path) -> tuple[dict, bytes]:
    """The JSON and binary chunks of a .glb file."""
    data = Path(path).read_bytes()
    magic, _version, _length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise ValueError(f"{Path(path).name} is not a .glb file.")
    offset, document, binary = 12, None, b""
    while offset + 8 <= len(data):
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, offset)
        chunk = data[offset + 8: offset + 8 + chunk_length]
        if chunk_type == b"JSON":
            document = json.loads(chunk)
        elif chunk_type == b"BIN\x00":
            binary = chunk
        offset += 8 + chunk_length
    if document is None:
        raise ValueError(f"{Path(path).name} has no JSON chunk.")
    return document, binary


def write_glb(path: Path, document: dict, binary: bytes) -> None:
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    binary += b"\x00" * (-len(binary) % 4)
    chunks = struct.pack("<I4s", len(text), b"JSON") + text
    if binary:
        chunks += struct.pack("<I4s", len(binary), b"BIN\x00") + binary
    Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)


_SKELETON_DROP = ("mesh", "skin", "weights")


def strip_to_skeleton(source: Path, target: Path) -> Path:
    """Write `target`: `source` with only its skeleton, for putting clips onto.

    Meshes, materials, textures and animations are left out, and the binary keeps
    only the skin's inverse bind matrices. Nodes, joint lists and rest transforms
    stay as they are, so the imported skeleton and every action built on it are
    the same as from the full file.
    """
    source, target = Path(source), Path(target)
    if target.is_file() and target.stat().st_mtime >= source.stat().st_mtime:
        return target  # made from this model already; rewriting it could clash with a reader
    document, binary = read_glb(source)
    skins = document.get("skins", [])
    if not skins:
        raise ValueError(f"{source.name} has no skeleton.")
    accessors, views, data = [], [], bytearray()
    view_map: dict[int, int] = {}
    accessor_map: dict[int, int] = {}

    def keep_view(index: int) -> int:
        if index not in view_map:
            view = document["bufferViews"][index]
            start = view.get("byteOffset", 0)
            data.extend(b"\x00" * (-len(data) % 4))
            kept = dict(view)
            kept["buffer"] = 0
            kept["byteOffset"] = len(data)
            data.extend(binary[start:start + view["byteLength"]])
            views.append(kept)
            view_map[index] = len(views) - 1
        return view_map[index]

    def keep_accessor(index: int) -> int:
        if index not in accessor_map:
            kept = dict(document["accessors"][index])
            if "bufferView" in kept:
                kept["bufferView"] = keep_view(kept["bufferView"])
            for part in (kept.get("sparse") or {}).values():
                if isinstance(part, dict) and "bufferView" in part:
                    part["bufferView"] = keep_view(part["bufferView"])
            accessors.append(kept)
            accessor_map[index] = len(accessors) - 1
        return accessor_map[index]

    out_skins = []
    for skin in skins:
        kept = dict(skin)
        if "inverseBindMatrices" in kept:
            kept["inverseBindMatrices"] = keep_accessor(kept["inverseBindMatrices"])
        out_skins.append(kept)
    nodes = [{key: value for key, value in node.items() if key not in _SKELETON_DROP} for node in document.get("nodes", [])]
    stripped = {
        "asset": document.get("asset") or {"version": "2.0"},
        "scene": document.get("scene", 0),
        "scenes": document.get("scenes", []),
        "nodes": nodes,
        "skins": out_skins,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(data)}] if data else [],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    write_glb(partial, stripped, bytes(data))
    proc.replace_file(partial, target)
    return target


def _read_float_array(document: dict, binary: bytes, accessor_index: int) -> np.ndarray:
    """One float accessor as a (count, width) float32 NumPy array."""
    accessor = document["accessors"][accessor_index]
    if accessor.get("componentType") != _FLOAT:
        raise ValueError("only float accessors are read")
    width = _COMPONENTS[accessor["type"]]
    count = int(accessor["count"])
    if count == 0:
        return np.empty((0, width), dtype="<f4")
    view = document["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("byteStride") or 4 * width
    if stride == 4 * width:
        return np.frombuffer(binary, dtype="<f4", count=count * width, offset=start).reshape(count, width)
    raw = np.frombuffer(binary, dtype=np.uint8, count=(count - 1) * stride + 4 * width, offset=start)
    return np.lib.stride_tricks.as_strided(raw, shape=(count, 4 * width), strides=(stride, 1)).copy().view("<f4").reshape(count, width)


def _continuous_rotations_array(arr: np.ndarray) -> np.ndarray:
    """Vectorized sign-continuity pass on a (N, width) quaternion array."""
    if len(arr) <= 1:
        return arr
    dots = np.einsum("ij,ij->i", arr[:-1], arr[1:], dtype=np.float64)
    flips = (np.cumsum(dots < 0.0) & 1).astype(bool)
    if not np.any(flips):
        return arr
    out = arr.copy()
    out[1:][flips] = -out[1:][flips]
    return out


def read_floats(document: dict, binary: bytes, accessor_index: int) -> list[tuple[float, ...]]:
    """One float accessor as a list of tuples, one per element."""
    arr = _read_float_array(document, binary, accessor_index)
    return [tuple(row) for row in arr.tolist()]


def continuous_rotations(keys: list[tuple[float, ...]]) -> list[tuple[float, ...]]:
    """Flip quaternions that land on the far side of the previous key.

    q and -q are the same rotation, but interpolating between keys of opposite sign
    spins the long way round.
    """
    if len(keys) <= 1:
        return list(keys)
    arr = np.asarray(keys, dtype=np.float64)
    out = _continuous_rotations_array(arr)
    return [tuple(row) for row in out.tolist()]


def animation_names(document: dict) -> list[str]:
    return [animation.get("name", "") for animation in document.get("animations", [])]


REST_TOLERANCE = 0.001  # metres a bone's rest place may differ between a weapon model and a clip


def nodes_below(document: dict, name: str) -> list[int]:
    """Indices of every node under the first node called `name`, not counting that node."""
    nodes = document.get("nodes", [])
    start = next((i for i, node in enumerate(nodes) if node.get("name") == name), None)
    found, stack = [], list(nodes[start].get("children", [])) if start is not None else []
    while stack:
        index = stack.pop()
        found.append(index)
        stack.extend(nodes[index].get("children", []))
    return found


def _rest_offset(node: dict) -> list[float]:
    matrix = local_matrix(node)
    return [matrix[r][3] for r in range(3)]


def bones_below(document: dict, clip_document: dict, root: str) -> set[int]:
    """The clip's nodes under `root` that the model also has under its own `root`.

    Used for a held weapon: the clip carries the weapon's skeleton next to the agent's.
    The root itself is left out, since it follows the agent's weapon bone. When a
    shared bone rests somewhere else on the model, the clip was made for another
    weapon that happens to use the same bone names, and nothing is returned.
    """
    model_nodes = document.get("nodes", [])
    clip_nodes = clip_document.get("nodes", [])
    model = {model_nodes[i].get("name", ""): model_nodes[i] for i in nodes_below(document, root)}
    found = set()
    for index in nodes_below(clip_document, root):
        node = clip_nodes[index]
        own = model.get(node.get("name", ""))
        if own is None:
            continue
        if any(abs(a - b) > REST_TOLERANCE for a, b in zip(_rest_offset(node), _rest_offset(own))):
            return set()
        found.add(index)
    return found


def graft_animation(rig: Path, clip: Path, out: Path, name: str, below: str = "") -> int:
    """Write `out`: the rig .glb with its animations replaced by the clip's, matched by bone name.

    Animation channels hold each bone's own translation, rotation and scale, so they
    mean the same on any model built on the clip's skeleton. Bones the rig lacks
    (attachment helpers, a weapon's skeleton) are left out. With `below`, only the
    bones under that bone are copied (see bones_below). Returns the channel count.
    """
    document, binary = read_glb(rig)
    clip_document, clip_binary = read_glb(clip)
    nodes = {}
    for index, node in enumerate(document.get("nodes", [])):
        nodes.setdefault(node.get("name", ""), index)
    clip_nodes = clip_document.get("nodes", [])
    wanted = bones_below(document, clip_document, below) if below else None
    data = bytearray(binary)
    data += b"\x00" * (-len(data) % 4)
    accessors = document.setdefault("accessors", [])
    views = document.setdefault("bufferViews", [])
    copied: dict[tuple[int, bool], int] = {}

    def copy(accessor_index: int, rotation: bool) -> int:
        if (accessor_index, rotation) in copied:
            return copied[(accessor_index, rotation)]
        source = clip_document["accessors"][accessor_index]
        if source.get("componentType") != _FLOAT:
            raise ValueError("only float accessors are read")
        width = _COMPONENTS[source["type"]]
        count = int(source["count"])
        view = clip_document["bufferViews"][source["bufferView"]]
        start = view.get("byteOffset", 0) + source.get("byteOffset", 0)
        stride = view.get("byteStride") or 4 * width
        if not rotation and stride == 4 * width:
            packed = clip_binary[start : start + count * 4 * width]
        else:
            arr = _read_float_array(clip_document, clip_binary, accessor_index)
            if rotation:
                arr = _continuous_rotations_array(arr)
            packed = np.ascontiguousarray(arr, dtype="<f4").tobytes()
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(packed)})
        data.extend(packed)
        accessor = {"bufferView": len(views) - 1, "componentType": _FLOAT, "count": count, "type": source["type"]}
        if "min" in source and "max" in source and not rotation:
            accessor["min"], accessor["max"] = source["min"], source["max"]
        accessors.append(accessor)
        copied[(accessor_index, rotation)] = len(accessors) - 1
        return copied[(accessor_index, rotation)]

    animations = []
    for animation in clip_document.get("animations", []):
        channels, samplers = [], []
        for channel in animation.get("channels", []):
            target = channel.get("target", {})
            node_name = clip_nodes[target["node"]].get("name", "") if "node" in target else ""
            if node_name not in nodes or (wanted is not None and target.get("node") not in wanted):
                continue
            sampler = animation["samplers"][channel["sampler"]]
            rotation = target.get("path") == "rotation"
            samplers.append({
                "input": copy(sampler["input"], False),
                "output": copy(sampler["output"], rotation),
                "interpolation": sampler.get("interpolation", "LINEAR"),
            })
            channels.append({"sampler": len(samplers) - 1, "target": {"node": nodes[node_name], "path": target["path"]}})
        if channels:
            animations.append({"name": name, "channels": channels, "samplers": samplers})
    if len(animations) > 1:  # one clip makes one action; keep the longest
        animations = [max(animations, key=lambda a: len(a["channels"]))]
    document["animations"] = animations
    if not document.get("buffers"):
        document["buffers"] = [{"byteLength": 0}]
    document["buffers"][0]["byteLength"] = len(data)
    write_glb(out, document, bytes(data))
    return sum(len(a["channels"]) for a in animations)
