"""Game maps: build each one once into a library .blend, then link or append it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import bpy

from .core import log as log_mod
from .core import maplib, maplightmaps, maplights, mapshaders, proc, vpk
from .core.catalog import GameMap
from .core.maplive import ENV_ONLY_PROP
from .core.converter import failure_message
from .map_build import (
    MAP_NAME_PROP,
    PROBE_INDEX_PROP,
    PROBE_WORLDS_PROP,
    SKY_EXPOSURE_EV_PROP,
    SKY_WORLD_PROP,
    WORLD_KIND_PROP,
)
from .session import Session

BUILD_SCRIPT = Path(__file__).with_name("map_build.py")
BUILD_TIMEOUT = 3600
STALE_EXPORT_SECONDS = 7200
SKY_WORLD = "CS2 Rigs Sky"
SKY_COLOUR = (0.45, 0.62, 0.85)
SKY_STRENGTH = 0.3  # fill light only; the map's own sun does the rest
SKY_WORLD_PREFIX = "CS2 Sky "
LIGHTS_SUFFIX = "_lights"
EXTRAS_NAME = "map_extras.json"
_UI_CACHE_TTL = 2.0

_newer_build_cache: dict[tuple[str, str, str], tuple[float, bool]] = {}
_missing_maps_cache: tuple[tuple[tuple[int, str], ...], float, dict[str, bpy.types.Library]] | None = None


def invalidate_ui_caches() -> None:
    """Clear short-lived UI file-stat caches after map state changes."""
    global _missing_maps_cache
    _newer_build_cache.clear()
    _missing_maps_cache = None


def library_path(session: Session, game_map: GameMap) -> Path:
    return maplib.library_file(session.cache.map_dir(game_map.name), game_map.name)


def newer_build_possible(session: Session, game_map: GameMap) -> bool:
    """True when the built map came from other game files, so a rebuild is worth offering.

    Add Map keeps using the old build; this only lets the panel offer a new one.
    """
    map_dir = session.cache.map_dir(game_map.name)
    key = (str(map_dir), str(game_map.package), str(session.cache.game_version))
    now = time.monotonic()
    cached = _newer_build_cache.get(key)
    if cached is not None and (now - cached[0]) < _UI_CACHE_TTL:
        return cached[1]
    result = maplib.newer_build_possible(map_dir, Path(game_map.package), session.cache.game_version)
    _newer_build_cache[key] = (now, result)
    return result


def _old_library(session: Session, name: str) -> Path | None:
    """The library of a map built by 0.2.x inside a version folder, if it is still there."""
    folders = [session.cache.version_dir]
    if session.cache.cache_dir.is_dir():
        folders += sorted(
            (p for p in session.cache.cache_dir.iterdir() if p.is_dir() and p != session.cache.version_dir),
            key=lambda p: p.name,
            reverse=True,
        )
    for folder in folders:
        candidate = folder / "maps" / name / f"{name}.blend"
        if candidate.is_file():
            return candidate
    return None


def _migrated_stamp(session: Session, game_map: GameMap, source: Path) -> dict:
    """What to record about a map that 0.2.x built in a version folder."""
    if source.name == session.cache.version_dir.name:
        # Built against the same game version, so the package's current details are what it saw.
        return maplib.stamp_for(Path(game_map.package), session.cache.game_version)
    return maplib.stamp_for(Path(game_map.package), source.name, stats=False)


def prepare_library(session: Session, game_map: GameMap) -> Path:
    """The map's library, moving one built by 0.2.x out of its version folder first.

    Returns the stable path when the old build was moved or nothing was built
    yet, and the old path when it could not be moved (linking it still works).
    """
    library = library_path(session, game_map)
    if library.is_file():
        return library
    old = _old_library(session, game_map.name)
    if old is None:
        return library
    if maplib.move_map(old.parent, library.parent):
        try:
            maplib.write_stamp(library.parent, _migrated_stamp(session, game_map, old.parent.parent.parent))
        except OSError:
            log_mod.logger.warning("could not write the build stamp for %s", game_map.name)
        return library
    return old


def _remove_old_exports(folder: Path) -> None:
    """Delete converted files and partial builds left by a run that was killed."""
    for old in list(folder.glob("export*")) + list(folder.glob("*.new.blend*")):
        try:
            old_age = time.time() - old.stat().st_mtime
        except OSError:
            continue
        if old_age < STALE_EXPORT_SECONDS:
            continue
        if old.is_dir():
            shutil.rmtree(old, ignore_errors=True)
        else:
            old.unlink(missing_ok=True)


def find_game_map(session: Session, name: str) -> GameMap | None:
    """Resolve an official or Steam Workshop GameMap by map name."""
    official = Path(session.install.maps_dir) / f"{name}.vpk"
    if official.is_file():
        return GameMap(name, str(official), source="official")
    ws_dir = getattr(session.install, "workshop_dir", None)
    if ws_dir is not None and Path(ws_dir).is_dir():
        from .core import catalog as catalog_mod

        low = name.lower()
        for ws_map in catalog_mod.workshop_maps_from_dir(Path(ws_dir)):
            if ws_map.name.lower() == low and Path(ws_map.package).is_file():
                return ws_map
    return None


def _resolve_map_package(game_map: GameMap, work_dir: Path) -> Path:
    """Resolve a map's VPK package, unpacking nested `maps/<name>.vpk` from Workshop addons if needed."""
    pkg = Path(game_map.package)
    if game_map.source != "workshop" or not pkg.is_file():
        return pkg
    nested = f"maps/{game_map.name}.vpk"
    try:
        if vpk.is_vpk(pkg):
            entries = vpk.list_entries(pkg, path_filter="maps/")
            if any(e.path.replace("\\", "/").lower() == nested.lower() for e in entries):
                out_pkg = Path(work_dir) / f"{game_map.name}.vpk"
                out_pkg.parent.mkdir(parents=True, exist_ok=True)
                out_pkg.write_bytes(vpk.read_bytes(pkg, nested))
                return out_pkg
    except (vpk.VpkError, OSError):
        pass
    return pkg


