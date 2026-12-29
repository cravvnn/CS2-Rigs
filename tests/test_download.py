"""Unit tests for cs2_rigs.core.download (pinned Source2Viewer-CLI release)."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from core import converter, download


def test_pinned_cli_version_and_platform_digests():
    assert download.CLI_VERSION == "21.2"

    win_url, win_name, win_sha = download.asset_for_platform("win32")
    assert win_name == "cli-windows-x64.zip"
    assert win_url.endswith("/21.2/cli-windows-x64.zip")
    assert win_sha == "baf2c34a5d6a7b8424a9f67444823871bdf585f3a3be8d1bd1c2e92974da41ba"

    lin_url, lin_name, lin_sha = download.asset_for_platform("linux")
    assert lin_name == "cli-linux-x64.zip"
    assert lin_url.endswith("/21.2/cli-linux-x64.zip")
    assert lin_sha == "e097d2d69854fa28d2ae7bd3698de23fc922f64a89037abedb3ed8b34527f8ba"

    with pytest.raises(download.DownloadError):
        download.asset_for_platform("darwin")


def test_extract_verified_accepts_valid_archive_and_rejects_bad_digest(tmp_path: Path):
    archive = tmp_path / "cli.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(converter.CLI_NAME, b"binary-payload")
    expected = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert download.sha256_of(archive) == expected

    dest = download.cli_dir(tmp_path / "tools")
    assert download.installed_cli(tmp_path / "tools") is None
    download.extract_verified(archive, expected, dest)
    installed = download.installed_cli(tmp_path / "tools")
    assert installed == dest / converter.CLI_NAME
    assert installed.read_bytes() == b"binary-payload"

    with pytest.raises(download.DownloadError):
        download.extract_verified(archive, "0" * 64, dest)


def test_any_installed_cli_prefers_pinned_and_falls_back_newest_first(tmp_path: Path):
    tools = tmp_path / "tools"
    assert download.any_installed_cli(tools) is None

    # Ignore partial staging directories and empty placeholder binaries.
    partial = tools / "source2viewer-21.2.1234.partial"
    partial.mkdir(parents=True)
    (partial / converter.CLI_NAME).write_bytes(b"partial")
    empty = tools / "source2viewer-21.1"
    empty.mkdir(parents=True)
    (empty / converter.CLI_NAME).write_bytes(b"")
    assert download.any_installed_cli(tools) is None

    # With two older builds present, pick the newest older build.
    old_20 = tools / "source2viewer-20.9"
    old_20.mkdir(parents=True)
    (old_20 / converter.CLI_NAME).write_bytes(b"cli-20.9")
    old_21 = tools / "source2viewer-21.1"
    (old_21 / converter.CLI_NAME).write_bytes(b"cli-21.1")
    fallback = download.any_installed_cli(tools)
    assert fallback == old_21 / converter.CLI_NAME
    assert download.cli_version_of(fallback) == "21.1"

    # Once the pinned build exists, prefer it over older builds.
    pinned = download.cli_dir(tools)
    pinned.mkdir(parents=True)
    (pinned / converter.CLI_NAME).write_bytes(b"cli-pinned")
    chosen = download.any_installed_cli(tools)
    assert chosen == pinned / converter.CLI_NAME
    assert download.cli_version_of(chosen) == download.CLI_VERSION


def test_cleanup_old_clis_only_runs_when_pinned_is_present(tmp_path: Path):
    tools = tmp_path / "tools"
    old_21 = tools / "source2viewer-21.1"
    old_21.mkdir(parents=True)
    (old_21 / converter.CLI_NAME).write_bytes(b"old")
    unrelated = tools / "other-tool"
    unrelated.mkdir(parents=True)
    partial = tools / "source2viewer-21.2.99.partial"
    partial.mkdir(parents=True)

    # Without the pinned build, nothing is deleted.
    assert download.cleanup_old_clis(tools) == []
    assert old_21.is_dir()

    # Once the pinned build exists, only older managed source2viewer-* builds are deleted.
    pinned = download.cli_dir(tools)
    pinned.mkdir(parents=True)
    (pinned / converter.CLI_NAME).write_bytes(b"new")
    removed = download.cleanup_old_clis(tools)
    assert removed == [old_21]
    assert not old_21.exists()
    assert pinned.is_dir()
    assert unrelated.is_dir()
    assert partial.is_dir()


def test_download_cli_reports_progress_and_respects_cleanup_flag(tmp_path: Path, monkeypatch):
    tools = tmp_path / "tools"
    old_21 = tools / "source2viewer-21.1"
    old_21.mkdir(parents=True)
    (old_21 / converter.CLI_NAME).write_bytes(b"old")

    archive_path = tmp_path / "payload.zip"
    with zipfile.ZipFile(archive_path, "w") as bundle:
        bundle.writestr(converter.CLI_NAME, b"x" * 1024)
    payload = archive_path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()

    class FakeResponse:
        def __init__(self, data: bytes):
            self._data = data
            self._offset = 0
            self.headers = {"Content-Length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, size: int = -1) -> bytes:
            if self._offset >= len(self._data):
                return b""
            end = len(self._data) if size < 0 else self._offset + min(size, 256)
            chunk = self._data[self._offset:end]
            self._offset = end
            return chunk

    monkeypatch.setattr(download, "asset_for_platform", lambda *_: ("https://example/cli.zip", "cli.zip", digest))
    monkeypatch.setattr(download.urllib.request, "urlopen", lambda req, timeout=60.0: FakeResponse(payload))

    progress: list[tuple[int, int | None]] = []
    cli = download.download_cli(tools, on_progress=lambda done, total: progress.append((done, total)), cleanup_old=False)
    assert cli == download.cli_dir(tools) / converter.CLI_NAME
    assert progress[0] == (0, len(payload))
    assert progress[-1] == (len(payload), len(payload))
    assert len(progress) >= 3
    assert old_21.is_dir()  # deferred when cleanup_old=False

    # Second call sees installed pinned build and cleans up when cleanup_old=True.
    assert download.download_cli(tools, cleanup_old=True) == cli
    assert not old_21.exists()
