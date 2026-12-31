"""Pure-Python 2-link pendulum physics for CS2 weapon charms. No Blender imports here.

Every CS2 charm armature shares the same 3-bone pendulum chain in armature space:
  - ``joint1``: mounting rivet fixed to the weapon (``+X`` points outward from the receiver)
  - ``joint2``: swivel link just outside the mount
  - ``joint3``: charm body hanging along local ``-Z`` at rest

Individual charms have arbitrary rest bone rolls on ``joint2``/``joint3``. This
module solves rotations in the charm's armature space and conjugates them into
each bone's rest frame when ``bone2_rot`` / ``bone3_rot`` are provided.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Vec3 = tuple[float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]
Quat = tuple[float, float, float, float]  # WXYZ (matches Blender mathutils.Quaternion)

GRAVITY = 9.81
DEFAULT_LENGTH = 0.035  # metres (~3.5 cm effective charm pendulum length)
DEFAULT_DAMPING = 0.35  # 0..1 user damping parameter
DEFAULT_STIFFNESS = 0.15  # subtle swivel centering stiffness
DEFAULT_MAX_TILT_DEG = 80.0
DEFAULT_MIN_OUTWARD_X = 0.16  # ~9.2 deg (~5.6 mm) clearance off curved receiver/handguard when gravity pushes inward
DEFAULT_SECONDARY_SPLIT = 0.25  # fraction of static bend carried by joint3
DEFAULT_SUBSTEPS = 8
MAX_PIVOT_ACCEL = 40.0  # m/s^2 clamp to keep flicks/clip jumps numerically rock-solid
MAX_ANGULAR_SPEED = 35.0  # rad/s clamp
MAX_SECONDARY_LAG_DEG = 25.0

WORLD_GRAVITY_DIR: Vec3 = (0.0, 0.0, -1.0)
REST_HANG_DIR: Vec3 = (0.0, 0.0, -1.0)
IDENTITY_QUAT: Quat = (1.0, 0.0, 0.0, 0.0)
IDENTITY_MAT3: Mat3 = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
)


@dataclass(frozen=True)
class CharmPhysicsParams:
    length: float = DEFAULT_LENGTH
    damping: float = DEFAULT_DAMPING
    stiffness: float = DEFAULT_STIFFNESS
    max_tilt_deg: float = DEFAULT_MAX_TILT_DEG
    min_outward_x: float = DEFAULT_MIN_OUTWARD_X
    secondary_split: float = DEFAULT_SECONDARY_SPLIT
    substeps: int = DEFAULT_SUBSTEPS
    gravity: float = GRAVITY
    rest_hang: Vec3 = REST_HANG_DIR


@dataclass(frozen=True)
class PendulumState:
    dir1: Vec3  # link 1 world unit direction (joint2 -> joint3)
    omega1: Vec3  # link 1 world angular velocity (rad/s)
    dir2: Vec3  # link 2 world unit direction (joint3 body)
    omega2: Vec3  # link 2 world angular velocity (rad/s)
    prev_pivot: Vec3 | None = None
    prev_vel: Vec3 = (0.0, 0.0, 0.0)
    last_frame: int | None = None


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else value)


def vec_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vec_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vec_scale(v: Vec3, s: float) -> Vec3:
    return (v[0] * s, v[1] * s, v[2] * s)


def vec_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vec_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vec_len(v: Vec3) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def vec_normalize(v: Vec3, fallback: Vec3 = REST_HANG_DIR) -> Vec3:
    length = vec_len(v)
    if length < 1e-10 or not math.isfinite(length):
        return fallback
    inv = 1.0 / length
    return (v[0] * inv, v[1] * inv, v[2] * inv)


def vec_clamp_len(v: Vec3, max_len: float) -> Vec3:
    length = vec_len(v)
    if length <= max_len or length < 1e-12:
        return v
    scale = max_len / length
    return (v[0] * scale, v[1] * scale, v[2] * scale)


def mat3_mul_vec(m: Mat3, v: Vec3) -> Vec3:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def mat3_t_mul_vec(m: Mat3, v: Vec3) -> Vec3:
    return (
        m[0][0] * v[0] + m[1][0] * v[1] + m[2][0] * v[2],
        m[0][1] * v[0] + m[1][1] * v[1] + m[2][1] * v[2],
        m[0][2] * v[0] + m[1][2] * v[1] + m[2][2] * v[2],
    )


def mat3_transpose(m: Mat3) -> Mat3:
    return (
        (m[0][0], m[1][0], m[2][0]),
        (m[0][1], m[1][1], m[2][1]),
        (m[0][2], m[1][2], m[2][2]),
    )


def mat3_mul(a: Mat3, b: Mat3) -> Mat3:
    return (
        (
            a[0][0] * b[0][0] + a[0][1] * b[1][0] + a[0][2] * b[2][0],
            a[0][0] * b[0][1] + a[0][1] * b[1][1] + a[0][2] * b[2][1],
            a[0][0] * b[0][2] + a[0][1] * b[1][2] + a[0][2] * b[2][2],
        ),
        (
            a[1][0] * b[0][0] + a[1][1] * b[1][0] + a[1][2] * b[2][0],
            a[1][0] * b[0][1] + a[1][1] * b[1][1] + a[1][2] * b[2][1],
            a[1][0] * b[0][2] + a[1][1] * b[1][2] + a[1][2] * b[2][2],
        ),
        (
            a[2][0] * b[0][0] + a[2][1] * b[1][0] + a[2][2] * b[2][0],
            a[2][0] * b[0][1] + a[2][1] * b[1][1] + a[2][2] * b[2][1],
            a[2][0] * b[0][2] + a[2][1] * b[1][2] + a[2][2] * b[2][2],
        ),
    )


def orthonormalize_mat3(m: Mat3) -> Mat3:
    """Remove any scale/shear from a 3x3 matrix via Gram-Schmidt on its columns."""
    c0 = vec_normalize((m[0][0], m[1][0], m[2][0]), (1.0, 0.0, 0.0))
    c1_raw = (m[0][1], m[1][1], m[2][1])
    c1 = vec_normalize(vec_sub(c1_raw, vec_scale(c0, vec_dot(c0, c1_raw))), (0.0, 1.0, 0.0))
    c2 = vec_cross(c0, c1)
    if vec_len(c2) < 1e-8:
        return IDENTITY_MAT3
    c2 = vec_normalize(c2, (0.0, 0.0, 1.0))
    return (
        (c0[0], c1[0], c2[0]),
        (c0[1], c1[1], c2[1]),
        (c0[2], c1[2], c2[2]),
    )


def quat_normalize(q: Quat) -> Quat:
    w, x, y, z = q
    length = math.sqrt(w * w + x * x + y * y + z * z)
    if length < 1e-12 or not math.isfinite(length):
        return IDENTITY_QUAT
    inv = 1.0 / length
    w, x, y, z = w * inv, x * inv, y * inv, z * inv
    if w < 0.0:
        return (-w, -x, -y, -z)
    return (w, x, y, z)


def quat_conj(q: Quat) -> Quat:
    return (q[0], -q[1], -q[2], -q[3])


def quat_mul(a: Quat, b: Quat) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return quat_normalize(
        (
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        )
    )


def quat_from_axis_angle(axis: Vec3, angle: float) -> Quat:
    if abs(angle) < 1e-10:
        return IDENTITY_QUAT
    ax = vec_normalize(axis, (1.0, 0.0, 0.0))
    half = 0.5 * angle
    s = math.sin(half)
    return quat_normalize((math.cos(half), ax[0] * s, ax[1] * s, ax[2] * s))


def quat_pow(q: Quat, t: float) -> Quat:
    """Scale a rotation quaternion's angle by ``t`` (SLERP from identity)."""
    w, x, y, z = quat_normalize(q)
    sin_half = math.sqrt(x * x + y * y + z * z)
    if sin_half < 1e-10:
        return IDENTITY_QUAT
    half_angle = math.atan2(sin_half, w)
    new_half = half_angle * t
    scale = math.sin(new_half) / sin_half
    return quat_normalize((math.cos(new_half), x * scale, y * scale, z * scale))