def _write_extras(
    session: Session,
    game_map: GameMap,
    export_dir: Path,
    res_8k: bool = False,
    *,
    resolved_package: Path | None = None,
) -> Path | None:
    """Read the map's sky, lights and baked lightmap next to the geometry, for map_build.py.

    A map without an entity lump, or whose sky or lightmap cannot be exported,
    still builds: it just keeps the glTF sun, the fallback sky and no lightmaps.
    """
    outer_pkg = Path(game_map.package)
    pkg = resolved_package if resolved_package is not None else outer_pkg
    extra_pkgs = (outer_pkg,) if pkg != outer_pkg and outer_pkg.is_file() else ()
    try:
        extras = maplights.extract(
            session.converter,
            pkg,
            Path(session.install.main_package),
            game_map.name,
            export_dir / "sky",
            export_dir / "probes",
            lightmaps=True,
            lightmap_res=maplightmaps.resolution_from_flag(res_8k),
            extra_packages=extra_pkgs,
        )
    except Exception as exc:  # the geometry is still worth building
        log_mod.logger.warning("could not read the sky and lights of %s: %s", game_map.name, exc)
        return None
    path = export_dir / EXTRAS_NAME
    try:
        path.write_text(json.dumps(extras.as_dict(), separators=(",", ":")), encoding="utf-8")
    except OSError as exc:
        log_mod.logger.warning("could not store the sky and lights of %s: %s", game_map.name, exc)
        return None
    return path


def build_library(
    session: Session,
    game_map: GameMap,
    blender: str,
    force: bool = False,
    res_8k: bool = False,
) -> Path:
    """Convert a map and build its library file. Slow, and safe to run off the main thread.

    A rebuild is made beside the library and moved into its place only when it
    is complete, so a linked scene keeps its path and never sees half a build.
    """
    library = prepare_library(session, game_map)
    if library.is_file() and not force:
        return library
    folder = library_path(session, game_map).parent
    folder.mkdir(parents=True, exist_ok=True)
    _remove_old_exports(folder)
    export_dir = folder / f"export-{os.getpid()}"
    shutil.rmtree(export_dir, ignore_errors=True)
    partial = folder / f"{game_map.name}.{os.getpid()}.new.blend"
    partial.unlink(missing_ok=True)
    resolved_pkg = _resolve_map_package(game_map, export_dir)
    try:
        glb = session.converter.export(resolved_pkg, game_map.world_path, export_dir)
    except Exception:
        shutil.rmtree(export_dir, ignore_errors=True)
        raise
    extras_path = _write_extras(session, game_map, export_dir, res_8k=res_8k, resolved_package=resolved_pkg)
    command = [blender, "--background", "--factory-startup", "--python", str(BUILD_SCRIPT), "--", str(glb), str(partial), game_map.name]
    if extras_path is not None:
        command.append(str(extras_path))
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=proc.creation_flags(),
        )
    except OSError as exc:
        shutil.rmtree(export_dir, ignore_errors=True)
        raise RuntimeError(f"Building {game_map.name} did not finish: {exc}") from exc
    proc.track(process)
    try:
        output, _ = process.communicate(timeout=BUILD_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        proc.kill_tree(process)
        process.communicate()
        raise RuntimeError(f"Building {game_map.name} did not finish: {exc}") from exc
    finally:
        proc.discard(process)
    if process.returncode != 0 or not partial.is_file():
        shutil.rmtree(export_dir, ignore_errors=True)
        partial.unlink(missing_ok=True)
        raise RuntimeError(failure_message(f"Building {game_map.name} failed", output))
    try:
        partial.replace(library)
    except OSError as exc:
        shutil.rmtree(export_dir, ignore_errors=True)
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"Could not store {game_map.name} in {library}: {exc}") from exc
    # The library packs its textures, so the converted files are no longer needed.
    shutil.rmtree(export_dir, ignore_errors=True)
    try:
        maplib.write_stamp(library.parent, maplib.stamp_for(Path(game_map.package), session.cache.game_version))
    except OSError:
        log_mod.logger.warning("could not write the build stamp for %s", game_map.name)
    invalidate_ui_caches()
    return library


