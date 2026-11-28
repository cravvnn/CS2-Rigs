"""HLAE XML/BVH and SourceMVM camera path parsing and conversions, without Blender."""

import math

import pytest

from core import campath

HLAE_XML = """<?xml version="1.0" encoding="utf-8"?>
<campath positionInterp="linear" rotationInterp="sLinear" fovInterp="linear" hold="1">
  <points>
    <!-- Points are in Quake coordinates. -->
    <p t="0.000000" x="0.000000" y="0.000000" z="64.000000" fov="90.000000"
       rx="0.000000" ry="0.000000" rz="0.000000" qw="1.000000" qx="0.000000" qy="0.000000" qz="0.000000" />
    <p t="1.000000" x="256.000000" y="0.000000" z="64.000000" fov="75.000000"
       rx="0.000000" ry="0.000000" rz="90.000000" qw="0.707107" qx="0.000000" qy="0.000000" qz="0.707107" />
    <p t="2.000000" x="256.000000" y="256.000000" z="128.000000" fov="60.000000"
       rx="10.000000" ry="20.000000" rz="90.000000" />
    <p t="4.000000" x="0.000000" y="256.000000" z="64.000000" fov="90.000000"
       rx="0.000000" ry="0.000000" rz="180.000000" />
  </points>
</campath>
"""

HLAE_BVH = """HIERARCHY
ROOT camera
{
\tOFFSET 0.00 0.00 0.00
\tCHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
\tEnd Site
\t{
\t\tOFFSET 0.00 0.00 -1.00
\t}
}
MOTION
Frames: 3
Frame Time: 0.015625
0.000000 0.000000 0.000000 0.000000 0.000000 90.000000
100.000000 200.000000 300.000000 10.000000 20.000000 30.000000
-100.000000 -200.000000 -300.000000 -10.000000 -20.000000 -30.000000
"""

BVH_REORDERED = """HIERARCHY
ROOT camera
{
\tCHANNELS 6 Yrotation Zrotation Xrotation Zposition Yposition Xposition
\tEnd Site
\t{
\t\tOFFSET 0.00 0.00 -1.00
\t}
}
MOTION
Frames: 1
Frame Time: 0.015625
30.000000 10.000000 20.000000 300.000000 200.000000 100.000000
"""

SOURCE_MVM_JSON = """{
  "SchemaVersion": 1,
  "Name": "A Site Sweep",
  "ReplayIdentifier": { "ReplayName": "replays/test.dem", "TotalTicks": 1000 },
  "InterpolationMode": 1,
  "EasingMode": 3,
  "EndBehavior": 0,
  "Keyframes": [
    {
      "DemoTick": 0,
      "Camera": { "X": 100.0, "Y": 200.0, "Z": 300.0, "Pitch": 5.0, "Yaw": 90.0, "Roll": 0.0, "Fov": 90.0, "IsValid": true },
      "IsValid": true
    },
    {
      "DemoTick": 128,
      "Camera": { "X": 200.0, "Y": 300.0, "Z": 400.0, "Pitch": 10.0, "Yaw": 180.0, "Roll": 5.0, "Fov": 75.0, "IsValid": true },
      "IsValid": true
    },
    {
      "DemoTick": 192,
      "Camera": { "X": 0.0, "Y": 0.0, "Z": 0.0, "Pitch": 0.0, "Yaw": 0.0, "Roll": 0.0, "Fov": 90.0, "IsValid": false },
      "IsValid": false
    }
  ],
  "IsValid": true
}
"""


def test_blender_position():
    assert campath.blender_position((100.0, 200.0, 50.0)) == (5.08, -2.54, 1.27)


def test_identity_camera_axes():
    x, y, z = campath.camera_axes_for_angles((0.0, 0.0, 0.0))
    # Looking along Blender -Y with up +Z puts the camera's right at -X.
    assert x == pytest.approx((-1.0, 0.0, 0.0))
    assert y == pytest.approx((0.0, 0.0, 1.0))
    assert z == pytest.approx((0.0, 1.0, 0.0))
    # The camera looks along -Z, which is Source +X here.
    assert tuple(-component for component in z) == pytest.approx((0.0, -1.0, 0.0))


def test_camera_axes_are_right_handed():
    x, y, z = campath.camera_axes_for_angles((12.0, -73.0, 5.0))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    assert cross(x, y) == pytest.approx(z)
    assert sum(component * component for component in x) == pytest.approx(1.0)


def test_quaternion_round_trip():
    angles = (12.5, -73.25, 8.0)
    quaternion = campath.quaternion_from_angles(*angles)
    assert campath.angles_from_quaternion(quaternion) == pytest.approx(angles, abs=1e-6)


def test_quaternion_forward_up_matches_euler():
    angles = (-20.0, 130.0, 10.0)
    quaternion = campath.quaternion_from_angles(*angles)
    forward_q, up_q = campath.quaternion_forward_up(quaternion)
    forward_e, up_e = campath.euler_forward_up(angles)
    assert forward_q == pytest.approx(forward_e, abs=1e-6)
    assert up_q == pytest.approx(up_e, abs=1e-6)


def test_quaternion_yaw_ninety_faces_source_y():
    quaternion = campath.quaternion_from_angles(0.0, 90.0, 0.0)
    forward, _ = campath.quaternion_forward_up(quaternion)
    assert forward == pytest.approx((0.0, 1.0, 0.0), abs=1e-6)


