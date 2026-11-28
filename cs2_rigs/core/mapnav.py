"""Map spawns, cameras, bombsites and callouts read from a CS2 map's entity lump.

No Blender imports here, so the extraction can be tested with plain Python.

Where the names come from
-------------------------
CS2 ships each map with a compressed navigation mesh (``maps/<map>.nav``), and
older Source games stored their place names in that file's header. The shipped
CS2 navs checked here (``de_dust2``, ``de_mirage``, ``de_anubis``) carry an
empty place table, so the callouts are instead read from the map's
``env_soundscape`` entities: their ``soundscape`` key names the area the map's
own audio uses, and their origin and radius place it. Groups are collapsed to
one point per callout with a radius-weighted medoid, so the point stays inside
the authored area instead of drifting into a wall.

Bombsites come from ``func_bomb_target``. The entity itself sits at the world
origin and names a brush model, so the site's real volume is read from that
model's ``m_Bounds`` (Source units). Its centroid is the teleport point.

Spawns are grouped by class (CT, T, deathmatch, generic) and represented by the
member closest to the group's centroid, keeping an exact authored origin and
yaw rather than an average that may land between two spawns.

Coordinates
-----------
Source ``(x, y, z)`` becomes Blender ``(y, -x, z) * 0.0254``, the same mapping
the map's glTF conversion uses. Source angles are ``(pitch, yaw, roll)`` with
positive pitch looking down; the teleport code turns the yaw into a Blender Z
rotation, and the camera maths in ``core.campath`` turns a full angle triple
into an exact camera orientation.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import maplights, proc

UNIT = maplights.UNIT  # metres per Source unit (one inch)
SPOTS_VERSION = 4  # 4: soundscape callout labels keep their leading letters

SPAWN_CLASSES = {
    "info_player_counterterrorist": ("ct_spawn", "CT Spawn"),
    "info_player_terrorist": ("t_spawn", "T Spawn"),
    "info_player_deathmatch": ("dm_spawn", "Deathmatch Spawn"),
    "info_deathmatch_spawn": ("dm_spawn", "Deathmatch Spawn"),
    "info_player_start": ("spawn", "Spawn"),
}
CAMERA_CLASSES = ("point_viewcontrol", "info_camera_link", "point_camera")
BOMB_CLASS = "func_bomb_target"
SOUNDSCAPE_CLASS = "env_soundscape"

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_SLUG = re.compile(r"[^a-z0-9]+")

# Callouts that the game's own soundscape names use for the same places the
# spawn and bombsite extraction already handles, plus the common short names.
_CALLOUT_NAMES = {
    "abomb": "Bombsite A",
    "asite": "Bombsite A",
    "bbomb": "Bombsite B",
    "bsite": "Bombsite B",
    "cbomb": "Bombsite C",
    "csite": "Bombsite C",
    "ctstart": "CT Spawn",
    "ctspawn": "CT Spawn",
    "tstart": "T Spawn",
    "tspawn": "T Spawn",
    "bdoors": "B Doors",
    "middoors": "Mid Doors",
    "longdoors": "Long Doors",
    "longa": "Long A",
    "longtunnel": "Long Tunnel",
    "outsidelong": "Outside Long",
    "outsidetunnel": "Outside Tunnel",
    "uppertunnel": "Upper Tunnel",
    "lowertunnel": "Lower Tunnel",
    "topmid": "Top Mid",
    "topmidtunnel": "Top Mid Tunnel",
    "middle": "Mid",
    "mid": "Mid",
    "shortstairs": "Short Stairs",
    "shorta": "Short A",
    "undera": "Under A",
    "underb": "Under B",
    "catwalk": "Catwalk",
    "uppercatwalks": "Upper Catwalks",
    "lowercatwalks": "Lower Catwalks",
    "apartment": "Apartment",
    "shop": "Shop",
    "tunnel": "Tunnel",
    "alley": "Alley",
    "bbombgaz": "B Site Gazebo",
    "aramp": "A Ramp",
    "connector": "Connector",
    "ladderroom": "Ladder Room",
    "laddertunnel": "Ladder Tunnel",
    "palacehall1": "Palace Hall 1",
    "palacehall2": "Palace Hall 2",
    "windowroom": "Window Room",
    "palace_alley_01": "Palace Alley 1",
    "acmiddle": "AC Mid",
    "acb": "AC B",
    "alleyac": "Alley AC",
    "actspawn": "A CT Spawn",
    "palace": "Palace",
    "palacealley": "Palace Alley",
    "shop": "Shop",
    "tunnel": "Tunnel",
    "ladder": "Ladder",
    "sniper": "Sniper",
    "ctspawn": "CT Spawn",
}


@dataclass(frozen=True)
class Spot:
    """One named place in a map, in Source units and angles."""

    key: str
    label: str
    kind: str  # "spawn", "bombsite", "camera" or "callout"
    origin: tuple[float, float, float]
    angles: tuple[float, float, float] = (0.0, 0.0, 0.0)  # pitch, yaw, roll
    fov: float = 0.0  # cameras only
    detail: str = ""
    radius: float = 0.0
    entity: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Spot":
        origin = tuple(float(c) for c in data.get("origin") or (0.0, 0.0, 0.0))[:3]
        angles = tuple(float(c) for c in data.get("angles") or (0.0, 0.0, 0.0))[:3]
        return cls(
            key=str(data.get("key") or ""),
            label=str(data.get("label") or ""),
            kind=str(data.get("kind") or "callout"),
            origin=(origin + (0.0, 0.0, 0.0))[:3],
            angles=(angles + (0.0, 0.0, 0.0))[:3],
            fov=float(data.get("fov") or 0.0),
            detail=str(data.get("detail") or ""),
            radius=float(data.get("radius") or 0.0),
            entity=str(data.get("entity") or ""),
        )

    @property
    def blender_position(self) -> tuple[float, float, float]:
        return blender_position(self.origin)

    @property
    def yaw(self) -> float:
        return self.angles[1]


@dataclass(frozen=True)
class BombBounds:
    """A ``func_bomb_target`` brush model's bounds, in Source units."""

    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    centroid: tuple[float, float, float]

    @property
    def radius(self) -> float:
        return 0.5 * math.dist(self.minimum, self.maximum)


