"""Wrapper around Source2Viewer-CLI (ValveResourceFormat, MIT). No Blender imports here.

Facts this wrapper relies on, checked against CS2 1.42.0.2 with CLI 21.2:
- An agent exported WITHOUT animations has no skeleton at all, so every model
  export asks for at least one clip.
- Clips are standalone files in the package; the CLI resolves them onto the
  model. A clip's glTF animation name is its package path without extension.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote

from . import proc, vpk
from .vpk import PackageEntry

CLI_NAME = "Source2Viewer-CLI.exe" if sys.platform == "win32" else "Source2Viewer-CLI"
ENV_CLI = "CS2RIG_S2V_CLI"
EXPORT_TIMEOUT = 1800
STAGING_MARK = ".partial-"  # what 0.2.x called its staging folders, still cleaned up
STAGING_PREFIX = "s"  # this version's staging folders are '.s<id>': a short path adds no length
STAGING_MAX_AGE = 2 * EXPORT_TIMEOUT  # seconds before a staging folder counts as abandoned


class ConverterError(RuntimeError):
    pass


def failure_message(what: str, output: str, lines: int = 8) -> str:
    """A failure with the tool's last words on the first line, where Blender's status bar shows them."""
    tail = [line.strip() for line in output.strip().splitlines() if line.strip()][-lines:]
    if not tail:
        return f"{what}, without saying why."
    return f"{what}: {tail[-1]}" + ("\n" + "\n".join(tail[:-1]) if len(tail) > 1 else "")


def find_cli(override: str | os.PathLike | None = None) -> Path | None:
    """A converter the user pointed at, through the preferences or the environment."""
    for candidate in (override, os.environ.get(ENV_CLI)):
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_dir():
            path = path / CLI_NAME
        if path.is_file():
            return path
    return None


def parse_listing(text: str) -> list[PackageEntry]:
    """Parse `--vpk_list` lines: 'some/path.vmdl_c CRC:00d9a1dcca size:563655'."""
    entries = []
    for line in text.splitlines():
        head, sep, tail = line.rpartition(" CRC:")
        if not sep:
            continue
        _, _, size = tail.partition("size:")
        try:
            entries.append(PackageEntry(head.strip(), int(size.strip())))
        except ValueError:
            continue
    return entries


def exported_path(out_dir: Path, path: str, suffix: str = ".glb") -> Path:
    """Where the converter writes 'a/b.vmdl_c', 'maps/x.vmap_c' or 'a/t.vtex_c' under `out_dir`."""
    return out_dir / Path(path.removesuffix("_c")).with_suffix(suffix)


def slice_index(path: Path, stem: str) -> int | None:
    """The slice number in a texture-array export, or None for an unrelated file.

    Source2Viewer names a single-slice array 'name.exr' and a longer one
    'name_f00.exr', 'name_f01.exr' and so on.
    """
    name = Path(path).stem
    if name == stem:
        return 0
    prefix = stem + "_f"
    if not name.startswith(prefix):
        return None
    try:
        return int(name[len(prefix):])
    except ValueError:
        return None


def exported_slices(out_dir: Path, path: str, suffix: str = ".exr") -> dict[int, Path]:
    """Slices of a texture array already exported under `out_dir`, by array index."""
    base = Path(path.removesuffix("_c"))
    folder = Path(out_dir) / base.parent
    if not folder.is_dir():
        return {}
    found = {}
    wants = suffix.lower()
    for candidate in folder.iterdir():
        if candidate.suffix.lower() != wants:
            continue
        index = slice_index(candidate, base.stem)
        if index is not None:
            found.setdefault(index, candidate)
    return found

WINDOWS_MAX_PATH = 259  # characters; Blender cannot open longer paths even with Windows long paths on


def _too_long(path: Path) -> str:
    """A path Windows cannot open, said plainly, before any work is done."""
    return (
        f"The path for {path.name} is {len(str(path))} characters, longer than Windows allows ({WINDOWS_MAX_PATH}). "
        "Choose a shorter Cache Folder in the add-on preferences, such as C:\\cs2-rigs."
    )


def _missing_output(result: Path, path: str, package: Path) -> str:
    """Why a conversion left no file: usually a path too long for Windows, otherwise the file is not in the package."""
    if sys.platform == "win32" and len(str(result)) > WINDOWS_MAX_PATH:
        return _too_long(result)
    return f"The converter finished but did not write {result.name}. Is '{path}' in {package.name}?"


def _remove_abandoned(parent: Path) -> None:
    """Delete staging folders a killed run left behind, once they are old enough to be safe."""
    patterns = (f".{STAGING_PREFIX}*", f"*{STAGING_MARK}*")
    for pattern in patterns:
        for old in parent.glob(pattern):
            try:
                abandoned = time.time() - old.stat().st_mtime > STAGING_MAX_AGE
            except OSError:
                continue
            if abandoned and old.is_dir():
                shutil.rmtree(old, ignore_errors=True)


def _glb_external_uris(glb_path: Path) -> list[str] | None:
    """Return external non-data image URIs from a binary glTF 2.0 `.glb` JSON chunk, or None if not binary GLB."""
    try:
        with open(glb_path, "rb") as handle:
            header = handle.read(12)
            if len(header) < 12 or header[:4] != b"glTF":
                return None
            chunk_hdr = handle.read(8)
            if len(chunk_hdr) < 8:
                return None
            chunk_len, chunk_type = struct.unpack("<I4s", chunk_hdr)
            if chunk_type != b"JSON" or chunk_len > 64 * 1024 * 1024:
                return None
            raw = handle.read(chunk_len)
        doc = json.loads(raw.decode("utf-8", errors="replace"))
    except (OSError, ValueError, struct.error):
        return None
    if not isinstance(doc, dict):
        return []
    uris: list[str] = []
    for entry in doc.get("images") or ():
        if not isinstance(entry, dict):
            continue
        uri = entry.get("uri")
        if isinstance(uri, str) and uri and not uri.startswith("data:"):
            uris.append(unquote(uri))
    return uris


def _glb_sidecars_complete(glb_path: Path) -> bool:
    """True when `glb_path` exists and every external image URI it references is present on disk."""
    if not glb_path.is_file():
        return False
    uris = _glb_external_uris(glb_path)
    if not uris:
        return True
    base = glb_path.parent
    for uri in uris:
        if not (base / uri).is_file():
            return False
    return True


def _copy_glb_with_sidecars(staged: Path, target: Path, staging_root: Path, out_root: Path) -> None:
    """Copy `staged` `.glb` and all its referenced sidecar textures atomically into `target.parent`."""
    staging_res = staging_root.resolve()
    out_res = out_root.resolve()
    uris = _glb_external_uris(staged)
    target.parent.mkdir(parents=True, exist_ok=True)

    if uris is None:
        # Non-binary GLB (e.g. unit-test stub): preserve any sibling image files in `staged.parent`.
        for sib in staged.parent.iterdir():
            if not sib.is_file() or sib.suffix.lower() not in (".png", ".jpg", ".jpeg", ".exr", ".tga"):
                continue
            dst_sib = target.parent / sib.name
            tmp_sib = proc.temp_name(dst_sib)
            try:
                shutil.copy2(sib, tmp_sib)
                proc.replace_file(tmp_sib, dst_sib)
            except OSError:
                tmp_sib.unlink(missing_ok=True)
                if not dst_sib.is_file():
                    raise
    else:
        for uri in dict.fromkeys(uris):
            src_img = (staged.parent / uri).resolve()
            try:
                src_img.relative_to(staging_res)
            except ValueError:
                continue
            if not src_img.is_file():
                continue
            dst_img = (target.parent / uri).resolve()
            try:
                dst_img.relative_to(out_res)
            except ValueError:
                continue
            dst_img.parent.mkdir(parents=True, exist_ok=True)
            tmp_img = proc.temp_name(dst_img)
            try:
                shutil.copy2(src_img, tmp_img)
                proc.replace_file(tmp_img, dst_img)
            except OSError:
                tmp_img.unlink(missing_ok=True)
                if not dst_img.is_file():
                    raise

    tmp_glb = proc.temp_name(target)
    try:
        shutil.copy2(staged, tmp_glb)
        proc.replace_file(tmp_glb, target)
    except OSError:
        tmp_glb.unlink(missing_ok=True)
        if not target.is_file():
            raise


class Converter:
    def __init__(self, cli: Path):
        self.cli = Path(cli)

    def tag(self) -> str:
        """Identifies this converter build; exports from different builds are kept apart."""
        try:
            stat = self.cli.stat()
        except OSError:
            return "unknown"
        return hashlib.sha1(f"{stat.st_size}-{stat.st_mtime_ns}".encode()).hexdigest()[:8]

    def _run(self, args: list[str], timeout: float) -> str:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            process = subprocess.Popen(
                [str(self.cli), *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
        except OSError as exc:
            raise ConverterError(f"Could not start the converter: {exc}") from exc
        proc.track(process)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            proc.kill_tree(process)
            process.communicate()
            raise ConverterError(f"The converter did not finish within {timeout:.0f} s.") from exc
        finally:
            proc.discard(process)
        if process.returncode != 0:
            raise ConverterError(failure_message("The converter failed", (stdout or "") + (stderr or "")))
        return stdout or ""

    def list_package(self, package: Path, path_filter: str = "", extensions: str = "") -> list[PackageEntry]:
        pkg = Path(package)
        if vpk.is_vpk(pkg):
            try:
                return vpk.list_entries(pkg, path_filter=path_filter, extensions=extensions)
            except (vpk.VpkError, OSError):
                pass
        args = ["-i", str(package), "--vpk_list"]
        if path_filter:
            args += ["-f", path_filter]
        if extensions:
            args += ["-e", extensions]
        return parse_listing(self._run(args, timeout=300))

    def read_text(self, package: Path, path: str, work_dir: Path) -> str:
        """The contents of one plain text file inside a package."""
        pkg = Path(package)
        if vpk.is_vpk(pkg):
            try:
                return vpk.read_text(pkg, path)
            except (vpk.VpkError, OSError):
                pass
        self._run(["-i", str(package), "-o", str(work_dir), "-f", path], timeout=300)
        try:
            return (work_dir / path).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            raise ConverterError(f"'{path}' could not be read from {package.name}: {exc}") from exc

    def dump(self, package: Path, path: str) -> str:
        """Everything the converter can print about one resource, as text."""
        return self._run(["-i", str(package), "-f", path, "-a"], timeout=300)

    def dump_block(self, package: Path, path: str, block: str) -> str:
        """One named block (such as DATA) of a compiled resource, as text."""
        return self._run(["-i", str(package), "-f", path, "-b", block], timeout=300)

    def decompile_file(self, package: Path, rel_path: str, out_dir: Path) -> Path:
        """Decompile one compiled resource (such as a .vmat_c) to text in `out_dir`, reusing cached output."""
        norm = rel_path.replace("\\", "/")
        compiled = norm if norm.endswith("_c") else norm + "_c"
        suffix = Path(compiled.removesuffix("_c")).suffix
        return self._convert(package, compiled, Path(out_dir), suffix, [])

    def stream(self, args: list[str], timeout: float):
        """Run the converter and yield its output line by line, for dumps too large to hold."""
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            process = subprocess.Popen(
                [str(self.cli), *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
        except OSError as exc:
            raise ConverterError(f"Could not start the converter: {exc}") from exc
        proc.track(process)
        started = time.monotonic()
        try:
            for line in process.stdout:
                if time.monotonic() - started > timeout:
                    raise ConverterError(f"The converter did not finish within {timeout:.0f} s.")
                yield line
            if process.wait(timeout=60) != 0:
                raise ConverterError(f"The converter failed with exit code {process.returncode}.")
        finally:
            if process.poll() is None:
                proc.kill_tree(process)
            proc.discard(process)
            process.stdout.close()

    def export_clip(self, package: Path, clip: str, out_dir: Path, compose_additive: bool = False) -> Path:
        """Export one animation clip on its own skeleton to .glb.

        A clip exported with a model is found through the model's animation graphs,
        and clips no graph uses any more come out empty. Exported alone, every clip
        converts, and its bone tracks are the same as on the model.
        """
        options = ["--gltf_export_format", "glb"]
        if compose_additive:
            options.append("--gltf_compose_additive")
        return self._convert(package, clip + ".vnmclip_c", out_dir, ".glb", options)

    def export_clip_folder(self, package: Path, folder: str, out_dir: Path, compose_additive: bool = False) -> None:
        """Export every clip under a folder in one run, much faster than one run per clip."""
        n_threads = min(8, os.cpu_count() or 4)
        args = [
            "-i",
            str(package),
            "-o",
            str(out_dir),
            "-d",
            "-f",
            folder.rstrip("/") + "/",
            "-e",
            "vnmclip_c",
            "--threads",
            str(n_threads),
            "--gltf_export_format",
            "glb",
        ]
        if compose_additive:
            args.append("--gltf_compose_additive")
        self._run(args, timeout=EXPORT_TIMEOUT)

    def dump_folder_block(self, package: Path, folder: str, extension: str, block: str) -> str:
        """One named block of every resource of one type under a folder, as one text."""
        return self._run(["-i", str(package), "-f", folder, "-e", extension, "-b", block], timeout=600)

    def dump_folder(self, package: Path, folder: str, extension: str) -> str:
        """The data block of every resource of one type under a folder, as one text."""
        return self.dump_folder_block(package, folder, extension, "DATA")

    def _convert(self, package: Path, path: str, out_dir: Path, suffix: str, options: list[str]) -> Path:
        """Decompile one resource into `out_dir`; return the converted file.

        A finished conversion is reused. A new one is written to a staging folder and
        moved into place only when the converter succeeds, so an interrupted run
        never leaves a half-written file that looks finished. The staging folder's
        name is short: the path already has to fit Windows, and the old name added
        22 characters to it.
        """
        result = exported_path(out_dir, path, suffix)
        if result.is_file() and (suffix != ".glb" or _glb_sidecars_complete(result)):
            return result
        if sys.platform == "win32" and len(str(result)) > WINDOWS_MAX_PATH:
            raise ConverterError(_too_long(result))
        # Staging is per process and thread, so two Blenders converting the same thing cannot collide.
        staging = out_dir.parent / proc.staging_name(STAGING_PREFIX)
        try:
            out_dir.parent.mkdir(parents=True, exist_ok=True)
            _remove_abandoned(out_dir.parent)
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir()
            self._run(["-i", str(package), "-o", str(staging), "-d", "-f", path, *options], timeout=EXPORT_TIMEOUT)
            staged = exported_path(staging, path, suffix)
            if not staged.is_file():
                raise ConverterError(_missing_output(result, path, package))
            try:
                staging.replace(out_dir)
            except OSError:
                if result.is_file() and (suffix != ".glb" or _glb_sidecars_complete(result)):
                    pass  # another Blender finished the same conversion first
                else:
                    # The folder was there but held no finished file (or missing sidecars); add ours to it
                    # rather than deleting whatever another Blender may be writing.
                    shutil.copytree(staging, out_dir, dirs_exist_ok=True)
                    if not result.is_file():
                        raise
        except OSError as exc:
            raise ConverterError(f"Could not store the converted files in {out_dir}: {exc}") from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return result

    def export(self, package: Path, path: str, out_dir: Path, clips: tuple[str, ...] = (), materials: bool = True) -> Path:
        """Export one compiled model or map to .glb in `out_dir`; return the .glb path."""
        options = ["--gltf_export_format", "glb"]
        if clips:
            options += ["--gltf_export_animations", "--gltf_animation_list", ",".join(clips)]
        if materials:
            options += ["--gltf_export_materials", "--gltf_textures_adapt"]
        return self._convert(package, path, out_dir, ".glb", options)

    def export_models_batch(
        self,
        package: Path,
        paths: list[str] | tuple[str, ...],
        out_dir_fn,
        *,
        materials: bool = True,
        threads: int | None = None,
    ) -> dict[str, Path]:
        """Export multiple compiled models to `.glb` in batched multi-threaded CLI runs.

        Already-cached `.glb` files are returned immediately without starting the
        converter. Missing models are chunked safely under Windows command-line
        limits and exported in one multi-threaded invocation per chunk, falling
        back per-item only if a chunk fails so one bad model never breaks the batch.
        """
        unique = list(dict.fromkeys(paths))
        results: dict[str, Path] = {}
        missing: list[tuple[str, Path, Path]] = []
        for path in unique:
            out_dir = Path(out_dir_fn(path))
            target = exported_path(out_dir, path, ".glb")
            if target.is_file() and (not materials or _glb_sidecars_complete(target)):
                results[path] = target
                continue
            if sys.platform == "win32" and len(str(target)) > WINDOWS_MAX_PATH:
                raise ConverterError(_too_long(target))
            missing.append((path, out_dir, target))

        if not missing:
            return results
        if len(missing) == 1:
            path, out_dir, _target = missing[0]
            results[path] = self.export(package, path, out_dir, clips=(), materials=materials)
            return results

        n_threads = threads if threads is not None else min(8, os.cpu_count() or 4)
        chunks: list[list[tuple[str, Path, Path]]] = []
        current: list[tuple[str, Path, Path]] = []
        current_len = 0
        for item in missing:
            item_len = len(item[0]) + (1 if current else 0)
            if current and current_len + item_len > 4000:
                chunks.append(current)
                current = [item]
                current_len = len(item[0])
            else:
                current.append(item)
                current_len += item_len
        if current:
            chunks.append(current)

        for chunk in chunks:
            parent = chunk[0][1].parent
            staging = parent / proc.staging_name(STAGING_PREFIX)
            chunk_failed = False
            try:
                parent.mkdir(parents=True, exist_ok=True)
                _remove_abandoned(parent)
                shutil.rmtree(staging, ignore_errors=True)
                staging.mkdir()
                args = [
                    "-i",
                    str(package),
                    "-o",
                    str(staging),
                    "-d",
                    "-f",
                    ",".join(item[0] for item in chunk),
                    "--threads",
                    str(n_threads),
                    "--gltf_export_format",
                    "glb",
                ]
                if materials:
                    args += ["--gltf_export_materials", "--gltf_textures_adapt"]
                self._run(args, timeout=EXPORT_TIMEOUT)
                for path, out_dir, target in chunk:
                    staged = exported_path(staging, path, ".glb")
                    if not staged.is_file():
                        try:
                            results[path] = self.export(package, path, out_dir, clips=(), materials=materials)
                        except ConverterError:
                            pass
                        continue
                    _copy_glb_with_sidecars(staged, target, staging, out_dir)
                    results[path] = target
            except (ConverterError, OSError):
                chunk_failed = True
            finally:
                shutil.rmtree(staging, ignore_errors=True)

            if chunk_failed:
                for path, out_dir, _target in chunk:
                    if path in results:
                        continue
                    try:
                        results[path] = self.export(package, path, out_dir, clips=(), materials=materials)
                    except ConverterError:
                        pass

        return results

    def export_animations(self, package: Path, model_path: str, out_dir: Path) -> Path:
        """Export one model with all its animation clips as .glb (skeleton and clips, no textures)."""
        compiled = model_path if model_path.endswith("_c") else model_path + "_c"
        return self._convert(
            package,
            compiled,
            out_dir,
            ".glb",
            ["--gltf_export_format", "glb", "--gltf_export_animations"],
        )

    def export_texture(self, package: Path, path: str, out_dir: Path, suffix: str = ".png", raw: bool = False) -> Path:
        """Convert one compiled texture in `out_dir`; return the image. Float textures come out as .exr.

        Set `raw` to keep the stored channels untouched (needed for HemiOctAnisoRoughness textures
        that Source2Viewer's automatic decoder otherwise misinterprets).
        """
        options = ["--texture_decode_flags", "none"] if raw else []
        return self._convert(package, path, out_dir, suffix, options)

    def export_textures_batch(
        self,
        package: Path,
        paths: list[str] | tuple[str, ...],
        out_dir_fn,
        suffix_fn,
        raw: bool = False,
        threads: int | None = None,
    ) -> dict[str, Path]:
        """Convert multiple textures in batched multi-threaded converter runs.

        Already-cached textures are returned immediately without starting the
        converter. Uncached textures are grouped into chunks safe for Windows
        command-line limits, decoded into a staging folder, and moved atomically
        into each texture's own cache directory.
        """
        unique = list(dict.fromkeys(paths))
        results: dict[str, Path] = {}
        missing: list[tuple[str, Path, str, Path]] = []
        for path in unique:
            out_dir = Path(out_dir_fn(path))
            suffix = suffix_fn(path)
            target = exported_path(out_dir, path, suffix)
            if target.is_file():
                results[path] = target
                continue
            if sys.platform == "win32" and len(str(target)) > WINDOWS_MAX_PATH:
                raise ConverterError(_too_long(target))
            missing.append((path, out_dir, suffix, target))

        if not missing:
            return results
        if len(missing) == 1:
            path, out_dir, suffix, _target = missing[0]
            results[path] = self.export_texture(package, path, out_dir, suffix, raw=raw)
            return results

        n_threads = threads if threads is not None else min(8, os.cpu_count() or 4)
        chunks: list[list[tuple[str, Path, str, Path]]] = []
        current: list[tuple[str, Path, str, Path]] = []
        current_len = 0
        for item in missing:
            item_len = len(item[0]) + (1 if current else 0)
            if current and current_len + item_len > 4000:
                chunks.append(current)
                current = [item]
                current_len = len(item[0])
            else:
                current.append(item)
                current_len += item_len
        if current:
            chunks.append(current)

        for chunk in chunks:
            parent = chunk[0][1].parent
            staging = parent / proc.staging_name(STAGING_PREFIX)
            try:
                parent.mkdir(parents=True, exist_ok=True)
                _remove_abandoned(parent)
                shutil.rmtree(staging, ignore_errors=True)
                staging.mkdir()
                args = [
                    "-i",
                    str(package),
                    "-o",
                    str(staging),
                    "-d",
                    "-f",
                    ",".join(item[0] for item in chunk),
                    "--threads",
                    str(n_threads),
                ]
                if raw:
                    args += ["--texture_decode_flags", "none"]
                self._run(args, timeout=EXPORT_TIMEOUT)
                for path, _out_dir, suffix, target in chunk:
                    staged = exported_path(staging, path, suffix)
                    if not staged.is_file():
                        raise ConverterError(_missing_output(target, path, package))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        proc.replace_file(staged, target)
                    except OSError:
                        if not target.is_file():
                            raise
                    results[path] = target
            except OSError as exc:
                raise ConverterError(f"Could not store the converted files in {parent}: {exc}") from exc
            finally:
                shutil.rmtree(staging, ignore_errors=True)

        return results

    def export_texture_slices(
        self,
        package: Path,
        path: str,
        out_dir: Path,
        keep: set[int] | None = None,
        suffix: str = ".exr",
    ) -> dict[int, Path]:
        """Convert a texture array and copy only the wanted slices into `out_dir`.

        The converter writes every slice of an array, and a map's cubemap array
        can hold a hundred of them. They are decoded into a staging folder and
        only `keep` is copied out, so a build does not leave gigabytes behind.
        Returns the copied files by array index.
        """
        path = path if path.endswith("_c") else path + "_c"
        existing = exported_slices(out_dir, path, suffix)
        if existing and (keep is None or keep.issubset(existing)):
            return {index: file for index, file in existing.items() if keep is None or index in keep}
        base = Path(path.removesuffix("_c"))
        result = Path(out_dir) / base.with_suffix(suffix)
        if sys.platform == "win32" and len(str(result)) > WINDOWS_MAX_PATH:
            raise ConverterError(_too_long(result))
        staging = Path(out_dir).parent / proc.staging_name(STAGING_PREFIX)
        try:
            Path(out_dir).parent.mkdir(parents=True, exist_ok=True)
            _remove_abandoned(Path(out_dir).parent)
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir()
            self._run(["-i", str(package), "-o", str(staging), "-d", "-f", path], timeout=EXPORT_TIMEOUT)
            staged = exported_slices(staging, path, suffix)
            if not staged:
                raise ConverterError(f"The converter finished but did not write the slices of {base.name}.")
            folder = Path(out_dir) / base.parent
            folder.mkdir(parents=True, exist_ok=True)
            copied = {}
            for index, file in staged.items():
                if keep is not None and index not in keep:
                    continue
                target = folder / file.name
                shutil.copy2(file, target)
                copied[index] = target
            return copied
        except OSError as exc:
            raise ConverterError(f"Could not store the converted files in {out_dir}: {exc}") from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def export_model(self, package: Path, model_path: str, out_dir: Path, clips: list[str], materials: bool) -> Path:
        """Export a model with the named clips. A model exported without a clip has no skeleton."""
        if not clips:
            raise ConverterError("A model export needs at least one clip, or it has no skeleton.")
        return self.export(package, model_path, out_dir, tuple(clips), materials)