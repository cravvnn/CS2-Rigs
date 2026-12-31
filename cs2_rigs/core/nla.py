"""Plan a chain of game clips and find the bone that carries horizontal root motion.

No Blender imports here: the maths and the bone names are testable on their own.
Blender's NLA strips cannot overlap on one track, so each clip starts where the
previous one ends and its blend-in eats into its own first frames. `place_strip`
also models a real overlap for callers that lay clips out on separate tracks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TRACK_NAME = "CS2 Rigs"
LAYER_TRACK_PREFIX = "CS2 Rigs Layer"
LAYER_MASK_PROP = "cs2rig_layer_mask"
LAYER_SOURCE_PROP = "cs2rig_layer_source"
IN_PLACE_CONSTRAINT = "In-Place Root Motion"
IN_PLACE_WEAPON_CONSTRAINT = "In-Place Weapon Offset"
IN_PLACE_PROP = "cs2rig_in_place"
DEFAULT_BLEND_FRAMES = 4

MASK_UPPER = "upper"
MASK_LOWER = "lower"
MASK_ARMS = "arms"
MASK_HEAD = "head"

LAYER_MASKS: tuple[tuple[str, str, str], ...] = (
    (
        MASK_UPPER,
        "Upper Body",
        "Spine, head, arms, hands, fingers and weapon bone — layers over running/crouching legs",
    ),
    (
        MASK_LOWER,
        "Lower Body",
        "Root motion, pelvis, legs, ankles and toes — layers over upper-body poses",
    ),
    (
        MASK_ARMS,
        "Arms & Weapon",
        "Clavicles, arms, hands, fingers and weapon bone — keeps torso/head from base clip",
    ),
    (
        MASK_HEAD,
        "Head & Neck",
        "Neck, head and eyeballs only",
    ),
)

VALID_LAYER_MASKS = frozenset(item[0] for item in LAYER_MASKS)
_MASK_SHORT_LABELS: dict[str, str] = {
    MASK_UPPER: "Upper",
    MASK_LOWER: "Lower",
    MASK_ARMS: "Arms",
    MASK_HEAD: "Head",
}

_FCURVE_BONE_RE = re.compile(r'^pose\.bones\[(?:"([^"]+)"|\'([^\']+)\')\]')

_HEAD_EXACT = frozenset({"neck", "head", "eye_target"})
_HEAD_PREFIXES = ("neck_", "head_", "eyeball_", "eye_")

_ARMS_EXACT = frozenset({"wpn", "weapon"})
_ARMS_PREFIXES = (
    "clavicle_",
    "arm_",
    "armupper",
    "armlower",
    "hand_",
    "finger_",
    "scapula_",
    "wpn",
    "weapon_",
)

_LOWER_EXACT = frozenset({"root_motion", "pelvis"})
_LOWER_PREFIXES = ("leg_", "ankle_", "ball_", "thigh_", "calf_", "foot_", "toe_", "hip")
_LOWER_JIGGLE_TOKENS = (
    "holster",
    "pouch",
    "thigh",
    "leg",
    "hip",
    "pelvis",
    "skirt",
    "waist",
    "knee",
    "ankle",
    "boot",
)

_UPPER_EXACT = frozenset({"spine", "chest", "torso"})
_UPPER_PREFIXES = (
    "spine_",
    "scap_",
    "chest_",
    "torso_",
    "collar",
    "backpack",
    "bag_",
    "hair_",
    "hat_",
    "helmet_",
    "visor_",
    "mask_",
)

_ONE_SHOT_TOKENS = frozenset(
    {
        "reload",
        "reload2",
        "throw",
        "flinch",
        "draw",
        "deploy",
        "shoot",
        "fire",
        "inspect",
        "attack",
        "swing",
        "frontswing",
        "stab",
        "backstab",
        "death",
        "die",
        "jump",
        "land",
        "enter",
        "exit",
        "hit",
        "plant",
        "planting",
    }
)
_LOOP_TOKENS = frozenset(
    {
        "idle",
        "loop",
        "run",
        "walk",
        "aim",
        "sprint",
        "crouch",
        "crouching",
        "ladder",
        "strafe",
        "inair",
        "fall",
    }
)

# Third-person CS2 clips animate the hips themselves; their 'root_motion' bone
# stays at zero. First-person clips move the arms' own root bone instead.
ROOT_MOTION_BONES = {
    "worldmodel": ("pelvis", "root_motion"),
    "viewmodel": ("root_motion",),
}
HORIZONTAL_AXES = (0, 1)  # Blender X and Y. Z is up, and stays free.


@dataclass(frozen=True)
class StripPlacement:
    """One clip's place on the NLA timeline, in whole frames."""

    start: int
    end: int
    blend_in: int

    @property
    def length(self) -> int:
        return self.end - self.start