def mat3_from_quat(q: Quat) -> Mat3:
    w, x, y, z = quat_normalize(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)),
        (2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)),
        (2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)),
    )


def quat_from_mat3(m: Mat3) -> Quat:
    """Convert an orthonormal 3x3 rotation matrix to a unit WXYZ quaternion."""
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]
    trace = m00 + m11 + m22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m00 - m11 - m22)) * 2.0
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m11 - m00 - m22)) * 2.0
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = math.sqrt(max(1e-12, 1.0 + m22 - m00 - m11)) * 2.0
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    return quat_normalize((w, x, y, z))


def shortest_arc_quat(v_from: Vec3, v_to: Vec3) -> Quat:
    """Shortest-arc WXYZ quaternion rotating unit vector ``v_from`` to ``v_to``."""
    a = vec_normalize(v_from)
    b = vec_normalize(v_to)
    dot = _clamp(vec_dot(a, b), -1.0, 1.0)
    if dot > 1.0 - 1e-9:
        return IDENTITY_QUAT
    if dot < -1.0 + 1e-9:
        # 180-degree flip: prefer rotating about +Y so the charm swings outward (+X), never into -X.
        ortho = vec_cross(a, (0.0, 1.0, 0.0))
        if vec_len(ortho) < 1e-6:
            ortho = vec_cross(a, (1.0, 0.0, 0.0))
        return quat_from_axis_angle(ortho, math.pi)
    cross = vec_cross(a, b)
    return quat_normalize((1.0 + dot, cross[0], cross[1], cross[2]))