def blender_position(origin: tuple[float, float, float]) -> tuple[float, float, float]:
    """A Source position in Blender metres: ``(y, -x, z) * 0.0254``."""
    x, y, z = origin
    return (y * UNIT, -x * UNIT, z * UNIT)


def parse_entities(text: str) -> list[dict]:
    """The values of every entity in a converter dump of ``default_ents.vents_c``."""
    return maplights.parse_entities(text)


def spots_from_entities(entities: list[dict], bomb_bounds: dict[str, BombBounds] | None = None) -> list[Spot]:
    """Every spawn, bombsite, camera and callout the entity lump describes."""
    bomb_bounds = bomb_bounds or {}
    spots: list[Spot] = []

    spots.extend(_spawns(entities))
    spots.extend(_bombsites(entities, bomb_bounds))
    spots.extend(_cameras(entities))

    taken = {spot.label.casefold() for spot in spots}
    spots.extend(_callouts(entities, taken))
    spots.extend(_named_targets(entities, taken))

    # A stable order: spawns and bombsites first, cameras in number order, callouts by name.
    order = {"spawn": 0, "bombsite": 1, "camera": 2, "callout": 3}

    def sort_key(spot: Spot):
        if spot.kind == "camera":
            try:
                number = int(spot.key.rsplit("_", 1)[-1])
            except ValueError:
                number = 0
            return (2, f"{number:06d}", spot.label.casefold())
        return (order.get(spot.kind, 9), spot.label.casefold(), spot.key)

    spots.sort(key=sort_key)
    return _unique_keys(spots)


def _unique_keys(spots: list[Spot]) -> list[Spot]:
    """Keep every dropdown identifier unique even when two authored names collide."""
    seen: set[str] = set()
    unique = []
    for spot in spots:
        key = spot.key
        suffix = 2
        while key in seen:
            key = f"{spot.key}_{suffix}"
            suffix += 1
        seen.add(key)
        unique.append(spot if key == spot.key else replace(spot, key=key))
    return unique


