"""Non-blocking on-demand and batch background 12-frame FX preview strip manager.

Runs `fx_preview_build.py` in headless Blender subprocesses tracked by `core.proc.Tracker`
so the user's Blender UI stays responsive and all workers terminate cleanly on close/load/unregister.
"""

from __future__ import annotations

import atexit
import json
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

import bpy

from .core import combat_vfx as vfx_core
from .core import log as log_mod
from .core import proc as proc_mod
from .core import vfxbrowse as vb
from .core import world_fx as wf_core

BUILD_SCRIPT = Path(__file__).with_name("fx_preview_build.py")


def strip_path(preview_dir: Path, kind: str, key: str) -> Path:
    return Path(preview_dir) / vb.strip_filename(kind, key)


def has_strip(preview_dir: Path, kind: str, key: str) -> bool:
    p = strip_path(preview_dir, kind, key)
    try:
        return p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


def core_preview_items() -> list[tuple[str, str]]:
    """Curated core set of 20 FX strips (8 Weapon FX presets + 6 Utility Grenades + 6 Weather)."""
    items: list[tuple[str, str]] = [("preset", k) for k in vfx_core.PRESET_ORDER]
    for item in vb.build_utility_items():
        items.append((item.kind, item.key))
    for item in vb.build_weather_items():
        items.append((item.kind, item.key))
    return items


def cached_count(preview_dir: Path, items: list[tuple[str, str]] | None = None) -> tuple[int, int]:
    """Return `(cached, total)` for `items` (defaults to the 20 core FX items)."""
    targets = core_preview_items() if items is None else list(items)
    if not targets:
        return (0, 0)
    made = sum(1 for kind, key in targets if has_strip(preview_dir, kind, key))
    return (made, len(targets))


def _run_build_subprocess(
    blender_bin: str,
    preview_dir: Path,
    items: list[tuple[str, str]],
    *,
    is_cancelled,
    set_process,
    timeout: int = 180,
) -> bool:
    """Spawn one headless Blender process to render `items` into `preview_dir`."""
    job_file: Path | None = None
    try:
        preview_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "preview_dir": str(preview_dir),
            "items": [{"kind": k, "key": v} for k, v in items],
            "overwrite": False,
        }
        fd, tmp_path = tempfile.mkstemp(prefix="cs2rig_fx_strip_", suffix=".json")
        job_file = Path(tmp_path)
        with open(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

        cmd = [
            str(blender_bin),
            "--background",
            "--factory-startup",
            "--python",
            str(BUILD_SCRIPT),
            "--",
            str(job_file),
        ]
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=proc_mod.creation_flags(),
        )
        set_process(process)
        proc_mod.track(process)
        try:
            if is_cancelled():
                proc_mod.kill_tree(process)
                return False
            process.wait(timeout=timeout)
            return process.returncode == 0
        except subprocess.TimeoutExpired:
            proc_mod.kill_tree(process)
            return False
        finally:
            proc_mod.discard(process)
            set_process(None)
    except Exception:
        log_mod.logger.exception("background FX preview strip subprocess failed")
        return False
    finally:
        if job_file is not None:
            job_file.unlink(missing_ok=True)


class FxPreviewWorker:
    """Single background worker that renders uncached FX strips on demand (most recent first)."""

    def __init__(self, blender_bin: str, preview_dir: Path) -> None:
        self._blender = str(blender_bin)
        self._preview_dir = Path(preview_dir)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._cancel = False
        self._queue: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._in_flight: set[tuple[str, str]] = set()
        self._failed: set[tuple[str, str]] = set()
        self._tracker = proc_mod.Tracker()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name="CS2RigFxPreviews", daemon=True)
        self._thread.start()

    @property
    def preview_dir(self) -> Path:
        return self._preview_dir

    @property
    def alive(self) -> bool:
        return not self._cancel and self._thread.is_alive()

    def request(self, kind: str, key: str) -> None:
        token = (str(kind), str(key))
        if has_strip(self._preview_dir, token[0], token[1]):
            return
        with self._lock:
            if self._cancel or token in self._in_flight or token in self._failed:
                return
            self._queue[token] = None
            self._queue.move_to_end(token)
        self._wake.set()

    def is_pending(self, kind: str, key: str) -> bool:
        token = (str(kind), str(key))
        with self._lock:
            return token in self._in_flight or token in self._queue

    def has_failed(self, kind: str, key: str) -> bool:
        token = (str(kind), str(key))
        with self._lock:
            return token in self._failed

    def cancel(self) -> None:
        with self._lock:
            self._cancel = True
            self._queue.clear()
        self._wake.set()
        self._tracker.cancel()
        process = self._process
        if process is not None:
            proc_mod.kill_tree(process)

    def _pop_next(self) -> tuple[str, str] | None:
        with self._lock:
            if not self._queue:
                return None
            token, _ = self._queue.popitem(last=True)
            self._in_flight.add(token)
            return token

    def _run(self) -> None:
        with proc_mod.tracked(self._tracker):
            while True:
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                with self._lock:
                    if self._cancel:
                        return
                token = self._pop_next()
                if token is None:
                    continue
                if has_strip(self._preview_dir, token[0], token[1]):
                    with self._lock:
                        self._in_flight.discard(token)
                    continue
                _run_build_subprocess(
                    self._blender,
                    self._preview_dir,
                    [token],
                    is_cancelled=lambda: self._cancel,
                    set_process=self._set_process,
                    timeout=120,
                )
                with self._lock:
                    self._in_flight.discard(token)
                    if not has_strip(self._preview_dir, token[0], token[1]) and not self._cancel:
                        self._failed.add(token)

    def _set_process(self, process: subprocess.Popen | None) -> None:
        self._process = process