def clip_frames(frame_range) -> int:
    """How many whole frames a clip covers, never less than one.

    The converter writes a clip of N frames as 0 .. N-1 plus a last key a
    fraction before the next frame (21.999 for 22 frames at 30 fps), so the
    rounded span is the clip's own length without stretching it.
    """
    start, end = float(frame_range[0]), float(frame_range[1])
    return max(1, int(round(end - start)))


def clamp_blend(blend_frames, length: int) -> int:
    """Blend frames that fit inside a clip: never the whole clip, never negative."""
    length = max(1, int(length))
    if length <= 1:
        return 0
    return max(0, min(int(blend_frames), length - 1))


def place_strip(cursor: int, length: int, blend_frames: int = 0, *, overlap: bool = False) -> StripPlacement:
    """Place one clip after `cursor`.

    The range always covers at least one frame. `blend_in` is clamped to the
    clip's own length, so a short clip can never have a blend that runs past its
    end. With `overlap`, the strip starts `blend_in` frames before the cursor so
    the outgoing clip stays underneath the blend; the start is clamped at zero
    so an overlap can never make a negative range.
    """
    length = max(1, int(length))
    blend = clamp_blend(blend_frames, length)
    cursor = max(0, int(cursor))
    start = max(0, cursor - blend) if overlap else cursor
    return StripPlacement(start=start, end=start + length, blend_in=blend)


def plan_chain(lengths, blend_frames: int = 0, frame_start: int = 0, *, overlap: bool = False) -> list[StripPlacement]:
    """Place every clip in order. The first one starts on `frame_start` and does not blend in."""
    placements: list[StripPlacement] = []
    cursor = max(0, int(frame_start))
    for index, length in enumerate(lengths):
        placement = place_strip(cursor, length, 0 if index == 0 else blend_frames, overlap=overlap)
        placements.append(placement)
        cursor = placement.end
    return placements


def timeline_range(placements) -> tuple[int, int]:
    """First and last frame a chain covers; (0, 0) when there is nothing in it."""
    placements = list(placements)
    if not placements:
        return (0, 0)
    return (min(item.start for item in placements), max(item.end for item in placements))


def summary_text(count: int, start: int, end: int) -> str:
    """The one-line summary the Animation section shows, e.g. 'NLA: 3 clips · 0–96'."""
    if count <= 0:
        return ""
    clips = "clip" if count == 1 else "clips"
    return f"NLA: {count} {clips} · {int(start)}–{int(end)}"


def root_motion_bone(skeleton: str, bone_names=()) -> str:
    """The bone whose horizontal translation moves a rig across the floor.

    Third-person worldmodel clips animate `pelvis`; first-person viewmodel clips
    animate their `root_motion`. A rig without the expected bone falls back to
    the other candidate, and an unknown skeleton has none.
    """
    names = set(bone_names)
    for candidate in ROOT_MOTION_BONES.get(skeleton, ()):
        if not names or candidate in names:
            return candidate
    return ""


def location_path(bone: str) -> str:
    """The action channel a pose bone's translation lives on."""
    return f'pose.bones["{bone}"].location'


def root_motion_channels(bone: str) -> dict[str, tuple[int, ...]]:
    """The channel path and the axes that count as root motion.

    Horizontal axes are locked in place; the vertical axis is left alone so a
    run keeps its bob.
    """
    return {"path": location_path(bone), "horizontal": HORIZONTAL_AXES, "vertical": (2,)}