class BuildJob:
    """One map build running on a worker thread. Nothing in it touches Blender data."""

    def __init__(self, session: Session, game_map: GameMap, force: bool = False, res_8k: bool = False):
        self.game_map = game_map
        self.force = force
        self.res_8k = bool(res_8k)
        self.started = time.monotonic()
        self.library: Path | None = None
        self.error = ""
        self.cancelled = False
        self._tracker = proc.Tracker()
        self._thread = threading.Thread(target=self._run, args=(session, bpy.app.binary_path), daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Stop now: the converter and background Blender are killed, and partial files are removed."""
        self.cancelled = True
        self._tracker.cancel()

    def _run(self, session: Session, blender: str) -> None:
        try:
            with proc.tracked(self._tracker):
                library = build_library(session, self.game_map, blender, force=self.force, res_8k=self.res_8k)
            if not self.cancelled:
                self.library = library
        except Exception as exc:  # reported on the main thread
            if not self.cancelled:
                self.error = str(exc)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    @property
    def elapsed(self) -> str:
        seconds = int(time.monotonic() - self.started)
        return f"{seconds // 60}:{seconds % 60:02d}"


def upgrade_map_lightmaps(
    session: Session,
    game_map: GameMap | str,
    blender: str | None = None,
    res_8k: bool = False,
) -> Path:
    """Add baked lightmaps to an existing cached map library in place.

    The lightmap atlas and vertex-layout mask are read from the map package, then
    a background Blender opens the cached library, renames the lightmap UV layers,
    injects the shared `CS2_Live_Lightmap` group, packs the 4K/8K DWAA EXR and
    saves beside it. Geometry is never re-exported, so this finishes in under a
    minute and linked scenes only need their library reloaded.
    """
    if blender is None:
        blender = bpy.app.binary_path
    if isinstance(game_map, str):
        name = game_map
        game_map = find_game_map(session, name) or GameMap(name, str(Path(session.install.maps_dir) / f"{name}.vpk"))
    library = library_path(session, game_map)
    if not library.is_file():
        raise RuntimeError(f"{game_map.name} has not been built yet. Add it to build it first.")
    folder = library.parent
    work_dir = folder / f"lightmap-{os.getpid()}"
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    partial = folder / f"{game_map.name}.{os.getpid()}.lightmap.new.blend"
    partial.unlink(missing_ok=True)
    try:
        outer_pkg = Path(game_map.package)
        resolved_pkg = _resolve_map_package(game_map, work_dir)
        extra_pkgs = (outer_pkg,) if resolved_pkg != outer_pkg and outer_pkg.is_file() else ()
        manifest = maplightmaps.extract(
            session.converter,
            resolved_pkg,
            game_map.name,
            work_dir / "extract",
            res=maplightmaps.resolution_from_flag(res_8k),
        )
        if manifest is None:
            raise RuntimeError(f"{game_map.name} has no baked lightmaps in its game files.")
        shader_specs = None
        try:
            extracted_shaders = mapshaders.extract_map_shaders(
                session.converter,
                Path(session.install.main_package),
                resolved_pkg,
                blend_dir=work_dir / "blend_textures",
                extra_packages=extra_pkgs,
            )
            if extracted_shaders:
                shader_specs = extracted_shaders
        except Exception as exc:
            log_mod.logger.warning("could not read map shaders of %s: %s", game_map.name, exc)
        exposure_info = None
        try:
            ent_text = session.converter.dump(resolved_pkg, f"maps/{game_map.name}/entities/default_ents.vents_c")
            exposure_info = maplights.exposure_from_entities(maplights.parse_entities(ent_text))
        except Exception as exc:
            log_mod.logger.warning("could not read exposure settings of %s: %s", game_map.name, exc)
        extras_path = work_dir / EXTRAS_NAME
        extras_payload = {
            "version": maplights.MANIFEST_VERSION,
            "lightmaps": manifest.as_dict(),
        }
        if shader_specs:
            extras_payload["shaders"] = shader_specs
        if exposure_info is not None:
            extras_payload["exposure"] = exposure_info
        extras_path.write_text(
            json.dumps(extras_payload, separators=(",", ":")),
            encoding="utf-8",
        )
        command = [
            blender,
            "--background",
            "--factory-startup",
            "--python",
            str(BUILD_SCRIPT),
            "--",
            "--lightmaps-only",
            str(library),
            str(partial),
            game_map.name,
            str(extras_path),
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=proc.creation_flags(),
            )
        except OSError as exc:
            raise RuntimeError(f"Upgrading {game_map.name} did not finish: {exc}") from exc
        proc.track(process)
        try:
            output, _ = process.communicate(timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            proc.kill_tree(process)
            process.communicate()
            raise RuntimeError(f"Upgrading {game_map.name} did not finish: {exc}") from exc
        finally:
            proc.discard(process)
        if process.returncode != 0 or not partial.is_file():
            partial.unlink(missing_ok=True)
            raise RuntimeError(failure_message(f"Upgrading {game_map.name} failed", output))
        try:
            partial.replace(library)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"Could not store {game_map.name} in {library}: {exc}") from exc
        try:
            maplib.write_stamp(folder, maplib.stamp_for(Path(game_map.package), session.cache.game_version))
        except OSError:
            log_mod.logger.warning("could not write the build stamp for %s", game_map.name)
        invalidate_ui_caches()
        return library
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        partial.unlink(missing_ok=True)


def maps_in_scene(scene: bpy.types.Scene) -> dict[str, bpy.types.Collection]:
    return {c[MAP_NAME_PROP]: c for c in scene.collection.children_recursive if MAP_NAME_PROP in c.keys()}


def missing_maps(*, use_cache: bool = True) -> dict[str, bpy.types.Library]:
    """Linked maps whose built file is gone: cleared, or from an older game version."""
    global _missing_maps_cache
    libraries = bpy.data.libraries
    if not libraries:
        _missing_maps_cache = None
        return {}
    libs_key = tuple((library.as_pointer(), library.filepath) for library in libraries)
    now = time.monotonic()
    if use_cache and _missing_maps_cache is not None:
        cached_key, cached_at, cached_found = _missing_maps_cache
        if cached_key == libs_key and (now - cached_at) < _UI_CACHE_TTL:
            return dict(cached_found)
    found = {}
    for library in libraries:
        path = Path(bpy.path.abspath(library.filepath))
        if path.parent.parent.name == "maps" and path.stem == path.parent.name and not path.is_file():
            found[path.stem] = library
    _missing_maps_cache = (libs_key, now, dict(found))
    return found


def relink_linked_maps(map_root: Path) -> int:
    """Point maps linked from an old version folder at their stable file, when it exists."""
    root = Path(map_root)
    relinked = 0
    for library in list(bpy.data.libraries):
        path = Path(bpy.path.abspath(library.filepath))
        if path.parent.parent.name != "maps" or path.stem != path.parent.name:
            continue
        target = root / path.parent.name / path.name
        if target == path or not target.is_file():
            continue
        library.filepath = str(target)
        try:
            library.reload()
        except RuntimeError:
            library.filepath = str(path)  # leave a file that still points where it did
            continue
        relinked += 1
    if relinked:
        invalidate_ui_caches()
    return relinked


def reload_map(name: str) -> bool:
    """Reload a linked map after its file was rebuilt. False when the scene holds a copy instead."""
    for library in bpy.data.libraries:
        path = Path(bpy.path.abspath(library.filepath))
        if path.parent.parent.name != "maps" or path.stem != name:
            continue
        try:
            library.reload()
        except RuntimeError:
            return False
        invalidate_ui_caches()
        return True
    return False


def remove_missing_map(name: str) -> None:
    """Drop a missing map's library, and the empty stand-ins Blender keeps for what it linked."""
    library = missing_maps(use_cache=False).get(name)
    if library is not None:
        bpy.data.libraries.remove(library)
        invalidate_ui_caches()


def add_map(context: bpy.types.Context, library: Path, name: str, link: bool) -> bpy.types.Collection | None:
    """Bring a built map into the scene, linked to its library file or as a local copy.

    A map already linked from a file that is gone is pointed at the new file instead,
    keeping its place in the scene; that returns None.
    """
    invalidate_ui_caches()
    missing = missing_maps(use_cache=False).get(name)
    if missing is not None:
        if link:
            missing.filepath = str(library)
            missing.reload()
            if name in maps_in_scene(context.scene):
                return None
            # Linked in another scene only: keep that one, and link the same map here.
            collection = next((c for c in bpy.data.collections if c.library == missing and c.name == name), None)
            if collection is not None:
                context.scene.collection.children.link(collection)
                return collection
        else:
            bpy.data.libraries.remove(missing)
    with bpy.data.libraries.load(str(library), link=link) as (source, target):
        if name not in source.collections:
            raise RuntimeError(f"{library.name} does not hold the map '{name}'. Rebuild it.")
        target.collections = [name]
    collection = target.collections[0]
    context.scene.collection.children.link(collection)
    return collection


def remove_map(scene: bpy.types.Scene, name: str) -> None:
    top = maps_in_scene(scene).get(name)
    if top is None:
        return
    invalidate_ui_caches()
    from . import mapcrop as mapcrop_mod
    from . import maplive as maplive_mod

    mapcrop_mod.forget_map(scene, name)
    maplive_mod.forget_map(scene, name)
    map_world = (
        scene.world
        if scene.world is not None
        and (scene.world.get(MAP_NAME_PROP) == name or scene.world.get("cs2rig_live_map") == name)
        else None
    )
    if map_world is not None:
        scene.world = None
    collections = [top, *top.children_recursive]
    objects = list(top.all_objects)
    datas = {obj.data for obj in objects if obj.data is not None}
    bpy.data.batch_remove(objects)
    bpy.data.batch_remove(collections)
    # Materials and textures are left for Blender to drop when the file is saved and reopened.
    bpy.data.batch_remove([data for data in datas if data.users == 0])
    if map_world is not None and map_world.users == 0:
        bpy.data.worlds.remove(map_world)
    # Copied maps own their probe worlds; linked ones live in the map's library.
    for world in list(bpy.data.worlds):
        if world.get(MAP_NAME_PROP) == name and world.library is None and (
            world.users == 0 or (world.users == 1 and world.use_fake_user)
        ):
            bpy.data.worlds.remove(world)
    # Environment-only maps pack local sky and probe images; drop the ones just freed.
    for image in list(bpy.data.images):
        if image.library is not None or image.users != 0:
            continue
        if (
            image.name == f"CS2 Sky {name}"
            or image.name.startswith(f"CS2 Probe {name} ")
            or image.name == f"CS2 Lightmap {name} irradiance"
        ):
            bpy.data.images.remove(image)
    if not maps_in_scene(scene):
        if bool(scene.get("cs2rig_auto_exposure")):
            scene.view_settings.exposure = 0.0
            if "cs2rig_auto_exposure" in scene.keys():
                del scene["cs2rig_auto_exposure"]
        if scene.get("cs2rig_auto_view_transform"):
            prev_vt = str(scene.get("cs2rig_auto_view_transform") or "AgX")
            if getattr(scene.view_settings, "view_transform", "") == "Khronos PBR Neutral":
                try:
                    scene.view_settings.view_transform = prev_vt
                    scene.view_settings.look = "None"
                except (TypeError, ValueError):
                    pass
            if "cs2rig_auto_view_transform" in scene.keys():
                del scene["cs2rig_auto_view_transform"]
        if bool(scene.get("cs2rig_auto_look")):
            if getattr(scene.view_settings, "view_transform", "") == "AgX" and getattr(
                scene.view_settings, "look", ""
            ) == "AgX - Medium High Contrast":
                try:
                    scene.view_settings.look = "None"
                except (TypeError, ValueError):
                    pass
            if "cs2rig_auto_look" in scene.keys():
                del scene["cs2rig_auto_look"]


def is_environment_only(collection: bpy.types.Collection | None) -> bool:
    """True for a Map Environment Only collection (sky, lights, fog, probes; no geometry)."""
    return bool(collection is not None and collection.get(ENV_ONLY_PROP))


def create_environment_map(context: bpy.types.Context, session: Session, game_map: GameMap) -> bpy.types.Collection:
    """Add a map's real sky, sun, lamps, fog, indoor probes and spots in a few seconds."""
    from . import maplive as maplive_mod

    return maplive_mod.add_map_environment(context, session, game_map)


def sky_world_name(name: str) -> str:
    return f"{SKY_WORLD_PREFIX}{name}"


def lights_collection(collection: bpy.types.Collection) -> bpy.types.Collection | None:
    return next((child for child in collection.children if child.name.endswith(LIGHTS_SUFFIX)), None)


def _layer_collection_for(view_layer: bpy.types.ViewLayer, collection: bpy.types.Collection):
    """The view layer entry that owns a collection, or None when this view layer does not show it."""
    pending = [view_layer.layer_collection]
    while pending:
        layer = pending.pop()
        if layer.collection == collection:
            return layer
        pending.extend(layer.children)
    return None


def _view_layers_using(collection: bpy.types.Collection):
    scenes = list(getattr(collection, "users_scene", ()) or ())
    active = getattr(bpy.context, "scene", None)
    if active is not None:
        scenes = [active, *[scene for scene in scenes if scene != active]]
    for scene in scenes:
        yield from scene.view_layers


def show_map_lights(collection: bpy.types.Collection, on: bool) -> bool:
    """Show or hide a map's lights, for a map that has them. False when it has none.

    A linked collection belongs to the map's library file, so Blender drops edits to
    its own hide flags when a saved scene is reopened. The view layer's entry for the
    lights collection is local to the scene, and excluding it there is saved.
    """
    from . import mapcrop as mapcrop_mod
    from . import maplive as maplive_mod

    if maplive_mod.has_live_lights(collection):
        # Live Lights drive the lighting; never re-enable the map's own lamps as well.
        maplive_mod.set_live_lights_visible(collection, on)
        lights = lights_collection(collection)
        if lights is not None:
            for view_layer in _view_layers_using(lights):
                layer = _layer_collection_for(view_layer, lights)
                if layer is not None:
                    layer.exclude = True
        mapcrop_mod.set_lights_visible(collection[MAP_NAME_PROP], False, collection)
        return True
    lights = lights_collection(collection)
    if lights is None:
        return False
    layers = [
        layer
        for view_layer in _view_layers_using(lights)
        if (layer := _layer_collection_for(view_layer, lights)) is not None
    ]
    for layer in layers:
        layer.exclude = not on
        if on:
            layer.hide_viewport = False
    if layers:
        if lights.library is None:
            lights.hide_viewport = not on
            lights.hide_render = not on
    else:
        lights.hide_viewport = not on
        lights.hide_render = not on
    # A cropped map keeps its lights in a local collection of their own.
    mapcrop_mod.set_lights_visible(collection[MAP_NAME_PROP], on, collection)
    return True


def map_lights_visible(collection: bpy.types.Collection) -> bool:
    """True when a map's own lights are shown in the view layer that holds them."""
    from . import maplive as maplive_mod

    live = maplive_mod.live_lights_for_collection(collection)
    if live is not None:
        return not live.hide_viewport
    lights = lights_collection(collection)
    if lights is None:
        return False
    for view_layer in _view_layers_using(lights):
        layer = _layer_collection_for(view_layer, lights)
        if layer is not None:
            return not layer.exclude and not layer.hide_viewport
    return not lights.hide_viewport and not lights.hide_render


def _map_world(name: str, library: Path | None, collection: bpy.types.Collection, link: bool) -> bpy.types.World | None:
    """The map's sky World from its library, linked or copied to match the map."""
    stored = collection.get(SKY_WORLD_PROP)
    expected = str(stored) if stored else sky_world_name(name)
    source_file = Path(bpy.path.abspath(collection.library.filepath)) if collection.library is not None else None
    for world in bpy.data.worlds:
        if world.get(MAP_NAME_PROP) != name:
            continue
        if world.get(WORLD_KIND_PROP, "sky") != "sky":
            continue
        if source_file is not None:
            if world.library is not None and Path(bpy.path.abspath(world.library.filepath)) == source_file:
                return world
        elif not link and world.library is None:
            return world
    if library is None:
        return None
    library = Path(bpy.path.abspath(str(library)))
    if not library.is_file():
        return None
    try:
        with bpy.data.libraries.load(str(library), link=link) as (source, target):
            if expected not in source.worlds:
                return None
            target.worlds = [expected]
    except (OSError, RuntimeError):
        return None
    return target.worlds[0] if target.worlds else None


def probe_worlds(collection: bpy.types.Collection) -> list[dict]:
    """The indoor cubemap worlds a built map carries, best first."""
    raw = collection.get(PROBE_WORLDS_PROP)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("world")]