class FxBatchJob:
    """Batch background builder for all uncached FX preview strips with live progress & cancel."""

    def __init__(
        self,
        blender_bin: str,
        preview_dir: Path,
        items: list[tuple[str, str]],
    ) -> None:
        self._blender = str(blender_bin)
        self._preview_dir = Path(preview_dir)
        self._items = [(str(k), str(v)) for k, v in items]
        self.started = time.monotonic()
        self.total = len(self._items)
        self.done = sum(1 for k, v in self._items if has_strip(self._preview_dir, k, v))
        self.error = ""
        self._cancel = False
        self._tracker = proc_mod.Tracker()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name="CS2RigFxBatch", daemon=True)
        self._thread.start()

    @property
    def cancelled(self) -> bool:
        return self._cancel

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    @property
    def progress(self) -> str:
        return f"Building previews {self.done}/{self.total}..."

    def cancel(self) -> None:
        self._cancel = True
        self._tracker.cancel()
        process = self._process
        if process is not None:
            proc_mod.kill_tree(process)

    def _set_process(self, process: subprocess.Popen | None) -> None:
        self._process = process

    def _run(self) -> None:
        try:
            with proc_mod.tracked(self._tracker):
                todo = [(k, v) for k, v in self._items if not has_strip(self._preview_dir, k, v)]
                chunk_size = 2
                for idx in range(0, len(todo), chunk_size):
                    if self._cancel:
                        break
                    chunk = todo[idx : idx + chunk_size]
                    _run_build_subprocess(
                        self._blender,
                        self._preview_dir,
                        chunk,
                        is_cancelled=lambda: self._cancel,
                        set_process=self._set_process,
                        timeout=180,
                    )
                    self.done = sum(1 for k, v in self._items if has_strip(self._preview_dir, k, v))
        except Exception as exc:
            self.error = str(exc)


_lock = threading.Lock()
_worker: FxPreviewWorker | None = None
_batch_job: FxBatchJob | None = None
_atexit_hooked = False


def _ensure_atexit() -> None:
    global _atexit_hooked
    if not _atexit_hooked:
        atexit.register(cancel_all)
        _atexit_hooked = True


def request_preview(preview_dir: Path, kind: str, key: str, *, blender_bin: str | None = None) -> None:
    """Queue `(kind, key)` for lazy non-blocking background 12-frame strip rendering."""
    if has_strip(preview_dir, kind, key):
        return
    _ensure_atexit()
    binary = blender_bin or bpy.app.binary_path
    if not binary:
        return
    global _worker
    with _lock:
        if _worker is None or not _worker.alive or _worker.preview_dir != Path(preview_dir):
            if _worker is not None:
                _worker.cancel()
            _worker = FxPreviewWorker(binary, Path(preview_dir))
        worker = _worker
    worker.request(kind, key)


def is_pending(kind: str, key: str) -> bool:
    with _lock:
        worker = _worker
        batch = _batch_job
    if worker is not None and worker.is_pending(kind, key):
        return True
    if batch is not None and batch.running:
        return True
    return False


def has_failed(kind: str, key: str) -> bool:
    with _lock:
        worker = _worker
    return worker is not None and worker.has_failed(kind, key)


def start_batch_build(
    preview_dir: Path,
    items: list[tuple[str, str]] | None = None,
    *,
    blender_bin: str | None = None,
) -> FxBatchJob:
    """Start (or return existing active) batch background builder for all uncached FX strips."""
    _ensure_atexit()
    global _batch_job
    with _lock:
        if _batch_job is not None and _batch_job.running:
            return _batch_job
        targets = core_preview_items() if items is None else list(items)
        binary = blender_bin or bpy.app.binary_path
        _batch_job = FxBatchJob(binary, Path(preview_dir), targets)
        return _batch_job


def cancel_worker() -> None:
    """Stop only the lazy on-demand preview worker (leaving any explicit batch build running)."""
    global _worker
    with _lock:
        worker = _worker
        _worker = None
    if worker is not None:
        worker.cancel()


def batch_job() -> FxBatchJob | None:
    with _lock:
        return _batch_job


def batch_running() -> bool:
    with _lock:
        return _batch_job is not None and _batch_job.running


def cancel_batch() -> None:
    global _batch_job
    with _lock:
        job = _batch_job
        _batch_job = None
    if job is not None:
        job.cancel()


def cancel_all() -> None:
    """Cancel both the on-demand worker and any active batch strip build cleanly."""
    global _worker, _batch_job
    with _lock:
        worker = _worker
        job = _batch_job
        _worker = None
        _batch_job = None
    if worker is not None:
        worker.cancel()
    if job is not None:
        job.cancel()
