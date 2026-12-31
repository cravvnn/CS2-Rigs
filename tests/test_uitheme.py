"""Pure-Python unit tests for cs2_rigs.core.uitheme (Floating Editorial Noir tokens)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from core import uitheme as ut


@dataclass(frozen=True)
class _R:
    x: float
    y: float
    w: float
    h: float


def test_uitheme_has_zero_blender_or_numpy_imports():
    forbidden = {"bpy", "bmesh", "mathutils", "gpu", "blf", "numpy"}
    tree = ast.parse(Path(ut.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden imports in core.uitheme: {imported & forbidden}"


def test_stage_bg_is_pure_black_invariant():
    assert ut.STAGE_BG == (0.0, 0.0, 0.0, 1.0)
    assert ut.NOIR_COLORS["stage"] == (0.0, 0.0, 0.0, 1.0)


def test_noir_primary_buttons_and_active_pills_are_crisp_white_with_dark_text():
    r, g, b, a = ut.NOIR_COLORS["btn"]
    assert (r, g, b) == ut.NOIR_COLORS["selected"][:3]
    assert r > 0.90 and g > 0.90 and b > 0.90 and a == 1.0
    tr, tg, tb, _ = ut.NOIR_COLORS["btn-text"]
    assert tr < 0.15 and tg < 0.15 and tb < 0.15


def test_hex_rgba_parses_and_validates():
    c = ut.hex_rgba("#ff8000", 0.5)
    assert c[0] == pytest.approx(1.0)
    assert c[1] == pytest.approx(128 / 255.0)
    assert c[2] == pytest.approx(0.0)
    assert c[3] == pytest.approx(0.5)
    with pytest.raises(ValueError):
        ut.hex_rgba("#fff")


def test_noir_palette_overrides_without_mutating_defaults():
    custom = ut.noir_palette(extra=(0.1, 0.2, 0.3, 1.0))
    assert custom["extra"] == (0.1, 0.2, 0.3, 1.0)
    assert "extra" not in ut.NOIR_COLORS


def test_point_in_hull_covers_tight_island_gaps():
    top = _R(100, 600, 800, 44)
    left = _R(100, 180, 500, 410)
    right = _R(610, 180, 290, 410)
    dock = _R(260, 96, 480, 74)
    islands = (top, left, right, dock)

    # Inside the 10px gap between left and right islands -> still inside hull (does not dismiss)
    assert ut.point_in_hull(605, 400, islands)
    # Inside the 10px gap between gallery and dock -> still inside hull
    assert ut.point_in_hull(500, 175, islands)
    # Well outside the floating cluster -> outside hull (dismisses modal)
    assert not ut.point_in_hull(50, 400, islands)
    assert not ut.point_in_hull(500, 40, islands)
    assert not ut.point_in_hull(960, 400, islands)


def test_slider_geometry_and_mouse_roundtrip():
    x, y, w, h = 100.0, 200.0, 260.0, 22.0
    for target in (0.0, 0.25, 0.5, 0.8, 1.0):
        _tx, _cy, _tw, _th, thumb_cx = ut.slider_geometry(x, y, w, h, target, 1.0)
        recovered = ut.slider_value_from_x(x, w, thumb_cx, 1.0)
        assert recovered == pytest.approx(target, abs=1e-6)
    assert ut.slider_value_from_x(x, w, x - 50.0, 1.0) == 0.0
    assert ut.slider_value_from_x(x, w, x + w + 50.0, 1.0) == 1.0