def _stored_world(
    name: str,
    kind: str,
    index: int,
    world_name: str,
    library: Path | None,
    link: bool,
) -> bpy.types.World | None:
    """A map's sky or probe World from its library, linked or copied to match the map."""
    source_file = Path(bpy.path.abspath(str(library))) if library is not None else None
    for world in bpy.data.worlds:
        if world.get(MAP_NAME_PROP) != name or world.get(WORLD_KIND_PROP) != kind:
            continue
        if kind == "probe" and int(world.get(PROBE_INDEX_PROP, -1)) != index:
            continue
        if not link:
            if world.library is None:
                return world
        elif world.library is not None and Path(bpy.path.abspath(world.library.filepath)) == source_file:
            return world
    if library is None:
        return None
    library = Path(bpy.path.abspath(str(library)))
    if not library.is_file():
        return None
    try:
        with bpy.data.libraries.load(str(library), link=link) as (source, target):
            if world_name not in source.worlds:
                return None
            target.worlds = [world_name]
    except (OSError, RuntimeError):
        return None
    return target.worlds[0] if target.worlds else None


def apply_map_probes(
    scene: bpy.types.Scene,
    name: str,
    library: Path | None,
    collection: bpy.types.Collection,
    index: int | None = None,
) -> int | None:
    """Light the scene with one of this map's indoor cubemap HDRI probes.

    Returns the probe's array index, or None when the map was built without
    probes. `index` picks a probe; without it the most indoor one is used.
    """
    from . import maplive as maplive_mod

    probes = probe_worlds(collection)
    if not probes:
        return None
    fallback = probes[0] if index is None else None
    chosen = next((probe for probe in probes if int(probe.get("index", -1)) == index), fallback)
    if chosen is None:
        return None
    link = collection.library is not None
    source = Path(bpy.path.abspath(collection.library.filepath)) if collection.library is not None else library
    if source is None and is_environment_only(collection):
        source = maplive_mod.env_library(collection)
    world = _stored_world(name, "probe", int(chosen["index"]), str(chosen["world"]), source, link)
    if world is None:
        return None
    maplive_mod.reset(scene, name, collection, restore_indirect=False)
    prev_world = scene.world
    scene.world = world
    _cleanup_displaced_world(scene, prev_world, world)
    show_map_lights(collection, True)
    return int(chosen["index"])