def armature_quat_to_bone_local(q_arm: Quat, bone_rot: Mat3) -> Quat:
    """Conjugate an armature-space rotation into a pose bone's local rest frame."""
    b = orthonormalize_mat3(bone_rot)
    r_arm = mat3_from_quat(q_arm)
    r_local = mat3_mul(mat3_transpose(b), mat3_mul(r_arm, b))
    return quat_from_mat3(r_local)


def _effective_outward_x(grav_arm: Vec3, min_outward_x: float) -> float:
    """Smooth outward standoff floor when gravity pushes the charm into the weapon (`grav_arm.x < 0`).

    Keeps upright vertical weapons (`grav_arm.x >= 0`) at exact `0.0` so charms
    hang straight down without artificial standoff, while giving tilted weapons
    (e.g. crouched AK-47 wood handguards + flat dog-tag slabs) a consistent
    non-drooping outward plane floor across every physics substep.
    """
    outward = max(0.0, float(min_outward_x))
    if outward <= 0.0 or grav_arm[0] >= -1e-6:
        return 0.0
    return outward * min(1.0, max(0.0, -grav_arm[0] / 0.22))


def clamp_direction_in_armature(
    dir_arm: Vec3,
    rest_hang: Vec3 = REST_HANG_DIR,
    max_tilt_deg: float = DEFAULT_MAX_TILT_DEG,
    min_outward_x: float = DEFAULT_MIN_OUTWARD_X,
    *,
    hard_floor: bool = False,
) -> tuple[Vec3, bool]:
    """Clamp an armature-space hang vector to stay outside the weapon plane and within the tilt cone.

    In CS2 charm armature space, the weapon receiver lies on the ``-X`` side and
    the swivel mounts on the ``+X`` side. When ``hard_floor`` is True, any
    vector with ``dir_arm.x < min_outward_x`` is clamped onto ``min_outward_x``
    (preventing dynamic droop/bounce on curved handguards); otherwise triggers
    whenever ``dir_arm.x < 0``.
    """
    rest = vec_normalize(rest_hang, REST_HANG_DIR)
    d = vec_normalize(dir_arm, rest)
    hit_plane = False
    outward = max(0.0, float(min_outward_x))
    threshold = outward if hard_floor else 0.0
    if d[0] < threshold:
        hit_plane = True
        yz_sq = d[1] * d[1] + d[2] * d[2]
        if yz_sq < 1e-8:
            # Gravity points straight into the weapon side (-X): fall back toward rest_hang with exact +X clearance.
            scale = math.sqrt(max(0.0, 1.0 - outward * outward))
            d = vec_normalize((outward, rest[1] * scale, rest[2] * scale), rest)
        else:
            scale = math.sqrt(max(0.0, 1.0 - outward * outward) / yz_sq)
            d = vec_normalize((outward, d[1] * scale, d[2] * scale), rest)

    max_rad = math.radians(_clamp(float(max_tilt_deg), 5.0, 175.0))
    cos_ang = _clamp(vec_dot(rest, d), -1.0, 1.0)
    ang = math.acos(cos_ang)
    if ang > max_rad:
        axis = vec_cross(rest, d)
        if vec_len(axis) < 1e-8:
            # Anti-parallel to rest_hang: swing outward (+X) away from the weapon receiver.
            axis = (0.0, -1.0, 0.0)
        q_clamped = quat_from_axis_angle(axis, max_rad)
        d = vec_normalize(mat3_mul_vec(mat3_from_quat(q_clamped), rest), rest)
        if d[0] < threshold:
            hit_plane = True
            yz_sq = d[1] * d[1] + d[2] * d[2]
            if yz_sq < 1e-8:
                scale = math.sqrt(max(0.0, 1.0 - outward * outward))
                d = vec_normalize((outward, rest[1] * scale, rest[2] * scale), rest)
            else:
                scale = math.sqrt(max(0.0, 1.0 - outward * outward) / yz_sq)
                d = vec_normalize((outward, d[1] * scale, d[2] * scale), rest)
    return d, hit_plane