def test_fov_hor_plus():
    hor = campath.source_horizontal_fov(90.0, 16.0 / 9.0)
    vert = campath.source_vertical_fov(90.0, 16.0 / 9.0)
    assert hor == pytest.approx(106.2602047, abs=1e-6)
    assert vert == pytest.approx(73.7397953, abs=1e-6)
    assert campath.source_horizontal_fov(90.0, 4.0 / 3.0) == pytest.approx(90.0)
    assert campath.source_vertical_fov(90.0, 4.0 / 3.0) == pytest.approx(73.7397953, abs=1e-6)


def test_xml_parsing_uses_euler_and_metadata():
    path = campath.parse_xml(HLAE_XML, "test.xml")
    assert path.kind == "hlae-xml"
    assert len(path.frames) == 4
    assert path.position_interp == "linear"
    assert path.rotation_interp == "slinear"
    assert path.duration == 4.0
    third = path.frames[2]
    assert third.time == 2.0
    assert third.position == (256.0, 256.0, 128.0)
    assert third.fov == 60.0
    assert third.angles == pytest.approx((20.0, 90.0, 10.0), abs=1e-6)


def test_xml_quaternion_takes_precedence_over_euler():
    path = campath.parse_xml(HLAE_XML, "test.xml")
    second = path.frames[1]
    # The euler attributes claim yaw 90 with rx 0; the quaternion says yaw 90 too.
    assert second.angles == pytest.approx((0.0, 90.0, 0.0), abs=1e-6)

    swapped = HLAE_XML.replace(
        'rx="0.000000" ry="0.000000" rz="90.000000" qw="0.707107"',
        'rx="45.000000" ry="45.000000" rz="-90.000000" qw="0.707107"',
    )
    path = campath.parse_xml(swapped, "test.xml")
    assert path.frames[1].angles == pytest.approx((0.0, 90.0, 0.0), abs=1e-6)


def test_xml_rejects_missing_points():
    with pytest.raises(campath.CampathError):
        campath.parse_xml("<campath></campath>")
    with pytest.raises(campath.CampathError):
        campath.parse_xml("<notcampath><points /></notcampath>")


def test_bvh_parsing_and_hlae_axes():
    path = campath.parse_bvh(HLAE_BVH, "test.bvh")
    assert path.kind == "hlae-bvh"
    assert len(path.frames) == 3
    assert path.fps == pytest.approx(64.0)
    assert path.duration == pytest.approx(2.0 / 64.0)
    assert path.frames[0].position == (0.0, 0.0, 0.0)
    assert path.frames[0].angles == pytest.approx((0.0, 90.0, 0.0))
    assert path.frames[1].position == (-300.0, -100.0, 200.0)
    assert path.frames[1].angles == pytest.approx((-20.0, 30.0, -10.0))
    assert path.frames[2].position == (300.0, 100.0, -200.0)


def test_bvh_channels_are_read_by_name():
    path = campath.parse_bvh(BVH_REORDERED, "test.bvh")
    frame = path.frames[0]
    assert frame.position == (-300.0, -100.0, 200.0)
    assert frame.angles == pytest.approx((-20.0, 30.0, -10.0))


def test_sourcemvm_json_parsing():
    path = campath.parse_sourcemvm_json(SOURCE_MVM_JSON, "test.campath.json", tick_rate=64.0)
    assert path.kind == "sourcemvm-json"
    assert len(path.frames) == 2
    assert path.start_time == 0.0
    assert path.end_time == 2.0
    assert path.frames[1].position == (200.0, 300.0, 400.0)
    assert path.frames[1].fov == 75.0
    assert path.frames[1].angles == pytest.approx((10.0, 180.0, 5.0))


def test_load_sniffs_content_not_just_the_extension(tmp_path):
    xml_file = tmp_path / "campath.dat"
    xml_file.write_text(HLAE_XML, encoding="utf-8")
    assert campath.load(xml_file).kind == "hlae-xml"

    json_file = tmp_path / "campath.json"
    json_file.write_text(SOURCE_MVM_JSON, encoding="utf-8")
    assert campath.load(json_file).kind == "sourcemvm-json"

    bad = tmp_path / "camera.txt"
    bad.write_text("not a camera path", encoding="utf-8")
    with pytest.raises(campath.CampathError):
        campath.load(bad)


def test_sampling_lerps_position_and_slerps_rotation():
    path = campath.parse_xml(HLAE_XML, "test.xml")
    middle = path.sample(0.5)
    assert middle.position == pytest.approx((128.0, 0.0, 64.0))
    assert middle.fov == pytest.approx(82.5)
    assert middle.angles[1] == pytest.approx(45.0, abs=1e-6)


def test_resample_at_scene_fps_keeps_authored_keys_exact():
    path = campath.parse_xml(HLAE_XML, "test.xml")
    samples = path.resample(24.0)
    assert len(samples) == 97
    assert samples[0].time == 0.0
    assert samples[48].time == pytest.approx(2.0)
    assert samples[48].position == (256.0, 256.0, 128.0)
    assert samples[48].fov == 60.0
    assert samples[-1].time == 4.0
    assert samples[-1].position == (0.0, 256.0, 64.0)
