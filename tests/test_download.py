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
