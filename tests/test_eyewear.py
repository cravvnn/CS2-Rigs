"""Unit tests for cs2_rigs.core.eyewear (Blender-free)."""

from __future__ import annotations

import math

import pytest

from core import eyewear as ew


def _make_disc(cx: float, cy: float, cz: float, rx: float, rz: float, n_ring: int = 12, flip: bool = False):
    """Build a 2-ring triangulated filled disc (polys > verts) facing -Y (or +Y if flip)."""
    verts = [(cx, cy, cz)]
    for scale in (0.5, 1.0):
        for i in range(n_ring):
            ang = 2.0 * math.pi * i / n_ring
            verts.append((cx + rx * scale * math.cos(ang), cy, cz + rz * scale * math.sin(ang)))
    polys = []
    normals = []
    ny = 1.0 if flip else -1.0
    for i in range(n_ring):
        ni = (i + 1) % n_ring
        a0, b0 = 1 + i, 1 + ni
        a1, b1 = 1 + n_ring + i, 1 + n_ring + ni
        tris = (
            [(0, b0, a0), (a0, b0, b1), (a0, b1, a1)]
            if flip
            else [(0, a0, b0), (a0, b1, b0), (a0, a1, b1)]
        )
        for tri in tris:
            polys.append(tri)
            normals.append((0.0, ny, 0.0))
    return verts, polys, normals


def _make_hollow_ring(cx: float, cy: float, cz: float, rx: float, rz: float, n_ring: int = 16):
    """Build a hollow wire rim (polys == verts) facing -Y."""
    verts = []
    for r_scale in (0.92, 1.0):
        for i in range(n_ring):
            ang = 2.0 * math.pi * i / n_ring
            verts.append((cx + rx * r_scale * math.cos(ang), cy, cz + rz * r_scale * math.sin(ang)))
    polys = []
    normals = []
    for i in range(n_ring):
        ni = (i + 1) % n_ring
        polys.append((i, ni, n_ring + ni))
        polys.append((i, n_ring + ni, n_ring + i))
        normals.append((0.0, -1.0, 0.0))
        normals.append((0.0, -1.0, 0.0))
    # 2*n_ring verts and 2*n_ring polys -> polys == verts (hollow)
    return verts, polys, normals


def _merge(*parts):
    verts, polys, normals = [], [], []
    for v, p, n in parts:
        offset = len(verts)
        verts.extend(v)
        polys.extend(tuple(vi + offset for vi in poly) for poly in p)
        normals.extend(n)
    return verts, polys, normals


def test_extract_roughness_adjust_skips_identity_and_parses_non_identity():
    assert ew.extract_roughness_adjust({}) is None
    assert ew.extract_roughness_adjust({"g_vRoughnessAdjustBrightnessContrast": (0.0, 1.0, 0.0, 0.0)}) is None
    adj = ew.extract_roughness_adjust({"g_vRoughnessAdjustBrightnessContrast": (0.362, 1.0, 0.0, 0.0)})
    assert adj == ew.RoughnessAdjust(brightness=pytest.approx(0.362), contrast=pytest.approx(1.0))
    adj2 = ew.extract_roughness_adjust({"g_vRoughnessAdjustBrightnessContrast": (-0.1, 1.25)})
    assert adj2 == ew.RoughnessAdjust(brightness=pytest.approx(-0.1), contrast=pytest.approx(1.25))


def test_extract_cloth_params_skips_solid_metal_and_translucent():
    assert ew.extract_cloth_params({}) is None
    # Solid-metal SAS lenses carry F_CLOTH_SHADING = 1 but TextureMetalness = (1, 1, 1, 0)
    sas_lenses = {
        "F_CLOTH_SHADING": 1,
        "TextureMetalness": (1.0, 1.0, 1.0, 0.0),
        "g_flSheenScale": 0.667,
        "g_tMetalness": "characters/models/ctm_sas/materials/ctm_sas_lenses_metal.vtex_c",
    }
    assert ew.is_solid_metal_vmat(sas_lenses)
    assert ew.extract_cloth_params(sas_lenses) is None
    # Translucent visor is skipped
    assert ew.extract_cloth_params({"F_CLOTH_SHADING": 1, "F_TRANSLUCENT": 1}) is None
    # Real cloth jumpsuit material
    sas_body = {
        "F_CLOTH_SHADING": 1,
        "g_flSheenScale": 0.667,
        "g_flSheenTintColor": (1.0, 0.95, 0.9, 0.0),
        "g_tMetalness": "characters/models/ctm_sas/materials/ctm_sas_body_metal_psd_92213d01.vtex_c",
    }
    cloth = ew.extract_cloth_params(sas_body)
    assert cloth is not None
    assert cloth.metalness_texture == "characters/models/ctm_sas/materials/ctm_sas_body_metal_psd_92213d01.vtex"
    assert cloth.sheen_scale == pytest.approx(0.667)
    assert cloth.sheen_tint == pytest.approx((1.0, 0.95, 0.9, 1.0))


