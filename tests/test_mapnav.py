"""Map spawn, camera, bombsite and callout extraction, without Blender."""

import math

from core import mapnav

ENTITY_LUMP = r'''
[1/1] maps/de_test/entities/default_ents.vents_c

--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_entityKeyValues =
	[
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_counterterrorist"
					origin = [ 382.0, 2102.0, -109.0 ]
					angles = [ 0.0, 101.0, 0.0 ]
					enabled = true
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_counterterrorist"
					origin = [ 500.0, 2102.0, -109.0 ]
					angles = [ 0.0, 120.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_counterterrorist"
					origin = [ 600.0, 2200.0, -109.0 ]
					angles = [ 0.0, 80.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_terrorist"
					origin = [ -1139.0, -858.0, 221.0 ]
					angles = [ 0.0, -45.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_terrorist"
					origin = [ -1200.0, -900.0, 221.0 ]
					angles = [ 0.0, -60.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_terrorist"
					origin = [ 0.0, 0.0, 0.0 ]
					angles = [ 0.0, 0.0, 0.0 ]
					enabled = false
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_player_start"
					origin = [ 10.0, 20.0, 30.0 ]
					angles = [ 0.0, 15.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "func_bomb_target"
					bomb_site_designation = "0"
					origin = [ 0.0, 0.0, 0.0 ]
					model = resource_name:"maps/de_test/entities/bombsite_a.vmdl"
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "func_bomb_target"
					bomb_site_designation = "1"
					origin = [ 0.0, 0.0, 0.0 ]
					model = resource_name:"maps/de_test/entities/bombsite_b.vmdl"
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "point_camera"
					targetname = "[PR#]screenshot"
					FOV = 75.0
					origin = [ 521.0, -934.0, 284.0 ]
					angles = [ 14.0, 130.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "point_viewcontrol"
					targetname = "A_site_watch"
					FOV = 90.0
					origin = [ 1000.0, 2500.0, 200.0 ]
					angles = [ -10.0, 180.0, 2.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.abomb"
					origin = [ 1134.0, 2500.0, 136.0 ]
					radius = 177.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.abomb"
					origin = [ 1300.0, 2800.0, 130.0 ]
					radius = 360.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.abomb"
					origin = [ 700.0, 2200.0, 150.0 ]
					radius = 200.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.longa"
					origin = [ 1598.0, 1012.0, 39.0 ]
					radius = 386.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.longa"
					origin = [ 1450.0, 1000.0, 40.0 ]
					radius = 250.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "test_new.topmidtunnel"
					origin = [ -416.0, -128.0, 62.0 ]
					radius = 200.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "env_soundscape"
					soundscape = "Nothing"
					origin = [ 0.0, 0.0, 0.0 ]
					radius = 3000.0
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_target"
					targetname = "position.palace0"
					origin = [ 1000.0, 2000.0, 100.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_target"
					targetname = "position.ctspawn0"
					origin = [ 0.0, 0.0, 0.0 ]
				}
			}
		},
		{
			keyValues3Data =
			{
				values =
				{
					classname = "info_target"
					targetname = "position.ladder0"
					origin = [ 10.0, 20.0, 30.0 ]
				}
			}
		}
	]
}
'''


def _spots(bomb_bounds=None):
    entities = mapnav.parse_entities(ENTITY_LUMP)
    assert len(entities) == 21, len(entities)
    return mapnav.spots_from_entities(
        entities,
        bomb_bounds
        or {
            "A": mapnav.BombBounds((976.0, 2448.0, 96.0), (1072.0, 2624.0, 136.0), (1024.0, 2536.0, 116.0)),
            "B": mapnav.BombBounds((-2000.0, 2000.0, 0.0), (-1900.0, 2100.0, 50.0), (-1950.0, 2050.0, 25.0)),
        },
    )


def test_source_to_blender_position():
    assert mapnav.blender_position((100.0, 200.0, 50.0)) == (200.0 * 0.0254, -100.0 * 0.0254, 50.0 * 0.0254)


def test_spawns_are_grouped_and_keep_an_authored_point():
    spots = _spots()
    spawns = {spot.key: spot for spot in spots if spot.kind == "spawn"}
    assert set(spawns) == {"ct_spawn", "t_spawn", "spawn"}
    assert spawns["ct_spawn"].label == "CT Spawn"
    assert spawns["t_spawn"].label == "T Spawn"
    assert spawns["ct_spawn"].origin in {
        (382.0, 2102.0, -109.0),
        (500.0, 2102.0, -109.0),
        (600.0, 2200.0, -109.0),
    }
    assert spawns["ct_spawn"].angles[1] in {101.0, 120.0, 80.0}
    assert "3 spawn points" in spawns["ct_spawn"].detail
    # The disabled T spawn is not part of the group.
    assert spawns["t_spawn"].origin in {(-1139.0, -858.0, 221.0), (-1200.0, -900.0, 221.0)}


def test_bombsites_use_the_soundscape_area_and_brush_model_centroid():
    spots = {spot.key: spot for spot in _spots() if spot.kind == "bombsite"}
    assert set(spots) == {"bombsite_a", "bombsite_b"}
    assert spots["bombsite_a"].label == "Bombsite A"
    # A's own soundscape areas give an authored open point; its brush bounds still
    # supply the radius.
    assert spots["bombsite_a"].origin == (1134.0, 2500.0, 136.0)
    assert spots["bombsite_a"].detail.startswith("3 soundscape areas")
    assert spots["bombsite_b"].origin == (-1950.0, 2050.0, 25.0)
    assert spots["bombsite_a"].radius > 0.0


