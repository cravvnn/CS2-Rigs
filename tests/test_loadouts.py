"""Unit tests for cs2_rigs.core.loadouts (Blender-free)."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import loadouts as lo
from core import stickers as sticker_core

ITEMS_GAME = {
    "items_game": {
        "items": {
            "4": {"name": "weapon_glock", "prefab": "weapon_glock_prefab"},
            "7": {"name": "weapon_ak47", "prefab": "weapon_ak47_prefab"},
            "9": {"name": "weapon_awp", "prefab": "weapon_awp_prefab"},
            "16": {"name": "weapon_m4a1", "prefab": "weapon_m4a1_prefab"},
            "23": {"name": "weapon_mp5sd", "prefab": "weapon_mp5sd_prefab"},
            "48": {"name": "weapon_incgrenade", "prefab": "weapon_incgrenade_prefab"},
            "60": {"name": "weapon_m4a1_silencer", "prefab": "weapon_m4a1_silencer_prefab"},
            "507": {"name": "weapon_knife_karambit", "prefab": "melee_unusual"},
            "515": {"name": "weapon_knife_butterfly", "prefab": "melee_unusual"},
            "4725": {"name": "studded_brokenfang_gloves", "prefab": "hands_paintable"},
            "5027": {"name": "studded_bloodhound_gloves", "prefab": "hands_paintable"},
            "5028": {"name": "t_gloves", "prefab": "hands"},
            "5030": {"name": "sporty_gloves", "prefab": "hands_paintable"},
            "5035": {"name": "studded_hydra_gloves", "prefab": "hands_paintable"},
            "999": {"name": "weapon_knifegg", "prefab": "melee"},
        }
    }
}

ITEMS_TEXT = """\
"items_game"
{
    "items"
    {
        "7" { "name" "weapon_ak47" "prefab" "weapon_ak47_prefab" }
        "9" { "name" "weapon_awp" "prefab" "weapon_awp_prefab" }
        "16" { "name" "weapon_m4a1" "prefab" "weapon_m4a1_prefab" }
        "60" { "name" "weapon_m4a1_silencer" "prefab" "weapon_m4a1_silencer_prefab" }
        "507" { "name" "weapon_knife_karambit" "prefab" "melee_unusual" }
        "515" { "name" "weapon_knife_butterfly" "prefab" "melee_unusual" }
        "5030" { "name" "sporty_gloves" "prefab" "hands_paintable" }
        "5035" { "name" "studded_hydra_gloves" "prefab" "hands_paintable" }
    }
}
"""

TABLE = lo.parse_defindexes(ITEMS_GAME)
PAINTS = {639, 10037, 10006}
STICKERS = {37, 76, 97}


def test_defindex_table_maps_weapons_knives_and_gloves():
    assert TABLE.weapon(7).key == "ak47"
    assert TABLE.weapon(9).key == "awp"
    assert TABLE.weapon(16).key == "m4a4"
    assert TABLE.weapon(60).key == "m4a1_silencer"
    assert TABLE.weapon(507).key == "knife_karambit"
    assert TABLE.weapon(515).key == "knife_butterfly"
    assert TABLE.weapon(4).key == "glock18"
    assert TABLE.weapon(23).key == "mp5sd"
    assert TABLE.weapon(48).key == "incendiarygrenade"
    assert TABLE.glove(5030).glove == "sporty_gloves"
    assert TABLE.glove(5035).glove == "studded_hydra_gloves"
    assert TABLE.glove(4725).glove == "studded_brokenfang_gloves"
    assert TABLE.glove(5027).glove == "studded_bloodhound_gloves"
    assert TABLE.glove(5028).glove == "t_gloves"
    assert TABLE.for_weapon("ak47").defindex == 7
    assert TABLE.for_glove("sporty_gloves").defindex == 5030
    assert len(TABLE) == 15


def test_defindex_json_roundtrip():
    rows = lo.defindexes_to_json(TABLE)
    assert lo.defindexes_from_json(rows).by_index[7].key == "ak47"


class Converter:
    def __init__(self, text: str):
        self.text = text
        self.reads = 0

    def read_text(self, package: Path, path: str, work_dir: Path) -> str:
        self.reads += 1
        assert path == "scripts/items/items_game.txt"
        return self.text


class BrokenConverter:
    def read_text(self, package: Path, path: str, work_dir: Path) -> str:
        raise AssertionError("the cache should have been used")


def test_load_or_build_defindexes_caches(tmp_path: Path):
    cache = tmp_path / "defindexes.json"
    converter = Converter(ITEMS_TEXT)
    table = lo.load_or_build_defindexes(converter, Path("pak01_dir.vpk"), cache)
    assert converter.reads == 1
    assert table.weapon(7).key == "ak47"
    assert table.glove(5030).glove == "sporty_gloves"
    assert cache.is_file()
    stored = json.loads(cache.read_text(encoding="utf-8"))
    assert stored["version"] == lo.DEFINDEX_VERSION

    cached = lo.load_or_build_defindexes(BrokenConverter(), Path("pak01_dir.vpk"), cache)
    assert cached.weapon(515).key == "knife_butterfly"


def test_parse_classic_four_fields():
    code = lo.parse_gen_code("!gen 7 639 42 0.15", TABLE)
    assert code.key == "ak47"
    assert code.paint_id == 639
    assert code.seed == 42
    assert code.wear == 0.15
    assert not code.is_glove
    assert code.sticker_count == 0
    assert len(code.stickers) == 5


def test_parse_classic_four_stickers():
    code = lo.parse_gen_code("!gen 7 639 42 0.15 37 0 37 0.1 0 0 37 0.2", TABLE)
    assert [sticker.id for sticker in code.stickers] == [37, 37, 0, 37, 0]
    assert [sticker.wear for sticker in code.stickers] == [0.0, 0.1, 0.0, 0.2, 0.0]
    assert not code.extended
    assert code.sticker_count == 3


def test_parse_classic_five_stickers():
    code = lo.parse_gen_code("!gen 7 639 42 0.15 37 0 37 0 37 0 37 0 76 0.25", TABLE)
    assert [sticker.id for sticker in code.stickers] == [37, 37, 37, 37, 76]
    assert code.stickers[4].wear == 0.25
    assert code.sticker_count == 5


def test_parse_extended_placement():
    code = lo.parse_gen_code(
        "!gen 7 639 42 0.15 "
        "37 0.1 -0.12 -0.33 15 12.5 "
        "76 0 0 0 0 0 "
        "97 0.2 0.05 0.08 -30 20 "
        "0 0 0 0 0 0 "
        "37 0 0.2 -0.2 180 40",
        TABLE,
    )
    assert code.extended
    assert [sticker.id for sticker in code.stickers] == [37, 76, 97, 0, 37]
    assert code.stickers[0].offset == (-0.12, -0.33)
    assert code.stickers[0].rotation == 15
    assert code.stickers[0].scale == 12.5
    assert code.stickers[0].scale_is_shader is True
    assert code.stickers[1].offset is None
    assert code.stickers[2].offset == (0.05, 0.08)
    assert code.stickers[2].rotation == -30


def test_parse_extended_scale_only_keeps_default_offset():
    code = lo.parse_gen_code("!gen 7 639 42 0.15 37 0 0 0 0 12.5", TABLE)
    assert code.extended
    assert code.stickers[0].id == 37
    assert code.stickers[0].offset is None
    assert code.stickers[0].rotation is None
    assert code.stickers[0].scale == 12.5


def test_parse_glove_gengl_and_gen():
    code = lo.parse_gen_code("!gengl 5030 10037 42 0.15", TABLE, paints=PAINTS)
    assert code.is_glove
    assert code.glove == "sporty_gloves"
    assert code.paint_id == 10037
    assert code.sticker_count == 0

    glove_from_gen = lo.parse_gen_code("!gen 4725 10006 7 0.2", TABLE)
    assert glove_from_gen.is_glove
    assert glove_from_gen.glove == "studded_brokenfang_gloves"


def test_parse_aliases_and_bare_numbers():
    for text in ("!g 7 639 42 0.15", "!s 7 639 42 0.15", "7 639 42 0.15", "  '!gen 7 639 42 0.15'  "):
        code = lo.parse_gen_code(text, TABLE)
        assert code.key == "ak47" and code.seed == 42
    assert lo.parse_gen_code("!gl 5030 10037 42 0.15", TABLE).is_glove


def test_parse_with_known_paints_and_stickers():
    code = lo.parse_gen_code("!gen 7 639 42 0.15 37 0 76 0 0 0 0 0", TABLE, paints=PAINTS, stickers=STICKERS)
    assert code.paint_id == 639
    assert code.stickers[0].id == 37
    stock = lo.parse_gen_code("!gen 7 0 42 0.15", TABLE, paints=PAINTS, stickers=STICKERS)
    assert stock.paint_id == 0
    glove_stock = lo.parse_gen_code("!gengl 5030 0 0 0", TABLE, paints=PAINTS)
    assert glove_stock.is_glove and glove_stock.paint_id == 0


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "!foo 7 639 42 0.15",
        "!gen 7 639 42",
        "!gen 7 639 42 0.15 1 2 3",
        "!gen 7 639 42 0.15 37 0 37 0 37 0 37 0 37 0 37 0 37 0",
        "!gen 9999 639 42 0.15",
        "!gengl 7 639 42 0.15",
        "!gengl 5030 10037 42 0.15 37 0",
        "!gen 7 639 1001 0.15",
        "!gen 7 639 -1 0.15",
        "!gen 7 639 42 1.5",
        "!gen 7 639 42 -0.1",
        "!gen 7 639 42 abc",
        "!gen 7 639 42.5 0.15",
        "!gen 7 639 42 0.15 37 1.5",
        "!gen 7 639 42 0.15 37 0 0 0 0 200",
        "!gen 7 639 42 0.15 37 0 -2 0 0 10",
    ],
)
def test_parse_errors(text: str):
    with pytest.raises(lo.LoadoutError):
        lo.parse_gen_code(text, TABLE)


def test_parse_errors_are_helpful():
    with pytest.raises(lo.LoadoutError, match="Unknown item defindex 9999"):
        lo.parse_gen_code("!gen 9999 639 42 0.15", TABLE)
    with pytest.raises(lo.LoadoutError, match="Unknown sticker id 12345"):
        lo.parse_gen_code("!gen 7 639 42 0.15 12345 0 0 0 0 0 0 0", TABLE, stickers=STICKERS)
    with pytest.raises(lo.LoadoutError, match="Unknown paint kit id 123"):
        lo.parse_gen_code("!gen 7 123 42 0.15", TABLE, paints=PAINTS)
    with pytest.raises(lo.LoadoutError, match="Glove codes do not carry stickers"):
        lo.parse_gen_code("!gen 5030 10037 42 0.15 37 0", TABLE)
    with pytest.raises(lo.LoadoutError, match="sticker pairs"):
        lo.parse_gen_code("!gen 7 639 42 0.15 1 2 3", TABLE)
    with pytest.raises(lo.LoadoutError, match="!gengl takes a glove defindex"):
        lo.parse_gen_code("!gengl 7 639 42 0.15", TABLE)


def test_roundtrip_classic():
    text = "!gen 7 639 42 0.15 37 0 37 0.1 0 0 76 0.2"
    code = lo.parse_gen_code(text, TABLE, paints=PAINTS, stickers=STICKERS)
    again = lo.parse_gen_code(lo.encode_gen_code(code), TABLE, paints=PAINTS, stickers=STICKERS)
    assert again == code
    assert lo.encode_gen_code(code) == text


def test_roundtrip_five_stickers():
    text = "!gen 7 639 42 0.15 37 0 37 0 37 0 37 0 76 0.25"
    code = lo.parse_gen_code(text, TABLE, stickers=STICKERS)
    assert lo.encode_gen_code(code) == text


def test_roundtrip_extended():
    text = (
        "!gen 7 639 42 0.15 "
        "37 0.1 -0.12 -0.33 15 12.5 "
        "76 0 0 0 0 0 "
        "97 0.2 0.05 0.08 -30 20 "
        "0 0 0 0 0 0 "
        "37 0 0.2 -0.2 180 40"
    )
    code = lo.parse_gen_code(text, TABLE, paints=PAINTS, stickers=STICKERS)
    encoded = lo.encode_gen_code(code)
    assert encoded == text
    assert lo.parse_gen_code(encoded, TABLE) == code


def test_roundtrip_glove():
    for text in ("!gengl 5030 10037 42 0.15", "!gen 4725 10006 7 0.2"):
        code = lo.parse_gen_code(text, TABLE)
        assert lo.encode_gen_code(code) == text
        assert lo.parse_gen_code(lo.encode_gen_code(code), TABLE) == code


def test_format_number():
    assert lo.format_number(0.15) == "0.15"
    assert lo.format_number(42) == "42"
    assert lo.format_number(-0.125) == "-0.125"
    assert lo.format_number(0.0) == "0"
    assert lo.format_number(1.0) == "1"


# --- G2 (skinweb) codes ------------------------------------------------------

G2_SIMPLE = "G2:MACQFYAAAAAAAAAAAAAAAAAAAAAAAAA0CA"
G2_AK_REDLINE = (
    "G2:MABwEayddXgAAAAACAAMAAAAAAAAnEAhAAEAAAAAAAAnEAhAAAAAAAAAAAnEAhAAIAAAAAAAAnEAAAAAAB9U"
)
G2_AK_REDLINE_URL = (
    "https://skinweb.io/inspect?code=G2%3A"
    "MABwEayddXgAAAAACAAMAAAAAAAAnEAhAAEAAAAAAAAnEAhAAAAAAAAAAAAnEAhAAIAAAAAAAAAnEAAAAAAB9U"
)
G2_RICH = "G2:MABwJ_ComZoApyAkhJAEqAP-I_rYF3C7gAAAAAAAABMGoAAAAAAAATiAAFACaAMgBkAJZAAiZ6JA6Lc"
G2_SKINWEB_URL = (
    "https://skinweb.io/inspect?code=G2%3A"
    "MAEAVJCQR6QAAAABuaAEAAAAAAAAAnEBuaAAABAADAAAnEBuaAIABAABAAAnEBuaAP_oP_rAAAnEBuaAH_vgB2EionEABKAAA98wKkOgEAA-gAACKsg"
)
CS2INSPECTS_GENS_CUSTOM = (
    "!gens 16 1353 36 0.07 "
    "0 3533 0 15 0.05 -0.08 "
    "1 3533 0.01 0 0 0 "
    "2 3533 0 0 0 0 "
    "3 3533 0 0 0 0 "
    "4 3533 0 45 0.12 0.34 "
    "0 0 37 1.5 2.5 3.5 3533"
)
CS2INSPECTS_GENCODE2 = (
    "!gens 16 1353 36 0.07 "
    "1 3533 0 0 0 0 "
    "0 3533 0 0 0.004 0.003 "
    "2 3533 0 0 0.004 0.001 "
    "3 3533 0 0 -0.096 -0.021 "
    "1 3533 0 46.5 -0.066 0.118 "
    "0 0 37 15.859 0.676 14.849 0"
)
CS2INSPECTS_G_CLASSIC = "!g 2036003225 1353 36 0.07 3533 0 3533 0.01 3533 0 3533 0 3533 0 37 3533"

CS2INSPECTS_PAINTS = {
    282: SimpleNamespace(id=282, weapons=("weapon_ak47",)),
    639: SimpleNamespace(id=639, weapons=("weapon_ak47",)),
    1353: SimpleNamespace(id=1353, weapons=("weapon_m4a1",)),
    10037: SimpleNamespace(id=10037, weapons=("sporty_gloves",)),
}
CS2INSPECTS_STICKERS = {37, 64, 76, 1056, 3533}


def test_parse_g2_simple():
    for text in (G2_SIMPLE, "!g " + G2_SIMPLE, "!gen " + G2_SIMPLE):
        code = lo.parse_gen_code(text, TABLE)
        assert code.defindex == 9
        assert code.key == "awp"
        assert code.paint_id == 344
        assert code.seed == 0
        assert code.wear == 0.0
        assert code.sticker_count == 0


def test_parse_g2_ak_redline_stickers_and_slots():
    code = lo.parse_gen_code(G2_AK_REDLINE, TABLE)
    assert code.defindex == 7
    assert code.key == "ak47"
    assert code.paint_id == 282
    assert code.seed == 807
    assert code.wear == pytest.approx(0.36472114, abs=1e-7)
    assert [sticker.id for sticker in code.stickers] == [1056, 1056, 1056, 64, 0]
    assert code.sticker_count == 4
    for sticker in code.stickers[:4]:
        assert sticker.wear == 0.0
        assert sticker.offset is None
        assert sticker.rotation is None
        assert sticker.scale is None


def test_parse_g2_url_and_repeated_character_repair():
    valid = lo.parse_gen_code(G2_AK_REDLINE, TABLE)
    assert lo.parse_gen_code(G2_AK_REDLINE_URL, TABLE) == valid
    # The code pasted from the browser carried two extra A characters; the checksum repair recovers it.
    assert lo.parse_gen_code(G2_AK_REDLINE_URL, TABLE) == lo.parse_gen_code(
        "https://skinweb.io/inspect?code=G2%3A"
        "MABwEayddXgAAAAACAAMAAAAAAAAnEAhAAEAAAAAAAAnEAhAAAAAAAAAAAnEAhAAIAAAAAAAAnEAAAAAAB9U",
        TABLE,
    )
    assert lo.parse_gen_code(
        "https://skinweb.io/inspect?code=G2%3A"
        "MABwEayddXgAAAAACAAMAAAAAAAAnEAhAAEAAAAAAAAnEAhAAAAAAAAAAAAnEAhAAIAAAAAAAAAnEAAAAAAB9U",
        TABLE,
    ) == valid


def test_parse_g2_placement_name_tag_and_keychain():
    code = lo.parse_gen_code(G2_RICH, TABLE, paints=PAINTS | {282}, stickers=STICKERS | {1056})
    assert code.defindex == 7
    assert code.paint_id == 639
    assert code.seed == 42
    assert code.wear == pytest.approx(0.15, abs=1e-4)
    assert code.stickers[0].id == 37
    assert code.stickers[0].wear == pytest.approx(0.251, abs=0.002)
    assert code.stickers[0].offset == pytest.approx((-0.12, -0.33))
    assert code.stickers[0].rotation == pytest.approx(15.0)
    assert code.stickers[0].scale == pytest.approx(1.2)
    assert code.stickers[4].id == 76
    assert code.stickers[4].wear == pytest.approx(0.102, abs=0.002)
    assert code.stickers[4].offset is None
    assert code.stickers[4].scale is None
    assert code.stickers[0].scale == pytest.approx(1.2)
    assert code.stickers[0].scale_is_shader is False
    assert code.charm == lo.GenCharm(id=5, pattern=77, offset=(0.1, 0.2, 0.3), scale=1.1)
    assert code.stattrak == 1337
    assert code.nametag == "HI"


def test_parse_g2_rejects_bad_checksum():
    bad = G2_SIMPLE[:-3] + "AAA"
    with pytest.raises(lo.LoadoutError, match="checksum|damaged"):
        lo.parse_gen_code(bad, TABLE)
    with pytest.raises(lo.LoadoutError, match="incomplete"):
        lo.parse_gen_code("G2:", TABLE)


def test_parse_skinweb_craft_keeps_all_five_stickers_and_slab_position():
    code = lo.parse_gen_code(
        G2_SKINWEB_URL,
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert code.defindex == 16 and code.key == "m4a4"
    assert code.paint_id == 1353 and code.seed == 36
    assert code.wear == pytest.approx(0.0699626, abs=1e-6)
    assert [sticker.id for sticker in code.stickers] == [3533] * 5
    assert code.sticker_count == 5
    # G2 encodes the preset anchor in each sticker's slot field; the free fifth
    # sticker shares slot 1's anchor and must move to the spare slot instead of
    # overwriting the sticker already there.
    assert [sticker.anchor for sticker in code.stickers] == [0, 1, 2, 3, 1]
    assert code.stickers[0].offset == pytest.approx((0.004, 0.003))
    assert code.stickers[1].offset is None
    assert code.stickers[2].offset == pytest.approx((0.004, 0.001))
    assert code.stickers[3].offset == pytest.approx((-0.096, -0.021))
    assert code.stickers[4].offset == pytest.approx((-0.066, 0.118))
    assert code.stickers[4].rotation == pytest.approx(46.5)
    assert code.charm is not None
    assert code.charm.id == 37 and code.charm.pattern == 0 and code.charm.wrapped_sticker == 0
    assert code.charm.offset == pytest.approx((15.859, 0.676, 14.849))
    assert code.charm.scale == pytest.approx(1.0)


def test_inspect_and_cs2inspects_gens_place_the_fifth_sticker_on_its_anchor():
    defaults = m4a4_defaults()
    placement = sticker_core.resolve_sticker_placement(
        defaults,
        4,
        offset=(-0.066, 0.118),
        rotation_deg=46.5,
        anchor=1,
    )
    assert placement.anchor == 1
    assert placement.offset == pytest.approx((0.028 - 0.066, -0.389 + 0.118))
    assert placement.rotation_turns == pytest.approx(46.5 / 360.0)
    for text in (G2_SKINWEB_URL, CS2INSPECTS_GENCODE2):
        code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
        assert code.sticker_count == 5
        assert code.stickers[4].anchor == 1
        assert code.stickers[4].offset == pytest.approx((-0.066, 0.118))
        assert code.stickers[4].rotation == pytest.approx(46.5)
        assert code.charm.offset == pytest.approx((15.859, 0.676, 14.849))


def test_parse_cs2inspects_gens_custom_offsets_and_slab_sticker():
    code = lo.parse_gen_code(
        CS2INSPECTS_GENS_CUSTOM,
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert code.defindex == 16 and code.paint_id == 1353
    assert [sticker.id for sticker in code.stickers] == [3533] * 5
    assert code.stickers[0].offset == pytest.approx((0.05, -0.08))
    assert code.stickers[0].rotation == pytest.approx(15.0)
    assert code.stickers[0].anchor == 0
    assert code.stickers[1].offset is None and code.stickers[1].wear == pytest.approx(0.01)
    assert code.stickers[4].offset == pytest.approx((0.12, 0.34))
    assert code.stickers[4].rotation == pytest.approx(45.0)
    assert code.stickers[4].anchor == 4
    assert code.charm is not None and code.charm.id == 37
    assert code.charm.offset == pytest.approx((1.5, 2.5, 3.5))
    assert code.charm.pattern == 3533
    assert code.charm.wrapped_sticker == 3533


def test_parse_cs2inspects_classic_g_infers_m4a4_and_slab_sticker():
    code = lo.parse_gen_code(
        CS2INSPECTS_G_CLASSIC,
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert code.defindex == 16 and code.key == "m4a4"
    assert code.paint_id == 1353 and code.seed == 36
    assert [sticker.id for sticker in code.stickers] == [3533] * 5
    assert all(sticker.offset is None for sticker in code.stickers)
    assert code.charm is not None and code.charm.id == 37
    assert code.charm.wrapped_sticker == 3533


def test_parse_gens_sticker_slab_trailing_wrapped_sticker_and_nametag():
    # Trailing token 37 is wrapped_sticker when charm_id == 37 and pattern == 0.
    text = (
        "!gens 16 1353 36 0.07 "
        "0 3533 0 0 0 0 "
        "1 0 0 0 0 0 "
        "2 0 0 0 0 0 "
        "3 0 0 0 0 0 "
        "4 0 0 0 0 0 "
        "0 0 37 15.859 0.676 14.849 0 3533 MY SLAB"
    )
    code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code.charm is not None
    assert code.charm.id == 37
    assert code.charm.pattern == 0
    assert code.charm.wrapped_sticker == 3533
    assert code.nametag == "MY SLAB"

    # Unknown integer token stays as nametag when stickers catalogue is given.
    unknown_num = text.replace(" 3533 MY SLAB", " 999999")
    code2 = lo.parse_gen_code(unknown_num, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code2.charm is not None and code2.charm.wrapped_sticker == 0
    assert code2.nametag == "999999"

    # Works without a nametag and without stickers catalogue too.
    no_tag = text.replace(" MY SLAB", "")
    code3 = lo.parse_gen_code(no_tag, TABLE)
    assert code3.charm is not None and code3.charm.wrapped_sticker == 3533
    assert code3.nametag is None


def test_parse_numeric_13_trailing_tokens_for_sticker_slab():
    text = "!gen 16 1353 36 0.07 3533 0 0 0 0 0 0 0 0 0 37 0 3533"
    code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code.key == "m4a4"
    assert code.charm is not None
    assert code.charm.id == 37
    assert code.charm.pattern == 0
    assert code.charm.wrapped_sticker == 3533

    # Non-slab charm with 13 trailing tokens is rejected.
    with pytest.raises(lo.LoadoutError):
        lo.parse_gen_code("!gen 16 1353 36 0.07 3533 0 0 0 0 0 0 0 0 0 5 0 3533", TABLE)


def test_cs2inspects_response_lookup_helpers():
    from core import cs2inspects as cs2i

    assert cs2i.looks_like_lookup(CS2INSPECTS_G_CLASSIC)
    assert not cs2i.looks_like_lookup(CS2INSPECTS_GENS_CUSTOM)
    assert not cs2i.looks_like_lookup(G2_SKINWEB_URL)
    found = cs2i._find_gens_code({"comboParts": [{"gencode2": CS2INSPECTS_GENCODE2}]})
    assert found == CS2INSPECTS_GENCODE2
    assert cs2i._find_gens_code({"genCode": "!gen 16 1353 36 0.07"}) == ""


# --- cs2inspects numeric codes -----------------------------------------------


def test_parse_cs2inspects_g_with_code_id_and_charm_pair():
    text = "!g 2035946508 282 807 0.36472114 64 0 1056 0.1 1056 0 1056 0 0 0 1355 42"
    code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code.defindex == 7
    assert code.key == "ak47"
    assert code.paint_id == 282
    assert code.seed == 807
    assert code.wear == pytest.approx(0.36472114)
    assert [sticker.id for sticker in code.stickers] == [64, 1056, 1056, 1056, 0]
    assert [sticker.wear for sticker in code.stickers] == [0.0, 0.1, 0.0, 0.0, 0.0]
    # A real defindex works the same even without the paint kit catalogue.
    plain = lo.parse_gen_code("!g 7 639 42 0.15 37 0 37 0 37 0 37 0 76 0.25 0 0", TABLE)
    assert [sticker.id for sticker in plain.stickers] == [37, 37, 37, 37, 76]
    # The classic cs2inspects !g keychain pair becomes a parsed charm.
    assert code.charm == lo.GenCharm(id=1355, pattern=42)
    assert plain.charm is None


def test_parse_cs2inspects_g_without_paint_catalogue_explains_code_id():
    text = "!g 2035946508 282 807 0.36472114 64 0 1056 0.1 1056 0 1056 0 0 0 1355 42"
    with pytest.raises(lo.LoadoutError, match="Unknown item defindex 2035946508"):
        lo.parse_gen_code(text, TABLE)


def test_parse_cs2inspects_glove_with_trailing_charm_pair():
    for text in (
        "!gengl 5030 10037 807 0.36472114 0 0 0 0 0 0 0 0 0 0 0 0",
        "!gengl 5030 10037 807 0.36472114 " + " ".join(["0"] * 37),
        "!g 2035946516 10037 807 0.36472114 " + " ".join(["0"] * 12),
    ):
        code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS)
        assert code.is_glove and code.glove == "sporty_gloves"
        assert code.defindex == 5030
        assert code.paint_id == 10037
        assert code.seed == 807
        assert code.wear == pytest.approx(0.36472114)
        assert code.sticker_count == 0


def test_parse_cs2inspects_gens_full_record():
    # 5 sticker records then StatTrak flag/kills, keychain id/x/y/z/pattern and the name tag.
    text = (
        "!gens 7 282 807 0.36472114 "
        "3 64 0.25 15.5 -0.1 0.2 "
        "1 1056 0.1 0 0 0 "
        "0 0 0 0 0 0 "
        "0 0 0 0 0 0 "
        "2 76 0 0 0 0 "
        "1 1337 1355 1.5 2.5 3.5 42 HELLO"
    )
    code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code.defindex == 7
    assert code.paint_id == 282
    assert code.seed == 807
    assert code.stickers[3].id == 64
    assert code.stickers[3].wear == pytest.approx(0.25)
    assert code.stickers[3].offset == pytest.approx((-0.1, 0.2))
    assert code.stickers[3].rotation == pytest.approx(15.5)
    assert code.stickers[1].id == 1056
    assert code.stickers[1].wear == pytest.approx(0.1)
    assert code.stickers[2].id == 76
    assert code.stickers[0].id == 0 and code.stickers[4].id == 0
    assert code.sticker_count == 3
    assert code.charm == lo.GenCharm(id=1355, pattern=42, offset=(1.5, 2.5, 3.5))
    assert code.stattrak == 1337
    assert code.nametag == "HELLO"


def test_parse_cs2inspects_gens_plain():
    text = (
        "!gens 9 344 0 0.0 "
        + " ".join(["0"] * (5 * 6 + 2 + 5))
    )
    code = lo.parse_gen_code(text, TABLE)
    assert code.defindex == 9 and code.key == "awp"
    assert code.paint_id == 344 and code.sticker_count == 0


# --- inspect links and protobuf hex -----------------------------------------

INSPECT_PLAIN = "001807209A02280138BBF9EAF50340A7069B8C8F0B"
INSPECT_STICKERS = (
    "001807209A02280138BBF9EAF50340A706"
    "6218080310401D000000002D000078413DCDCCCCBD45CDCC4C3E"
    "6219080110A0081DCDCCCC3D2D000000003D000000004500000000"
    "6219080010A0081D000000002D000000003D000000004500000000"
    "6219080210A0081D000000002D000000003D000000004500000000"
    "A2011A080010CB0A3D0000000045000000004D00000000502A58006000FC890064"
)


def test_parse_inspect_plain_hex_and_steam_links():
    expected = (7, 282, 807, 0.36472114)
    texts = (
        INSPECT_PLAIN,
        "csgo_econ_action_preview " + INSPECT_PLAIN,
        "steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20" + INSPECT_PLAIN,
        "steam://run/730//+csgo_econ_action_preview%20" + INSPECT_PLAIN,
        "!i steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20" + INSPECT_PLAIN,
        "!i " + INSPECT_PLAIN,
        "S" + INSPECT_PLAIN,
        "!i csgo_econ_action_preview S" + INSPECT_PLAIN,
        "csgo_econ_action_preview " + INSPECT_PLAIN.lower(),
    )
    for text in texts:
        code = lo.parse_gen_code(text, TABLE)
        assert (code.defindex, code.paint_id, code.seed) == expected[:3]
        assert code.key == "ak47"
        assert code.wear == pytest.approx(expected[3], abs=1e-6)
        assert code.sticker_count == 0


def test_parse_inspect_stickers_and_keychain():
    code = lo.parse_gen_code("!i " + INSPECT_STICKERS, TABLE)
    assert code.defindex == 7 and code.paint_id == 282 and code.seed == 807
    assert code.wear == pytest.approx(0.36472114, abs=1e-6)
    assert [sticker.id for sticker in code.stickers] == [1056, 1056, 1056, 64, 0]
    assert code.stickers[1].wear == pytest.approx(0.1, abs=1e-4)
    assert code.stickers[3].offset == pytest.approx((-0.1, 0.2), abs=1e-5)
    assert code.stickers[3].rotation == pytest.approx(15.5)
    assert code.stickers[3].scale is None
    assert code.charm == lo.GenCharm(id=1355, pattern=42)


def test_parse_inspect_masked_hex():
    raw = bytes.fromhex(INSPECT_PLAIN)
    for mask in (0x5A, 0x92, 0xFF):
        masked = bytes([mask]) + bytes(raw[index] ^ mask for index in range(1, len(raw)))
        code = lo.parse_gen_code(masked.hex().upper(), TABLE)
        assert code.defindex == 7 and code.paint_id == 282 and code.seed == 807
        assert code.wear == pytest.approx(0.36472114, abs=1e-6)
    # A real CS2 item certificate (knife, masked) from the community documentation.
    table = lo.parse_defindexes(
        {"items_game": {"items": {"508": {"name": "weapon_knife_butterfly", "prefab": "melee_unusual"}}}}
    )
    forum = "92826859045B28938A6E91B20991BA94A291AA016F546091D24895FAE5E29A90E5B003"
    code = lo.parse_gen_code(forum, table)
    assert code.key == "knife_butterfly"
    assert code.paint_id == 411
    assert code.seed == 986
    assert code.wear == pytest.approx(0.20482854545116425)


def test_parse_inspect_errors():
    with pytest.raises(lo.LoadoutError, match="S\\.\\.\\.A\\.\\.\\.D"):
        lo.parse_gen_code(
            "steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20S76561198084749846A20948775051D1234567890",
            TABLE,
        )
    with pytest.raises(lo.LoadoutError, match="!i"):
        lo.parse_gen_code("!i not an inspect link", TABLE)
    with pytest.raises(lo.LoadoutError, match="too short|could not be read"):
        lo.parse_gen_code("!i 00DEADBEEF", TABLE)
    with pytest.raises(lo.LoadoutError, match="could not be read"):
        lo.parse_gen_code("!i 000102030405060708090A0B0C0D0E0F1011121314", TABLE)


def sample_preset(name: str = "Bloodsport Crowns") -> lo.LoadoutPreset:
    return lo.LoadoutPreset(
        name=name,
        agent="ctm_sas/ctm_sas",
        weapon="ak47",
        finish="gs_ak47_bloodsport",
        wear=0.15,
        seed=42,
        glove_kit="sporty_purple",
        glove_wear=0.2,
        glove_seed=7,
        stickers=(
            lo.PresetSticker(kit="std_crown_foil", wear=0.1, offset=(-0.12, -0.33), scale=12.5, rotation=15.0),
            None,
            lo.PresetSticker(kit="kat2014_ibuypower_holo", wear=0.0, offset=None, scale=None, rotation=None),
            None,
            lo.PresetSticker(kit="std_crown_foil", wear=0.3, offset=(0.2, -0.2), scale=20.0, rotation=-30.0),
        ),
    )


def test_preset_roundtrip_all_five_slots(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    preset = sample_preset()
    store.save(preset)
    loaded = store.get("Bloodsport Crowns")
    assert loaded == preset
    assert len(loaded.stickers) == 5
    assert loaded.stickers[0].offset == (-0.12, -0.33)
    assert loaded.stickers[0].scale == 12.5
    assert loaded.stickers[0].rotation == 15.0
    assert loaded.stickers[2].kit == "kat2014_ibuypower_holo"
    assert loaded.stickers[1] is None and loaded.stickers[3] is None


def test_preset_crud(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    assert store.names() == []
    assert store.get("missing") is None
    assert not store.delete("missing")

    store.save(sample_preset("One"))
    store.save(sample_preset("Two"))
    assert store.names() == ["One", "Two"]
    assert store.delete("One")
    assert store.names() == ["Two"]

    store.save(sample_preset("Two"))
    assert store.get("Two").wear == 0.15

    data = json.loads((tmp_path / "presets.json").read_text(encoding="utf-8"))
    assert data["version"] == lo.PRESET_VERSION
    assert len(data["presets"]["Two"]["stickers"]) == 5
    assert data["presets"]["Two"]["gloves"] == {"kit": "sporty_purple", "wear": 0.2, "seed": 7}


def test_preset_file_is_lf_and_has_no_bom(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    store.save(sample_preset())
    raw = (tmp_path / "presets.json").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw


def test_preset_store_survives_bad_json(tmp_path: Path):
    path = tmp_path / "presets.json"
    path.write_text("{not json", encoding="utf-8")
    store = lo.PresetStore(path)
    assert store.names() == []
    store.save(sample_preset())
    assert store.names() == ["Bloodsport Crowns"]


def test_preset_validation(tmp_path: Path):
    with pytest.raises(lo.LoadoutError, match="needs a name"):
        lo.LoadoutPreset(name="  ")
    with pytest.raises(lo.LoadoutError, match="reserved"):
        lo.LoadoutPreset(name="none")
    with pytest.raises(lo.LoadoutError, match="line breaks"):
        lo.LoadoutPreset(name="bad\nname")
    with pytest.raises(lo.LoadoutError, match="wear must be between"):
        lo.LoadoutPreset(name="Bad", wear=1.5)
    with pytest.raises(lo.LoadoutError, match="glove wear must be between"):
        lo.LoadoutPreset(name="Bad", glove_wear=-0.1)

    preset = lo.LoadoutPreset(name=" Few slots ", stickers=(lo.PresetSticker(kit="std_crown_foil"),))
    assert preset.name == "Few slots"
    assert len(preset.stickers) == 5


def test_default_presets_path(tmp_path: Path):
    assert lo.default_presets_path(tmp_path) == tmp_path / "presets.json"


def test_default_presets_path_uses_localappdata(monkeypatch, tmp_path: Path):
    if sys.platform != "win32":
        pytest.skip("LOCALAPPDATA is Windows-only")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert lo.default_presets_path() == tmp_path / "cs2-rigs" / "presets.json"


def complete_preset(name: str = "Full Phantom") -> lo.LoadoutPreset:
    return lo.LoadoutPreset(
        name=name,
        agent="ctm_fbi/ctm_fbi_variantf",
        weapon="ak47",
        finish="gs_ak47_bloodsport",
        wear=0.15,
        seed=42,
        glove_kit="sporty_purple",
        glove_wear=0.2,
        glove_seed=7,
        stickers=(
            lo.PresetSticker(kit="std_crown_foil", wear=0.1, offset=(-0.12, -0.33), scale=12.5, rotation=15.0),
            None,
            None,
            None,
            None,
        ),
        charm=lo.PresetCharm(name="kc_missinglink_banana", offset=(0.5, -0.25, 1.75), scale=1.35),
        stattrak=1337,
        nametag="PHANTOM",
        holstered=(lo.PresetHolstered(key="awp", slot="primary"),),
        patches=(
            lo.PresetPatch(slot=0, name="patch_banana", material="characters/models/ctm_fbi/materials/ctm_fbi_v2_body_variantf.vmat"),
        ),
    )


def test_preset_roundtrip_complete_loadout(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    preset = complete_preset()
    store.save(preset)
    loaded = store.get("Full Phantom")
    assert loaded == preset
    assert loaded.charm == lo.PresetCharm(name="kc_missinglink_banana", offset=(0.5, -0.25, 1.75), scale=1.35)
    assert loaded.stattrak == 1337
    assert loaded.nametag == "PHANTOM"
    assert loaded.holstered == (lo.PresetHolstered(key="awp", slot="primary"),)
    assert loaded.patches == preset.patches


def test_preset_writes_the_complete_loadout_keys(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    store.save(complete_preset())
    data = json.loads((tmp_path / "presets.json").read_text(encoding="utf-8"))["presets"]["Full Phantom"]
    assert data["charm"] == {"name": "kc_missinglink_banana", "offset": [0.5, -0.25, 1.75], "scale": 1.35}
    assert data["stattrak"] == 1337
    assert data["nametag"] == "PHANTOM"
    assert data["holstered"] == [{"key": "awp", "slot": "primary"}]
    assert data["patches"] == [
        {
            "slot": 0,
            "name": "patch_banana",
            "material": "characters/models/ctm_fbi/materials/ctm_fbi_v2_body_variantf.vmat",
        }
    ]
    # The 0.5.0 keys are untouched, so an older build reads the file the same way.
    assert data["stickers"][0]["kit"] == "std_crown_foil"
    assert data["gloves"] == {"kit": "sporty_purple", "wear": 0.2, "seed": 7}


def test_preset_reads_a_v050_file_without_new_fields(tmp_path: Path):
    path = tmp_path / "presets.json"
    old = {
        "version": 1,
        "presets": {
            "Old Bloodsport": {
                "agent": "ctm_sas/ctm_sas",
                "weapon": "ak47",
                "finish": "gs_ak47_bloodsport",
                "wear": 0.15,
                "seed": 42,
                "gloves": {"kit": "sporty_purple", "wear": 0.2, "seed": 7},
                "stickers": [
                    {"kit": "std_crown_foil", "wear": 0.1, "offset": [-0.12, -0.33], "scale": 12.5, "rotation": 15.0},
                    None,
                    None,
                    None,
                    None,
                ],
            }
        },
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    preset = lo.PresetStore(path).get("Old Bloodsport")
    assert preset is not None
    assert preset.weapon == "ak47" and preset.wear == 0.15
    assert preset.charm is None and preset.stattrak is None and preset.nametag is None
    assert preset.holstered == () and preset.patches == ()


def test_preset_from_dict_tolerates_bad_complete_fields():
    preset = lo.LoadoutPreset.from_dict(
        "Bad rows",
        {
            "charm": "not a dict",
            "stattrak": "many",
            "nametag": 123,
            "holstered": [{"key": ""}, {"slot": "primary"}, {"key": "awp", "slot": "primary"}],
            "patches": [
                {"name": "patch_banana", "slot": "zero"},
                {"name": "patch_banana", "slot": 9},
                {"name": "", "slot": 0},
                {"name": "patch_boss", "slot": 1},
            ],
        },
    )
    assert preset.charm is None
    assert preset.stattrak is None
    assert preset.nametag == "123"
    assert preset.holstered == (lo.PresetHolstered(key="awp", slot="primary"),)
    assert preset.patches == (lo.PresetPatch(slot=1, name="patch_boss"),)


def test_preset_clamps_complete_fields():
    preset = lo.LoadoutPreset(
        name="Loud",
        stattrak=10_000_000,
        nametag="a name tag longer than twenty characters",
        holstered=(lo.PresetHolstered(key="awp", slot="back"),),
        patches=(
            lo.PresetPatch(slot=-1, name="patch_banana"),
            lo.PresetPatch(slot=3, name="patch_banana"),
            lo.PresetPatch(slot=0, name=""),
            lo.PresetPatch(slot=2, name="patch_boss"),
        ),
    )
    assert preset.stattrak == lo.MAX_KILLS
    assert preset.nametag == "a name tag longer th"
    assert preset.holstered == ()
    assert preset.patches == (lo.PresetPatch(slot=2, name="patch_boss"),)


def test_charm_and_patch_helpers_ignore_partial_rows():
    assert lo.PresetCharm.from_dict({"name": "kc", "offset": [1, 2]}) == lo.PresetCharm(name="kc")
    assert lo.PresetPatch.from_dict({"slot": "1", "name": "patch_boss"}) == lo.PresetPatch(slot=1, name="patch_boss")


def test_preset_clamps_charm_placement():
    preset = lo.LoadoutPreset(
        name="Loud charm",
        charm=lo.PresetCharm(name="kc", offset=(999.0, -999.0, 2.0), scale=99.0),
    )
    assert preset.charm == lo.PresetCharm(name="kc", offset=(200.0, -200.0, 2.0), scale=5.0)
    assert lo.PresetCharm.from_dict({"name": "kc", "offset": [1, 2, 3], "scale": "x"}) == lo.PresetCharm(
        name="kc", offset=(1.0, 2.0, 3.0), scale=1.0
    )


# --- sticker placement anchors and deltas ------------------------------------


def m4a4_defaults():
    values = {}
    for index, (offset, scale) in enumerate(
        (
            ((0.096, -0.382), 14.05),
            ((0.028, -0.389), 14.05),
            ((-0.04, -0.354), 14.05),
            ((0.287, -0.381), 16.0),
        )
    ):
        values[f"g_vSticker{index}Offset"] = [offset[0], offset[1], 0.0, 0.0]
        values[f"g_vSticker{index}Scale"] = [scale, scale, 0.0, 0.0]
        values[f"g_flSticker{index}Rotation"] = 0.0
    values["g_vSticker4Offset"] = [0.0, 0.0, 0.0, 0.0]
    values["g_vSticker4Scale"] = [0.0, 0.0, 0.0, 0.0]
    values["g_flSticker4Rotation"] = 0.0
    return sticker_core.parse_body_vmat_slots(values)


def test_fifth_sticker_anchors_on_first_slot_and_adds_custom_deltas():
    defaults = m4a4_defaults()
    assert sticker_core.anchor_slot(defaults, 4) == 0
    placement = sticker_core.resolve_sticker_placement(
        defaults,
        4,
        offset=(0.05, -0.02),
        scale=1.25,
        rotation_deg=15.0,
    )
    assert placement.anchor == 0
    assert placement.offset == pytest.approx((0.146, -0.402))
    assert placement.scale == pytest.approx(14.05 / 1.25)
    assert placement.rotation_turns == pytest.approx(15.0 / 360.0)


def test_fifth_sticker_without_placement_uses_first_anchor_not_center_mass():
    defaults = m4a4_defaults()
    placement = sticker_core.resolve_sticker_placement(defaults, 4)
    assert placement.offset == pytest.approx((0.096, -0.382))
    assert placement.scale == pytest.approx(14.05)
    assert placement.offset != sticker_core.FALLBACK_OFFSET


def test_sticker_deltas_and_rotations_are_relative_to_the_slot_preset():
    defaults = m4a4_defaults()
    placement = sticker_core.resolve_sticker_placement(
        defaults, 1, offset=(-0.1, 0.05), rotation_deg=-30.0
    )
    assert placement.anchor == 1
    assert placement.offset == pytest.approx((-0.072, -0.339))
    assert placement.rotation_turns == pytest.approx(-30.0 / 360.0)
    # A size multiplier divides the preset's inverse shader scale.
    sized = sticker_core.resolve_sticker_placement(defaults, 3, scale=2.0)
    assert sized.offset == pytest.approx((0.287, -0.381))
    assert sized.scale == pytest.approx(8.0)


def test_legacy_shader_scale_is_taken_directly_and_rotation_adds_to_preset():
    defaults = m4a4_defaults()
    defaults.slots[3] = sticker_core.StickerSlotDefault(3, (0.287, -0.381), 16.0, 0.05)
    placement = sticker_core.resolve_sticker_placement(
        defaults, 3, scale=12.5, rotation_deg=15.0, scale_is_shader=True
    )
    assert placement.scale == pytest.approx(12.5)
    assert placement.rotation_turns == pytest.approx(0.05 + 15.0 / 360.0)


def test_placement_round_trips_back_to_gen_deltas_and_matches_g2_scale():
    defaults = m4a4_defaults()
    placement = sticker_core.resolve_sticker_placement(
        defaults, 4, offset=(0.12, -0.08), scale=1.2, rotation_deg=22.5
    )
    offset, rotation, shader_scale = sticker_core.placement_to_gen_values(
        defaults,
        4,
        offset=placement.offset,
        scale=placement.scale,
        rotation_deg=placement.rotation_turns * 360.0,
    )
    assert offset == pytest.approx((0.12, -0.08))
    assert rotation == pytest.approx(22.5)
    assert shader_scale == pytest.approx(placement.scale)
    again = sticker_core.resolve_sticker_placement(
        defaults, 4, offset=offset, scale=shader_scale, rotation_deg=rotation, scale_is_shader=True
    )
    assert again.offset == pytest.approx(placement.offset)
    assert again.scale == pytest.approx(placement.scale)
    assert again.rotation_turns == pytest.approx(placement.rotation_turns)
    # G2's 1.2 size multiplier enlarges a 14.05 preset to 14.05 / 1.2.
    g2 = sticker_core.resolve_sticker_placement(defaults, 0, scale=1.2)
    assert g2.scale == pytest.approx(14.05 / 1.2)


def test_missing_presets_fall_back_cleanly():
    defaults = sticker_core.BodyStickerDefaults(slots={})
    placement = sticker_core.resolve_sticker_placement(defaults, 4, offset=(0.1, 0.1))
    assert placement.anchor == -1
    assert placement.offset == pytest.approx((0.1, -0.3))
    assert placement.scale == pytest.approx(sticker_core.FALLBACK_SCALE)
    assert sticker_core.resolve_sticker_placement(None, 0).offset == pytest.approx(sticker_core.FALLBACK_OFFSET)


def test_gens_accepts_legacy_markup_anchor_indices_up_to_7():
    # Legacy models like M4A4/Five-SeveN/P250/MP5-SD have non-deprecated markup indices 5..7.
    text = (
        "!gens 16 1353 36 0.07 "
        "3 3533 0 0 0 0 "
        "4 3533 0 0 0 0 "
        "5 3533 0 0 0.01 -0.02 "
        "6 3533 0 0 0 0 "
        "4 3533 0 45 -0.05 0.05 "
        "0 0 37 0 0 0 3533"
    )
    code = lo.parse_gen_code(text, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert code.sticker_count == 5
    anchors = sorted(s.anchor for s in code.stickers)
    assert anchors == [3, 4, 4, 5, 6]
    assert code.charm is not None and code.charm.wrapped_sticker == 3533


def test_preset_charm_and_stacked_holstered_weapons_round_trip(tmp_path: Path):
    store = lo.PresetStore(tmp_path / "presets.json")
    preset = lo.LoadoutPreset(
        name="Full Stacked Kit",
        agent="ctm_sas/ctm_sas",
        weapon="ak47",
        finish="gs_ak47_bloodsport",
        wear=0.07,
        seed=42,
        charm=lo.PresetCharm(name="kc_sticker_display_case", offset=(1.0, 2.0, 3.0), scale=1.0, pattern=3533, wrapped_sticker=3533),
        holstered=(
            lo.PresetHolstered(
                key="awp",
                slot="primary",
                finish="gs_awp_gungnir",
                wear=0.03,
                seed=247,
                stickers=(lo.PresetSticker(kit="kat2014_titan_holo"), None, None, None, None),
                charm=lo.PresetCharm(name="kc_sticker_display_case", wrapped_sticker=3533),
                stattrak=999,
                nametag="Sniper 1",
                location=(0.0, 0.0, 0.0),
                rotation=(0.0, 0.0, 0.0),
            ),
            lo.PresetHolstered(
                key="m4a4",
                slot="primary",
                finish="cu_m4a4_howl",
                wear=0.04,
                seed=10,
                location=(0.08, -0.02, 0.05),
                rotation=(0.1, -0.2, 0.3),
            ),
            lo.PresetHolstered(key="usp_silencer", slot="pistol", location=(0.0, 0.04, 0.0)),
            lo.PresetHolstered(key="deagle", slot="pistol", location=(0.0, -0.04, 0.0)),
        ),
    )
    store.save(preset)
    loaded = store.get("Full Stacked Kit")
    assert loaded == preset
    assert loaded.charm.wrapped_sticker == 3533
    assert len(loaded.holstered) == 4
    assert [h.slot for h in loaded.holstered] == ["primary", "primary", "pistol", "pistol"]
    assert loaded.holstered[0].finish == "gs_awp_gungnir"
    assert loaded.holstered[0].charm.wrapped_sticker == 3533
    assert loaded.holstered[1].location == pytest.approx((0.08, -0.02, 0.05))
    assert loaded.holstered[1].rotation == pytest.approx((0.1, -0.2, 0.3))

    # Backward compatibility: legacy presets with only {"key", "slot"} still load cleanly.
    legacy = lo.LoadoutPreset.from_dict("Old", {"holstered": [{"key": "awp", "slot": "primary"}]})
    assert len(legacy.holstered) == 1
    assert legacy.holstered[0].key == "awp" and legacy.holstered[0].finish == ""
    assert legacy.holstered[0].location == (0.0, 0.0, 0.0)


def _varint_bytes(value: int) -> bytes:
    out = bytearray()
    v = int(value)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint(field: int, value: int) -> bytes:
    return _varint_bytes((field << 3) | 0) + _varint_bytes(value)


def _pb_bytes(field: int, payload: bytes) -> bytes:
    return _varint_bytes((field << 3) | 2) + _varint_bytes(len(payload)) + payload


def test_sticker_slab_parsed_across_all_code_formats():
    # 1. !gen with 12 trailing numbers (5 sticker pairs + charm_id=37 + wrapped_sticker=3533)
    gen12 = lo.parse_gen_code(
        "!gen 7 639 42 0.15 0 0 0 0 0 0 0 0 0 0 37 3533",
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert gen12.key == "ak47"
    assert gen12.charm is not None
    assert gen12.charm.id == 37
    assert gen12.charm.wrapped_sticker == 3533

    # 2. !g with 12 trailing numbers
    g12 = lo.parse_gen_code(
        "!g 7 639 42 0.15 0 0 0 0 0 0 0 0 0 0 37 3533",
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert g12.charm is not None and g12.charm.id == 37 and g12.charm.wrapped_sticker == 3533

    # 3. !gens with wrapped_sticker in pattern (slot 36) preserves numeric nametags (no token stealing)
    gens_numeric_tag = (
        "!gens 16 1353 36 0.07 "
        + " ".join(["0"] * 32)
        + " 37 0 0 0 0 1337 Headshots"
    )
    parsed_num = lo.parse_gen_code(gens_numeric_tag, TABLE, paints=CS2INSPECTS_PAINTS, stickers=CS2INSPECTS_STICKERS)
    assert parsed_num.charm is not None
    assert parsed_num.charm.id == 37
    assert parsed_num.charm.wrapped_sticker == 0
    assert parsed_num.nametag == "1337 Headshots"

    # 3b. Extended 2-sticker !gen (12 trailing numbers with rotation=0, scale=1) must not be misread as classic+charm
    ext2 = lo.parse_gen_code(
        "!gen 7 639 42 0.15 3533 0.1 0 0 0 1 3533 0.2 0 0 0 1",
        TABLE,
        paints=CS2INSPECTS_PAINTS,
        stickers=CS2INSPECTS_STICKERS,
    )
    assert ext2.extended is True
    assert ext2.charm is None
    assert ext2.stickers[0].id == 3533 and ext2.stickers[0].wear == pytest.approx(0.1) and ext2.stickers[0].scale == pytest.approx(1.0)
    assert ext2.stickers[1].id == 3533 and ext2.stickers[1].wear == pytest.approx(0.2) and ext2.stickers[1].scale == pytest.approx(1.0)

    # 3c. Non-slab charms must ignore wrapped_sticker field 12
    kc_nonslab = _pb_varint(2, 12) + _pb_varint(12, 3533)
    prev_ns = _pb_varint(3, 7) + _pb_varint(4, 639) + _pb_bytes(20, kc_nonslab)
    hx_ns = (b"\x00" + prev_ns + b"\x00\x00\x00\x00").hex().upper()
    res_ns = lo.parse_gen_code("!i " + hx_ns, TABLE)
    assert res_ns.charm is not None and res_ns.charm.id == 12 and res_ns.charm.wrapped_sticker == 0

    # 4. steam:// protobuf with field 12 (wrapped_sticker) AND stock weapon with only a Sticker Slab
    kc_field12 = _pb_varint(2, 37) + _pb_varint(12, 3533)
    preview = _pb_varint(3, 7) + _pb_bytes(20, kc_field12)
    hex_code = (b"\x00" + preview + b"\x00\x00\x00\x00").hex().upper()
    pb_code = lo.parse_gen_code(
        f"steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20{hex_code}",
        TABLE,
    )
    assert pb_code.key == "ak47"
    assert pb_code.charm is not None
    assert pb_code.charm.id == 37
    assert pb_code.charm.wrapped_sticker == 3533

    # 5. steam:// protobuf fallback when wrapped sticker is stored in field 10 (pattern) or field 11 (highlight_reel)
    for field_num in (10, 11):
        kc = _pb_varint(2, 37) + _pb_varint(field_num, 3533)
        prev = _pb_varint(3, 7) + _pb_varint(4, 639) + _pb_bytes(20, kc)
        hx = (b"\x00" + prev + b"\x00\x00\x00\x00").hex().upper()
        res = lo.parse_gen_code("!i " + hx, TABLE)
        assert res.charm is not None and res.charm.id == 37 and res.charm.wrapped_sticker == 3533

    # 6. G2 code with Sticker Slab (id=37) and pattern=3533 (17-bit field)
    bits: list[int] = []
    def push(val: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)
    push(3, 4)        # version 3
    push(7, 16)       # AK-47
    push(639, 16)     # Bloodsport
    push(42, 10)      # seed
    push(9830, 16)    # wear ~0.15
    push(0, 1)        # stat_trak
    push(0, 20)       # kills
    push(0, 1)        # souvenir
    push(0, 8)        # name_length
    for _ in range(5):
        push(0, 15)   # 5 empty stickers
    push(37, 15)      # keychain_id = Sticker Slab
    push(3533, 17)    # pattern = wrapped sticker 3533
    push(0, 16)       # x
    push(0, 16)       # y
    push(0, 16)       # z
    push(0, 8)        # wear
    push(1000, 16)    # scale 1.0
    push(0, 16)       # rotation
    while len(bits) % 8:
        bits.append(0)
    payload = bytes(
        sum(bits[i + j] << (7 - j) for j in range(8))
        for i in range(0, len(bits), 8)
    )
    crc = lo._crc16_ccitt(payload).to_bytes(2, "big")
    import base64
    g2_slab = "G2:" + base64.urlsafe_b64encode(payload + crc).decode("ascii").rstrip("=")
    g2_parsed = lo.parse_gen_code(g2_slab, TABLE)
    assert g2_parsed.charm is not None
    assert g2_parsed.charm.id == 37
    assert g2_parsed.charm.wrapped_sticker == 3533


def test_thirteen_token_sticker_slab_rejects_unknown_wrapped_sticker():
    raw = "!gen 16 0 0 0.05 0 0 0 0 0 0 0 0 0 0 37 0 9999999"
    with pytest.raises(lo.LoadoutError, match="Unknown sticker id 9999999"):
        lo.parse_gen_code(raw, TABLE, stickers={3533})
    ok = lo.parse_gen_code("!gen 16 0 0 0.05 0 0 0 0 0 0 0 0 0 0 37 0 3533", TABLE, stickers={3533})
    assert ok.charm is not None and ok.charm.id == 37 and ok.charm.wrapped_sticker == 3533


# --- Shareable Community Loadout Codes (CS2L1:) -----------------------------


def _rich_preset() -> lo.LoadoutPreset:
    return lo.LoadoutPreset(
        name="Major Grand Final",
        agent="ctm_diver/ctm_diver_varianta",
        weapon="ak47",
        finish="gs_ak47_bloodsport",
        wear=0.075,
        seed=661,
        glove_kit="sporty_purple",
        glove_wear=0.14,
        glove_seed=12,
        stickers=(
            lo.PresetSticker(kit="std_crown_foil", wear=0.05, offset=(-0.12, 0.04), scale=12.5, rotation=15.0),
            None,
            lo.PresetSticker(kit="kat2014_ibuypower_holo", wear=0.0),
            None,
            lo.PresetSticker(kit="std_crown_foil", wear=0.25),
        ),
        charm=lo.PresetCharm(name="kc_db_8ball", offset=(0.5, -0.25, 1.0), scale=1.15, pattern=777, wrapped_sticker=3533),
        stattrak=42069,
        nametag="ACE MAKER",
        holstered=(
            lo.PresetHolstered(
                key="deagle",
                slot="pistol",
                finish="aa_flames",
                wear=0.01,
                seed=99,
                stickers=(lo.PresetSticker(kit="std_crown_foil", wear=0.0),),
                charm=lo.PresetCharm(name="kc_db_200iq", pattern=42),
                stattrak=999,
                nametag="JUAN",
                location=(0.01, -0.02, 0.03),
                rotation=(0.1, 0.2, 0.3),
            ),
            lo.PresetHolstered(key="knife_karambit", slot="knife", finish="am_marble_fade", wear=0.008, seed=412),
        ),
        patches=(
            lo.PresetPatch(slot=0, name="patch_hydra", material="ctm_diver_body"),
            lo.PresetPatch(slot=2, name="patch_gold", material="ctm_diver_vest"),
        ),
    )


def test_share_code_full_roundtrip_and_format():
    preset = _rich_preset()
    code = lo.encode_share_code(preset)
    assert code.startswith(lo.SHARE_CODE_PREFIX)
    assert "=" not in code
    assert "\n" not in code
    assert lo.is_share_code(code)
    assert lo.is_share_code(f"  \n  {code} \r\n ")
    assert lo.is_share_code(f'"{code}"')
    assert not lo.is_share_code("!gen 7 639 42 0.15")
    assert not lo.is_share_code("CS2L1:")
    assert not lo.is_share_code("CS2L2:AAAA")
    assert not lo.is_share_code("")

    decoded = lo.decode_share_code(code)
    assert decoded == preset

    # Tolerates surrounding whitespace, quotes, and wrapped line breaks (e.g. Discord paste).
    wrapped = f"  \n  {code[:24]}\n{code[24:64]}  {code[64:]}  \n"
    assert lo.decode_share_code(wrapped) == preset


def test_share_code_rejects_zip_bomb_above_64kb():
    import base64
    import zlib

    # 200 KB of highly compressible zeros compresses to < 300 bytes (classic zip bomb).
    huge = b'{"v":1,"name":"Bomb","data":{"agent":"' + (b"a" * (200 * 1024)) + b'"}}'
    compressed = zlib.compress(huge, level=9)
    assert len(compressed) < 1024
    bomb = lo.SHARE_CODE_PREFIX + base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
    with pytest.raises(lo.LoadoutError, match="64 KB"):
        lo.decode_share_code(bomb)


@pytest.mark.parametrize(
    "bad_code",
    [
        "",
        "   ",
        "CS2L1:",
        "CS2L2:eJwFwQEBAAAA",
        "!gen 7 639 42 0.15",
        "CS2L1:!!!not-base64!!!",
        "CS2L1:AAAAAAAAAAAA",  # valid base64, invalid zlib stream
    ],
)
def test_share_code_rejects_malformed_inputs(bad_code: str):
    with pytest.raises(lo.LoadoutError):
        lo.decode_share_code(bad_code)


def test_share_code_rejects_bad_json_and_wrong_version():
    import base64
    import zlib

    def pack(raw: bytes) -> str:
        return lo.SHARE_CODE_PREFIX + base64.urlsafe_b64encode(zlib.compress(raw, level=9)).decode("ascii").rstrip("=")

    with pytest.raises(lo.LoadoutError, match="JSON"):
        lo.decode_share_code(pack(b"{not valid json"))
    with pytest.raises(lo.LoadoutError, match="JSON object"):
        lo.decode_share_code(pack(b"[1,2,3]"))
    with pytest.raises(lo.LoadoutError, match="version"):
        lo.decode_share_code(pack(b'{"v":99,"name":"Future","data":{}}'))
    with pytest.raises(lo.LoadoutError, match="version"):
        lo.decode_share_code(pack(b'{"v":true,"name":"BoolVersion","data":{}}'))
    with pytest.raises(lo.LoadoutError, match="wear"):
        lo.decode_share_code(pack(b'{"v":1,"name":"Bad","data":{"wear":5.0}}'))

    # Trailing garbage bytes appended after a valid zlib stream must be rejected.
    valid_zlib = zlib.compress(b'{"v":1,"name":"Ok","data":{}}', level=9)
    trailing = lo.SHARE_CODE_PREFIX + base64.urlsafe_b64encode(valid_zlib + b"GARBAGE").decode("ascii").rstrip("=")
    with pytest.raises(lo.LoadoutError, match="trailing|incomplete"):
        lo.decode_share_code(trailing)
