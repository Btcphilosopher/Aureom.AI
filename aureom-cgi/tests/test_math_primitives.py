import math
import random

import pytest

from aureom_cgi.core import math3d as m
from aureom_cgi.core.primitives import (GeometryError, PRIMITIVES, blob_to_mesh, generate, grid, mesh_to_blob,
                                        validate_params)


def test_compose_order_is_T_R_S():
    M = m.compose([1, 2, 3], [0, 0, 90], [2, 1, 1])
    # scale X by 2, rotate +90° about Z (X axis -> Y axis), then translate
    assert m.transform_point(M, (1, 0, 0)) == pytest.approx((1, 4, 3))
    assert m.transform_point(M, (0, 1, 0)) == pytest.approx((0, 2, 3))


def test_euler_xyz_is_extrinsic_x_then_y_then_z():
    R = m.euler_xyz_to_mat3([90, 0, 90])
    # X first: +Y -> +Z ; then Z: unchanged for +Z
    v = [sum(R[i][k] * (0, 1, 0)[k] for k in range(3)) for i in range(3)]
    assert v == pytest.approx([0, 0, 1], abs=1e-12)


@pytest.mark.parametrize("seed", range(20))
def test_euler_and_decompose_roundtrip(seed):
    rng = random.Random(seed)
    loc = [rng.uniform(-5, 5) for _ in range(3)]
    rot = [rng.uniform(-170, 170), rng.uniform(-80, 80), rng.uniform(-170, 170)]
    sc = [rng.uniform(0.2, 3) for _ in range(3)]
    M = m.compose(loc, rot, sc)
    l2, r2, s2 = m.decompose(M)
    assert m.mat_close(m.compose(l2, r2, s2), M, 1e-9)
    assert l2 == pytest.approx(loc) and s2 == pytest.approx(sc)


def test_negative_scale_and_gimbal_lock_recompose():
    M = m.compose([0, 0, 0], [10, 90, 30], [1, 1, -1])
    assert m.mat_close(m.compose(*m.decompose(M)), M, 1e-9)


def test_inverse_and_shear_detection():
    M = m.compose([1, 2, 3], [10, 20, 30], [1, 2, 3])
    assert m.mat_close(m.mat_mul(M, m.inverse(M)), m.identity(), 1e-9)
    sheared = m.mat_mul(m.compose([0, 0, 0], [0, 0, 0], [1, 3, 1]), m.compose([0, 0, 0], [0, 0, 45], [1, 1, 1]))
    assert m.shear_error(sheared) > 1e-3
    with pytest.raises(ValueError):
        m.inverse(m.compose([0, 0, 0], [0, 0, 0], [0, 1, 1]))


def test_look_at_points_minus_z_at_target_with_y_up():
    eye, target = (3.0, -4.0, 2.0), (0.0, 0.0, 0.5)
    R = m.euler_xyz_to_mat3(m.look_at_rotation(eye, target))
    minus_z = [-R[i][2] for i in range(3)]
    expect = m.normalize(m.sub(target, eye))
    assert minus_z == pytest.approx(expect, abs=1e-9)
    assert R[2][1] > 0        # local +Y has a positive world-Z component (upright)


def test_camera_fov_matches_blender_sensor_fit():
    fx, fy = m.camera_fov(50, 36, 24, "auto", 16 / 9)
    assert math.degrees(fx) == pytest.approx(39.5978, abs=1e-3)
    assert math.tan(fx / 2) / math.tan(fy / 2) == pytest.approx(16 / 9)


ANALYTIC_VOLUME = {
    "cube": 1.0,
    "sphere": 4 / 3 * math.pi * 0.5 ** 3,
    "cylinder": math.pi * 0.25 * 1.0,
    "cone": math.pi * 0.25 * 1.0 / 3,
    "torus": 2 * math.pi ** 2 * 0.5 * 0.125 ** 2,
}


def signed_volume(mesh):
    vol = 0.0
    for f in mesh.faces:
        a = mesh.vertices[f[0]]
        for k in range(1, len(f) - 1):
            b, c = mesh.vertices[f[k]], mesh.vertices[f[k + 1]]
            vol += m.dot(a, m.cross(b, c)) / 6.0
    return vol


@pytest.mark.parametrize("prim", [p for p in PRIMITIVES if p != "plane"])
def test_closed_primitives_have_outward_winding_and_correct_volume(prim):
    mesh = generate(prim)
    assert len(mesh.uvs) == mesh.face_count and all(len(u) == len(f) for u, f in zip(mesh.uvs, mesh.faces))
    vol = signed_volume(mesh)
    # positive signed volume <=> counter-clockwise (outward) winding; tessellation loses a little volume
    assert vol > 0
    assert vol == pytest.approx(ANALYTIC_VOLUME[prim], rel=0.06)   # 12-segment torus tube keeps ~95.5% of the area
    edges = {}
    for f in mesh.faces:
        for i in range(len(f)):
            e = (f[i], f[(i + 1) % len(f)])
            edges[e] = edges.get(e, 0) + 1
    assert all(edges.get((b, a)) == 1 for (a, b) in edges), "mesh must be closed and consistently wound"


def test_plane_faces_up():
    mesh = generate("plane")
    a, b, c = (mesh.vertices[i] for i in mesh.faces[0][:3])
    assert m.normalize(m.cross(m.sub(b, a), m.sub(c, a))) == pytest.approx((0, 0, 1))


def test_cube_dimensions_and_validation():
    b = generate("cube", {"size_x": 0.36, "size_y": 0.25, "size_z": 0.062}).bounds()
    assert b[1] == pytest.approx((0.18, 0.125, 0.031))
    with pytest.raises(GeometryError):
        validate_params("torus", {"major_radius": 0.1, "minor_radius": 0.2})
    with pytest.raises(GeometryError):
        validate_params("sphere", {"segments": 2})
    with pytest.raises(GeometryError):
        validate_params("cube", {"colour": 1})


def test_mesh_blob_roundtrip_and_corruption():
    mesh = generate("cylinder", {"vertices": 12})
    back = blob_to_mesh(mesh_to_blob(mesh))
    assert back.faces == mesh.faces
    for v1, v2 in zip(back.vertices, mesh.vertices):
        assert v1 == pytest.approx(v2, abs=1e-6)
    blob = mesh_to_blob(mesh)
    blob["vertex_count"] += 1
    with pytest.raises(GeometryError):
        blob_to_mesh(blob)


def test_grid_heights():
    g = grid(2, 2, 2, 2, heights=[0, 1, 2, 3, 4, 5, 6, 7, 8])
    assert g.vertex_count == 9 and g.face_count == 4
    assert g.vertices[8] == pytest.approx((1, 1, 8))
