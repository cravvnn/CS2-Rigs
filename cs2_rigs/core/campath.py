"""HLAE and SourceMVM camera paths, converted to Blender. No Blender imports here.

Supported files
---------------
``.xml``
    HLAE's ``mirv_campath save`` format. The root is ``<campath>`` with an
    optional interpolation/offset/hold block and a ``<points>`` list of
    ``<p t x y z fov rx ry rz qw qx qy qz>`` keys. Positions are Source world
    units; ``rx`` is roll, ``ry`` pitch and ``rz`` yaw, in degrees. When all four
    quaternion attributes are present they take precedence, exactly as HLAE's
    own loader does. This is the format HLAE loads, and SourceMVM is built on
    HLAE's ``CamPath`` code, so the same XML is SourceMVM-compatible.

``.bvh``
    HLAE's camera motion export. HLAE's file is *not* standard BioVision: its
    channel order is ``Xposition Yposition Zposition Zrotation Xrotation
    Yrotation`` (XYZ rotation order). This module reads the six channels by
    name, so a standard BVH with the same channels also loads. The conversion
    matches advancedfx's ``bvhimport.cpp``:

        Source position = (-Zposition, -Xposition, +Yposition)
        Source angles   = (-Xrotation, +Yrotation, -Zrotation)

``.json``
    The ``.campath.json`` written by the Deadlock MVM launcher, SourceMVM's
    sibling tool (same author). Its keyframes are ``Camera`` objects with
    ``X``, ``Y``, ``Z``, ``Pitch``, ``Yaw``, ``Roll``, ``Fov`` and a
    ``DemoTick``. This is a documented compatibility reader, not a claim about
    SourceMVM's own save format; the XML above is the verified shared one.

Math
----
Source positions become Blender ``(y, -x, z) * 0.0254``. A Source angle triple
is turned into forward/up vectors with the same right-hand-rule convention as
``Afx::Math::MakeVectors`` and then into a Blender camera basis:

    camera local -Z = Source forward
    camera local +Y = Source up
    camera local +X = +Y cross +Z

HLAE's quaternion basis is the Quake basis used by advancedfx: ``W, X, Y, Z``,
with a quaternion built as ``qYawZ * qPitchY * qRollX``. ``angles_from_quaternion``
is the exact inverse of that construction.

FOV
---
HLAE stores the game's ``fov`` value, which Source treats as the horizontal FOV
at 4:3 and widens for wider screens (Hor+). For a render with aspect ``a``:

    horizontal = 2 * atan(tan(fov / 2) * a / (4 / 3))
    vertical   = 2 * atan(tan(horizontal / 2) / a)

So CS2's default 90 becomes 106.26 degrees horizontally at 16:9. Blender's
camera uses ``sensor_fit = HORIZONTAL`` so its ``angle`` is the horizontal one.

Interpolation
-------------
Keyframes are resampled at the scene's frame rate. Positions and FOV are
interpolated linearly between authored keys and rotations by shortest-path
quaternion slerp. Authored keys are exact at their own times; HLAE's optional
natural-cubic position/FOV spline is not reproduced, and is recorded in the
path metadata for callers that care.
"""

from __future__ import annotations

import bisect
import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path

UNIT = 0.0254  # metres per Source unit (one inch)
SOURCE_ASPECT = 4.0 / 3.0
DEFAULT_FOV = 90.0
DEFAULT_TICK_RATE = 64.0
MIN_FOV = 1.0
MAX_FOV = 179.0

_FLOAT = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


class CampathError(ValueError):
    """A camera path file that cannot be read."""