def _spawns(entities: list[dict]) -> list[Spot]:
    groups: dict[str, list[tuple[tuple[float, float, float], float]]] = {}
    for entity in entities:
        classname = str(entity.get("classname") or "")
        group = SPAWN_CLASSES.get(classname)
        if group is None or not _enabled(entity):
            continue
        origin = _vector(entity.get("origin"))
        yaw = _vector(entity.get("angles"))[1]
        groups.setdefault(group[0], []).append((origin, yaw))

    spots = []
    for key, members in groups.items():
        label = next(label for group_key, label in SPAWN_CLASSES.values() if group_key == key)
        centre = tuple(sum(member[0][axis] for member in members) / len(members) for axis in range(3))
        origin, yaw = min(members, key=lambda member: math.dist(member[0], centre))
        spots.append(
            Spot(
                key=key,
                label=label,
                kind="spawn",
                origin=origin,
                angles=(0.0, yaw, 0.0),
                detail=f"{len(members)} spawn point{'s' if len(members) != 1 else ''}",
                entity="info_player_*",
            )
        )
    return spots


def _bombsites(entities: list[dict], bomb_bounds: dict[str, BombBounds]) -> list[Spot]:
    soundscapes: dict[str, list[tuple[tuple[float, float, float], float]]] = {}
    for entity in entities:
        if entity.get("classname") != SOUNDSCAPE_CLASS or not _enabled(entity):
            continue
        token = callout_token(_text(entity.get("soundscape")))
        if not token:
            continue
        radius = max(0.0, _number(entity.get("radius"), 0.0))
        soundscapes.setdefault(_flat(token), []).append((_vector(entity.get("origin")), radius))

    found: dict[str, list[tuple[dict, BombBounds | None]]] = {}
    for entity in entities:
        if entity.get("classname") != BOMB_CLASS or not _enabled(entity):
            continue
        designation = designation_letter(entity.get("bomb_site_designation"))
        found.setdefault(designation, []).append((entity, bomb_bounds.get(designation)))

    spots = []
    for designation in sorted(found):
        members = found[designation]
        bounds = [member[1] for member in members if member[1] is not None]
        chosen_bounds = max(bounds, key=lambda item: item.radius) if bounds else None
        letter = designation.casefold()
        candidates = (
            f"{letter}bomb",
            f"{letter}site",
            f"bombsite{letter}",
            f"bomb{letter}",
            f"{letter}bombsites",
            f"bombsites{letter}",
        )
        areas = next((soundscapes[key] for key in candidates if soundscapes.get(key)), None)
        area_origin = _medoid(areas) if areas else None

        if area_origin is not None and area_origin != (0.0, 0.0, 0.0):
            # The map's own soundscape area is an authored, open point inside the
            # site; the brush volume alone often has its centroid on a crate.
            origin = area_origin
            detail = f"{len(areas)} soundscape area{'s' if len(areas) != 1 else ''} · bomb site volume"
        elif chosen_bounds is not None:
            origin = chosen_bounds.centroid
            detail = "bomb site volume"
        else:
            origin = _vector(members[0][0].get("origin"))
            detail = "bomb site entity"
        if origin == (0.0, 0.0, 0.0):
            continue
        spots.append(
            Spot(
                key=f"bombsite_{designation.lower()}",
                label=f"Bombsite {designation}",
                kind="bombsite",
                origin=origin,
                radius=chosen_bounds.radius if chosen_bounds is not None else 0.0,
                detail=detail,
                entity=BOMB_CLASS,
            )
        )
    return spots


def _cameras(entities: list[dict]) -> list[Spot]:
    spots = []
    number = 0
    for entity in entities:
        classname = str(entity.get("classname") or "")
        if classname not in CAMERA_CLASSES or not _enabled(entity):
            continue
        number += 1
        name = _text(entity.get("targetname"))
        label = f"Camera {number}" + (f" · {name}" if name else "")
        fov = _number(entity.get("FOV", entity.get("fov")), 90.0)
        if not 1.0 <= fov <= 179.0:
            fov = 90.0
        spots.append(
            Spot(
                key=f"camera_{number}",
                label=label,
                kind="camera",
                origin=_vector(entity.get("origin")),
                angles=_vector(entity.get("angles")),
                fov=fov,
                detail=f"{classname} · {fov:g}° FOV",
                entity=classname,
            )
        )
    return spots


