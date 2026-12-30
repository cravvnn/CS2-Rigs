"""Non-blocking on-demand and batch background 12-frame FX preview strip manager.

Drives a persistent warm headless Blender daemon (`fx_preview_build.py --daemon`)
tracked by `core.proc.Tracker` so the user's Blender UI stays responsive, EEVEE
shaders and `vfx_pool` stay warm across strips, and all workers terminate cleanly
on idle, cancel, close, load, or unregister.
"""

from __future__ import annotations

import atexit
import json
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

import bpy

from .core import combat_vfx as vfx_core
from .core import log as log_mod
from .core import proc as proc_mod
from .core import vfxbrowse as vb

BUILD_SCRIPT = Path(__file__).with_name("fx_preview_build.py")
DAEMON_IDLE_TIMEOUT = 60.0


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


def _parse_daemon_event(line: str) -> dict | None:
    s = line.strip()
    if not s.startswith("{"):
        return None
    try:
        data = json.loads(s)
    except ValueError:
        return None
    return data if isinstance(data, dict) and "event" in data else None


class _WarmFxDaemon:
    """Manages one persistent `fx_preview_build.py --daemon` headless Blender process."""

    def __init__(
        self,
        blender_bin: str,
        preview_dir: Path,
        *,
        idle_timeout: float = DAEMON_IDLE_TIMEOUT,
        set_process: Callable[[subprocess.Popen | None], None] | None = None,
    ) -> None:
        self._blender = str(blender_bin)
        self._preview_dir = Path(preview_dir)
        self._idle_timeout = float(idle_timeout)
        self._set_process = set_process
        self._process: subprocess.Popen | None = None
        self._cfg_file: Path | None = None
        self._closed = False
        self._close_lock = threading.Lock()

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self, *, is_cancelled: Callable[[], bool]) -> bool:
        if self.alive:
            return True
        self.close()
        self._closed = False
        try:
            self._preview_dir.mkdir(parents=True, exist_ok=True)
            cfg = {
                "preview_dir": str(self._preview_dir),
                "overwrite": False,
                "idle_timeout": self._idle_timeout,
            }
            fd, tmp_path = tempfile.mkstemp(prefix="cs2rig_fx_daemon_", suffix=".json")
            self._cfg_file = Path(tmp_path)
            with open(fd, "w", encoding="utf-8") as handle:
                json.dump(cfg, handle)

            cmd = [
                self._blender,
                "--background",
                "--factory-startup",
                "--python",
                str(BUILD_SCRIPT),
                "--",
                "--daemon",
                str(self._cfg_file),
            ]
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=proc_mod.creation_flags(),
            )
            self._process = process
            if self._set_process is not None:
                self._set_process(process)
            proc_mod.track(process)

            # Wait for {"event": "ready"} from daemon stdout.
            assert process.stdout is not None
            for raw in process.stdout:
                if is_cancelled():
                    self.close()
                    return False
                ev = _parse_daemon_event(raw)
                if ev is not None and ev.get("event") == "ready":
                    return True
            self.close()
            return False
        except Exception:
            log_mod.logger.exception("warm FX preview daemon failed to start")
            self.close()
            return False

    def render_items(
        self,
        items: list[tuple[str, str]],
        *,
        is_cancelled: Callable[[], bool],
        on_done: Callable[[str, str, bool], None] | None = None,
    ) -> bool:
        if not items:
            return True
        if not self.alive and not self.start(is_cancelled=is_cancelled):
            return False
        proc = self._process
        if proc is None or proc.stdin is None or proc.stdout is None:
            return False

        payload = {
            "cmd": "render",
            "items": [{"kind": k, "key": v} for k, v in items],
        }
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except OSError:
            self.close()
            return False

        remaining = len(items)
        try:
            for raw in proc.stdout:
                if is_cancelled():
                    self.close()
                    return False
                ev = _parse_daemon_event(raw)
                if ev is None:
                    continue
                if ev.get("event") == "done":
                    kind = str(ev.get("kind", ""))
                    key = str(ev.get("key", ""))
                    ok = bool(ev.get("ok", False))
                    if on_done is not None:
                        on_done(kind, key, ok)
                    remaining -= 1
                    if remaining <= 0:
                        return True
        except OSError:
            pass
        self.close()
        return remaining <= 0

    def close(self, *, graceful: bool = True) -> None:
        with self._close_lock:
            self._closed = True
            proc = self._process
            self._process = None
            cfg = self._cfg_file
            self._cfg_file = None
            if self._set_process is not None:
                self._set_process(None)
        if proc is not None:
            try:
                if graceful and proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc_mod.kill_tree(proc)
                        try:
                            proc.wait(timeout=2.0)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                elif proc.poll() is None:
                    proc_mod.kill_tree(proc)
                    try:
                        proc.wait(timeout=2.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
            finally:
                for stream in (proc.stdin, proc.stdout):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                proc_mod.discard(proc)
        if cfg is not None:
            try:
                cfg.unlink(missing_ok=True)
            except OSError:
                pass


class FxPreviewWorker:
    """Single background worker driving one persistent warm FX daemon on demand (auto-shutdown on 60s idle)."""

    def __init__(self, blender_bin: str, preview_dir: Path, *, idle_timeout: float = DAEMON_IDLE_TIMEOUT) -> None:
        self._blender = str(blender_bin)
        self._preview_dir = Path(preview_dir)
        self._idle_timeout = float(idle_timeout)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._cancel = False
        self._queue: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._in_flight: set[tuple[str, str]] = set()
        self._failed: set[tuple[str, str]] = set()
        self._tracker = proc_mod.Tracker()
        self._process: subprocess.Popen | None = None
        self._daemon = _WarmFxDaemon(
            self._blender,
            self._preview_dir,
            idle_timeout=self._idle_timeout,
            set_process=self._set_process,
        )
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
        self._daemon.close(graceful=False)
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
        last_activity = time.monotonic()
        with proc_mod.tracked(self._tracker):
            try:
                while True:
                    self._wake.wait(timeout=0.5)
                    self._wake.clear()
                    with self._lock:
                        if self._cancel:
                            return
                    token = self._pop_next()
                    if token is None:
                        if self._daemon.alive and (time.monotonic() - last_activity) >= self._idle_timeout:
                            self._daemon.close()
                        continue
                    if has_strip(self._preview_dir, token[0], token[1]):
                        with self._lock:
                            self._in_flight.discard(token)
                        continue

                    ok_flag = [False]

                    def _on_done(_k: str, _v: str, ok: bool) -> None:
                        ok_flag[0] = ok

                    self._daemon.render_items(
                        [token],
                        is_cancelled=lambda: self._cancel,
                        on_done=_on_done,
                    )
                    last_activity = time.monotonic()
                    with self._lock:
                        self._in_flight.discard(token)
                        if not ok_flag[0] and not has_strip(self._preview_dir, token[0], token[1]) and not self._cancel:
                            self._failed.add(token)
            finally:
                self._daemon.close()

    def _set_process(self, process: subprocess.Popen | None) -> None:
        self._process = process


class FxBatchJob:
    """Batch background builder running ONE persistent warm daemon over all uncached FX strips."""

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
        self._daemon = _WarmFxDaemon(
            self._blender,
            self._preview_dir,
            idle_timeout=DAEMON_IDLE_TIMEOUT,
            set_process=self._set_process,
        )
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
        self._daemon.close(graceful=False)
        process = self._process
        if process is not None:
            proc_mod.kill_tree(process)

    def _set_process(self, process: subprocess.Popen | None) -> None:
        self._process = process

    def _run(self) -> None:
        try:
            with proc_mod.tracked(self._tracker):
                max_restarts = 2
                restarts = 0
                while not self._cancel:
                    todo = [(k, v) for k, v in self._items if not has_strip(self._preview_dir, k, v)]
                    if not todo:
                        return
                    before_done = self.done

                    def _on_done(_k: str, _v: str, _ok: bool) -> None:
                        self.done = min(self.total, self.done + 1)

                    ok = self._daemon.render_items(
                        todo,
                        is_cancelled=lambda: self._cancel,
                        on_done=_on_done,
                    )
                    if self._cancel:
                        return
                    remaining = [(k, v) for k, v in self._items if not has_strip(self._preview_dir, k, v)]
                    if ok or not remaining:
                        return
                    if self.done == before_done:
                        restarts += 1
                    if restarts > max_restarts:
                        self.error = f"Preview worker stopped with {len(remaining)} strip(s) unbuilt."
                        return
        except Exception as exc:
            self.error = str(exc)
        finally:
            self._daemon.close(graceful=not self._cancel)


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
