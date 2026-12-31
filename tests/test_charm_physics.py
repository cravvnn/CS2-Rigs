"""Unit tests for cs2_rigs.core.charm_physics (Blender-free)."""

from __future__ import annotations

import math

import pytest

from core import charm_physics as cp


def _rot_x(deg: float) -> cp.Mat3:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def _rot_y(deg: float) -> cp.Mat3:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return ((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c))


def _rot_z(deg: float) -> cp.Mat3:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def _world_hang_dir(mount_rot: cp.Mat3, q2: cp.Quat, q3: cp.Quat) -> cp.Vec3:
    q_total = cp.quat_mul(q2, q3)
    arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(q_total), cp.REST_HANG_DIR)
    return cp.vec_normalize(cp.mat3_mul_vec(mount_rot, arm_dir))


def test_static_gravity_hang_upright_is_identity():
    q2, q3 = cp.static_gravity_hang(cp.IDENTITY_MAT3)
    assert q2 == pytest.approx(cp.IDENTITY_QUAT, abs=1e-6)
    assert q3 == pytest.approx(cp.IDENTITY_QUAT, abs=1e-6)


def test_static_gravity_hang_tilted_weapon_points_straight_down():
    # Pitching the weapon around X by 50 degrees tilts the barrel up/down.
    mount = _rot_x(50.0)
    q2, q3 = cp.static_gravity_hang(mount)
    world_dir = _world_hang_dir(mount, q2, q3)
    assert world_dir == pytest.approx((0.0, 0.0, -1.0), abs=1e-5)

    # Rolling outward (+X tilted down by 45 degrees around Y): still hangs straight down!
    mount_outward = _rot_y(45.0)
    q2_out, q3_out = cp.static_gravity_hang(mount_outward)
    assert _world_hang_dir(mount_outward, q2_out, q3_out) == pytest.approx((0.0, 0.0, -1.0), abs=1e-5)


def test_static_gravity_hang_prevents_clipping_into_weapon_receiver():
    # Rolling inward (-X tilted down by 50 degrees around Y): gravity points into -X receiver!
    # The solver must clamp armature-space X >= min_outward_x so the charm never clips inside.
    mount_inward = _rot_y(-50.0)
    q2, q3 = cp.static_gravity_hang(mount_inward)
    q_total = cp.quat_mul(q2, q3)
    arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(q_total), cp.REST_HANG_DIR)
    assert arm_dir[0] >= cp.DEFAULT_MIN_OUTWARD_X - 1e-5

    # Completely flat with +X pointing straight UP (90 deg around Y): gravity points straight into -X.
    mount_flat = _rot_y(-90.0)
    q2_f, q3_f = cp.static_gravity_hang(mount_flat)
    arm_dir_f = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2_f, q3_f)), cp.REST_HANG_DIR)
    assert arm_dir_f[0] >= cp.DEFAULT_MIN_OUTWARD_X - 1e-5
    assert math.isfinite(arm_dir_f[0]) and math.isfinite(arm_dir_f[1]) and math.isfinite(arm_dir_f[2])


def test_static_gravity_hang_respects_max_tilt_cone():
    # Upside-down weapon (180 deg around X): gravity is +Z in armature space.
    # Must clamp to max_tilt_deg (80 deg) from REST_HANG_DIR.
    mount_upside_down = _rot_x(180.0)
    q2, q3 = cp.static_gravity_hang(mount_upside_down)
    arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2, q3)), cp.REST_HANG_DIR)
    angle_deg = math.degrees(math.acos(max(-1.0, min(1.0, cp.vec_dot(cp.REST_HANG_DIR, arm_dir)))))
    assert angle_deg == pytest.approx(cp.DEFAULT_MAX_TILT_DEG, abs=1e-3)


