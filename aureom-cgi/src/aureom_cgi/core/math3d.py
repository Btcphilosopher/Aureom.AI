"""3D maths with the document's coordinate conventions.

Conventions (identical to Blender, the processing engine, so no conversion is
ever applied between the document and the engine):

* Right-handed coordinate system, **+Z up**. Blender's "front" view looks
  along +Y, so a model's front faces −Y.
* Units: **1 unit = 1 metre**.
* Matrices are 4×4, row-major nested sequences ``M[row][col]``, used with
  **column vectors**: ``p' = M · p``. Translation is in column 3.
* Rotation representation: **Euler XYZ in degrees** (Blender's 'XYZ' mode).
  The rotation is applied about X first, then Y, then Z, all about the parent
  (extrinsic) axes, so ``R = Rz · Ry · Rx``.
* Transform order: scale, then rotate, then translate: ``M = T · R · S``.
* Parenting: ``world = parent_world · local``. The local transform is always
  relative to the parent (no hidden parent-inverse matrix).
* Cameras look along their local **−Z** with **+Y** up; spot, area and sun
  lights emit along local −Z.

Stdlib only (shared with the Blender worker).
"""
from __future__ import annotations

import math
from typing import Sequence

Vec3 = tuple[float, float, float]
Mat4 = list[list[float]]

EPS = 1e-9


def identity() -> Mat4:
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def mat_mul(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> Mat4:
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def mat3_mul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(3)) for c in range(3)] for r in range(3)]


def transform_point(m: Sequence[Sequence[float]], p: Sequence[float]) -> Vec3:
    x, y, z = p
    w = m[3][0] * x + m[3][1] * y + m[3][2] * z + m[3][3]
    if abs(w) < EPS:
        w = 1.0
    return (
        (m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3]) / w,
        (m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3]) / w,
        (m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3]) / w,
    )


def transform_direction(m: Sequence[Sequence[float]], d: Sequence[float]) -> Vec3:
    x, y, z = d
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def translation(t: Sequence[float]) -> Mat4:
    m = identity()
    m[0][3], m[1][3], m[2][3] = float(t[0]), float(t[1]), float(t[2])
    return m


def _rx(a):
    c, s = math.cos(a), math.sin(a)
    return [[1, 0, 0], [0, c, -s], [0, s, c]]


def _ry(a):
    c, s = math.cos(a), math.sin(a)
    return [[c, 0, s], [0, 1, 0], [-s, 0, c]]


def _rz(a):
    c, s = math.cos(a), math.sin(a)
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def euler_xyz_to_mat3(rot_deg: Sequence[float]):
    rx, ry, rz = (math.radians(float(v)) for v in rot_deg)
    return mat3_mul(_rz(rz), mat3_mul(_ry(ry), _rx(rx)))


def mat3_to_euler_xyz(r) -> Vec3:
    """Inverse of :func:`euler_xyz_to_mat3`, returning degrees.

    For R = Rz·Ry·Rx: r[2][0] = −sin(y). At gimbal lock (|cos y| ≈ 0) the X
    angle is set to zero and the remaining rotation is attributed to Z."""
    sy = -r[2][0]
    sy = max(-1.0, min(1.0, sy))
    y = math.asin(sy)
    cy = math.cos(y)
    if abs(cy) > 1e-6:
        x = math.atan2(r[2][1], r[2][2])
        z = math.atan2(r[1][0], r[0][0])
    else:
        x = 0.0
        z = math.atan2(-r[0][1], r[1][1])
    return (math.degrees(x), math.degrees(y), math.degrees(z))


def compose(location: Sequence[float], rotation_deg: Sequence[float], scale: Sequence[float]) -> Mat4:
    """M = T · R · S."""
    r = euler_xyz_to_mat3(rotation_deg)
    sx, sy, sz = (float(v) for v in scale)
    m = identity()
    for row in range(3):
        m[row][0] = r[row][0] * sx
        m[row][1] = r[row][1] * sy
        m[row][2] = r[row][2] * sz
        m[row][3] = float(location[row])
    return m


def decompose(m: Sequence[Sequence[float]]) -> tuple[Vec3, Vec3, Vec3]:
    """Split an affine matrix into (location, Euler XYZ degrees, scale).

    Assumes no shear. A negative determinant is represented by negating the X
    scale. Returns the decomposition whose recomposition is closest to ``m``;
    callers that need to know about shear should use :func:`shear_error`."""
    loc = (m[0][3], m[1][3], m[2][3])
    cols = [[m[r][c] for r in range(3)] for c in range(3)]
    sc = [math.sqrt(sum(v * v for v in col)) for col in cols]
    det = (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )
    if det < 0:
        sc[0] = -sc[0]
    r = [[0.0] * 3 for _ in range(3)]
    for c in range(3):
        s = sc[c] if abs(sc[c]) > EPS else 1.0
        for row in range(3):
            r[row][c] = m[row][c] / s
    rot = mat3_to_euler_xyz(r)
    return (tuple(loc), rot, tuple(sc))  # type: ignore[return-value]


