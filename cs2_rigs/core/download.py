"""Download the pinned Source2Viewer-CLI release. No Blender imports here.

The version is pinned, and the archive is checked against a known SHA-256 before
anything is extracted, so an add-on update is what moves users to a new converter.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from .converter import CLI_NAME

CLI_VERSION = "21.2"
_CLI_DIR_PREFIX = "source2viewer-"
_RELEASE_URL = "https://github.com/ValveResourceFormat/ValveResourceFormat/releases/download"
# asset name -> SHA-256, from the release's published digests
_ASSETS = {
    "win32": ("cli-windows-x64.zip", "baf2c34a5d6a7b8424a9f67444823871bdf585f3a3be8d1bd1c2e92974da41ba"),
    "linux": ("cli-linux-x64.zip", "e097d2d69854fa28d2ae7bd3698de23fc922f64a89037abedb3ed8b34527f8ba"),
}


class DownloadError(RuntimeError):
    pass


def cli_dir(tools_dir: Path) -> Path:
    return tools_dir / f"{_CLI_DIR_PREFIX}{CLI_VERSION}"


def _valid_cli(path: Path) -> bool:
    # An empty file is what an interrupted copy can leave; it would only fail later.
    return path.is_file() and path.stat().st_size > 0


def installed_cli(tools_dir: Path) -> Path | None:
    path = cli_dir(tools_dir) / CLI_NAME
    return path if _valid_cli(path) else None


def cli_version_of(path: Path) -> str:
    """Return the version string from a managed `source2viewer-<ver>` path, or ''."""
    folder = path.parent.name if path.name == CLI_NAME else path.name
    if not folder.startswith(_CLI_DIR_PREFIX) or ".partial" in folder:
        return ""
    return folder[len(_CLI_DIR_PREFIX):]


def _version_sort_key(version: str) -> tuple[tuple[int, int | str], ...]:
    parts = [p for p in re.split(r"([0-9]+)", version) if p]
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts)


def any_installed_cli(tools_dir: Path) -> Path | None:
    """Return the pinned converter if installed, else the newest older managed build."""
    pinned = installed_cli(tools_dir)
    if pinned is not None:
        return pinned
    if not tools_dir.is_dir():
        return None
    candidates: list[tuple[tuple[tuple[int, int | str], ...], Path]] = []
    for entry in tools_dir.iterdir():
        if not entry.is_dir():
            continue
        version = cli_version_of(entry)
        if not version:
            continue
        exe = entry / CLI_NAME
        if _valid_cli(exe):
            candidates.append((_version_sort_key(version), exe))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def cleanup_old_clis(tools_dir: Path) -> list[Path]:
    """Delete older managed `source2viewer-*` folders once the pinned version is installed."""
    if installed_cli(tools_dir) is None or not tools_dir.is_dir():
        return []
    current = cli_dir(tools_dir)
    removed: list[Path] = []
    for entry in list(tools_dir.iterdir()):
        if not entry.is_dir() or entry == current:
            continue
        if not cli_version_of(entry):
            continue
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            removed.append(entry)
    return removed


def asset_for_platform(platform: str = sys.platform) -> tuple[str, str, str]:
    """Return (url, file name, sha256) for this platform."""
    key = "linux" if platform.startswith("linux") else platform
    if key not in _ASSETS:
        raise DownloadError(f"There is no converter download for this platform ({platform}).")
    name, digest = _ASSETS[key]
    return f"{_RELEASE_URL}/{CLI_VERSION}/{name}", name, digest


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def extract_verified(archive: Path, expected_sha256: str, destination: Path) -> None:
    """Check the archive's hash, then extract it into `destination` atomically."""
    actual = sha256_of(archive)
    if actual != expected_sha256:
        raise DownloadError("The converter download is damaged or not the expected file. Try again.")
    staging = destination.with_name(f"{destination.name}.{os.getpid()}.partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            root = staging.resolve()
            for member in bundle.infolist():
                target = (staging / member.filename).resolve()
                if root != target and root not in target.parents:
                    raise DownloadError("The converter archive contains an unsafe path.")
            bundle.extractall(staging)
        if not (staging / CLI_NAME).is_file():
            raise DownloadError(f"The converter archive does not contain {CLI_NAME}.")
        if sys.platform != "win32":
            os.chmod(staging / CLI_NAME, 0o755)
        shutil.rmtree(destination, ignore_errors=True)
        staging.replace(destination)
    except zipfile.BadZipFile as exc:
        raise DownloadError("The converter download is not a valid archive. Try again.") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def download_cli(
    tools_dir: Path,
    timeout: float = 60.0,
    on_progress: Callable[[int, int | None], None] | None = None,
    *,
    cleanup_old: bool = True,
) -> Path:
    """Download and unpack the pinned converter; return the path to the executable."""
    existing = installed_cli(tools_dir)
    if existing is not None:
        if cleanup_old:
            cleanup_old_clis(tools_dir)
        return existing
    url, name, digest = asset_for_platform()
    archive = tools_dir / f"{name}.{os.getpid()}.download"
    try:
        tools_dir.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "cs2-rigs"})
        with urllib.request.urlopen(request, timeout=timeout) as response, open(archive, "wb") as out:
            raw_len = response.headers.get("Content-Length") if response.headers else None
            total = int(raw_len) if raw_len and raw_len.isdigit() else None
            downloaded = 0
            if on_progress is not None:
                on_progress(0, total)
            while True:
                chunk = response.read(1 << 18)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(downloaded, total)
        extract_verified(archive, digest, cli_dir(tools_dir))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        raise DownloadError(f"Could not download the converter: {exc}") from exc
    finally:
        archive.unlink(missing_ok=True)
    if cleanup_old:
        cleanup_old_clis(tools_dir)
    return cli_dir(tools_dir) / CLI_NAME