def _callouts(entities: list[dict], taken: set[str]) -> list[Spot]:
    groups: dict[str, list[tuple[tuple[float, float, float], float]]] = {}
    for entity in entities:
        if entity.get("classname") != SOUNDSCAPE_CLASS or not _enabled(entity):
            continue
        token = callout_token(_text(entity.get("soundscape")))
        if not token or token.casefold() == "nothing":
            continue
        if "generic" in _flat(token) or "suite" in _flat(token):
            continue
        radius = max(0.0, _number(entity.get("radius"), 0.0))
        groups.setdefault(token, []).append((_vector(entity.get("origin")), radius))

    spots = []
    for token, members in groups.items():
        label = callout_label(token)
        if label.casefold() in taken:
            continue
        origin = _medoid(members)
        radius = max(member[1] for member in members)
        spots.append(
            Spot(
                key=f"callout_{_slug(token)}",
                label=label,
                kind="callout",
                origin=origin,
                radius=radius,
                detail=f"{len(members)} soundscape area{'s' if len(members) != 1 else ''}",
                entity=f"{SOUNDSCAPE_CLASS}:{token}",
            )
        )
        taken.add(label.casefold())
    return spots


def _named_targets(entities: list[dict], taken: set[str]) -> list[Spot]:
    """Named ``info_target`` points such as ``position.palace0`` (Mirage's callout anchors)."""
    spots = []
    for entity in entities:
        if entity.get("classname") != "info_target" or not _enabled(entity):
            continue
        name = _text(entity.get("targetname"))
        lowered = name.casefold()
        if not any(lowered.startswith(prefix) for prefix in ("position.", "callout.", "place.")):
            continue
        token = lowered.split(".", 1)[1]
        label = named_target_label(token)
        if not label or label.casefold() in taken:
            continue
        spots.append(
            Spot(
                key=f"place_{_slug(token)}",
                label=label,
                kind="callout",
                origin=_vector(entity.get("origin")),
                radius=max(0.0, _number(entity.get("radius"), 0.0)),
                detail="named info_target",
                entity="info_target",
            )
        )
        taken.add(label.casefold())
    return spots


def named_target_label(token: str) -> str:
    """A readable label for a named target token, without inventing a place."""
    basename = token.rstrip("0123456789")
    known = _CALLOUT_NAMES.get(basename.casefold())
    if known is not None:
        return known
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", token)
    words = _SLUG.sub(" ", words.casefold()).strip()
    return " ".join(word[:1].upper() + word[1:] for word in words.split())


def _medoid(members: list[tuple[tuple[float, float, float], float]]) -> tuple[float, float, float]:
    """The authored point closest to all the others, weighted by each area's radius."""
    if len(members) == 1:
        return members[0][0]
    best = None
    best_score = math.inf
    for candidate, _ in members:
        score = 0.0
        for other, radius in members:
            score += math.dist(candidate[:2], other[:2]) * max(radius, 1.0)
        if score < best_score:
            best, best_score = candidate, score
    return best if best is not None else members[0][0]


def callout_token(name: str) -> str:
    """The area part of a soundscape name: ``dust2_new.middle`` -> ``middle``."""
    token = name.strip().rsplit(".", 1)[-1].strip()
    return token if token and token.casefold() != "nothing" else ""


def callout_label(token: str) -> str:
    """A readable name for a soundscape area token, without inventing places."""
    known = _CALLOUT_NAMES.get(token.casefold())
    if known is not None:
        return known
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", token)
    words = _SLUG.sub(" ", spaced.casefold()).strip()
    return " ".join(word[:1].upper() + word[1:] for word in words.split()) or token


def designation_letter(value) -> str:
    """``bomb_site_designation`` 0/1/2 as A/B/C, passing letter designations through."""
    text = str(value or "").strip().upper()
    if text in ("0", "A"):
        return "A"
    if text in ("1", "B"):
        return "B"
    if text in ("2", "C"):
        return "C"
    return text or "A"


def parse_bomb_bounds(dump: str) -> BombBounds | None:
    """A ``func_bomb_target`` brush model's bounds from a converter dump."""
    minimum = _vector_from_text(dump, "m_vMinBounds")
    maximum = _vector_from_text(dump, "m_vMaxBounds")
    centroid = _vector_from_text(dump, "m_vCentroid")
    if minimum is None or maximum is None:
        return None
    if centroid is None:
        centroid = tuple((minimum[axis] + maximum[axis]) * 0.5 for axis in range(3))
    return BombBounds(minimum, maximum, centroid)