def test_bone_local_conjugation_handles_arbitrary_charm_bone_rolls():
    # Real CS2 banana charm joint2/joint3 rest bone matrices have non-identity rolls.
    banana_b2 = ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0))
    banana_b3 = ((0.0, 1.0, 0.0), (0.0, 0.0, -1.0), (-1.0, 0.0, 0.0))
    mount = _rot_x(50.0)
    q2_arm, q3_arm = cp.static_gravity_hang(mount)
    q2_loc, q3_loc = cp.static_gravity_hang(mount, bone2_rot=banana_b2, bone3_rot=banana_b3)

    # Verify R_pose2 = B2 @ R_loc2 == R_arm2 @ B2
    r_pose2_a = cp.mat3_mul(banana_b2, cp.mat3_from_quat(q2_loc))
    r_pose2_b = cp.mat3_mul(cp.mat3_from_quat(q2_arm), banana_b2)
    for i in range(3):
        for j in range(3):
            assert r_pose2_a[i][j] == pytest.approx(r_pose2_b[i][j], abs=1e-5)

    # Verify R_pose3 = R_arm2 @ B3 @ R_loc3 == R_arm2 @ R_arm3 @ B3
    r_pose3_a = cp.mat3_mul(cp.mat3_from_quat(q2_arm), cp.mat3_mul(banana_b3, cp.mat3_from_quat(q3_loc)))
    r_pose3_b = cp.mat3_mul(cp.mat3_from_quat(cp.quat_mul(q2_arm, q3_arm)), banana_b3)
    for i in range(3):
        for j in range(3):
            assert r_pose3_a[i][j] == pytest.approx(r_pose3_b[i][j], abs=1e-5)


def test_step_pendulum_swings_on_weapon_flick_and_settles():
    dt = 1.0 / 60.0
    state = cp.initial_state((0.0, 0.0, 0.0), cp.IDENTITY_MAT3, frame=0)
    # Sharp sideways flick in +Y over 6 frames, then stop.
    angles = []
    for frame in range(1, 90):
        y = min(0.30, frame * 0.05) if frame <= 6 else 0.30
        state, q2, q3 = cp.step_pendulum(state, (0.0, y, 0.0), cp.IDENTITY_MAT3, dt, frame=frame)
        arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2, q3)), cp.REST_HANG_DIR)
        ang = math.degrees(math.acos(max(-1.0, min(1.0, cp.vec_dot(cp.REST_HANG_DIR, arm_dir)))))
        angles.append(ang)
        assert math.isfinite(ang)
        assert arm_dir[0] >= -1e-5

    # Must visibly swing during/after the flick (> 10 deg) and settle back near 0 (< 2 deg).
    assert max(angles[:25]) > 10.0
    assert angles[-1] < 2.0


def test_step_pendulum_is_stable_on_extreme_teleport_jump():
    dt = 1.0 / 30.0
    state = cp.initial_state((0.0, 0.0, 0.0), cp.IDENTITY_MAT3, frame=0)
    # Teleport 100 metres in one frame!
    state, q2, q3 = cp.step_pendulum(state, (100.0, -50.0, 25.0), _rot_y(-70.0), dt, frame=1)
    for val in (*q2, *q3, *state.dir1, *state.omega1, *state.dir2, *state.omega2):
        assert math.isfinite(val)
    assert cp.vec_len(state.omega1) <= cp.MAX_ANGULAR_SPEED + 1e-5
    assert cp.vec_len(state.dir1) == pytest.approx(1.0, abs=1e-5)


def test_bake_pendulum_returns_matching_frame_count_and_smooth_swing():
    samples = []
    for f in range(40):
        # Smooth yaw + translation flick from frame 5 to 15.
        t = max(0.0, min(1.0, (f - 5) / 10.0))
        x = 0.25 * math.sin(t * math.pi)
        rot = _rot_x(45.0 * t)
        samples.append(((x, 0.0, 0.0), rot))

    baked = cp.bake_pendulum(samples, fps=30.0)
    assert len(baked) == len(samples)
    # Frame 0 starts settled at identity.
    assert baked[0][0] == pytest.approx(cp.IDENTITY_QUAT, abs=1e-3)
    # Later frames must differ from frame 0 as the weapon tilts and swings.
    q_mid = cp.quat_mul(*baked[15])
    assert abs(q_mid[0] - 1.0) > 0.01
    assert cp.bake_pendulum([], fps=30.0) == []