def _plain_world() -> bpy.types.World:
    world = bpy.data.worlds.get(SKY_WORLD) or bpy.data.worlds.new(SKY_WORLD)
    world.color = SKY_COLOUR
    # A world with nodes ignores its plain colour.
    for node in world.node_tree.nodes if world.node_tree else ():
        if node.type == "BACKGROUND":
            node.inputs["Color"].default_value = (*SKY_COLOUR, 1.0)
            node.inputs["Strength"].default_value = SKY_STRENGTH
    return world


def _is_factory_default_world(world: bpy.types.World) -> bool:
    """True for Blender's untouched startup 'World' (plain grey Background, no images or links)."""
    if world.library is not None or world.name != "World" or world.get(MAP_NAME_PROP):
        return False
    tree = world.node_tree
    if tree is None:
        return True
    if any(n.type not in ("BACKGROUND", "OUTPUT_WORLD") for n in tree.nodes):
        return False
    bg = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None or bg.inputs["Color"].is_linked or bg.inputs["Strength"].is_linked:
        return False
    col = bg.inputs["Color"].default_value
    return abs(col[0] - 0.050876) < 0.01 and abs(col[1] - 0.050876) < 0.01 and abs(col[2] - 0.050876) < 0.01


def _is_replaceable_world(world: bpy.types.World | None) -> bool:
    """True for Blender's factory default world or any CS2 Rigs-managed world."""
    if world is None:
        return True
    if _is_factory_default_world(world) or world.name == SKY_WORLD:
        return True
    return bool(
        world.get("cs2rig_studio_world")
        or world.get("cs2rig_hdri")
        or world.get("cs2rig_hdri_world")
        or world.get(MAP_NAME_PROP)
        or world.get("cs2rig_live_map")
    )