def horizontal_lock(x: float, y: float) -> dict[str, float]:
    """Limit Location values that pin a bone's armature-space head to (x, y), leaving Z free."""
    return {"min_x": float(x), "max_x": float(x), "min_y": float(y), "max_y": float(y)}


def in_place_axis_expression(row, anchor_var: str) -> tuple[str, tuple[int, ...]]:
    """Build a pure-arithmetic Blender C++ simple driver expression for `anchor - unconstrained_pelvis_axis`.

    Given row `r = (m0, m1, m2, c0)` of the effective pelvis-local-to-armature-pose
    matrix `M_eff = M_root_pose @ M_root_rest^-1 @ M_pelvis_rest`, the unconstrained
    pelvis head along that axis is `c0 + m0*p0 + m1*p1 + m2*p2`. Returning
    `anchor_var - c0 - m0*p0 - m1*p1 - m2*p2` shifts `wpnPivot` by the exact XY
    delta `LIMIT_LOCATION` applies to `pelvis`, keeping held weapons locked in hand
    even when Blender's Auto-Run Python Scripts is disabled.
    """
    parts = [anchor_var]
    c0 = float(row[3])
    if abs(c0) > 1e-6:
        parts.append(f"{-c0:+.8f}")
    used: list[int] = []
    for col in range(3):
        coef = float(row[col])
        if abs(coef) > 1e-4:
            parts.append(f"{-coef:+.8f}*p{col}")
            used.append(col)
    return "".join(parts), tuple(used)


# --- Bone-masked NLA layering -----------------------------------------------


def _is_head_bone(low: str) -> bool:
    return low in _HEAD_EXACT or low.startswith(_HEAD_PREFIXES)


def _is_arms_bone(low: str) -> bool:
    return low in _ARMS_EXACT or low.startswith(_ARMS_PREFIXES)


def _is_lower_jiggle(low: str) -> bool:
    return low.startswith("jiggle_") and any(token in low for token in _LOWER_JIGGLE_TOKENS)


def _is_lower_bone(low: str) -> bool:
    return low in _LOWER_EXACT or low.startswith(_LOWER_PREFIXES) or _is_lower_jiggle(low)


def _is_upper_bone(low: str) -> bool:
    if _is_head_bone(low) or _is_arms_bone(low):
        return True
    if low in _UPPER_EXACT or low.startswith(_UPPER_PREFIXES):
        return True
    if low.startswith("jiggle_") and not _is_lower_jiggle(low):
        return True
    return False


def bone_in_mask(bone_name: str, mask: str) -> bool:
    """True when `bone_name` belongs to the CS2 third-person skeleton mask."""
    low = (bone_name or "").strip().lower()
    if not low:
        return False
    if mask == MASK_UPPER:
        return _is_upper_bone(low)
    if mask == MASK_LOWER:
        return _is_lower_bone(low)
    if mask == MASK_ARMS:
        return _is_arms_bone(low)
    if mask == MASK_HEAD:
        return _is_head_bone(low)
    return False


def fcurve_bone_name(data_path: str) -> str:
    """Extract the pose bone name from an F-curve data path, or '' when it targets no bone."""
    if not data_path:
        return ""
    match = _FCURVE_BONE_RE.match(data_path)
    if match is None:
        return ""
    return match.group(1) if match.group(1) is not None else (match.group(2) or "")


def filter_fcurve_paths(data_paths, mask: str) -> list[str]:
    """Return only F-curve data paths whose target bone belongs to `mask`."""
    return [path for path in data_paths if bone_in_mask(fcurve_bone_name(path), mask)]


def mask_short_label(mask: str) -> str:
    """Short title for a mask key, e.g. 'upper' -> 'Upper'."""
    key = (mask or "").strip().lower()
    return _MASK_SHORT_LABELS.get(key, key.title() if key else "Upper")


def layer_track_name(mask: str, index: int = 1) -> str:
    """Name of a bone-masked NLA layer track, e.g. 'CS2 Rigs Layer Upper' or 'CS2 Rigs Layer Upper 2'."""
    label = mask_short_label(mask)
    idx = max(1, int(index))
    return f"{LAYER_TRACK_PREFIX} {label}" if idx == 1 else f"{LAYER_TRACK_PREFIX} {label} {idx}"


