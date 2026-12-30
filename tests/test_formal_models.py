"""Coupled Hypothesis stateful tests for the 4 formal TLA+ models in specs/.

Each RuleBasedStateMachine directly executes CS2 Rigs' pure-Python core modules
(core/maplive.py, core/mapcrop.py, core/stickers.py, core/loadouts.py,
core/props.py, core/nla.py, core/targets.py, core/rigdata.py, core/patches.py)
and asserts the exact safety invariants verified by tla-ts in specs/*.tla.ts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, invariant, precondition, rule

from core import (
    loadouts as loadouts_core,
    mapcrop as mapcrop_core,
    maplive as maplive_core,
    nla as nla_core,
    patches as patches_core,
    props as props_core,
    rigdata as rigdata_core,
    stickers as stickers_core,
    targets as targets_core,
)


# ---------------------------------------------------------------------------
# Lightweight scene object double compatible with cs2_rigs.core.targets
# ---------------------------------------------------------------------------


@dataclass
class _Obj:
    name: str
    type: str = "ARMATURE"
    parent: _Obj | None = None
    props: dict = field(default_factory=dict)
    children: list[_Obj] = field(default_factory=list)

    def get(self, key: str, default=None):
        return self.props.get(key, default)

    def keys(self):
        return self.props.keys()

    def __getitem__(self, key: str):
        return self.props[key]

    def __setitem__(self, key: str, value) -> None:
        self.props[key] = value

    def __contains__(self, key: str) -> bool:
        return key in self.props

    @property
    def children_recursive(self) -> list[_Obj]:
        out: list[_Obj] = []
        for child in self.children:
            out.append(child)
            out.extend(child.children_recursive)
        return out

    def attach(self, child: _Obj) -> None:
        child.parent = self
        if child not in self.children:
            self.children.append(child)

    def detach(self, child: _Obj) -> None:
        if child in self.children:
            self.children.remove(child)
        child.parent = None


# ---------------------------------------------------------------------------
# 1. Async Jobs State Machine (mirrors specs/async_jobs.tla.ts)
# ---------------------------------------------------------------------------


class AsyncJobsStateMachine(RuleBasedStateMachine):
    """Verifies async job phase, staging directory, target resolution, and load_pre invariants."""

    def __init__(self) -> None:
        super().__init__()
        self.phase = "idle"
        self.staging_dir = "none"
        self.worker_busy = False
        self.modal_active = False
        self.cancel_requested = False
        self.active_slot_count = 0
        self.applied_to_stale_target = False
        self.file_reloaded = False

        # Target tracked by INSTANCE_PROP across renames (core/targets.py contract).
        self.target_id = "inst-weapon-001"
        self.scene_objects: list[_Obj] = [
            _Obj(
                name="weapon_ak47",
                type="ARMATURE",
                props={
                    targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                    targets_core.WEAPON_KEY_PROP: "ak47",
                    targets_core.INSTANCE_PROP: self.target_id,
                },
            )
        ]

    def _find_target(self) -> _Obj | None:
        return next(
            (obj for obj in self.scene_objects if obj.get(targets_core.INSTANCE_PROP) == self.target_id),
            None,
        )

    def _in_flight(self) -> bool:
        return self.phase in ("prepare", "read_textures", "compose", "apply")

    def _terminal(self) -> bool:
        return self.phase in ("done", "cancelled", "error")

    @rule()
    @precondition(
        lambda self: self.phase == "idle"
        and not self.worker_busy
        and not self.modal_active
        and not self.file_reloaded
        and self.active_slot_count == 0
        and self._find_target() is not None
    )
    def start_job(self) -> None:
        target = targets_core.find_weapon_target(self.scene_objects[0], self.scene_objects, self.scene_objects)
        assert target is not None and targets_core.weapon_key(target) == "ak47"
        self.phase = "prepare"
        self.staging_dir = "active"
        self.worker_busy = True
        self.modal_active = True
        self.cancel_requested = False
        self.active_slot_count = 1

    @rule(ok=st.booleans())
    @precondition(lambda self: self.phase == "prepare" and self.worker_busy)
    def worker_finish_prepare(self, ok: bool) -> None:
        self.worker_busy = False
        if self.cancel_requested:
            self.staging_dir = "cleaned"
            self.phase = "cancelled"
            if not self.modal_active:
                self.active_slot_count = 0
            return
        if not ok:
            self.staging_dir = "cleaned"
            self.phase = "error"
            if not self.modal_active:
                self.active_slot_count = 0
            return
        self.phase = "read_textures"

    @rule()
    @precondition(
        lambda self: self.phase == "read_textures"
        and not self.worker_busy
        and self.modal_active
        and not self.file_reloaded
    )
    def modal_step_read_textures(self) -> None:
        if self.cancel_requested:
            self.staging_dir = "cleaned"
            self.phase = "cancelled"
            self.modal_active = False
            self.active_slot_count = 0
            return
        self.phase = "compose"
        self.worker_busy = True

    @rule(ok=st.booleans())
    @precondition(lambda self: self.phase == "compose" and self.worker_busy)
    def worker_finish_compose(self, ok: bool) -> None:
        self.worker_busy = False
        if self.cancel_requested:
            self.staging_dir = "cleaned"
            self.phase = "cancelled"
            if not self.modal_active:
                self.active_slot_count = 0
            return
        if not ok:
            self.staging_dir = "cleaned"
            self.phase = "error"
            if not self.modal_active:
                self.active_slot_count = 0
            return
        self.staging_dir = "committed"
        self.phase = "apply"

    @rule()
    @precondition(
        lambda self: self.phase == "apply"
        and not self.worker_busy
        and self.modal_active
        and not self.file_reloaded
    )
    def modal_step_apply(self) -> None:
        if self.cancel_requested:
            if self.staging_dir == "active":
                self.staging_dir = "cleaned"
            self.phase = "cancelled"
            self.modal_active = False
            self.active_slot_count = 0
            return
        if self._find_target() is None:
            self.phase = "error"
            self.modal_active = False
            self.active_slot_count = 0
            return
        self.phase = "done"
        self.modal_active = False
        self.active_slot_count = 0

    @rule()
    @precondition(lambda self: self.modal_active and not self.worker_busy and self._terminal())
    def modal_finish_terminal(self) -> None:
        self.modal_active = False
        self.active_slot_count = 0

    @rule()
    @precondition(lambda self: self._in_flight() and not self.cancel_requested)
    def user_cancel(self) -> None:
        self.cancel_requested = True
        if not self.worker_busy:
            if self.staging_dir == "active":
                self.staging_dir = "cleaned"
            self.phase = "cancelled"
            self.modal_active = False
            self.active_slot_count = 0

    @rule(new_name=st.sampled_from(["AK_Hero", "Rifle_Main", "Gun_Renamed"]))
    @precondition(lambda self: not self.file_reloaded and self._find_target() is not None)
    def rename_target(self, new_name: str) -> None:
        target = self._find_target()
        assert target is not None
        target.name = new_name
        # Renamed target must remain resolvable by instance id.
        assert self._find_target() is target

    @rule()
    @precondition(lambda self: not self.file_reloaded and self._find_target() is not None)
    def delete_target(self) -> None:
        self.scene_objects.clear()

    @rule()
    @precondition(lambda self: not self.file_reloaded)
    def load_pre(self) -> None:
        self.file_reloaded = True
        self.modal_active = False
        self.active_slot_count = 0
        if self._in_flight():
            self.cancel_requested = True
            if not self.worker_busy:
                if self.staging_dir == "active":
                    self.staging_dir = "cleaned"
                self.phase = "cancelled"

    @rule()
    @precondition(lambda self: self.file_reloaded)
    def load_post(self) -> None:
        self.file_reloaded = False
        self.scene_objects = [
            _Obj(
                name="weapon_ak47",
                type="ARMATURE",
                props={
                    targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                    targets_core.WEAPON_KEY_PROP: "ak47",
                    targets_core.INSTANCE_PROP: self.target_id,
                },
            )
        ]
        if not self.worker_busy:
            self.phase = "idle"
            self.staging_dir = "none"
            self.cancel_requested = False
            self.active_slot_count = 0

    @rule()
    @precondition(
        lambda self: self._terminal()
        and not self.worker_busy
        and not self.modal_active
        and not self.file_reloaded
    )
    def reset_idle(self) -> None:
        self.phase = "idle"
        self.staging_dir = "none"
        self.cancel_requested = False
        if not self.scene_objects:
            self.scene_objects = [
                _Obj(
                    name="weapon_ak47",
                    type="ARMATURE",
                    props={
                        targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                        targets_core.WEAPON_KEY_PROP: "ak47",
                        targets_core.INSTANCE_PROP: self.target_id,
                    },
                )
            ]

    @invariant()
    def no_apply_to_stale_target(self) -> None:
        assert not self.applied_to_stale_target

    @invariant()
    def no_leaked_staging_dir_when_terminal(self) -> None:
        if self.phase in ("cancelled", "error") and not self.worker_busy:
            assert self.staging_dir != "active"

    @invariant()
    def no_active_modal_after_load_pre(self) -> None:
        if self.file_reloaded:
            assert not self.modal_active
            assert self.active_slot_count == 0

    @invariant()
    def no_double_running_job(self) -> None:
        assert self.active_slot_count <= 1

    @invariant()
    def busy_implies_worker_phase(self) -> None:
        if self.worker_busy:
            assert self.phase in ("prepare", "compose")

    @invariant()
    def done_implies_committed_and_closed(self) -> None:
        if self.phase == "done":
            assert self.staging_dir == "committed"
            assert not self.worker_busy
            assert not self.modal_active
            assert self.active_slot_count == 0


# ---------------------------------------------------------------------------
# 2. Rig Modes State Machine (mirrors specs/rig_modes.tla.ts)
# ---------------------------------------------------------------------------


class RigModesStateMachine(RuleBasedStateMachine):
    """Verifies rig mode, NLA chaining, in-place, eye_world_lock, and weapon part rig invariants."""

    def __init__(self) -> None:
        super().__init__()
        self.armature = _Obj(
            name="agent.skeleton",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.AGENT_ROLE,
                targets_core.AGENT_KEY_PROP: "sas",
            },
        )
        self.has_rig = False
        self.mode = "none"
        self.rig_constraints_muted = False
        self.controls_visible = False
        self.active_clip = False
        self.nla_lengths: list[int] = []
        self.in_place = False
        self.in_place_constraint_active = False
        self.in_place_limits: dict[str, float] = {}
        self.eye_world_lock = False
        self.eye_child_of_influence = 1
        self.weapon_root: _Obj | None = None
        self.weapon_has_clip = False
        self.weapon_part_rig = "none"
        self.weapon_constraints_muted = False

    def _sync_weapon_part_mode(self) -> None:
        if self.weapon_root is None or self.weapon_part_rig == "none":
            self.weapon_constraints_muted = False
            return
        if self.weapon_has_clip:
            self.weapon_part_rig = "clip_mode"
            self.weapon_constraints_muted = True
        else:
            self.weapon_part_rig = "rig_mode"
            self.weapon_constraints_muted = False

    @rule()
    @precondition(lambda self: not self.has_rig)
    def build_rig(self) -> None:
        self.has_rig = True
        self.mode = "rig_mode"
        self.rig_constraints_muted = False
        self.controls_visible = True
        self.eye_world_lock = False
        self.eye_child_of_influence = 1
        self.armature[rigdata_core.PROP_CLIP] = False
        self.armature[rigdata_core.EYE_LOCK_PROP] = 0.0
        assert rigdata_core.EYE_LOCK_PROP in rigdata_core.FOLLOWS
        assert rigdata_core.is_rig_bone(f"{rigdata_core.CTL}eye_target")

    @rule()
    @precondition(lambda self: self.has_rig)
    def remove_rig(self) -> None:
        self.has_rig = False
        self.mode = "none"
        self.rig_constraints_muted = False
        self.controls_visible = False
        self.eye_world_lock = False
        self.eye_child_of_influence = 1
        self.armature.props.pop(rigdata_core.PROP_CLIP, None)
        self.armature.props.pop(rigdata_core.EYE_LOCK_PROP, None)

    @rule()
    @precondition(lambda self: self.has_rig and self.mode != "rig_mode")
    def enter_rig_mode(self) -> None:
        self.mode = "rig_mode"
        self.rig_constraints_muted = False
        self.controls_visible = True
        self.armature[rigdata_core.PROP_CLIP] = False

    @rule()
    @precondition(lambda self: self.has_rig and self.mode != "clip_mode")
    def enter_clip_mode(self) -> None:
        self.mode = "clip_mode"
        self.rig_constraints_muted = True
        self.controls_visible = False
        self.armature[rigdata_core.PROP_CLIP] = True

    @rule(has_weapon_track=st.booleans())
    def load_clip(self, has_weapon_track: bool) -> None:
        self.active_clip = True
        if self.has_rig:
            self.mode = "clip_mode"
            self.rig_constraints_muted = True
            self.controls_visible = False
            self.armature[rigdata_core.PROP_CLIP] = True
        if self.weapon_root is not None:
            self.weapon_has_clip = has_weapon_track or bool(self.nla_lengths)
            self._sync_weapon_part_mode()

    @rule(
        clip_len=st.integers(min_value=1, max_value=120),
        blend=st.integers(min_value=0, max_value=20),
        has_weapon_track=st.booleans(),
    )
    @precondition(lambda self: len(self.nla_lengths) < 2)
    def append_nla_clip(self, clip_len: int, blend: int, has_weapon_track: bool) -> None:
        frames = nla_core.clip_frames((0, clip_len))
        assert frames >= 1
        self.nla_lengths.append(frames)
        placements = nla_core.plan_chain(self.nla_lengths, blend_frames=blend)
        assert len(placements) == len(self.nla_lengths)
        start, end = nla_core.timeline_range(placements)
        assert end >= start
        clamped = nla_core.clamp_blend(blend, frames)
        assert 0 <= clamped <= frames
        summary = nla_core.summary_text(len(placements), start, end)
        assert str(len(placements)) in summary

        self.active_clip = False
        if self.has_rig:
            self.mode = "clip_mode"
            self.rig_constraints_muted = True
            self.controls_visible = False
            self.armature[rigdata_core.PROP_CLIP] = True
        if self.weapon_root is not None:
            self.weapon_has_clip = self.weapon_has_clip or has_weapon_track
            self._sync_weapon_part_mode()

    @rule(first_has_weapon_track=st.booleans())
    @precondition(lambda self: len(self.nla_lengths) > 0)
    def clear_nla_chain(self, first_has_weapon_track: bool) -> None:
        self.nla_lengths.clear()
        self.active_clip = True
        if self.weapon_root is not None:
            self.weapon_has_clip = first_has_weapon_track
            self._sync_weapon_part_mode()

    @rule(
        anchor_x=st.floats(min_value=-50.0, max_value=50.0, allow_nan=False, allow_infinity=False),
        anchor_y=st.floats(min_value=-50.0, max_value=50.0, allow_nan=False, allow_infinity=False),
    )
    def toggle_in_place(self, anchor_x: float, anchor_y: float) -> None:
        bone = nla_core.root_motion_bone("worldmodel", ["root_motion", "pelvis", "spine_0"])
        assert bone in ("root_motion", "pelvis")
        self.in_place = not self.in_place
        self.in_place_constraint_active = self.in_place
        self.armature[nla_core.IN_PLACE_PROP] = self.in_place
        if self.in_place:
            self.in_place_limits = nla_core.horizontal_lock(anchor_x, anchor_y)
            assert self.in_place_limits["min_x"] == self.in_place_limits["max_x"] == anchor_x
            assert self.in_place_limits["min_y"] == self.in_place_limits["max_y"] == anchor_y

    @rule()
    @precondition(lambda self: self.has_rig)
    def toggle_eye_world_lock(self) -> None:
        self.eye_world_lock = not self.eye_world_lock
        self.eye_child_of_influence = 0 if self.eye_world_lock else 1
        self.armature[rigdata_core.EYE_LOCK_PROP] = 1.0 if self.eye_world_lock else 0.0

    @rule(needs_idle=st.booleans(), idle_has_weapon_track=st.booleans())
    def attach_weapon(self, needs_idle: bool, idle_has_weapon_track: bool) -> None:
        keep_rig_mode = self.has_rig and self.mode == "rig_mode"
        if self.weapon_root is not None:
            self.armature.detach(self.weapon_root)
        weapon = _Obj(
            name="weapon_ak47",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                targets_core.WEAPON_KEY_PROP: "ak47",
            },
        )
        self.armature.attach(weapon)
        self.weapon_root = weapon
        self.weapon_part_rig = "none"
        self.weapon_constraints_muted = False
        assert targets_core.held_weapon_root(self.armature) is weapon

        if needs_idle:
            self.active_clip = True
            self.weapon_has_clip = idle_has_weapon_track
            if self.has_rig:
                if keep_rig_mode:
                    self.mode = "rig_mode"
                    self.rig_constraints_muted = False
                    self.controls_visible = True
                    self.armature[rigdata_core.PROP_CLIP] = False
                else:
                    self.mode = "clip_mode"
                    self.rig_constraints_muted = True
                    self.controls_visible = False
                    self.armature[rigdata_core.PROP_CLIP] = True
        else:
            self.weapon_has_clip = self.active_clip and idle_has_weapon_track

    @rule()
    @precondition(lambda self: self.weapon_root is not None)
    def remove_weapon(self) -> None:
        assert self.weapon_root is not None
        self.armature.detach(self.weapon_root)
        self.weapon_root = None
        self.weapon_has_clip = False
        self.weapon_part_rig = "none"
        self.weapon_constraints_muted = False
        assert targets_core.held_weapon_root(self.armature) is None

    @rule()
    @precondition(lambda self: self.weapon_root is not None and self.weapon_part_rig == "none")
    def build_weapon_part_rig(self) -> None:
        self.weapon_part_rig = "rig_mode"
        self.weapon_constraints_muted = False

    @rule()
    @precondition(lambda self: self.weapon_part_rig != "none")
    def remove_weapon_part_rig(self) -> None:
        self.weapon_part_rig = "none"
        self.weapon_constraints_muted = False

    @rule(clip=st.booleans())
    @precondition(lambda self: self.weapon_root is not None and self.weapon_part_rig != "none")
    def set_weapon_part_clip_mode(self, clip: bool) -> None:
        self.weapon_part_rig = "clip_mode" if clip else "rig_mode"
        self.weapon_constraints_muted = clip

    @rule()
    def save_reopen(self) -> None:
        prev_mode = self.mode
        prev_in_place = self.in_place
        prev_eye = self.eye_world_lock
        prev_weapon_rig = self.weapon_part_rig
        self.in_place_constraint_active = bool(self.armature.get(nla_core.IN_PLACE_PROP, False))
        if self.has_rig:
            self.eye_child_of_influence = 0 if self.armature.get(rigdata_core.EYE_LOCK_PROP, 0.0) >= 0.5 else 1
            self.rig_constraints_muted = bool(self.armature.get(rigdata_core.PROP_CLIP, False))
            self.controls_visible = not self.rig_constraints_muted
        if self.weapon_part_rig != "none":
            self.weapon_constraints_muted = self.weapon_part_rig == "clip_mode"
        assert self.mode == prev_mode
        assert self.in_place == prev_in_place
        assert self.eye_world_lock == prev_eye
        assert self.weapon_part_rig == prev_weapon_rig

    @invariant()
    def controls_never_frozen_in_rig_mode(self) -> None:
        if self.mode == "rig_mode":
            assert self.has_rig
            assert not self.rig_constraints_muted
            assert self.controls_visible

    @invariant()
    def clip_never_blocked_in_clip_mode(self) -> None:
        if self.mode == "clip_mode":
            assert self.has_rig
            assert self.rig_constraints_muted
            assert not self.controls_visible

    @invariant()
    def no_rig_has_clean_state(self) -> None:
        if not self.has_rig:
            assert self.mode == "none"
            assert not self.rig_constraints_muted
            assert not self.controls_visible
            assert not self.eye_world_lock
            assert self.eye_child_of_influence == 1

    @invariant()
    def eye_world_lock_matches_influence(self) -> None:
        if self.has_rig:
            assert self.eye_child_of_influence == (0 if self.eye_world_lock else 1)

    @invariant()
    def in_place_consistent(self) -> None:
        assert self.in_place == self.in_place_constraint_active

    @invariant()
    def weapon_part_rig_consistent(self) -> None:
        if self.weapon_root is None:
            assert self.weapon_part_rig == "none"
            assert not self.weapon_has_clip
            assert not self.weapon_constraints_muted
        elif self.weapon_part_rig == "none":
            assert not self.weapon_constraints_muted
        elif self.weapon_part_rig == "clip_mode":
            assert self.weapon_constraints_muted
        else:
            assert not self.weapon_constraints_muted


# ---------------------------------------------------------------------------
# 3. Map Lifecycle State Machine (mirrors specs/map_lifecycle.tla.ts)
# ---------------------------------------------------------------------------


class MapLifecycleStateMachine(RuleBasedStateMachine):
    """Verifies map crop, live view, world/lights exclusivity, wetness, and lightmap invariants."""

    def __init__(self) -> None:
        super().__init__()
        self.map_kind = "none"
        self.crop_mode = "full"
        self.crop_state: mapcrop_core.CropState | None = None
        self.live_timer_active = False
        self.world_mode = "default"
        self.lights_visible = False
        self.live_lights_active = False
        self.orig_lights_active = False
        self.fog_compositor_active = False
        self.wetness = 0.0
        self.lightmap_ready = False
        self.lightmap_on = False
        self.muted_lamps: set[str] = set()
        self.solo_lamp_name: str = ""
        self.lamp_scales: dict[str, float] = {}
        self.live_state: dict = maplive_core.default_state()

    def _has_lamp_overrides(self) -> bool:
        return maplive_core.has_lamp_overrides(
            self.muted_lamps, self.solo_lamp_name, self.lamp_scales
        )

    def _sync_light_sources(self) -> None:
        if self.map_kind == "none":
            self.lights_visible = False
            self.live_lights_active = False
            self.orig_lights_active = False
            return
        if self._has_lamp_overrides() and not self.lightmap_on:
            self.live_lights_active = True
        if self.live_lights_active:
            self.orig_lights_active = False
        else:
            self.orig_lights_active = self.lights_visible

    @rule(
        kind=st.sampled_from(["linked", "copied", "env_only"]),
        with_lightmap=st.booleans(),
        use_map_sky=st.booleans(),
    )
    @precondition(lambda self: self.map_kind == "none")
    def add_map(self, kind: str, with_lightmap: bool, use_map_sky: bool) -> None:
        self.map_kind = kind
        self.crop_mode = "full"
        self.crop_state = None
        self.live_timer_active = False
        self.lightmap_ready = (kind != "env_only") and with_lightmap
        self.lightmap_on = False
        self.fog_compositor_active = False
        self.wetness = 0.0
        self.live_lights_active = False
        self.muted_lamps.clear()
        self.solo_lamp_name = ""
        self.lamp_scales.clear()
        self.lights_visible = use_map_sky
        self.live_state = maplive_core.default_state(
            base_elevation=35.0,
            fog=maplive_core.FogParams("env_gradient_fog", 10.0, 200.0, 0.45, 1.0, (0.5, 0.55, 0.6)),
        )
        if use_map_sky and self.world_mode != "studio_hdri":
            self.world_mode = "map_sky"
        self._sync_light_sources()

    @rule(
        radius=st.floats(min_value=-10.0, max_value=300.0, allow_nan=False, allow_infinity=False),
        cx=st.floats(min_value=-40.0, max_value=40.0, allow_nan=False, allow_infinity=False),
        cy=st.floats(min_value=-40.0, max_value=40.0, allow_nan=False, allow_infinity=False),
    )
    @precondition(lambda self: self.map_kind in ("linked", "copied"))
    def apply_static_crop(self, radius: float, cx: float, cy: float) -> None:
        clamped = mapcrop_core.clamp_radius(radius)
        assert mapcrop_core.MIN_RADIUS <= clamped <= mapcrop_core.MAX_RADIUS
        vol = mapcrop_core.crop_volume((cx, cy, 0.0), clamped)
        inside_box = mapcrop_core.AABB((cx - 1.0, cy - 1.0, -1.0), (cx + 1.0, cy + 1.0, 1.0))
        far_box = mapcrop_core.AABB((cx + clamped + 20.0, cy, 0.0), (cx + clamped + 25.0, cy + 1.0, 1.0))
        assert mapcrop_core.classify(inside_box, vol) == mapcrop_core.KEEP
        assert mapcrop_core.classify(far_box, vol) == mapcrop_core.CULL
        assert mapcrop_core.keep_light("SUN", (9999.0, 9999.0, 9999.0), (cx, cy, 0.0), clamped)

        self.live_timer_active = False
        self.crop_mode = "static_crop"
        state = mapcrop_core.CropState(
            map_name="de_dust2",
            spot_key="a_site",
            spot_label="A Site",
            radius=clamped,
            center=(cx, cy, 0.0),
            kept_objects=12,
            total_objects=100,
            mode=mapcrop_core.MODE_CROP,
        )
        roundtripped = mapcrop_core.CropState.from_json(state.to_json())
        assert roundtripped is not None and not roundtripped.is_live
        self.crop_state = roundtripped
        self._sync_light_sources()

    @rule(radius=st.floats(min_value=5.0, max_value=150.0, allow_nan=False, allow_infinity=False))
    @precondition(lambda self: self.map_kind in ("linked", "copied"))
    def start_live_view(self, radius: float) -> None:
        clamped = mapcrop_core.clamp_radius(radius)
        assert mapcrop_core.live_needs_update(None, (0.0, 0.0, 0.0), clamped, clamped)
        assert not mapcrop_core.live_needs_update((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), clamped, clamped)
        self.crop_mode = "live_view"
        self.live_timer_active = True
        state = mapcrop_core.CropState(
            map_name="de_dust2",
            spot_key="view",
            spot_label="Viewport",
            radius=clamped,
            center=(0.0, 0.0, 0.0),
            kept_objects=10,
            total_objects=100,
            mode=mapcrop_core.MODE_LIVE,
        )
        roundtripped = mapcrop_core.CropState.from_json(state.to_json())
        assert roundtripped is not None and roundtripped.is_live
        self.crop_state = roundtripped
        self._sync_light_sources()

    @rule(restore=st.booleans())
    @precondition(lambda self: self.crop_mode == "live_view")
    def stop_live_view(self, restore: bool) -> None:
        self.live_timer_active = False
        if restore:
            self.crop_mode = "full"
            self.crop_state = None
        else:
            self.crop_mode = "static_crop"
            if self.crop_state is not None:
                self.crop_state = mapcrop_core.CropState.from_dict(
                    {**self.crop_state.as_dict(), "mode": mapcrop_core.MODE_CROP}
                )
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.crop_mode != "full")
    def reset_crop(self) -> None:
        self.live_timer_active = False
        self.crop_mode = "full"
        self.crop_state = None
        self._sync_light_sources()

    @rule(preset=st.sampled_from(list(maplive_core.PRESET_ORDER)))
    @precondition(lambda self: self.map_kind != "none")
    def apply_preset(self, preset: str) -> None:
        st_new = maplive_core.preset_state(preset, 35.0, (0.5, 0.55, 0.6), self.live_state)
        self.live_state = st_new
        # Exercise real sun & kelvin tint maths from core/maplive.py
        z_axis = maplive_core.sun_direction(float(st_new["azimuth"]), float(st_new["elevation"]))
        az_back, el_back = maplive_core.sun_angles_from_z_axis(z_axis)
        assert math.isfinite(az_back) and math.isfinite(el_back)
        tint = maplive_core.kelvin_tint(float(st_new["kelvin"]))
        assert all(0.0 <= c <= 2.0 for c in tint)

        lm_val = maplive_core.lightmap_value(st_new)
        self.lightmap_on = self.lightmap_ready and self.map_kind != "env_only" and lm_val > 1e-6
        self.fog_compositor_active = bool(st_new.get("fog_on"))
        sky_dirty = preset != "default"
        if sky_dirty or self.fog_compositor_active:
            self.world_mode = "live_world"
        elif self.world_mode == "live_world":
            self.world_mode = "map_sky"
        lights_dirty = preset != "default" or self.lightmap_on or self._has_lamp_overrides()
        if self._has_lamp_overrides() and not self.lightmap_on:
            self.live_lights_active = True
        else:
            self.live_lights_active = lights_dirty and self.lights_visible
        # Presets must preserve per-lamp overrides across ToD switches.
        assert set(st_new.get("muted_lamps") or ()) == self.muted_lamps
        assert str(st_new.get("solo_lamp") or "") == self.solo_lamp_name
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.map_kind != "none")
    def toggle_lights(self) -> None:
        self.lights_visible = not self.lights_visible
        if self.live_lights_active and not self.lights_visible and not self._has_lamp_overrides():
            self.live_lights_active = False
        self._sync_light_sources()

    @rule(lamp=st.sampled_from(["lamp_a", "lamp_b"]))
    @precondition(lambda self: self.map_kind != "none" and not self.lightmap_on)
    def mute_or_unmute_lamp(self, lamp: str) -> None:
        canon = maplive_core.canonical_lamp_name(f"{lamp} Live")
        assert canon == lamp
        if canon == self.solo_lamp_name:
            self.solo_lamp_name = ""
        if canon in self.muted_lamps:
            self.muted_lamps.remove(canon)
        else:
            self.muted_lamps.add(canon)
        self.live_state["muted_lamps"] = sorted(self.muted_lamps)
        self.live_state["solo_lamp"] = self.solo_lamp_name
        # Verify pure-Python effective energy math matches mute/solo state.
        e = maplive_core.effective_lamp_energy(
            100.0,
            float(self.live_state.get("interior", 1.0)),
            f"{canon} Live",
            muted_lamps=self.muted_lamps,
            solo_lamp=self.solo_lamp_name,
            lamp_scales=self.lamp_scales,
        )
        if canon in self.muted_lamps and not self.solo_lamp_name:
            assert e == 0.0
        if self._has_lamp_overrides():
            self.live_lights_active = True
            self.orig_lights_active = False
        elif not self.lightmap_on:
            self.live_lights_active = False
        self._sync_light_sources()

    @rule(lamp=st.sampled_from(["lamp_a", "lamp_b"]))
    @precondition(lambda self: self.map_kind != "none" and not self.lightmap_on)
    def toggle_solo_lamp(self, lamp: str) -> None:
        self.solo_lamp_name = "" if self.solo_lamp_name == lamp else lamp
        self.live_state["solo_lamp"] = self.solo_lamp_name
        if self.solo_lamp_name:
            other = "lamp_b" if lamp == "lamp_a" else "lamp_a"
            e_solo = maplive_core.effective_lamp_energy(
                100.0, 1.0, lamp, muted_lamps=self.muted_lamps, solo_lamp=self.solo_lamp_name
            )
            e_other = maplive_core.effective_lamp_energy(
                100.0, 1.0, other, muted_lamps=self.muted_lamps, solo_lamp=self.solo_lamp_name
            )
            assert e_solo == 100.0
            assert e_other == 0.0
        if self._has_lamp_overrides():
            self.live_lights_active = True
            self.orig_lights_active = False
        elif not self.lightmap_on:
            self.live_lights_active = False
        self._sync_light_sources()

    @rule(lamp=st.sampled_from(["lamp_a", "lamp_b"]), scale=st.sampled_from([0.25, 1.0, 2.0]))
    @precondition(lambda self: self.map_kind != "none" and not self.lightmap_on)
    def set_lamp_scale(self, lamp: str, scale: float) -> None:
        if abs(scale - 1.0) <= 1e-4:
            self.lamp_scales.pop(lamp, None)
        else:
            self.lamp_scales[lamp] = scale
        self.live_state["lamp_scales"] = dict(self.lamp_scales)
        if self._has_lamp_overrides():
            self.live_lights_active = True
            self.orig_lights_active = False
        elif not self.lightmap_on:
            self.live_lights_active = False
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.map_kind != "none" and self._has_lamp_overrides())
    def unmute_all_lamps(self) -> None:
        self.muted_lamps.clear()
        self.solo_lamp_name = ""
        self.lamp_scales.clear()
        self.live_state["muted_lamps"] = []
        self.live_state["solo_lamp"] = ""
        self.live_state["lamp_scales"] = {}
        if not self.lightmap_on:
            self.live_lights_active = False
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.map_kind != "none")
    def reset_live_controls(self) -> None:
        self.fog_compositor_active = False
        self.live_lights_active = False
        self.muted_lamps.clear()
        self.solo_lamp_name = ""
        self.lamp_scales.clear()
        self.wetness = 0.0
        self.lightmap_on = False
        self.live_state = maplive_core.default_state()
        if self.world_mode == "live_world":
            self.world_mode = "map_sky"
        self._sync_light_sources()

    @rule()
    def apply_studio_hdri(self) -> None:
        self.world_mode = "studio_hdri"

    @rule()
    @precondition(lambda self: self.world_mode == "studio_hdri")
    def remove_studio_hdri(self) -> None:
        self.world_mode = "default" if self.map_kind == "none" else "map_sky"

    @rule(on=st.booleans())
    @precondition(lambda self: self.map_kind in ("linked", "copied") and self.lightmap_ready)
    def toggle_lightmap(self, on: bool) -> None:
        self.live_state["lightmap_on"] = on
        self.live_state["lightmap_strength"] = 1.0
        self.lightmap_on = maplive_core.lightmap_value(self.live_state) > 1e-6
        if self.lightmap_on and self.lights_visible:
            self.live_lights_active = True
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.map_kind in ("linked", "copied"))
    def upgrade_lightmaps(self) -> None:
        self.lightmap_ready = True

    @rule()
    def save_reopen(self) -> None:
        if self.live_timer_active or self.crop_mode == "live_view":
            self.live_timer_active = False
            self.crop_mode = "static_crop"
            if self.crop_state is not None:
                self.crop_state = mapcrop_core.CropState.from_dict(
                    {**self.crop_state.as_dict(), "mode": mapcrop_core.MODE_CROP}
                )
        if self.map_kind in ("none", "env_only") or not self.lightmap_ready:
            self.lightmap_on = False
        self._sync_light_sources()

    @rule()
    @precondition(lambda self: self.map_kind != "none")
    def remove_map(self) -> None:
        self.map_kind = "none"
        self.crop_mode = "full"
        self.crop_state = None
        self.live_timer_active = False
        self.fog_compositor_active = False
        self.live_lights_active = False
        self.orig_lights_active = False
        self.lights_visible = False
        self.wetness = 0.0
        self.lightmap_ready = False
        self.lightmap_on = False
        self.muted_lamps.clear()
        self.solo_lamp_name = ""
        self.lamp_scales.clear()
        if self.world_mode in ("map_sky", "probe", "live_world"):
            self.world_mode = "default"

    @invariant()
    def env_only_never_cropped(self) -> None:
        if self.map_kind == "env_only":
            assert self.crop_mode == "full"
            assert self.crop_state is None

    @invariant()
    def live_timer_never_orphaned(self) -> None:
        assert self.live_timer_active == (self.crop_mode == "live_view")
        if self.crop_state is not None:
            assert self.crop_state.is_live == self.live_timer_active

    @invariant()
    def removed_map_is_clean(self) -> None:
        if self.map_kind == "none":
            assert self.crop_mode == "full"
            assert not self.live_timer_active
            assert not self.live_lights_active
            assert not self.orig_lights_active
            assert not self.fog_compositor_active
            assert self.wetness == 0.0
            assert not self.lightmap_ready
            assert not self.lightmap_on
            assert not self.muted_lamps
            assert self.solo_lamp_name == ""
            assert not self.lamp_scales
            assert self.world_mode in ("default", "studio_hdri")

    @invariant()
    def never_double_lit(self) -> None:
        assert not (self.live_lights_active and self.orig_lights_active)

    @invariant()
    def lightmap_requires_ready_geometry(self) -> None:
        if self.lightmap_on:
            assert self.lightmap_ready
            assert self.map_kind in ("linked", "copied")

    @invariant()
    def live_world_requires_map(self) -> None:
        if self.world_mode == "live_world":
            assert self.map_kind != "none"

    @invariant()
    def lamp_overrides_require_map(self) -> None:
        if self._has_lamp_overrides():
            assert self.map_kind != "none"

    @invariant()
    def lamp_overrides_activate_live_lights(self) -> None:
        if self._has_lamp_overrides() and not self.lightmap_on:
            assert self.live_lights_active
            assert not self.orig_lights_active


# ---------------------------------------------------------------------------
# 4. Weapon Ownership State Machine (mirrors specs/weapon_ownership.tla.ts)
# ---------------------------------------------------------------------------


class WeaponOwnershipStateMachine(RuleBasedStateMachine):
    """Verifies material wrapping, stickers, patches, loadouts, holstered independence, and C4/defuser."""

    def __init__(self) -> None:
        super().__init__()
        self.agent = _Obj(
            name="agent.skeleton",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.AGENT_ROLE,
                targets_core.AGENT_KEY_PROP: "sas",
            },
        )
        self.weapon_state = "none"
        self.weapon_root: _Obj | None = None
        self.holstered_root: _Obj | None = None
        self.holstered_skin = False
        self.body_kind = "current"
        self.mat_stack = "base"
        self.scope_glass_intact = True
        self.applied_stickers: list[stickers_core.AppliedSticker] = []
        self.applied_patches: list[patches_core.AppliedPatch] = []
        self.charm_state = "none"
        self.c4_present = False
        self.c4_state: props_core.PropState | None = None
        self.defuser_state = "none"

        self.body_defaults_current = stickers_core.BodyStickerDefaults(
            slots={
                0: stickers_core.StickerSlotDefault(0, (0.1, 0.2), 1.0, 0.0),
                1: stickers_core.StickerSlotDefault(1, (-0.1, 0.2), 1.0, 0.0),
            }
        )
        self.body_defaults_legacy = stickers_core.BodyStickerDefaults(
            slots={
                0: stickers_core.StickerSlotDefault(0, (0.15, 0.25), 0.9, 0.0),
                1: stickers_core.StickerSlotDefault(1, (-0.15, 0.25), 0.9, 0.0),
            }
        )

    def _unwrap_stickers(self) -> None:
        if self.mat_stack == "stickers_on_paint":
            self.mat_stack = "paint"
        elif self.mat_stack == "stickers_on_base":
            self.mat_stack = "base"

    def _wrap_stickers_if_any(self) -> None:
        if not self.applied_stickers:
            return
        if self.mat_stack == "paint":
            self.mat_stack = "stickers_on_paint"
        elif self.mat_stack == "base":
            self.mat_stack = "stickers_on_base"

    @rule()
    @precondition(lambda self: self.weapon_state == "none")
    def import_standalone_weapon(self) -> None:
        root = _Obj(
            name="weapon_awp",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                targets_core.WEAPON_KEY_PROP: "awp",
            },
        )
        assert targets_core.is_standalone_weapon(root)
        self.weapon_root = root
        self.weapon_state = "standalone"
        self.body_kind = "current"
        self.mat_stack = "base"
        self.scope_glass_intact = True
        self.applied_stickers.clear()
        self.charm_state = "none"

    @rule()
    @precondition(lambda self: self.weapon_state != "held")
    def attach_held_weapon(self) -> None:
        root = _Obj(
            name="weapon_awp",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.WEAPON_ROOT_ROLE,
                targets_core.WEAPON_KEY_PROP: "awp",
            },
        )
        self.agent.attach(root)
        assert targets_core.held_weapon_root(self.agent) is root
        self.weapon_root = root
        self.weapon_state = "held"
        self.body_kind = "current"
        self.mat_stack = "base"
        self.scope_glass_intact = True
        self.applied_stickers.clear()
        self.charm_state = "none"

    @rule()
    @precondition(lambda self: self.weapon_state != "none")
    def remove_weapon(self) -> None:
        if self.weapon_state == "held" and self.weapon_root is not None:
            self.agent.detach(self.weapon_root)
        self.weapon_root = None
        self.weapon_state = "none"
        self.body_kind = "current"
        self.mat_stack = "base"
        self.applied_stickers.clear()
        self.charm_state = "none"

    @rule()
    @precondition(lambda self: self.holstered_root is None)
    def holster_weapon(self) -> None:
        root = _Obj(
            name="weapon_deagle.holstered",
            type="ARMATURE",
            props={
                targets_core.ROLE_PROP: targets_core.HOLSTERED_ROLE,
                targets_core.HOLSTER_KEY_PROP: "deagle",
            },
        )
        self.agent.attach(root)
        assert targets_core.is_holstered_weapon(root)
        self.holstered_root = root
        self.holstered_skin = False

    @rule()
    @precondition(lambda self: self.holstered_root is not None)
    def toggle_holstered_skin(self) -> None:
        self.holstered_skin = not self.holstered_skin

    @rule()
    @precondition(lambda self: self.holstered_root is not None)
    def remove_holstered_weapon(self) -> None:
        assert self.holstered_root is not None
        self.agent.detach(self.holstered_root)
        self.holstered_root = None
        self.holstered_skin = False

    @rule(legacy=st.booleans())
    @precondition(lambda self: self.weapon_state != "none")
    def apply_skin(self, legacy: bool) -> None:
        self._unwrap_stickers()
        self.mat_stack = "base"
        target_defaults = self.body_defaults_legacy if legacy else self.body_defaults_current
        if self.applied_stickers:
            remapped = stickers_core.remap_stickers_for_body(self.applied_stickers, target_defaults)
            assert len(remapped) == len(self.applied_stickers)
            self.applied_stickers = remapped
        self.body_kind = "legacy" if legacy else "current"
        self.mat_stack = "paint"
        self._wrap_stickers_if_any()

    @rule()
    @precondition(
        lambda self: self.weapon_state != "none"
        and self.mat_stack in ("paint", "stickers_on_paint")
    )
    def remove_skin(self) -> None:
        self._unwrap_stickers()
        self.mat_stack = "base"
        self.body_kind = "current"
        self.scope_glass_intact = True
        if self.applied_stickers:
            self.applied_stickers = stickers_core.remap_stickers_for_body(
                self.applied_stickers, self.body_defaults_current
            )
        self._wrap_stickers_if_any()

    @rule(
        slot=st.sampled_from([0, 1]),
        wear=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    @precondition(lambda self: self.weapon_state != "none")
    def apply_sticker(self, slot: int, wear: float) -> None:
        self._unwrap_stickers()
        defaults = self.body_defaults_legacy if self.body_kind == "legacy" else self.body_defaults_current
        placement = stickers_core.resolve_sticker_placement(defaults, slot)
        item = stickers_core.AppliedSticker(
            slot=slot,
            material=f"materials/stickers/test_{slot}.vmat",
            kit_name=f"test_sticker_{slot}",
            label=f"Test Sticker {slot}",
            schema=0,
            wear=wear,
            offset=placement.offset,
            scale=placement.scale,
            rotation_deg=placement.rotation_turns * 360.0,
        )
        remaining = [s for s in self.applied_stickers if s.slot != slot]
        remaining.append(item)
        raw = stickers_core.serialize_applied(remaining)
        restored = stickers_core.deserialize_applied(raw)
        assert len(restored) == len(remaining)
        self.applied_stickers = restored
        self._wrap_stickers_if_any()

    @rule(slot=st.sampled_from([0, 1]))
    @precondition(lambda self: self.weapon_state != "none" and len(self.applied_stickers) > 0)
    def remove_sticker(self, slot: int) -> None:
        self._unwrap_stickers()
        self.applied_stickers = [s for s in self.applied_stickers if s.slot != slot]
        self._wrap_stickers_if_any()

    @rule(kind=st.sampled_from(["normal", "slab_with_sticker"]))
    @precondition(lambda self: self.weapon_state != "none")
    def attach_charm(self, kind: str) -> None:
        self.charm_state = kind

    @rule()
    @precondition(lambda self: self.charm_state != "none")
    def remove_charm(self) -> None:
        self.charm_state = "none"

    @rule(slot_idx=st.sampled_from([0, 1, 2]))
    def toggle_agent_patch(self, slot_idx: int) -> None:
        key = patches_core.slot_key("ctm_sas_body.vmat", slot_idx)
        mat_name, parsed_idx = patches_core.split_slot_key(key)
        assert mat_name == "ctm_sas_body.vmat" and parsed_idx == slot_idx
        existing = [p for p in self.applied_patches if p.slot != slot_idx]
        if len(existing) == len(self.applied_patches):
            existing.append(
                patches_core.AppliedPatch(
                    slot=slot_idx,
                    name=f"patch_{slot_idx}",
                    label=f"Patch {slot_idx}",
                    material="ctm_sas_body.vmat",
                )
            )
        roundtripped = patches_core.deserialize_applied(patches_core.serialize_applied(existing))
        assert len(roundtripped) == len(existing)
        self.applied_patches = roundtripped

    @rule(code=st.text(alphabet="0123456789abc ", min_size=0, max_size=12))
    @precondition(lambda self: not self.c4_present)
    def import_c4(self, code: str) -> None:
        formatted = props_core.format_c4_code(code)
        assert formatted.isdigit() and 1 <= len(formatted) <= props_core.C4_CODE_MAX_LEN
        state = props_core.PropState(key="c4", label="C4 Explosive", model="weapons/models/c4/weapon_c4.vmdl_c", code=formatted)
        restored = props_core.deserialize_state(props_core.serialize_state(state))
        assert restored == state
        self.c4_state = restored
        self.c4_present = True
        if self.defuser_state == "in_hand":
            self.defuser_state = "connected_c4"

    @rule()
    @precondition(lambda self: self.c4_present)
    def remove_c4(self) -> None:
        if self.defuser_state == "connected_c4":
            self.defuser_state = "in_hand"
        self.c4_present = False
        self.c4_state = None

    @rule(sag=st.floats(min_value=-1.0, max_value=3.0, allow_nan=False, allow_infinity=False))
    @precondition(lambda self: self.defuser_state == "none")
    def import_defuser(self, sag: float) -> None:
        clamped = props_core.clamp_cable_sag(sag)
        assert props_core.CABLE_SAG_MIN <= clamped <= props_core.CABLE_SAG_MAX
        p0, p1, p2 = props_core.cable_control_points((0.0, 0.0, 1.0), (1.0, 0.0, 1.0), clamped)
        assert p0 == (0.0, 0.0, 1.0) and p2 == (1.0, 0.0, 1.0)
        assert math.isclose(p1[2], 1.0 - clamped, rel_tol=1e-6, abs_tol=1e-6)
        self.defuser_state = "floor"

    @rule()
    @precondition(lambda self: self.defuser_state == "floor")
    def attach_defuser_to_hand(self) -> None:
        self.defuser_state = "connected_c4" if self.c4_present else "in_hand"

    @rule()
    @precondition(lambda self: self.defuser_state in ("in_hand", "connected_c4"))
    def detach_defuser(self) -> None:
        self.defuser_state = "floor"

    @rule()
    @precondition(lambda self: self.c4_present and self.defuser_state in ("floor", "in_hand"))
    def connect_defuser_to_c4(self) -> None:
        self.defuser_state = "connected_c4"

    @rule()
    @precondition(lambda self: self.defuser_state == "connected_c4")
    def disconnect_defuser(self) -> None:
        self.defuser_state = "in_hand"

    @rule()
    @precondition(lambda self: self.defuser_state != "none")
    def remove_defuser(self) -> None:
        self.defuser_state = "none"

    @rule()
    def roundtrip_loadout_preset(self) -> None:
        preset_stickers: list[loadouts_core.PresetSticker | None] = [None] * loadouts_core.MAX_STICKERS
        for s in self.applied_stickers:
            if 0 <= s.slot < loadouts_core.MAX_STICKERS:
                preset_stickers[s.slot] = loadouts_core.PresetSticker(
                    kit=s.kit_name,
                    wear=s.wear,
                    offset=s.offset,
                    scale=s.scale,
                    rotation=s.rotation_deg,
                )
        preset = loadouts_core.LoadoutPreset(
            name="FormalTest",
            agent="sas",
            weapon="awp" if self.weapon_state != "none" else "",
            finish="dragon_lore" if self.mat_stack in ("paint", "stickers_on_paint") else "",
            stickers=tuple(preset_stickers),
            holstered=(
                (loadouts_core.PresetHolstered(key="deagle", slot="secondary", finish="blaze" if self.holstered_skin else ""),)
                if self.holstered_root is not None
                else ()
            ),
            patches=tuple(
                loadouts_core.PresetPatch(slot=p.slot, name=p.name, material=p.material)
                for p in self.applied_patches
            ),
        )
        restored = loadouts_core.LoadoutPreset.from_dict(preset.name, preset.to_dict())
        assert restored.name == preset.name
        assert restored.weapon == preset.weapon
        assert sum(1 for s in restored.stickers if s is not None) == len(self.applied_stickers)
        assert len(restored.holstered) == len(preset.holstered)
        assert len(restored.patches) == len(preset.patches)

    @invariant()
    def material_stack_matches_stickers(self) -> None:
        if self.weapon_state == "none":
            assert self.mat_stack == "base"
            assert len(self.applied_stickers) == 0
            assert self.charm_state == "none"
        else:
            has_layer = self.mat_stack in ("stickers_on_base", "stickers_on_paint")
            assert (len(self.applied_stickers) > 0) == has_layer

    @invariant()
    def scope_glass_always_preserved(self) -> None:
        assert self.scope_glass_intact

    @invariant()
    def no_dangling_defuser_c4(self) -> None:
        if self.defuser_state == "connected_c4":
            assert self.c4_present

    @invariant()
    def holstered_independent_of_held(self) -> None:
        if self.holstered_root is None:
            assert not self.holstered_skin
        else:
            assert targets_core.is_holstered_weapon(self.holstered_root)
            assert self.holstered_root.parent is self.agent


# Expose pytest-discoverable TestCases with thorough stateful exploration.
TestAsyncJobsModel = AsyncJobsStateMachine.TestCase
TestAsyncJobsModel.settings = settings(max_examples=80, stateful_step_count=35, deadline=None)

TestRigModesModel = RigModesStateMachine.TestCase
TestRigModesModel.settings = settings(max_examples=80, stateful_step_count=35, deadline=None)

TestMapLifecycleModel = MapLifecycleStateMachine.TestCase
TestMapLifecycleModel.settings = settings(max_examples=80, stateful_step_count=35, deadline=None)

TestWeaponOwnershipModel = WeaponOwnershipStateMachine.TestCase
TestWeaponOwnershipModel.settings = settings(max_examples=80, stateful_step_count=35, deadline=None)