def _cleanup_displaced_world(
    scene: bpy.types.Scene,
    prev_world: bpy.types.World | None,
    new_world: bpy.types.World | None,
) -> None:
    """Sync film_transparent and purge displaced 0-user CS2 HDRI / Studio worlds."""
    try:
        from . import hdri as hdri_mod

        hdri_mod.sync_film_transparent(scene)
    except Exception:
        pass
    if (
        prev_world is None
        or prev_world is new_world
        or getattr(prev_world, "library", None) is not None
        or getattr(prev_world, "users", 1) != 0
    ):
        return
    if prev_world.get("cs2rig_hdri"):
        freed_images: list[bpy.types.Image] = []
        tree = getattr(prev_world, "node_tree", None)
        if tree is not None:
            for node in tree.nodes:
                if getattr(node, "type", "") == "TEX_IMAGE" and getattr(node, "image", None) is not None:
                    if node.image not in freed_images:
                        freed_images.append(node.image)
        blur_name = str(prev_world.get("cs2rig_hdri_blur_image") or "")
        if blur_name:
            blur_img = bpy.data.images.get(blur_name)
            if blur_img is not None and blur_img not in freed_images:
                freed_images.append(blur_img)
        try:
            bpy.data.worlds.remove(prev_world)
        except Exception:
            return
        for img in freed_images:
            if getattr(img, "library", None) is None and getattr(img, "users", 1) == 0:
                try:
                    bpy.data.images.remove(img)
                except Exception:
                    pass
    elif prev_world.get("cs2rig_studio_world"):
        try:
            bpy.data.worlds.remove(prev_world)
        except Exception:
            pass