def layer_summary_text(entries: list[tuple[str, str, float]]) -> str:
    """One-line summary for active NLA layers, e.g. 'Upper: reload_ak (100%)' or '2 layers · Upper, Head'."""
    if not entries:
        return ""
    if len(entries) == 1:
        mask, clip_name, influence = entries[0]
        label = mask_short_label(mask)
        short_clip = (clip_name or "").rsplit("/", 1)[-1] or "clip"
        pct = int(round(max(0.0, min(1.0, float(influence))) * 100.0))
        return f"{label}: {short_clip} ({pct}%)"
    seen: list[str] = []
    for mask, _clip_name, _influence in entries:
        label = mask_short_label(mask)
        if label not in seen:
            seen.append(label)
    return f"{len(entries)} layers · {', '.join(seen)}"


def is_looping_clip(clip_name: str) -> bool:
    """True for continuous locomotion/idle/loop clips that should repeat across a longer base span."""
    stem = (clip_name or "").rsplit("/", 1)[-1].lower()
    if not stem:
        return False
    tokens = {tok for tok in re.split(r"[^a-z0-9]+", stem) if tok}
    if "loop" in tokens:
        return True
    if tokens & _ONE_SHOT_TOKENS:
        return False
    return bool(tokens & _LOOP_TOKENS)


def compute_layer_repeat(base_span: int, layer_length: int, *, match_base: bool = True) -> float:
    """Repeat factor for a layered strip so a shorter loop covers `base_span` cleanly."""
    if not match_base:
        return 1.0
    span = int(base_span)
    length = int(layer_length)
    if span <= 0 or length <= 0 or length >= span:
        return 1.0
    return float(span) / float(length)


def clamp_layer_blend(blend_frames: int, total_length: int) -> int:
    """Symmetric blend_in/blend_out frames that never overlap inside a layer strip."""
    length = max(1, int(total_length))
    if length <= 1:
        return 0
    return max(0, min(int(blend_frames), (length - 1) // 2))


# --- Quaternion hemisphere alignment for NLA crossfades & layers -------------


def quat_dot(a, b) -> float:
    """4D dot product between two `(w, x, y, z)` quaternions."""
    return float(a[0]) * float(b[0]) + float(a[1]) * float(b[1]) + float(a[2]) * float(b[2]) + float(a[3]) * float(b[3])


def ensure_quat_continuity(quats) -> list[tuple[float, float, float, float]]:
    """Flip consecutive antipodal quaternions so adjacent keys never spin 180+ degrees."""
    out: list[tuple[float, float, float, float]] = []
    prev: tuple[float, float, float, float] | None = None
    for q in quats:
        cur = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
        if prev is not None and quat_dot(prev, cur) < 0.0:
            cur = (-cur[0], -cur[1], -cur[2], -cur[3])
        out.append(cur)
        prev = cur
    return out


def should_flip_quat_track(track_quats, ref_quats) -> bool:
    """True when `track_quats` lies in the opposite quaternion hemisphere from `ref_quats`.

    Blender NLA blends quaternion F-curves component-wise (NLERP without antipodal sign
    alignment), so `dot < 0` across two clips causes a 180-degree bone flip during
    blend-in, blend-out, or partial layer influence. Negating all 4 components preserves
    the exact 3D rotation while guaranteeing shortest-arc NLA blending.
    """
    total = 0.0
    count = 0
    for q, ref in zip(track_quats, ref_quats):
        total += quat_dot(q, ref)
        count += 1
    return count > 0 and total < 0.0


def align_quat_sequence(
    quats,
    ref_quats=None,
) -> tuple[list[tuple[float, float, float, float]], bool]:
    """Ensure internal sign continuity and align `quats` to the hemisphere of `ref_quats`."""
    cont = ensure_quat_continuity(quats)
    if not cont or ref_quats is None:
        return cont, False
    refs = list(ref_quats)
    if not refs:
        return cont, False
    if len(refs) == 1 and len(cont) > 1:
        refs = refs * len(cont)
    if should_flip_quat_track(cont, refs):
        return [(-q[0], -q[1], -q[2], -q[3]) for q in cont], True
    return cont, False