def test_step_pendulum_static_tilted_matches_static_gravity_hang_without_snap():
    rot = _rot_y(math.radians(45.0))
    params = cp.CharmPhysicsParams()
    q2_s, q3_s = cp.static_gravity_hang(rot, params=params)
    state = cp.initial_state((0.0, 0.0, 0.0), rot, params=params, frame=1)
    _, q2_d, q3_d = cp.step_pendulum(state, (0.0, 0.0, 0.0), rot, 1.0 / 30.0, params=params, frame=2)
    # Cosine of half-angle between static frame 1 and dynamic frame 2 should be ~1.0 (no 12 deg snap).
    dot2 = abs(sum(a * b for a, b in zip(q2_s, q2_d)))
    dot3 = abs(sum(a * b for a, b in zip(q3_s, q3_d)))
    assert dot2 > 0.9999 and dot3 > 0.9999


def test_rear_slide_mounted_charm_hangs_cleanly_behind_backplate_without_clipping():
    from core import attachments as at

    # USP-S rear slide backplate normal in Source 2 space: (-0.95, +0.15, +0.28).
    x_ax, y_ax, z_ax = at.locator_mount_basis((-0.95, 0.15, 0.28))
    mount: cp.Mat3 = (
        (x_ax[0], y_ax[0], z_ax[0]),
        (x_ax[1], y_ax[1], z_ax[1]),
        (x_ax[2], y_ax[2], z_ax[2]),
    )
    # Upright pistol: charm hangs downward behind the backplate (+X_arm >= 0, world Z < -0.9).
    q2, q3 = cp.static_gravity_hang(mount)
    arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2, q3)), cp.REST_HANG_DIR)
    world_dir = _world_hang_dir(mount, q2, q3)
    assert arm_dir[0] >= cp.DEFAULT_MIN_OUTWARD_X - 1e-5
    assert world_dir[2] < -0.9

    # Pistol tilted muzzle-up by 60 deg (gravity pulls toward the slide in -X_arm):
    # -X receiver plane clamp keeps arm_dir.x >= min_outward_x (ZERO slide clipping!).
    pitched = cp.mat3_mul(_rot_x(60.0), mount)
    q2_p, q3_p = cp.static_gravity_hang(pitched)
    arm_dir_p = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2_p, q3_p)), cp.REST_HANG_DIR)
    assert arm_dir_p[0] >= cp.DEFAULT_MIN_OUTWARD_X - 1e-5

    # Dynamic swing on a rear-slide recoil kick stays behind the backplate on every frame.
    state = cp.initial_state((0.0, 0.0, 0.0), mount, frame=0)
    for frame in range(1, 30):
        y = 0.06 if frame <= 3 else 0.0
        state, q2_s, q3_s = cp.step_pendulum(state, (0.0, y, 0.0), mount, 1.0 / 60.0, frame=frame)
        d = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2_s, q3_s)), cp.REST_HANG_DIR)
        assert d[0] >= -1e-5


def test_step_pendulum_tilted_inward_never_droops_below_outward_clearance():
    # Tilted AK-47 handguard (-55 deg roll inward): gravity pushes the charm toward the curved wood.
    # Dynamic substeps must hold arm_dir.x >= DEFAULT_MIN_OUTWARD_X on every frame (zero droop/clip).
    mount = _rot_y(-55.0)
    params = cp.CharmPhysicsParams()
    state = cp.initial_state((0.0, 0.0, 0.0), mount, params=params, frame=0)
    for frame in range(1, 61):
        state, q2, q3 = cp.step_pendulum(state, (0.0, 0.0, 0.0), mount, 1.0 / 60.0, params=params, frame=frame)
        arm_dir = cp.mat3_mul_vec(cp.mat3_from_quat(cp.quat_mul(q2, q3)), cp.REST_HANG_DIR)
        assert arm_dir[0] >= cp.DEFAULT_MIN_OUTWARD_X - 1e-4