def shear_error(m: Sequence[Sequence[float]]) -> float:
    """Max absolute difference between ``m`` and its TRS recomposition.
    Non-zero values mean the matrix contains shear that TRS cannot express
    (e.g. a rotated child under a non-uniformly scaled parent)."""
    loc, rot, sc = decompose(m)
    back = compose(loc, rot, sc)
    return max(abs(back[r][c] - m[r][c]) for r in range(3) for c in range(4))


def inverse(m: Sequence[Sequence[float]]) -> Mat4:
    """General 4×4 inverse (Gauss–Jordan with partial pivoting)."""
    a = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(4)] for i, row in enumerate(m)]
    for col in range(4):
        pivot = max(range(col, 4), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise ValueError("matrix is singular (zero scale?)")
        a[col], a[pivot] = a[pivot], a[col]
        pv = a[col][col]
        a[col] = [v / pv for v in a[col]]
        for r in range(4):
            if r != col:
                f = a[r][col]
                if f:
                    a[r] = [rv - f * cv for rv, cv in zip(a[r], a[col])]
    return [row[4:] for row in a]


def sub(a, b) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def scale_vec(a, s) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a) -> float:
    return math.sqrt(dot(a, a))


def normalize(a) -> Vec3:
    n = length(a)
    if n < EPS:
        raise ValueError("cannot normalise a zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def look_at_rotation(eye: Sequence[float], target: Sequence[float], up: Sequence[float] = (0.0, 0.0, 1.0)) -> Vec3:
    """Euler XYZ (degrees) orienting an object at ``eye`` so that its local −Z
    axis points at ``target`` and its local +Y is as close to ``up`` as
    possible (camera / light convention)."""
    forward = normalize(sub(target, eye))
    back = scale_vec(forward, -1.0)            # local +Z
    try:
        right = normalize(cross(up, back))      # local +X
    except ValueError:
        # Looking straight along the up axis: pick an arbitrary stable right.
        right = normalize(cross((0.0, 1.0, 0.0), back))
    true_up = cross(back, right)                # local +Y
    r = [[right[i], true_up[i], back[i]] for i in range(3)]
    return mat3_to_euler_xyz(r)


def orbit_position(target: Sequence[float], distance: float, yaw_deg: float, pitch_deg: float) -> Vec3:
    """Point on a sphere around ``target``: yaw about +Z (0° = looking from −Y,
    i.e. the front view), pitch above the XY plane."""
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    return (
        target[0] + distance * math.cos(pitch) * math.sin(yaw),
        target[1] - distance * math.cos(pitch) * math.cos(yaw),
        target[2] + distance * math.sin(pitch),
    )


def perspective(fov_y_rad: float, aspect: float, near: float, far: float) -> Mat4:
    f = 1.0 / math.tan(fov_y_rad / 2.0)
    return [
        [f / aspect, 0, 0, 0],
        [0, f, 0, 0],
        [0, 0, (far + near) / (near - far), (2 * far * near) / (near - far)],
        [0, 0, -1, 0],
    ]


def orthographic(half_w: float, half_h: float, near: float, far: float) -> Mat4:
    return [
        [1.0 / half_w, 0, 0, 0],
        [0, 1.0 / half_h, 0, 0],
        [0, 0, -2.0 / (far - near), -(far + near) / (far - near)],
        [0, 0, 0, 1],
    ]


def view_matrix_from_world(world: Sequence[Sequence[float]]) -> Mat4:
    """View matrix of a camera whose world matrix is ``world``, with any scale
    removed (camera scale must not distort the view)."""
    loc, rot, _ = decompose(world)
    return inverse(compose(loc, rot, (1.0, 1.0, 1.0)))


def camera_fov(focal_length_mm: float, sensor_width_mm: float, sensor_height_mm: float,
               sensor_fit: str, aspect: float) -> tuple[float, float]:
    """Horizontal and vertical field of view (radians) using Blender's sensor
    fit rules. ``aspect`` = width / height of the output frame."""
    if sensor_fit == "vertical":
        fov_y = 2 * math.atan(sensor_height_mm / (2 * focal_length_mm))
        fov_x = 2 * math.atan(math.tan(fov_y / 2) * aspect)
    elif sensor_fit == "horizontal" or aspect >= 1.0:
        fov_x = 2 * math.atan(sensor_width_mm / (2 * focal_length_mm))
        fov_y = 2 * math.atan(math.tan(fov_x / 2) / aspect)
    else:  # auto with portrait frame: sensor width applies to the larger (vertical) side
        fov_y = 2 * math.atan(sensor_width_mm / (2 * focal_length_mm))
        fov_x = 2 * math.atan(math.tan(fov_y / 2) * aspect)
    return fov_x, fov_y


def mat_to_list(m) -> list[list[float]]:
    return [[float(m[r][c]) for c in range(4)] for r in range(4)]


def mat_close(a, b, tol: float = 1e-6) -> bool:
    return all(abs(a[r][c] - b[r][c]) <= tol for r in range(4) for c in range(4))