def _dirs_to_quats(
    dir1_arm: Vec3,
    dir2_arm: Vec3,
    rest_hang: Vec3,
    bone2_rot: Mat3 | None,
    bone3_rot: Mat3 | None,
    secondary_split: float = 0.25,
) -> tuple[Quat, Quat]:
    split = _clamp(float(secondary_split), 0.0, 0.5)
    q_link1 = shortest_arc_quat(rest_hang, dir1_arm)
    q_link2 = shortest_arc_quat(rest_hang, dir2_arm)
    q_arm2 = quat_pow(q_link1, 1.0 - split)
    q_arm3 = quat_mul(quat_conj(q_arm2), q_link2)
    if bone2_rot is not None:
        q2 = armature_quat_to_bone_local(q_arm2, bone2_rot)
    else:
        q2 = q_arm2
    if bone3_rot is not None:
        q3 = armature_quat_to_bone_local(q_arm3, bone3_rot)
    else:
        q3 = q_arm3
    return q2, q3


def static_gravity_hang(
    mount_rot: Mat3,
    *,
    params: CharmPhysicsParams = CharmPhysicsParams(),
    bone2_rot: Mat3 | None = None,
    bone3_rot: Mat3 | None = None,
) -> tuple[Quat, Quat]:
    """Solve static equilibrium quaternions ``(q_joint2, q_joint3)`` so the charm hangs straight down."""
    w = orthonormalize_mat3(mount_rot)
    rest = vec_normalize(params.rest_hang, REST_HANG_DIR)
    grav_arm = mat3_t_mul_vec(w, WORLD_GRAVITY_DIR)
    eff_outward = _effective_outward_x(grav_arm, params.min_outward_x)
    target_arm, _hit = clamp_direction_in_armature(
        grav_arm,
        rest_hang=rest,
        max_tilt_deg=params.max_tilt_deg,
        min_outward_x=eff_outward,
        hard_floor=True,
    )
    q_total = shortest_arc_quat(rest, target_arm)
    split = _clamp(float(params.secondary_split), 0.0, 0.5)
    q_arm2 = quat_pow(q_total, 1.0 - split)
    q_arm3 = quat_pow(q_total, split)
    q2 = armature_quat_to_bone_local(q_arm2, bone2_rot) if bone2_rot is not None else q_arm2
    q3 = armature_quat_to_bone_local(q_arm3, bone3_rot) if bone3_rot is not None else q_arm3
    return q2, q3


def initial_state(
    pivot_pos: Vec3,
    mount_rot: Mat3,
    *,
    params: CharmPhysicsParams = CharmPhysicsParams(),
    frame: int | None = None,
) -> PendulumState:
    """Create a settled pendulum state hanging cleanly at static gravity equilibrium."""
    w = orthonormalize_mat3(mount_rot)
    rest = vec_normalize(params.rest_hang, REST_HANG_DIR)
    grav_arm = mat3_t_mul_vec(w, WORLD_GRAVITY_DIR)
    eff_outward = _effective_outward_x(grav_arm, params.min_outward_x)
    target_arm, _ = clamp_direction_in_armature(
        grav_arm,
        rest_hang=rest,
        max_tilt_deg=params.max_tilt_deg,
        min_outward_x=eff_outward,
        hard_floor=True,
    )
    dir_world = vec_normalize(mat3_mul_vec(w, target_arm), WORLD_GRAVITY_DIR)
    return PendulumState(
        dir1=dir_world,
        omega1=(0.0, 0.0, 0.0),
        dir2=dir_world,
        omega2=(0.0, 0.0, 0.0),
        prev_pivot=pivot_pos,
        prev_vel=(0.0, 0.0, 0.0),
        last_frame=frame,
    )


