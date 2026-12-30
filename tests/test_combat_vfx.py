"""Unit tests for cs2_rigs.core.combat_vfx and Cache VFX paths (pure Python, zero bpy)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from core import cache as cache_mod
from core import combat_vfx as vfx

REAL_VDATA = Path(r"D:\cs2-rigs-scratch\v095-combat-vfx\vdata\scripts\weapons.vdata")

SYNTHETIC_VDATA = """\
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
    generic_data_type = "CBasePlayerWeaponVData"
    weapon_base =
    {
        _not_pickable = 1
        taxonomy =
        {
            weapon = true
        }
        m_nNumBullets = 1
        m_eSilencerType = "WEAPONSILENCER_NONE"
        m_flCycleTime = [ 0.15, 0.3 ]
        m_nTracerFrequency = 0
    }
    rifle =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_RIFLE"
    }
    secondary =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_PISTOL"
    }
    shotgun =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_SHOTGUN"
    }
    smg =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_SUBMACHINEGUN"
    }
    sniper_rifle =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_SNIPER_RIFLE"
    }
    machinegun =
    {
        _base = "weapon_base"
        _not_pickable = 1
        m_WeaponType = "WEAPONTYPE_MACHINEGUN"
    }
    weapon_ak47 =
    {
        _base = "rifle"
        // scalar cycle time and tracer frequency
        m_flCycleTime = 0.1
        m_nTracerFrequency = 3
        m_szTracerParticle = resource_name:"particles/weapons/cs_weapon_fx/weapon_tracers_assrifle.vpcf"
        m_szName = "weapon_ak47"
    }
    weapon_m4a1 =
    {
        _base = "rifle"
        m_flCycleTime = 0.09
        m_nTracerFrequency = 3
        m_szName = "weapon_m4a1"
    }
    weapon_m4a1_silencer =
    {
        _base = "rifle"
        m_flCycleTime = 0.1
        m_eSilencerType = "WEAPONSILENCER_DETACHABLE"
        m_nTracerFrequency = [ 3, 0 ]
        m_szName = "weapon_m4a1_silencer"
    }
    weapon_glock =
    {
        _base = "secondary"
        m_flCycleTime = [ 0.15, 0.3 ]
        m_nTracerFrequency = [ 1, 1 ]
        m_szName = "weapon_glock"
    }
    weapon_usp_silencer =
    {
        _base = "secondary"
        m_flCycleTime = 0.17
        m_eSilencerType = "WEAPONSILENCER_DETACHABLE"
        m_nTracerFrequency = [ 1, 0 ]
        m_szName = "weapon_usp_silencer"
    }
    weapon_elite =
    {
        _base = "secondary"
        m_flCycleTime = 0.12
        m_nTracerFrequency = 1
        m_szName = "weapon_elite"
    }
    weapon_deagle =
    {
        _base = "secondary"
        m_flCycleTime = 0.225
        m_nTracerFrequency = 1
        m_szName = "weapon_deagle"
    }
    weapon_mp5sd =
    {
        _base = "smg"
        m_flCycleTime = 0.08
        m_eSilencerType = "WEAPONSILENCER_INTEGRATED"
        m_nTracerFrequency = 0
        m_szName = "weapon_mp5sd"
    }
    weapon_p90 =
    {
        _base = "smg"
        m_flCycleTime = 0.07
        m_nTracerFrequency = 3
        m_szName = "weapon_p90"
    }
    weapon_awp =
    {
        _base = "sniper_rifle"
        m_flCycleTime = 1.455
        m_nTracerFrequency = 1
        m_szName = "weapon_awp"
    }
    weapon_nova =
    {
        _base = "shotgun"
        m_flCycleTime = 0.88
        m_nNumBullets = 9
        m_nTracerFrequency = 1
        m_szName = "weapon_nova"
    }
    weapon_xm1014 =
    {
        _base = "shotgun"
        m_flCycleTime = 0.35
        m_nNumBullets = 6
        m_nTracerFrequency = 1
        m_szName = "weapon_xm1014"
    }
    weapon_mag7 =
    {
        _base = "shotgun"
        m_flCycleTime = 0.85
        m_nNumBullets = 8
        m_nTracerFrequency = 1
        m_szName = "weapon_mag7"
    }
    weapon_m249 =
    {
        _base = "machinegun"
        m_flCycleTime = 0.08
        m_nTracerFrequency = 1
        m_szName = "weapon_m249"
    }
    weapon_taser =
    {
        _base = "weapon_base"
        m_WeaponType = "WEAPONTYPE_TASER"
        m_flCycleTime = [ 0.15, 0.3 ]
        m_nTracerFrequency = 1
        m_szName = "weapon_taser"
    }
    weapon_knife =
    {
        _base = "weapon_base"
        m_WeaponType = "WEAPONTYPE_KNIFE"
        m_szName = "weapon_knife"
    }
    weapon_hegrenade =
    {
        _base = "weapon_base"
        m_WeaponType = "WEAPONTYPE_GRENADE"
        m_szName = "weapon_hegrenade"
    }
    weapon_c4 =
    {
        _base = "weapon_base"
        m_WeaponType = "WEAPONTYPE_C4"
        m_szName = "weapon_c4"
    }
}
"""


def test_parse_weapons_vdata_inheritance_and_arrays():
    # Also verify a leading CLI banner before '{' is ignored cleanly.
    parsed = vfx.parse_weapons_vdata("--- Resource scripts/weapons.vdata_c ---\n" + SYNTHETIC_VDATA)
    assert "weapon_base" not in parsed
    assert "weapon_ak47" in parsed

    ak = parsed["weapon_ak47"]
    assert ak["m_WeaponType"] == "WEAPONTYPE_RIFLE"  # inherited from `rifle`
    assert ak["m_nNumBullets"] == 1  # inherited from `weapon_base`
    assert ak["m_eSilencerType"] == "WEAPONSILENCER_NONE"
    assert ak["m_flCycleTime"] == pytest.approx(0.1)
    assert ak["m_nTracerFrequency"] == 3
    assert ak["m_szTracerParticle"] == "particles/weapons/cs_weapon_fx/weapon_tracers_assrifle.vpcf"

    glock = parsed["weapon_glock"]
    assert glock["m_flCycleTime"] == pytest.approx(0.15)
    assert glock["m_nTracerFrequency"] == 1
    assert glock["m_nTracerFrequency_alt"] == 1

    m4s = parsed["weapon_m4a1_silencer"]
    assert m4s["m_eSilencerType"] == "WEAPONSILENCER_DETACHABLE"
    assert m4s["m_nTracerFrequency"] == 3
    assert m4s["m_nTracerFrequency_alt"] == 0

    nova = parsed["weapon_nova"]
    assert nova["m_nNumBullets"] == 9


def test_build_profiles_maps_keys_and_excludes_non_firearms():
    profiles = vfx.build_profiles(SYNTHETIC_VDATA)
    assert "glock18" in profiles
    assert "m4a4" in profiles
    assert "glock" not in profiles
    assert "m4a1" not in profiles
    assert "knife" not in profiles
    assert "hegrenade" not in profiles
    assert "c4" not in profiles

    assert profiles["ak47"].shell_model == vfx.SHELL_RIFLE
    assert profiles["ak47"].rpm == 600
    assert profiles["glock18"].shell_model == vfx.SHELL_9MM
    assert profiles["deagle"].shell_model == vfx.SHELL_DEAGLE
    assert profiles["awp"].shell_model == vfx.SHELL_AWP
    assert profiles["awp"].tracer_style == "sniper_wisp"
    assert profiles["p90"].shell_model == vfx.SHELL_P90
    assert profiles["nova"].shell_model == vfx.SHELL_NOVA
    assert profiles["nova"].num_pellets == 9
    assert profiles["xm1014"].shell_model == vfx.SHELL_XM1014
    assert profiles["xm1014"].num_pellets == 6
    assert profiles["mag7"].shell_model == vfx.SHELL_MAG7
    assert profiles["mag7"].num_pellets == 8
    assert profiles["elite"].dual_wield is True
    assert profiles["taser"].shell_model == ""
    assert profiles["taser"].tracer_style == "taser_arc"

    assert profiles["m4a1_silencer"].silencer_type == "detachable"
    assert profiles["m4a1_silencer"].default_tracer is False
    assert profiles["usp_silencer"].silencer_type == "detachable"
    assert profiles["usp_silencer"].default_tracer is False
    assert profiles["mp5sd"].silencer_type == "integrated"
    assert profiles["mp5sd"].default_tracer is False


@pytest.mark.skipif(not REAL_VDATA.is_file(), reason="Real CS2 weapons.vdata not present")
def test_real_weapons_vdata_all_35_firearms():
    text = REAL_VDATA.read_text(encoding="utf-8-sig")
    profiles = vfx.build_profiles(text)
    assert len(profiles) == 35
    expected_keys = {
        "ak47", "aug", "awp", "bizon", "cz75a", "deagle", "elite", "famas",
        "fiveseven", "g3sg1", "galilar", "glock18", "hkp2000", "m249",
        "m4a1_silencer", "m4a4", "mac10", "mag7", "mp5sd", "mp7", "mp9",
        "negev", "nova", "p250", "p90", "revolver", "sawedoff", "scar20",
        "sg556", "ssg08", "taser", "tec9", "ump45", "usp_silencer", "xm1014",
    }
    assert set(profiles.keys()) == expected_keys
    assert profiles["nova"].num_pellets == 9
    assert profiles["xm1014"].num_pellets == 6
    assert profiles["mag7"].num_pellets == 8
    assert profiles["sawedoff"].num_pellets == 8
    assert profiles["taser"].shell_model == ""
    assert all(p.shell_model for k, p in profiles.items() if k != "taser")
    assert all(p.cycle_time > 0.0 for p in profiles.values())


def test_load_or_build_catalogue_caches_and_rebuilds(tmp_path):
    class _FakeConverter:
        def __init__(self):
            self.calls = 0

        def dump_block(self, package, path, block):
            self.calls += 1
            assert path == vfx.WEAPONS_VDATA
            assert block == "DATA"
            return SYNTHETIC_VDATA

    conv = _FakeConverter()
    c = cache_mod.Cache(tmp_path, "1.42.0.2", "abc123")
    assert c.combat_vfx_file == c.version_dir / "combat_vfx.json"
    assert c.vfx_dir == c.version_dir / "vfx"
    assert c.vfx_assets_blend == c.vfx_dir / "vfx_assets_v1.blend"

    first = vfx.load_or_build_catalogue(conv, Path("pak01_dir.vpk"), c.combat_vfx_file)
    assert conv.calls == 1
    assert "ak47" in first

    second = vfx.load_or_build_catalogue(conv, Path("pak01_dir.vpk"), c.combat_vfx_file)
    assert conv.calls == 1
    assert second == first

    # Stale cache version forces rebuild.
    c.combat_vfx_file.write_text(json.dumps({"version": 999, "profiles": {}}), encoding="utf-8")
    third = vfx.load_or_build_catalogue(conv, Path("pak01_dir.vpk"), c.combat_vfx_file)
    assert conv.calls == 2
    assert third == first


def test_sockets_and_effective_profile():
    profiles = vfx.build_profiles(SYNTHETIC_VDATA)
    m4s = profiles["m4a1_silencer"]
    usps = profiles["usp_silencer"]
    mp5 = profiles["mp5sd"]
    elite = profiles["elite"]
    taser = profiles["taser"]
    ak = profiles["ak47"]

    assert vfx.muzzle_socket_name(m4s, suppressed=True) == "muzzle_flash2"
    assert vfx.muzzle_socket_name(m4s, suppressed=False) == "muzzle_flash"
    assert vfx.muzzle_socket_name(usps, suppressed=True) == "muzzle_flash2"
    assert vfx.muzzle_socket_name(usps, suppressed=False) == "muzzle_flash"
    assert vfx.muzzle_socket_name(mp5, suppressed=True) == "muzzle_flash"
    assert vfx.muzzle_socket_name(elite, suppressed=False, barrel=0) == "muzzle_flash"
    assert vfx.muzzle_socket_name(elite, suppressed=False, barrel=1) == "muzzle_flash2"
    assert vfx.shell_socket_name(elite, barrel=0) == "shell_eject"
    assert vfx.shell_socket_name(elite, barrel=1) == "shell_eject2"
    assert vfx.shell_socket_name(taser) == ""

    sup = vfx.effective_profile(m4s, suppressed=True)
    unsup = vfx.effective_profile(m4s, suppressed=False)
    assert sup.flash_length < unsup.flash_length
    assert sup.light_power < unsup.light_power
    assert sup.smoke_opacity > unsup.smoke_opacity
    assert sup.tracer_style == "suppressed"
    assert unsup.tracer_style == "standard"

    # Integrated silencer stays suppressed even if suppressed=False is passed.
    assert vfx.effective_profile(mp5, suppressed=False).tracer_style == "suppressed"
    assert vfx.effective_profile(ak, suppressed=False) == ak


def test_presets_and_state_roundtrip():
    assert len(vfx.PRESET_ORDER) == 8
    for key in vfx.PRESET_ORDER:
        assert key in vfx.PRESETS

    m4s = vfx.fallback_profile("m4a1_silencer")
    ak = vfx.fallback_profile("ak47")
    st_m4s = vfx.default_state(m4s, fire_frame=24)
    assert st_m4s.suppressed is True
    assert st_m4s.tracer_on is False
    assert st_m4s.fire_frame == 24

    st_ak = vfx.default_state(ak, fire_frame=10)
    assert st_ak.suppressed is False
    assert st_ak.tracer_on is True

    st_burst = vfx.apply_preset_to_state(st_ak, ak, "burst")
    assert st_burst.mode == vfx.MODE_BURST
    assert st_burst.burst_count == 5
    assert st_burst.fire_frame == 10

    st_shells = vfx.apply_preset_to_state(st_ak, ak, "shells_only")
    assert st_shells.muzzle_on is False
    assert st_shells.light_on is False
    assert st_shells.tracer_on is False
    assert st_shells.smoke_on is False
    assert st_shells.shells_on is True

    # Unsilenced weapons must not turn on `suppressed` when applying the suppressed preset.
    st_ak_sup = vfx.apply_preset_to_state(st_ak, ak, "suppressed")
    assert st_ak_sup.suppressed is False
    assert st_ak_sup.tracer_on is False
    st_m4s_sup = vfx.apply_preset_to_state(st_m4s, m4s, "suppressed")
    assert st_m4s_sup.suppressed is True
    assert "ak47" in vfx.FIREARM_KEYS
    assert "incendiarygrenade" not in vfx.FIREARM_KEYS
    assert "healthshot" not in vfx.FIREARM_KEYS

    raw = st_burst.to_json()
    restored = vfx.VfxState.from_json(raw)
    assert restored == st_burst
    assert vfx.VfxState.from_json("{bad json", fallback_weapon="awp").weapon_key == "awp"


def test_envelopes_tracer_pellets_and_schedule():
    assert vfx.flash_envelope(-0.01) == 0.0
    assert vfx.flash_envelope(0.0) == pytest.approx(1.0)
    assert 0.0 < vfx.flash_envelope(0.03) < 1.0
    assert vfx.flash_envelope(0.1) == 0.0

    assert vfx.light_envelope(0.0) == pytest.approx(1.0)
    assert vfx.light_envelope(0.09) == 0.0

    assert vfx.smoke_envelope(0.0) == pytest.approx(0.0)
    assert vfx.smoke_envelope(0.09) == pytest.approx(1.0)
    assert vfx.smoke_envelope(0.65) == 0.0

    tail, head, op = vfx.tracer_span(0.05, 80.0, 2.0, max_dist_m=18.0)
    assert tail == pytest.approx(2.0)
    assert head == pytest.approx(4.0)
    assert op > 0.0
    assert vfx.tracer_span(-0.01, 80.0, 2.0)[2] == 0.0

    ft, fh, fo = vfx.freeze_tracer_span(0.2, 1.8)
    assert fh > ft > 0.0 and fo > 0.0
    tt, th, to = vfx.freeze_tracer_span(0.2, 2.2, taser=True)
    assert tt == 0.0 and th > 0.5 and to > 0.0

    assert vfx.pellet_directions(1) == [(0.0, -1.0, 0.0)]
    pellets = vfx.pellet_directions(9, spread_rad=0.06, seed=42)
    assert len(pellets) == 9
    assert pellets == vfx.pellet_directions(9, spread_rad=0.06, seed=42)
    for dx, dy, dz in pellets:
        assert math.isclose(dx * dx + dy * dy + dz * dz, 1.0, rel_tol=1e-6)
        assert dy < -0.95

    sched = vfx.shot_schedule(10, 4, 0.1, 30.0, dual_wield=True)
    assert [e.fire_frame for e in sched] == pytest.approx([10.0, 13.0, 16.0, 19.0])
    assert [e.barrel for e in sched] == [0, 1, 0, 1]


def test_simulate_shell_trajectory_ak47_and_p90():
    # AK-47: right and upward ejection, bounces on floor_z=0.0 and settles.
    ak_keys = vfx.simulate_shell_trajectory(
        origin=(0.0, 0.0, 1.2),
        eject_dir=(-0.92, 0.0, 0.40),
        up_dir=(0.0, 0.0, 1.0),
        speed=2.2,
        spin_rad_s=24.0,
        duration_s=1.5,
        fps=30.0,
        start_frame=10,
        floor_z=0.0,
        seed=7,
    )
    assert ak_keys == vfx.simulate_shell_trajectory(
        origin=(0.0, 0.0, 1.2),
        eject_dir=(-0.92, 0.0, 0.40),
        up_dir=(0.0, 0.0, 1.0),
        speed=2.2,
        spin_rad_s=24.0,
        duration_s=1.5,
        fps=30.0,
        start_frame=10,
        floor_z=0.0,
        seed=7,
    )
    assert ak_keys[0].frame == 10
    assert ak_keys[1].position[0] < ak_keys[0].position[0]  # moves in -X (right)
    assert ak_keys[1].position[2] > ak_keys[0].position[2]  # arcs upward initially
    assert any(k.bounced for k in ak_keys)
    assert all(k.position[2] >= 0.006 - 1e-9 for k in ak_keys)

    # Angular spin damps after bounce (delta rotation near end << delta rotation in air).
    air_drot = abs(ak_keys[2].rotation_euler[0] - ak_keys[1].rotation_euler[0])
    end_drot = abs(ak_keys[-1].rotation_euler[0] - ak_keys[-2].rotation_euler[0])
    assert end_drot < air_drot

    # P90: downward chute ejection drops straight down.
    p90_keys = vfx.simulate_shell_trajectory(
        origin=(0.0, -0.077, 1.1),
        eject_dir=(0.0, 0.20, -0.98),
        up_dir=(0.0, 0.0, 1.0),
        speed=1.2,
        spin_rad_s=20.0,
        duration_s=0.6,
        fps=30.0,
        start_frame=1,
        floor_z=0.0,
        seed=3,
    )
    vel_z = (p90_keys[1].position[2] - p90_keys[0].position[2]) * 30.0
    assert vel_z < -0.5


def test_detect_fire_frames_and_pick_exported_texture(tmp_path):
    clips = [
        ("idle_ak47", 1.0, 40.0),
        ("deploy_ak47", 41.0, 70.0),
        ("shoot_ak47_1", 71.0, 90.0),
        ("dryfire_ak47", 91.0, 100.0),
        ("reload_ak47", 101.0, 160.0),
        ("attack_primary", 161.0, 180.0),
        ("vm_fire_burst", 71.2, 85.0),
    ]
    assert vfx.detect_fire_frames(clips) == [71, 161]

    # Single PNG export.
    single_dir = tmp_path / "single"
    (single_dir / "materials" / "effects").mkdir(parents=True)
    p_single = single_dir / "materials" / "effects" / "muzzleflashx.png"
    p_single.write_bytes(b"png")
    assert vfx.pick_exported_texture(single_dir, vfx.TEX_MUZZLE_STAR, frame=0) == p_single

    # Sequence export: smoke1_seq0.png .. smoke1_seq5.png.
    seq_dir = tmp_path / "seq"
    smoke_folder = seq_dir / "materials" / "particle" / "smoke1"
    smoke_folder.mkdir(parents=True)
    for i in range(6):
        (smoke_folder / f"smoke1_seq{i}.png").write_bytes(b"png")
    assert vfx.pick_exported_texture(seq_dir, vfx.TEX_SMOKE, frame=0).name == "smoke1_seq0.png"
    assert vfx.pick_exported_texture(seq_dir, vfx.TEX_SMOKE, frame=4).name == "smoke1_seq4.png"
    assert vfx.pick_exported_texture(seq_dir, vfx.TEX_SMOKE, frame=7).name == "smoke1_seq1.png"

    # Multi-sequence export: numeric sorting (seq0_2 before seq0_10).
    seq2_dir = tmp_path / "seq2"
    v_folder = seq2_dir / "materials" / "particle" / "vistasmokev1"
    v_folder.mkdir(parents=True)
    for i in (0, 2, 10):
        (v_folder / f"vistasmokev1_emods_seq0_{i}.png").write_bytes(b"png")
    v_path = "materials/particle/vistasmokev1/vistasmokev1_emods.vtex_c"
    assert vfx.pick_exported_texture(seq2_dir, v_path, frame=1).name == "vistasmokev1_emods_seq0_2.png"
    assert vfx.pick_exported_texture(seq2_dir, v_path, frame=2).name == "vistasmokev1_emods_seq0_10.png"
    assert vfx.pick_exported_texture(tmp_path / "missing", vfx.TEX_MUZZLE_STAR) is None
