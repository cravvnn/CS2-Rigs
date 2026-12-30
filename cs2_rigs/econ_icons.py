"""Non-blocking batched background extractor for real CS2 econ icons (`panorama/images/econ/*.vtex_c`).

Uses `Source2Viewer-CLI` batched export (`-f path1,path2,...`) tracked by `core.proc.Tracker`
on a single background LIFO worker thread so Blender's UI draw loop never blocks. Extracted
PNGs are stored atomically in `<cache.version_dir>/econ_icons/<sha1[:16]>.png`.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

from .core import assetbrowse as ab
from .core import converter as converter_mod
from .core import log as log_mod
from .core import proc as proc_mod

_BATCH_MAX_ITEMS = 24
_BATCH_MAX_CHARS = 3600
_PREFETCH_MAX = 64
_BATCH_TIMEOUT = 120.0
_BATCH_SETTLE_SEC = 0.04


def icon_path(icon_dir: Path, vtex_path: str) -> Path | None:
    """Deterministic on-disk PNG cache path for `vtex_path`, or None if empty."""
    fname = ab.econ_icon_filename(vtex_path)
    if not fname:
        return None
    return Path(icon_dir) / fname


def has_icon(icon_dir: Path, vtex_path: str) -> bool:
    """True when `vtex_path` has already been extracted to a non-empty PNG in `icon_dir`."""
    target = icon_path(icon_dir, vtex_path)
    if target is None:
        return False
    try:
        return target.is_file() and target.stat().st_size > 0
    except OSError:
        return False


def _normalize_vtex(vtex_path: str) -> str:
    norm = str(vtex_path or "").replace("\\", "/").strip().lstrip("/")
    if not norm:
        return ""
    return norm if norm.endswith("_c") else norm + "_c"


class EconIconWorker:
    """Background LIFO worker that batches `Source2Viewer-CLI` econ icon PNG extractions."""

    def __init__(
        self,
        cli: Path,
        package: Path,
        icon_dir: Path,
        *,
        threads: int | None = None,
    ) -> None:
        self._cli = Path(cli)
        self._package = Path(package)
        self._icon_dir = Path(icon_dir)
        self._threads = threads if threads is not None else min(6, os.cpu_count() or 4)

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._cancel = False
        self._hi_queue: OrderedDict[str, str] = OrderedDict()  # icon_key -> vtex_path
        self._lo_queue: OrderedDict[str, str] = OrderedDict()
        self._in_flight: set[str] = set()
        self._failed: set[str] = set()
        self._completed_count = 0
        self._tracker = proc_mod.Tracker()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name="CS2RigEconIcons", daemon=True)
        self._thread.start()

    @property
    def icon_dir(self) -> Path:
        return self._icon_dir

    @property
    def alive(self) -> bool:
        return not self._cancel and self._thread.is_alive()

    @property
    def completed_count(self) -> int:
        with self._lock:
            return self._completed_count

    def request(self, vtex_path: str, *, priority: bool = True) -> None:
        """Queue one econ `.vtex_c` for non-blocking batched PNG extraction."""
        norm = _normalize_vtex(vtex_path)
        if not norm:
            return
        if has_icon(self._icon_dir, norm):
            return
        key = ab.econ_icon_key(norm)
        with self._lock:
            if self._cancel or key in self._in_flight or key in self._failed:
                return
            if priority:
                self._lo_queue.pop(key, None)
                self._hi_queue[key] = norm
                self._hi_queue.move_to_end(key)
            else:
                if key in self._hi_queue:
                    return
                self._lo_queue[key] = norm
                self._lo_queue.move_to_end(key)
                while len(self._lo_queue) > _PREFETCH_MAX:
                    self._lo_queue.popitem(last=False)
        self._wake.set()

    def request_many(self, vtex_paths: list[str] | tuple[str, ...], *, priority: bool = True) -> None:
        """Queue multiple econ `.vtex_c` paths for batched extraction."""
        for vtex in vtex_paths:
            self.request(vtex, priority=priority)

    def is_pending(self, vtex_path: str) -> bool:
        key = ab.econ_icon_key(_normalize_vtex(vtex_path))
        if not key:
            return False
        with self._lock:
            return key in self._in_flight or key in self._hi_queue or key in self._lo_queue

    def has_failed(self, vtex_path: str) -> bool:
        key = ab.econ_icon_key(_normalize_vtex(vtex_path))
        if not key:
            return False
        with self._lock:
            return key in self._failed

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Wait until all currently queued and in-flight batches finish (primarily for tests/tools)."""
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            with self._lock:
                if self._cancel or (not self._hi_queue and not self._lo_queue and not self._in_flight):
                    return True
            time.sleep(0.02)
        return False

    def cancel(self) -> None:
        """Stop the worker thread and kill any active converter child process cleanly."""
        with self._lock:
            self._cancel = True
            self._hi_queue.clear()
            self._lo_queue.clear()
        self._wake.set()
        self._tracker.cancel()
        process = self._process
        if process is not None and process.poll() is None:
            proc_mod.kill_tree(process)

    def _pop_batch(self) -> list[tuple[str, str]]:
        """Pop up to `_BATCH_MAX_ITEMS` paths LIFO (high-priority first) under Windows arg length cap."""
        batch: list[tuple[str, str]] = []
        chars = 0
        with self._lock:
            for queue in (self._hi_queue, self._lo_queue):
                while queue and len(batch) < _BATCH_MAX_ITEMS:
                    key, norm = queue.popitem(last=True)
                    add_len = len(norm) + (1 if batch else 0)
                    if batch and chars + add_len > _BATCH_MAX_CHARS:
                        queue[key] = norm
                        return batch
                    self._in_flight.add(key)
                    batch.append((key, norm))
                    chars += add_len
                if batch:
                    break
        return batch

    def _run(self) -> None:
        with proc_mod.tracked(self._tracker):
            while True:
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                with self._lock:
                    if self._cancel:
                        return
                # Brief settle window lets a full visible grid page coalesce into one CLI batch.
                time.sleep(_BATCH_SETTLE_SEC)
                while True:
                    with self._lock:
                        if self._cancel:
                            return
                    batch = self._pop_batch()
                    if not batch:
                        break
                    self._extract_batch(batch)

    def _extract_batch(self, batch: list[tuple[str, str]]) -> None:
        todo: list[tuple[str, str, Path]] = []
        for key, norm in batch:
            target = self._icon_dir / f"{key}.png"
            if target.is_file() and target.stat().st_size > 0:
                with self._lock:
                    self._in_flight.discard(key)
                continue
            todo.append((key, norm, target))

        if not todo:
            return

        staging = self._icon_dir / proc_mod.staging_name("ic")
        extracted_keys: set[str] = set()
        try:
            self._icon_dir.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=True)

            args = [
                str(self._cli),
                "-i",
                str(self._package),
                "-o",
                str(staging),
                "-d",
                "-f",
                ",".join(norm for _key, norm, _target in todo),
                "--threads",
                str(self._threads),
            ]
            process = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=proc_mod.creation_flags(),
            )
            self._process = process
            proc_mod.track(process)
            try:
                process.wait(timeout=_BATCH_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc_mod.kill_tree(process)
                try:
                    process.wait(timeout=2.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            finally:
                self._process = None
                proc_mod.discard(process)

            if self._cancel:
                return

            for key, norm, target in todo:
                staged = converter_mod.exported_path(staging, norm, ".png")
                if not (staged.is_file() and staged.stat().st_size > 0):
                    continue
                tmp = proc_mod.temp_name(target)
                try:
                    shutil.copy2(staged, tmp)
                    proc_mod.replace_file(tmp, target)
                    extracted_keys.add(key)
                except OSError:
                    tmp.unlink(missing_ok=True)
                    if target.is_file() and target.stat().st_size > 0:
                        extracted_keys.add(key)
        except Exception:
            log_mod.logger.exception("batched econ icon extraction failed for %d icon(s)", len(todo))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            with self._lock:
                for key, _norm, target in todo:
                    self._in_flight.discard(key)
                    if key in extracted_keys or (target.is_file() and target.stat().st_size > 0):
                        self._completed_count += 1
                    elif not self._cancel:
                        self._failed.add(key)


# --------------------------------------------------------------------------- #
# Module-level Singleton Worker Management
# --------------------------------------------------------------------------- #

_lock = threading.Lock()
_worker: EconIconWorker | None = None
_atexit_hooked = False


def _ensure_atexit() -> None:
    global _atexit_hooked
    if not _atexit_hooked:
        atexit.register(cancel_all)
        _atexit_hooked = True


def get_worker(cli: Path, package: Path, icon_dir: Path) -> EconIconWorker:
    """Return the active EconIconWorker for `(cli, package, icon_dir)`, creating one if needed."""
    _ensure_atexit()
    global _worker
    with _lock:
        if (
            _worker is None
            or not _worker.alive
            or _worker.icon_dir != Path(icon_dir)
        ):
            if _worker is not None:
                _worker.cancel()
            _worker = EconIconWorker(Path(cli), Path(package), Path(icon_dir))
        return _worker


def request_icon(cli: Path, package: Path, icon_dir: Path, vtex_path: str, *, priority: bool = True) -> None:
    """Queue one econ icon for non-blocking batched extraction."""
    if not vtex_path or has_icon(icon_dir, vtex_path):
        return
    get_worker(cli, package, icon_dir).request(vtex_path, priority=priority)


def cancel_all() -> None:
    """Stop any running econ icon background worker cleanly."""
    global _worker
    with _lock:
        worker = _worker
        _worker = None
    if worker is not None:
        worker.cancel()