def _clamp_secondary_lag(dir1: Vec3, dir2: Vec3, max_lag_deg: float) -> Vec3:
    cos_ang = _clamp(vec_dot(dir1, dir2), -1.0, 1.0)
    ang = math.acos(cos_ang)
    max_rad = math.radians(max_lag_deg)
    if ang <= max_rad:
        return dir2
    axis = vec_cross(dir1, dir2)
    if vec_len(axis) < 1e-8:
        return dir1
    q = quat_from_axis_angle(axis, max_rad)
    return vec_normalize(mat3_mul_vec(mat3_from_quat(q), dir1), dir1)


def step_pendulum(
    state: PendulumState | None,
    pivot_pos: Vec3,
    mount_rot: Mat3,
    dt: float,
    *,
    params: CharmPhysicsParams = CharmPhysicsParams(),
    bone2_rot: Mat3 | None = None,
    bone3_rot: Mat3 | None = None,
    frame: int | None = None,
) -> tuple[PendulumState, Quat, Quat]:
    """Advance the 2-link damped spherical pendulum by ``dt`` seconds.

    Returns ``(new_state, q_joint2, q_joint3)``.
    """
    w = orthonormalize_mat3(mount_rot)
    rest = vec_normalize(params.rest_hang, REST_HANG_DIR)
    if state is None or dt <= 1e-6 or not math.isfinite(dt):
        settled = initial_state(pivot_pos, w, params=params, frame=frame)
        q2, q3 = static_gravity_hang(w, params=params, bone2_rot=bone2_rot, bone3_rot=bone3_rot)
        return settled, q2, q3

    # Clamp dt so a single step never integrates across huge gaps.
    dt_clamped = min(float(dt), 0.1)
    if state.prev_pivot is not None:
        vel = vec_scale(vec_sub(pivot_pos, state.prev_pivot), 1.0 / dt_clamped)
        raw_accel = vec_scale(vec_sub(vel, state.prev_vel), 1.0 / dt_clamped)
        pivot_accel = vec_clamp_len(raw_accel, MAX_PIVOT_ACCEL)
    else:
        vel = (0.0, 0.0, 0.0)
        pivot_accel = (0.0, 0.0, 0.0)

    gravity_vec = vec_scale(WORLD_GRAVITY_DIR, max(0.0, float(params.gravity)))
    a_eff = vec_sub(gravity_vec, pivot_accel)
    grav_arm = mat3_t_mul_vec(w, WORLD_GRAVITY_DIR)
    eff_outward = _effective_outward_x(grav_arm, params.min_outward_x)

    length1 = max(0.008, float(params.length))
    length2 = max(0.006, length1 * 0.55)
    # Map normalized damping [0..1] to physical viscous damping rate (rad/s^2 per rad/s).
    # At damping=0.35, damp_rate ~ 5.6 /s -> natural ~1-2 swing settle.
    damp_norm = _clamp(float(params.damping), 0.02, 1.0)
    damp_rate1 = 1.5 + damp_norm * 12.0
    damp_rate2 = damp_rate1 * 1.35
    spring_k = max(0.0, float(params.stiffness)) * 18.0
    couple_k = 140.0  # coupling spring pulling link 2 toward link 1

    rest_world = vec_normalize(mat3_mul_vec(w, rest), WORLD_GRAVITY_DIR)
    substeps = max(1, int(params.substeps))
    h = dt_clamped / float(substeps)

    d1 = vec_normalize(state.dir1, WORLD_GRAVITY_DIR)
    w1 = state.omega1
    d2 = vec_normalize(state.dir2, d1)
    w2 = state.omega2

    for _ in range(substeps):
        # Link 1: gravity + pivot inertia + mild swivel spring - viscous damping.
        alpha1 = vec_scale(vec_cross(d1, a_eff), 1.0 / length1)
        if spring_k > 0.0:
            alpha1 = vec_add(alpha1, vec_scale(vec_cross(d1, rest_world), spring_k))
        alpha1 = vec_sub(alpha1, vec_scale(w1, damp_rate1))
        w1 = vec_add(w1, vec_scale(alpha1, h))
        # Keep angular velocity strictly orthogonal to d1 (no twist spin).
        w1 = vec_sub(w1, vec_scale(d1, vec_dot(w1, d1)))
        w1 = vec_clamp_len(w1, MAX_ANGULAR_SPEED)
        d1 = vec_normalize(vec_add(d1, vec_scale(vec_cross(w1, d1), h)), d1)

        # Enforce weapon-plane collision and cone limit in armature space.
        d1_arm_raw = mat3_t_mul_vec(w, d1)
        d1_arm, hit1 = clamp_direction_in_armature(
            d1_arm_raw,
            rest_hang=rest,
            max_tilt_deg=params.max_tilt_deg,
            min_outward_x=eff_outward,
            hard_floor=True,
        )
        if hit1 or vec_dot(d1_arm_raw, d1_arm) < 1.0 - 1e-6:
            d1 = vec_normalize(mat3_mul_vec(w, d1_arm), d1)
            # Damp velocity upon hitting the weapon receiver or cone stop.
            w1 = vec_scale(w1, 0.35 if hit1 else 0.6)
            w1 = vec_sub(w1, vec_scale(d1, vec_dot(w1, d1)))

        # Link 2: secondary follow-through coupled to link 1 + gravity/inertia.
        alpha2 = vec_scale(vec_cross(d2, a_eff), 1.0 / length2)
        alpha2 = vec_add(alpha2, vec_scale(vec_cross(d2, d1), couple_k))
        alpha2 = vec_sub(alpha2, vec_scale(w2, damp_rate2))
        w2 = vec_add(w2, vec_scale(alpha2, h))
        w2 = vec_sub(w2, vec_scale(d2, vec_dot(w2, d2)))
        w2 = vec_clamp_len(w2, MAX_ANGULAR_SPEED)
        d2 = vec_normalize(vec_add(d2, vec_scale(vec_cross(w2, d2), h)), d1)
        d2 = _clamp_secondary_lag(d1, d2, MAX_SECONDARY_LAG_DEG)

        d2_arm_raw = mat3_t_mul_vec(w, d2)
        d2_arm, hit2 = clamp_direction_in_armature(
            d2_arm_raw,
            rest_hang=rest,
            max_tilt_deg=params.max_tilt_deg,
            min_outward_x=eff_outward,
            hard_floor=True,
        )
        if hit2 or vec_dot(d2_arm_raw, d2_arm) < 1.0 - 1e-6:
            d2 = vec_normalize(mat3_mul_vec(w, d2_arm), d1)
            w2 = vec_scale(w2, 0.35 if hit2 else 0.6)
            w2 = vec_sub(w2, vec_scale(d2, vec_dot(w2, d2)))

    d1_arm, _ = clamp_direction_in_armature(
        mat3_t_mul_vec(w, d1),
        rest_hang=rest,
        max_tilt_deg=params.max_tilt_deg,
        min_outward_x=eff_outward,
        hard_floor=True,
    )
    d2_arm, _ = clamp_direction_in_armature(
        mat3_t_mul_vec(w, d2),
        rest_hang=rest,
        max_tilt_deg=params.max_tilt_deg,
        min_outward_x=eff_outward,
        hard_floor=True,
    )
    q2, q3 = _dirs_to_quats(d1_arm, d2_arm, rest, bone2_rot, bone3_rot, params.secondary_split)
    new_state = PendulumState(
        dir1=d1,
        omega1=w1,
        dir2=d2,
        omega2=w2,
        prev_pivot=pivot_pos,
        prev_vel=vel,
        last_frame=frame,
    )
    return new_state, q2, q3


