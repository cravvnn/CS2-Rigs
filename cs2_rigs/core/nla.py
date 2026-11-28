"""Plan a chain of game clips and find the bone that carries horizontal root motion.

No Blender imports here: the maths and the bone names are testable on their own.
Blender's NLA strips cannot overlap on one track, so each clip starts where the
previous one ends and its blend-in eats into its own first frames. `place_strip`
also models a real overlap for callers that lay clips out on separate tracks.
"""

from __future__ import annotations

from dataclasses import dataclass

TRACK_NAME = "CS2 Rigs"
IN_PLACE_CONSTRAINT = "In-Place Root Motion"
IN_PLACE_PROP = "cs2rig_in_place"
DEFAULT_BLEND_FRAMES = 4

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