@dataclass(frozen=True)
class Keyframe:
    """One camera key, in Source units and a Quake-basis quaternion."""

    time: float
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float]  # W, X, Y, Z
    fov: float = DEFAULT_FOV
    euler: tuple[float, float, float] | None = None  # pitch, yaw, roll, degrees

    @classmethod
    def from_euler(
        cls,
        time: float,
        position: tuple[float, float, float],
        angles: tuple[float, float, float],
        fov: float = DEFAULT_FOV,
    ) -> "Keyframe":
        return cls(time, position, quaternion_from_angles(*angles), _clamp_fov(fov), angles)

    @property
    def angles(self) -> tuple[float, float, float]:
        return self.euler if self.euler is not None else angles_from_quaternion(self.rotation)

    @property
    def forward_up(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        return quaternion_forward_up(self.rotation)


@dataclass
class CameraPath:
    """A camera path ready to sample at any time."""

    frames: list[Keyframe]
    name: str = ""
    kind: str = "hlae-xml"
    position_interp: str = "linear"
    rotation_interp: str = "slerp"
    fov_interp: str = "linear"
    source: str = ""
    metadata: dict | None = None

    def __post_init__(self) -> None:
        self.frames = sorted(self.frames, key=lambda frame: frame.time)
        if not self.frames:
            raise CampathError("The camera path has no keyframes.")

    @property
    def start_time(self) -> float:
        return self.frames[0].time

    @property
    def end_time(self) -> float:
        return self.frames[-1].time

    @property
    def duration(self) -> float:
        return max(0.0, self.end_time - self.start_time)

    @property
    def fps(self) -> float | None:
        value = (self.metadata or {}).get("fps")
        return float(value) if value else None

    def sample(self, time: float) -> Keyframe:
        """The path's value at ``time``, clamped to the first and last key."""
        frames = self.frames
        if len(frames) == 1 or time <= frames[0].time:
            return replace(frames[0], time=time)
        if time >= frames[-1].time:
            return replace(frames[-1], time=time)

        times = [frame.time for frame in frames]
        index = bisect.bisect_right(times, time) - 1
        lower, upper = frames[index], frames[min(index + 1, len(frames) - 1)]
        span = upper.time - lower.time
        alpha = 0.0 if span <= 0.0 else (time - lower.time) / span

        position = tuple(lower.position[axis] + (upper.position[axis] - lower.position[axis]) * alpha for axis in range(3))
        fov = lower.fov + (upper.fov - lower.fov) * alpha
        rotation = quaternion_slerp(lower.rotation, upper.rotation, alpha)
        return Keyframe(time, position, rotation, fov, angles_from_quaternion(rotation))

    def resample(self, fps: float, start_time: float | None = None, end_time: float | None = None) -> list[Keyframe]:
        """Sample the path once per frame, starting at its first key."""
        if fps <= 0.0:
            raise CampathError("The frame rate must be above zero.")
        start = self.start_time if start_time is None else float(start_time)
        end = self.end_time if end_time is None else float(end_time)
        if end < start:
            start, end = end, start
        count = max(2, int(math.ceil((end - start) * fps - 1e-9)) + 1)
        samples = []
        for index in range(count):
            time = min(end, start + index / fps)
            samples.append(self.sample(time))
            if time >= end:
                break
        return samples

    def frame_count(self, fps: float) -> int:
        return len(self.resample(fps))


def quaternion_multiply(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def quaternion_conjugate(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return (q[0], -q[1], -q[2], -q[3])


def quaternion_normalize(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    length = math.sqrt(sum(component * component for component in q))
    if length <= 0.0:
        return (1.0, 0.0, 0.0, 0.0)
    return tuple(component / length for component in q)


def quaternion_dot(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    return sum(left * right for left, right in zip(a, b))


def quaternion_slerp(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    alpha: float,
) -> tuple[float, float, float, float]:
    """Shortest-path spherical interpolation."""
    a = quaternion_normalize(a)
    b = quaternion_normalize(b)
    alpha = max(0.0, min(1.0, alpha))
    dot = quaternion_dot(a, b)
    if dot < 0.0:
        b = tuple(-component for component in b)
        dot = -dot
    if dot > 0.9995:
        return quaternion_normalize(tuple(a[i] + (b[i] - a[i]) * alpha for i in range(4)))
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sin_theta = math.sin(theta)
    scale_a = math.sin((1.0 - alpha) * theta) / sin_theta
    scale_b = math.sin(alpha * theta) / sin_theta
    return quaternion_normalize(tuple(a[i] * scale_a + b[i] * scale_b for i in range(4)))


def quaternion_from_angles(pitch: float, yaw: float, roll: float) -> tuple[float, float, float, float]:
    """advancedfx's ``Quaternion::FromQREulerAngles`` for Source pitch/yaw/roll."""
    pitch_half = math.radians(pitch) * 0.5
    yaw_half = math.radians(yaw) * 0.5
    roll_half = math.radians(roll) * 0.5
    q_pitch_y = (math.cos(pitch_half), 0.0, math.sin(pitch_half), 0.0)
    q_yaw_z = (math.cos(yaw_half), 0.0, 0.0, math.sin(yaw_half))
    q_roll_x = (math.cos(roll_half), math.sin(roll_half), 0.0, 0.0)
    return quaternion_normalize(quaternion_multiply(quaternion_multiply(q_yaw_z, q_pitch_y), q_roll_x))


def angles_from_quaternion(
    q: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    """advancedfx's ``Quaternion::ToQREulerAngles``, in degrees."""
    w, x, y, z = quaternion_normalize(q)
    sqw, sqx, sqy, sqz = w * w, x * x, y * y, z * z
    ssq = sqx + sqy + sqz + sqw
    invs = 1.0 / ssq if ssq else 0.0

    m00 = (sqx - sqy - sqz + sqw) * invs
    m10 = 2.0 * (x * y + z * w) * invs
    m20 = 2.0 * (x * z - y * w) * invs
    m21 = 2.0 * (y * z + x * w) * invs
    m22 = (-sqx - sqy + sqz + sqw) * invs

    sin_pitch = max(-1.0, min(1.0, -m20))
    if sin_pitch > 1.0 - 1e-6:
        pitch = math.pi / 2.0
        yaw = 0.0
        roll = -2.0 * math.atan2(z * invs, w * invs)
    elif sin_pitch < -1.0 + 1e-6:
        pitch = -math.pi / 2.0
        yaw = 0.0
        roll = 2.0 * math.atan2(z * invs, w * invs)
    else:
        pitch = math.asin(sin_pitch)
        yaw = math.atan2(m10, m00)
        roll = math.atan2(m21, m22)
    return (math.degrees(pitch), math.degrees(yaw), math.degrees(roll))


def quaternion_forward_up(
    q: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Source forward and up vectors for a Quake-basis quaternion."""
    w, x, y, z = quaternion_normalize(q)
    sqw, sqx, sqy, sqz = w * w, x * x, y * y, z * z
    ssq = sqx + sqy + sqz + sqw
    invs = 1.0 / ssq if ssq else 0.0
    m00 = (sqx - sqy - sqz + sqw) * invs
    m01 = 2.0 * (x * y - z * w) * invs
    m02 = 2.0 * (x * z + y * w) * invs
    m10 = 2.0 * (x * y + z * w) * invs
    m11 = (-sqx + sqy - sqz + sqw) * invs
    m12 = 2.0 * (y * z - x * w) * invs
    m20 = 2.0 * (x * z - y * w) * invs
    m21 = 2.0 * (y * z + x * w) * invs
    m22 = (-sqx - sqy + sqz + sqw) * invs
    return (m00, m10, m20), (m02, m12, m22)


def euler_forward_up(
    angles: tuple[float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Source forward/up for pitch, yaw, roll in degrees, as ``MakeVectors``."""
    pitch, yaw, roll = (math.radians(angle) for angle in angles)
    sp, cp = math.sin(pitch), math.cos(pitch)
    sy, cy = math.sin(yaw), math.cos(yaw)
    sr, cr = math.sin(roll), math.cos(roll)
    forward = (cp * cy, cp * sy, -sp)
    up = (cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp)
    return forward, up


def blender_forward(forward: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = forward
    return (y, -x, z)


def blender_position(position: tuple[float, float, float]) -> tuple[float, float, float]:
    """A Source position in Blender metres: ``(y, -x, z) * 0.0254``."""
    x, y, z = position
    return (y * UNIT, -x * UNIT, z * UNIT)


def blender_yaw(angles: tuple[float, float, float]) -> float:
    """The Z rotation, in degrees, that points Blender's -Y forward along a Source yaw."""
    return angles[1]


def blender_facing(yaw: float) -> tuple[float, float, float]:
    """Blender's -Y forward turned by a Source yaw (degrees)."""
    radians = math.radians(yaw)
    return (math.sin(radians), -math.cos(radians), 0.0)


def blender_camera_axes(
    forward: tuple[float, float, float], up: tuple[float, float, float]
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """The camera's local X, Y and Z axes in Blender for a Source forward/up pair.

    The returned axes are rows in the same order ``mathutils.Matrix((x, y, z))``
    takes them; transposing them makes a rotation matrix whose columns are the
    camera's local axes.
    """
    forward_b = blender_forward(forward)
    up_b = blender_forward(up)
    z = _normalize(tuple(-component for component in forward_b))
    y = _normalize(up_b)
    x = _normalize(_cross(y, z))
    y = _cross(z, x)  # re-orthogonalise against rounding
    return x, y, z


def camera_axes_for_angles(
    angles: tuple[float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    forward, up = euler_forward_up(angles)
    return blender_camera_axes(forward, up)


def camera_axes_for_quaternion(
    q: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    forward, up = quaternion_forward_up(q)
    return blender_camera_axes(forward, up)


def source_horizontal_fov(fov: float, aspect: float) -> float:
    """Source's 4:3 FOV widened for this aspect, in degrees."""
    if aspect <= 0.0:
        aspect = SOURCE_ASPECT
    half = math.radians(_clamp_fov(fov)) * 0.5
    return math.degrees(2.0 * math.atan(math.tan(half) * aspect / SOURCE_ASPECT))


def source_vertical_fov(fov: float, aspect: float) -> float:
    """The vertical FOV that goes with Source's horizontal FOV at this aspect."""
    horizontal = math.radians(source_horizontal_fov(fov, aspect))
    return math.degrees(2.0 * math.atan(math.tan(horizontal * 0.5) / max(aspect, 1e-9)))


def _clamp_fov(fov: float) -> float:
    try:
        value = float(fov)
    except (TypeError, ValueError):
        return DEFAULT_FOV
    if not math.isfinite(value) or value <= 0.0:
        return DEFAULT_FOV
    return max(MIN_FOV, min(MAX_FOV, value))


def _normalize(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(component * component for component in vector))
    if length <= 1e-12:
        return (0.0, 0.0, 1.0)
    return tuple(component / length for component in vector)


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def parse_xml(text: str, name: str = "") -> CameraPath:
    """HLAE's ``mirv_campath save`` XML."""
    if "<!DOCTYPE" in text.upper():
        raise CampathError("Camera path XML with a document type is not accepted.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise CampathError(f"The camera path XML could not be read: {exc}") from exc
    tag = root.tag.rsplit("}", 1)[-1].lower()
    if tag != "campath":
        raise CampathError(f"The camera path XML root is <{root.tag}>, not <campath>.")

    attributes = {key.lower(): value for key, value in root.attrib.items()}
    points = None
    for child in root:
        if child.tag.rsplit("}", 1)[-1].lower() == "points":
            points = child
            break
    if points is None:
        raise CampathError("The camera path XML has no <points> block.")

    frames: dict[float, Keyframe] = {}
    for point in points:
        if point.tag.rsplit("}", 1)[-1].lower() != "p":
            continue
        values = {key.lower(): value for key, value in point.attrib.items()}
        time = _float(values.get("t"))
        if time is None:
            continue
        position = (
            _float(values.get("x"), 0.0) or 0.0,
            _float(values.get("y"), 0.0) or 0.0,
            _float(values.get("z"), 0.0) or 0.0,
        )
        fov = _clamp_fov(_float(values.get("fov"), DEFAULT_FOV) or DEFAULT_FOV)
        quaternion = _xml_quaternion(values)
        if quaternion is not None:
            frames[time] = Keyframe(time, position, quaternion, fov, angles_from_quaternion(quaternion))
        else:
            angles = (
                _float(values.get("ry"), 0.0) or 0.0,
                _float(values.get("rz"), 0.0) or 0.0,
                _float(values.get("rx"), 0.0) or 0.0,
            )
            frames[time] = Keyframe.from_euler(time, position, angles, fov)

    if not frames:
        raise CampathError("The camera path XML has no usable <p> keyframes.")
    return CameraPath(
        frames=[frames[time] for time in sorted(frames)],
        name=name,
        kind="hlae-xml",
        position_interp=attributes.get("positioninterp", "default").lower(),
        rotation_interp=attributes.get("rotationinterp", "default").lower(),
        fov_interp=attributes.get("fovinterp", "default").lower(),
        source=str(Path(name)) if name else "",
        metadata={"offset": _float(attributes.get("offset"), 0.0) or 0.0, "hold": "hold" in attributes},
    )


def _xml_quaternion(values: dict[str, str]) -> tuple[float, float, float, float] | None:
    keys = ("qw", "qx", "qy", "qz")
    if not all(_float(values.get(key)) is not None for key in keys):
        return None
    return quaternion_normalize(tuple(_float(values[key], 0.0) or 0.0 for key in keys))


def parse_bvh(text: str, name: str = "", fov: float = DEFAULT_FOV) -> CameraPath:
    """HLAE's camera motion data BVH (XYZ channel order)."""
    lines = text.splitlines()
    if not lines or lines[0].strip().upper() != "HIERARCHY":
        raise CampathError("The BVH file does not start with HIERARCHY.")

    channels: list[str] | None = None
    motion_index = None
    for index, line in enumerate(lines):
        upper = line.strip().upper()
        if upper.startswith("CHANNELS") and channels is None:
            names = line.split()[2:]
            if len(names) >= 6:
                channels = [name.casefold() for name in names]
        if upper == "MOTION":
            motion_index = index
            break
    if channels is None or motion_index is None:
        raise CampathError("The BVH file has no MOTION channel block.")

    frame_count = None
    frame_time = None
    data_start = None
    for index in range(motion_index + 1, len(lines)):
        stripped = lines[index].strip()
        if not stripped:
            continue
        if frame_count is None:
            match = re.match(r"(?i)frames:\s*(\d+)", stripped)
            if match:
                frame_count = int(match.group(1))
                continue
        if frame_time is None:
            match = re.match(r"(?i)frame\s*time:\s*([-+0-9.eE]+)", stripped)
            if match:
                frame_time = float(match.group(1))
                data_start = index + 1
                break
    if frame_count is None or frame_time is None or frame_time <= 0.0 or data_start is None:
        raise CampathError("The BVH file's MOTION block is incomplete.")

    try:
        indices = {name: channels.index(name) for name in ("xposition", "yposition", "zposition", "zrotation", "xrotation", "yrotation")}
    except ValueError as exc:
        raise CampathError("The BVH file's channels are not HLAE's six-channel camera rig.") from exc

    frames = []
    for frame_index in range(frame_count):
        line_index = data_start + frame_index
        if line_index >= len(lines):
            raise CampathError("The BVH file ends before its frame count.")
        parts = _FLOAT.findall(lines[line_index])
        if len(parts) < len(channels):
            raise CampathError(f"BVH frame {frame_index} has too few channels.")
        values = [float(part) for part in parts[: len(channels)]]
        x_position = values[indices["xposition"]]
        y_position = values[indices["yposition"]]
        z_position = values[indices["zposition"]]
        x_rotation = values[indices["xrotation"]]
        y_rotation = values[indices["yrotation"]]
        z_rotation = values[indices["zrotation"]]
        position = (-z_position, -x_position, y_position)
        angles = (-x_rotation, y_rotation, -z_rotation)
        frames.append(Keyframe.from_euler(frame_index * frame_time, position, angles, fov))

    if not frames:
        raise CampathError("The BVH file has no frames.")
    return CameraPath(
        frames=frames,
        name=name,
        kind="hlae-bvh",
        source=str(Path(name)) if name else "",
        metadata={"fps": 1.0 / frame_time, "frame_time": frame_time},
    )


def parse_sourcemvm_json(text: str, name: str = "", tick_rate: float = DEFAULT_TICK_RATE) -> CameraPath:
    """The ``.campath.json`` used by the Deadlock MVM launcher (SourceMVM's sibling)."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise CampathError(f"The camera path JSON could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise CampathError("The camera path JSON is not an object.")
    keyframes = data.get("Keyframes")
    if not isinstance(keyframes, list) or not keyframes:
        raise CampathError("The camera path JSON has no Keyframes list.")
    rate = float(tick_rate) if tick_rate and tick_rate > 0.0 else DEFAULT_TICK_RATE
    if data.get("TickRate"):
        rate = float(data["TickRate"])

    frames: dict[float, Keyframe] = {}
    for entry in keyframes:
        if not isinstance(entry, dict) or entry.get("IsValid") is False:
            continue
        camera = entry.get("Camera")
        if not isinstance(camera, dict) or camera.get("IsValid") is False:
            continue
        tick = _float(entry.get("DemoTick"))
        seconds = _float(entry.get("Time"))
        time = seconds if seconds is not None else (tick / rate if tick is not None else None)
        if time is None:
            continue
        position = (
            _float(camera.get("X"), 0.0) or 0.0,
            _float(camera.get("Y"), 0.0) or 0.0,
            _float(camera.get("Z"), 0.0) or 0.0,
        )
        angles = (
            _float(camera.get("Pitch"), 0.0) or 0.0,
            _float(camera.get("Yaw"), 0.0) or 0.0,
            _float(camera.get("Roll"), 0.0) or 0.0,
        )
        frames[time] = Keyframe.from_euler(time, position, angles, _float(camera.get("Fov"), DEFAULT_FOV) or DEFAULT_FOV)

    if not frames:
        raise CampathError("The camera path JSON has no usable keyframes.")
    return CameraPath(
        frames=[frames[time] for time in sorted(frames)],
        name=name,
        kind="sourcemvm-json",
        source=str(Path(name)) if name else "",
        metadata={"tick_rate": rate, "schema": data.get("SchemaVersion")},
    )


def load(path: Path, tick_rate: float = DEFAULT_TICK_RATE) -> CameraPath:
    """Read an HLAE XML/BVH or SourceMVM-compatible JSON camera path."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CampathError(f"The camera path file could not be read: {exc}") from exc
    stripped = text.lstrip()
    if stripped.startswith("<"):
        return parse_xml(text, path.name)
    if stripped.startswith("{"):
        return parse_sourcemvm_json(text, path.name, tick_rate)
    if "HIERARCHY" in text.upper():
        return parse_bvh(text, path.name)
    suffix = path.suffix.casefold()
    if suffix == ".xml":
        return parse_xml(text, path.name)
    if suffix == ".bvh":
        return parse_bvh(text, path.name)
    if suffix == ".json":
        return parse_sourcemvm_json(text, path.name, tick_rate)
    raise CampathError("The camera path file is not HLAE XML, HLAE BVH or camera path JSON.")


def _float(value, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        match = _FLOAT.search(str(value))
        return float(match.group()) if match else default