def test_extract_cloth_params_strips_default_metal_texture():
    cloth = ew.extract_cloth_params(
        {
            "F_CLOTH_SHADING": 1,
            "g_tMetalness": "materials/default/default_metal_tga_dbfb4d6e.vtex_c",
        }
    )
    assert cloth is not None
    assert cloth.metalness_texture == ""


def test_extract_visor_params_parses_translucent_visors():
    assert ew.extract_visor_params({"F_TRANSLUCENT": 0}) is None
    st6_yellow = {
        "F_TRANSLUCENT": 1,
        "TextureColor": (0.8, 0.698, 0.0, 1.0),
        "TextureTranslucency": (0.602, 0.602, 0.602, 0.0),
        "g_flOpacityScale": 1.0,
        "TextureRoughness": (0.1255, 0.1255, 0.1255, 1.0),
    }
    visor = ew.extract_visor_params(st6_yellow, "ctm_st6_visor_yellow")
    assert visor is not None
    assert visor.tint_color[0] > visor.tint_color[2]  # yellow/amber tint
    assert 0.03 <= visor.roughness <= 0.18
    assert 0.10 <= visor.base_reflection <= 0.28


def test_classify_lens_islands_selects_filled_discs_and_skips_wire_frames():
    eye_l = (0.032, -0.045, 1.840)
    eye_r = (-0.032, -0.045, 1.840)
    left_front = _make_disc(0.034, -0.085, 1.840, 0.028, 0.022, n_ring=14, flip=False)
    right_front = _make_disc(-0.034, -0.085, 1.840, 0.028, 0.022, n_ring=14, flip=False)
    left_back = _make_disc(0.034, -0.083, 1.840, 0.028, 0.022, n_ring=14, flip=True)
    right_back = _make_disc(-0.034, -0.083, 1.840, 0.028, 0.022, n_ring=14, flip=True)
    left_frame = _make_hollow_ring(0.034, -0.085, 1.840, 0.030, 0.024, n_ring=16)
    right_frame = _make_hollow_ring(-0.034, -0.085, 1.840, 0.030, 0.024, n_ring=16)

    verts, polys, normals = _merge(left_front, right_front, left_back, right_back, left_frame, right_frame)
    result = ew.classify_lens_islands(verts, polys, normals, eye_l, eye_r, agent_key="tm_leet/tm_leet_varianti")
    assert result is not None
    assert result.style == ew.EYEWEAR_STYLE_SUNGLASSES
    # 4 discs * (3 * 14) tris = 168 polys; 0 wire frame polys
    assert len(result.polygon_indices) == 168
    assert max(result.polygon_indices) == 167


def test_classify_lens_islands_captures_unwelded_backfaces_for_spectacles():
    eye_l = (0.032, -0.045, 1.840)
    eye_r = (-0.032, -0.045, 1.840)
    left_front = _make_disc(0.032, -0.086, 1.840, 0.022, 0.018, n_ring=14, flip=False)
    right_front = _make_disc(-0.032, -0.086, 1.840, 0.022, 0.018, n_ring=14, flip=False)
    # Two unwelded single-triangle back-faces sitting 3mm behind left & right lenses
    unwelded_l = ([(0.025, -0.083, 1.835), (0.038, -0.083, 1.835), (0.032, -0.083, 1.846)], [(0, 2, 1)], [(0.0, 0.99, 0.0)])
    unwelded_r = ([(-0.025, -0.083, 1.835), (-0.038, -0.083, 1.835), (-0.032, -0.083, 1.846)], [(0, 1, 2)], [(0.0, 0.99, 0.0)])

    verts, polys, normals = _merge(left_front, right_front, unwelded_l, unwelded_r)
    result = ew.classify_lens_islands(verts, polys, normals, eye_l, eye_r, agent_key="tm_balkan/tm_balkan_varianth")
    assert result is not None
    assert result.style == ew.EYEWEAR_STYLE_SPECTACLES
    assert len(result.polygon_indices) == 84 + 2


def test_classify_lens_islands_rejects_eyelashes_asymmetric_monocle_and_gasmask():
    eye_l = (0.032, -0.045, 1.840)
    eye_r = (-0.032, -0.045, 1.840)
    # Eyelashes: too short in Z (span_z = 0.010 m) and too close in Y (dy = 0.012 m)
    lash_l = _make_disc(0.033, -0.057, 1.845, 0.014, 0.005, n_ring=10)
    lash_r = _make_disc(-0.033, -0.057, 1.845, 0.014, 0.005, n_ring=10)
    assert ew.classify_lens_islands(*_merge(lash_l, lash_r), eye_l, eye_r) is None

    # Asymmetric single monocle: only on -X
    mono = _make_disc(-0.036, -0.085, 1.840, 0.025, 0.020, n_ring=12)
    assert ew.classify_lens_islands(*mono, eye_l, eye_r) is None

    # Huge angled gasmask lenses: span_z = 0.084 m > LENS_MAX_SPAN_Z
    mask_l = _make_disc(0.055, -0.105, 1.850, 0.036, 0.042, n_ring=12)
    mask_r = _make_disc(-0.055, -0.105, 1.850, 0.036, 0.042, n_ring=12)
    assert ew.classify_lens_islands(*_merge(mask_l, mask_r), eye_l, eye_r) is None