def _apply_sky_exposure(
    scene: bpy.types.Scene,
    world: bpy.types.World | None,
    collection: bpy.types.Collection | None,
) -> None:
    """Apply the map's calibrated exposure EV offset and Khronos PBR Neutral parity when using defaults."""
    ev = 0.0
    if world is not None and SKY_EXPOSURE_EV_PROP in world.keys():
        ev = float(world[SKY_EXPOSURE_EV_PROP])
    elif collection is not None and SKY_EXPOSURE_EV_PROP in collection.keys():
        ev = float(collection[SKY_EXPOSURE_EV_PROP])
    current = float(scene.view_settings.exposure)
    if abs(current) < 1e-4 or bool(scene.get("cs2rig_auto_exposure")):
        scene.view_settings.exposure = ev
        if abs(ev) >= 1e-4:
            scene["cs2rig_auto_exposure"] = True
        elif "cs2rig_auto_exposure" in scene.keys():
            del scene["cs2rig_auto_exposure"]
    vt = getattr(scene.view_settings, "view_transform", "")
    look = getattr(scene.view_settings, "look", "")
    if (vt == "AgX" and look in ("None", "NONE")) or bool(scene.get("cs2rig_auto_view_transform")):
        try:
            scene.view_settings.view_transform = "Khronos PBR Neutral"
            scene.view_settings.look = "None"
            scene["cs2rig_auto_view_transform"] = str(scene.get("cs2rig_auto_view_transform") or "AgX")
            if "cs2rig_auto_look" in scene.keys():
                del scene["cs2rig_auto_look"]
        except (TypeError, ValueError):
            if vt == "AgX" and look in ("None", "NONE"):
                try:
                    scene.view_settings.look = "AgX - Medium High Contrast"
                    scene["cs2rig_auto_look"] = True
                except (TypeError, ValueError):
                    pass