def test_cameras_keep_angles_and_fov():
    cameras = [spot for spot in _spots() if spot.kind == "camera"]
    assert len(cameras) == 2
    screenshot = next(spot for spot in cameras if "screenshot" in spot.label)
    assert screenshot.origin == (521.0, -934.0, 284.0)
    assert screenshot.angles == (14.0, 130.0, 0.0)
    assert screenshot.fov == 75.0
    watch = next(spot for spot in cameras if "A_site_watch" in spot.label)
    assert watch.entity == "point_viewcontrol"
    assert watch.fov == 90.0


def test_callouts_collapse_to_one_named_point_and_skip_duplicates():
    callouts = {spot.label: spot for spot in _spots() if spot.kind == "callout"}
    assert "Bombsite A" not in callouts  # the real bombsite above is the better spot
    assert callouts["Long A"].key == "callout_longa"
    assert callouts["Long A"].origin in {
        (1598.0, 1012.0, 39.0),
        (1450.0, 1000.0, 40.0),
    }
    assert callouts["Top Mid Tunnel"].key == "callout_topmidtunnel"
    assert "Nothing" not in callouts
    # Named info_target anchors join the callouts; a duplicate CT Spawn is skipped.
    assert callouts["Palace"].origin == (1000.0, 2000.0, 100.0)
    assert callouts["Palace"].detail == "named info_target"
    assert callouts["Ladder"].origin == (10.0, 20.0, 30.0)
    assert "CT Spawn" not in callouts


def test_spot_order_puts_spawns_and_bombsites_first():
    spots = _spots()
    kinds = [spot.kind for spot in spots]
    assert kinds == sorted(kinds, key=lambda kind: {"spawn": 0, "bombsite": 1, "camera": 2, "callout": 3}[kind])


def test_callout_names_and_tokens():
    assert mapnav.callout_token("dust2_new.middle") == "middle"
    assert mapnav.callout_token("Nothing") == ""
    assert mapnav.callout_label("ctstart") == "CT Spawn"
    assert mapnav.callout_label("LongA") == "Long A"
    assert mapnav.callout_label("some_new_place") == "Some New Place"
    assert mapnav.callout_label("LadderRoom") == "Ladder Room"
    assert mapnav.callout_label("PalaceHall1") == "Palace Hall 1"
    assert mapnav.named_target_label("palace0") == "Palace"
    assert mapnav.named_target_label("SomePlace2") == "Some Place2"
    assert mapnav.named_target_label("unknown_spot2") == "Unknown Spot2"


def test_designation_letter():
    assert mapnav.designation_letter("0") == "A"
    assert mapnav.designation_letter("1") == "B"
    assert mapnav.designation_letter("2") == "C"
    assert mapnav.designation_letter("B") == "B"
    assert mapnav.designation_letter(None) == "A"


def test_bomb_bounds_from_a_model_dump():
    dump = """
--- Data for block "PHYS" ---
{
    m_Hull =
    {
        m_vCentroid = [ 1024.0, 2536.0, 116.0 ]
        m_Bounds =
        {
            m_vMinBounds = [ 976.0, 2448.0, 96.0 ]
            m_vMaxBounds = [ 1072.0, 2624.0, 136.0 ]
        }
    }
}
"""
    bounds = mapnav.parse_bomb_bounds(dump)
    assert bounds is not None
    assert bounds.centroid == (1024.0, 2536.0, 116.0)
    assert bounds.minimum == (976.0, 2448.0, 96.0)
    assert bounds.maximum == (1072.0, 2624.0, 136.0)
    assert bounds.radius > 0.0


def test_spot_round_trip():
    spot = mapnav.Spot("callout_longa", "Long A", "callout", (1.0, 2.0, 3.0), (0.0, 45.0, 0.0), 0.0, "3 areas", 386.0)
    restored = mapnav.Spot.from_dict(spot.as_dict())
    assert restored == spot
    assert restored.blender_position == (2.0 * 0.0254, -1.0 * 0.0254, 3.0 * 0.0254)


def test_cache_round_trip_and_staleness(tmp_path):
    package = tmp_path / "de_test.vpk"
    package.write_bytes(b"map package")
    cache = tmp_path / "de_test" / "spots.json"
    spots = [mapnav.Spot("spawn_ct", "CT Spawn", "spawn", (1.0, 2.0, 3.0))]

    assert mapnav.read_cache(cache, package, "1.0") is None
    mapnav.write_cache(cache, spots, package, "1.0")
    assert mapnav.read_cache(cache, package, "1.0") == spots
    assert mapnav.read_cache(cache, package, "2.0") is None

    package.write_bytes(b"map package with an update")
    assert mapnav.read_cache(cache, package, "1.0") is None


def test_spot_counts():
    spots = _spots()
    counts = mapnav.spot_counts(spots)
    assert counts["spawn"] == 3
    assert counts["bombsite"] == 2
    assert counts["camera"] == 2
    assert counts["callout"] == 4