def extract(converter, map_package: Path, map_name: str) -> list[Spot]:
    """Read a map package's spots, including each bombsite's brush model bounds."""
    text = converter.dump(Path(map_package), f"maps/{map_name}/entities/default_ents.vents_c")
    entities = parse_entities(text)

    bounds: dict[str, BombBounds] = {}
    for entity in entities:
        if entity.get("classname") != BOMB_CLASS:
            continue
        model = _resource_path(entity.get("model"))
        if not model:
            continue
        try:
            dump = converter.dump(Path(map_package), model)
        except Exception:
            continue
        found = parse_bomb_bounds(dump)
        if found is None:
            continue
        designation = designation_letter(entity.get("bomb_site_designation"))
        previous = bounds.get(designation)
        if previous is None or found.radius > previous.radius:
            bounds[designation] = found

    return spots_from_entities(entities, bounds)


def stamp_for(package: Path, game: str) -> dict:
    """What a spots cache made from this map package would record."""
    stamp = {"version": SPOTS_VERSION, "game": game}
    try:
        stat = Path(package).stat()
    except OSError:
        pass
    else:
        stamp["size"] = stat.st_size
        stamp["mtime"] = int(stat.st_mtime)
    return stamp


def read_cache(path: Path, package: Path, game: str) -> list[Spot] | None:
    """The cached spots for this package, or None when the cache is old or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("stamp") != stamp_for(Path(package), game):
        return None
    spots = data.get("spots")
    if not isinstance(spots, list):
        return None
    return [Spot.from_dict(item) for item in spots if isinstance(item, dict) and item.get("key")]


def load_spots(path: Path) -> list[Spot]:
    """Every spot in a cache file, without checking which game build it came from."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    spots = data.get("spots") if isinstance(data, dict) else None
    if not isinstance(spots, list):
        return []
    return [Spot.from_dict(item) for item in spots if isinstance(item, dict) and item.get("key")]



def write_cache(path: Path, spots: list[Spot], package: Path, game: str) -> None:
    """Write the spots cache through a temporary file, so it is never half-read."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"stamp": stamp_for(Path(package), game), "spots": [spot.as_dict() for spot in spots]}
    partial = proc.temp_name(path)
    partial.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    proc.replace_file(partial, path)


def spot_counts(spots: list[Spot]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for spot in spots:
        counts[spot.kind] = counts.get(spot.kind, 0) + 1
    return counts


def _vector_from_text(text: str, key: str) -> tuple[float, float, float] | None:
    match = re.search(re.escape(key) + r"\s*=\s*\[([^\]]+)\]", text)
    if match is None:
        return None
    values = [float(value) for value in _NUMBER.findall(match.group(1))]
    return tuple(values[:3]) if len(values) >= 3 else None


def _resource_path(value) -> str:
    if not isinstance(value, str):
        return ""
    return value.removeprefix("resource_name:").strip().strip('"').replace("\\", "/")


def _enabled(entity: dict) -> bool:
    enabled = entity.get("enabled")
    if enabled is False or enabled == 0 or enabled == "0":
        return False
    return entity.get("StartDisabled") is not True


def _text(value) -> str:
    if not isinstance(value, str):
        return ""
    return value.removeprefix("[PR#]").strip()


def _vector(value) -> tuple[float, float, float]:
    if isinstance(value, (list, tuple)):
        parts = list(value[:3])
    elif isinstance(value, str):
        parts = _NUMBER.findall(value.removeprefix("[PR#]"))
    else:
        return (0.0, 0.0, 0.0)
    if len(parts) != 3:
        return (0.0, 0.0, 0.0)
    try:
        return tuple(float(part) for part in parts)
    except (TypeError, ValueError):
        return (0.0, 0.0, 0.0)


def _number(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _slug(text: str) -> str:
    return _SLUG.sub("_", text.casefold()).strip("_") or "spot"


def _flat(text: str) -> str:
    return _SLUG.sub("", text.casefold())