def add_sky(
    scene: bpy.types.Scene,
    name: str = "",
    library: Path | None = None,
    collection: bpy.types.Collection | None = None,
    link: bool = True,
    use_map: bool = True,
) -> bool:
    """Give a scene without a custom world a sky, using the map's own when it has one.

    `use_map` also shows the map's lights; with it off the old plain sky is used
    and the lights stay hidden, which keeps a linked map's geometry cheap.
    """
    if collection is not None:
        show_map_lights(collection, use_map)
    if scene.world is not None:
        replaceable = (
            _is_replaceable_world(scene.world)
            if use_map
            else (_is_factory_default_world(scene.world) or scene.world.name == SKY_WORLD)
        )
        if not replaceable:
            return False
    world = None
    if use_map and collection is not None and name:
        world = _map_world(name, library, collection, link)
    if world is None:
        world = _plain_world()
    prev_world = scene.world
    scene.world = world
    _cleanup_displaced_world(scene, prev_world, world)
    if use_map and collection is not None and name and world is not None and world.get(MAP_NAME_PROP) == name:
        _apply_sky_exposure(scene, world, collection)
        from . import maplive as maplive_mod

        maplive_mod.initialize(scene, name, collection)
    return True


def apply_map_sky(
    scene: bpy.types.Scene,
    name: str,
    library: Path | None,
    collection: bpy.types.Collection,
) -> bool:
    """Put this map's real sky in the scene and show its lights again."""
    from . import maplive as maplive_mod

    maplive_mod.reset(scene, name, collection, restore_indirect=False)
    source = library
    if source is None and is_environment_only(collection):
        source = maplive_mod.env_library(collection)
    world = _map_world(name, source, collection, collection.library is not None)
    if world is None:
        return False
    prev_world = scene.world
    scene.world = world
    _cleanup_displaced_world(scene, prev_world, world)
    _apply_sky_exposure(scene, world, collection)
    show_map_lights(collection, True)
    maplive_mod.initialize(scene, name, collection)
    return True