def bake_pendulum(
    samples: list[tuple[Vec3, Mat3]],
    fps: float,
    *,
    params: CharmPhysicsParams = CharmPhysicsParams(),
    bone2_rot: Mat3 | None = None,
    bone3_rot: Mat3 | None = None,
    preroll_frames: int = 6,
) -> list[tuple[Quat, Quat]]:
    """Simulate a full per-frame sequence of ``(pivot_pos, mount_rot)`` into ``(q_joint2, q_joint3)`` pairs.

    Runs a brief pre-roll settle at the first sample so frame 0 begins cleanly hanging.
    """
    if not samples:
        return []
    dt = 1.0 / max(1.0, float(fps))
    first_pos, first_rot = samples[0]
    state = initial_state(first_pos, first_rot, params=params, frame=0)
    for _ in range(max(0, int(preroll_frames))):
        state, _, _ = step_pendulum(
            state,
            first_pos,
            first_rot,
            dt,
            params=params,
            bone2_rot=bone2_rot,
            bone3_rot=bone3_rot,
        )

    baked: list[tuple[Quat, Quat]] = []
    for index, (pos, rot) in enumerate(samples):
        state, q2, q3 = step_pendulum(
            state,
            pos,
            rot,
            dt,
            params=params,
            bone2_rot=bone2_rot,
            bone3_rot=bone3_rot,
            frame=index,
        )
        baked.append((q2, q3))
    return baked
