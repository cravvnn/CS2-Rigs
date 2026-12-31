"""Full-viewport CS2 World Prop Browser drawn over the 3D View with a pure-black, gridless 3D preview stage.

core/propbrowse.py computes the prop catalogue, category tree, fast filtering, layout, and hit targets;
this module draws them with gpu and blf, manages non-blocking on-demand 3D thumbnail renders, and runs
the modal operator `cs2rig.browse_world_props`.
"""

from __future__ import annotations

import atexit
import json
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import clip_browser, props as props_rt, session, studio_browser, world_props
from .core import log as log_mod
from .core import proc as proc_mod
from .core import propbrowse as pb
from .core import props as props_core

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_PREVIEW_IMG_PROP = "cs2rig_prop_browser_preview"
_DOUBLE_CLICK_SEC = 0.38
_THUMB_CACHE_MAX = 48
_DAEMON_IDLE_TIMEOUT = 60.0
_PREFETCH_QUEUE_MAX = 12
_PREFETCH_NEIGHBORS = 4
_BUILD_SCRIPT = Path(__file__).with_name("prop_preview_build.py")

COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "stage": STAGE_BG,
        "btn": (0.20, 0.30, 0.50, 1.0),
        "btn-hot": (0.28, 0.42, 0.68, 1.0),
        "btn-sec": (0.22, 0.22, 0.22, 1.0),
        "btn-sec-hot": (0.30, 0.30, 0.30, 1.0),
        "badge-theme": (0.43, 0.62, 0.86, 1.0),
        "badge-map": (0.87, 0.62, 0.26, 1.0),
        "badge-tech": (0.62, 0.56, 0.68, 1.0),
        "badge-utility": (0.36, 0.72, 0.94, 1.0),
        "badge-chicken": (0.94, 0.68, 0.30, 1.0),
        "toggle-on": (0.25, 0.46, 0.72, 1.0),
        "toggle-off": (0.18, 0.18, 0.20, 1.0),
    }
)


def _baseline(r: pb.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_textured_rect(r: pb.Rect, texture) -> None:
    """Draw a GPU texture inside `r` using Blender's built-in IMAGE shader."""
    if r.w <= 0 or r.h <= 0 or texture is None:
        return
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(r.x, r.y), (r.right, r.y), (r.right, r.top), (r.x, r.top)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


class PropThumbWorker:
    """Non-blocking background worker backed by one persistent warm headless Blender daemon."""

    def __init__(
        self,
        blender_bin: str,
        cli: Path,
        main_package: Path,
        maps_dir: Path | None,
        cache_dir: Path,
        thumb_dir: Path,
        idle_timeout: float = _DAEMON_IDLE_TIMEOUT,
    ) -> None:
        self._blender = str(blender_bin)
        self._cli = Path(cli)
        self._main_package = Path(main_package)
        self._maps_dir = Path(maps_dir) if maps_dir is not None else None
        self._cache_dir = Path(cache_dir)
        self._thumb_dir = Path(thumb_dir)
        self._idle_timeout = float(idle_timeout)

        self._lock = threading.Lock()
        self._daemon_lock = threading.Lock()
        self._wake = threading.Event()
        self._cancel = False
        self._hi_queue: OrderedDict[str, pb.WorldProp] = OrderedDict()
        self._lo_queue: OrderedDict[str, pb.WorldProp] = OrderedDict()
        self._in_flight: set[str] = set()
        self._failed: set[str] = set()
        self._crash_retries: dict[str, int] = {}
        self._tracker = proc_mod.Tracker()
        self._process: subprocess.Popen | None = None
        self._cfg_file: Path | None = None
        self._last_active = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="CS2RigPropThumbs", daemon=True)
        self._thread.start()

    def request(self, prop: pb.WorldProp, *, priority: bool = True) -> None:
        """Queue `prop` for background 3D rendering (`priority=True` = LIFO immediate, `False` = prefetch)."""
        tname = pb.prop_thumb_name(prop.model_path, prop.material_path)
        target = self._thumb_dir / tname
        if target.is_file() and target.stat().st_size > 0:
            return
        with self._lock:
            if self._cancel or tname in self._in_flight or tname in self._failed:
                return
            if priority:
                self._lo_queue.pop(tname, None)
                self._hi_queue[tname] = prop
                self._hi_queue.move_to_end(tname)
            else:
                if tname in self._hi_queue:
                    return
                self._lo_queue[tname] = prop
                self._lo_queue.move_to_end(tname)
                while len(self._lo_queue) > _PREFETCH_QUEUE_MAX:
                    self._lo_queue.popitem(last=False)
        self._wake.set()

    def is_pending(self, thumb_name: str) -> bool:
        with self._lock:
            return (
                thumb_name in self._in_flight
                or thumb_name in self._hi_queue
                or thumb_name in self._lo_queue
            )

    def has_failed(self, thumb_name: str) -> bool:
        with self._lock:
            return thumb_name in self._failed

    def cancel(self) -> None:
        with self._lock:
            self._cancel = True
            self._hi_queue.clear()
            self._lo_queue.clear()
        self._wake.set()
        self._tracker.cancel()
        self._stop_daemon(graceful=False)

    def _pop_batch(self) -> list[tuple[str, pb.WorldProp]]:
        with self._lock:
            if self._hi_queue:
                tname, prop = self._hi_queue.popitem(last=True)
                self._in_flight.add(tname)
                return [(tname, prop)]
            if self._lo_queue:
                batch: list[tuple[str, pb.WorldProp]] = []
                while self._lo_queue and len(batch) < 4:
                    tname, prop = self._lo_queue.popitem(last=True)
                    self._in_flight.add(tname)
                    batch.append((tname, prop))
                return batch
            return []

    def _ensure_daemon(self) -> subprocess.Popen | None:
        proc = self._process
        if proc is not None and proc.poll() is None:
            return proc
        self._stop_daemon(graceful=False)
        if self._cancel:
            return None

        try:
            self._thumb_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "cli": str(self._cli),
                "main_package": str(self._main_package),
                "maps_dir": str(self._maps_dir) if self._maps_dir is not None else "",
                "cache_dir": str(self._cache_dir),
                "thumb_dir": str(self._thumb_dir),
                "idle_timeout": self._idle_timeout,
            }
            fd, tmp_path = tempfile.mkstemp(prefix="cs2rig_prop_daemon_", suffix=".json")
            self._cfg_file = Path(tmp_path)
            with open(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)

            cmd = [
                self._blender,
                "--background",
                "--factory-startup",
                "--python",
                str(_BUILD_SCRIPT),
                "--",
                "--daemon",
                str(self._cfg_file),
            ]
            proc = subprocess.Popen(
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
            self._process = proc
            proc_mod.track(proc)

            if proc.stdout is None:
                self._stop_daemon(graceful=False)
                return None

            ready = False
            for raw_line in proc.stdout:
                if self._cancel:
                    self._stop_daemon(graceful=False)
                    return None
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("event") == "ready":
                    ready = True
                    break

            if not ready or proc.poll() is not None:
                self._stop_daemon(graceful=False)
                return None
            self._last_active = time.monotonic()
            return proc
        except Exception:
            log_mod.logger.exception("failed to start persistent prop thumbnail daemon")
            self._stop_daemon(graceful=False)
            return None

    def _stop_daemon(self, *, graceful: bool = True) -> None:
        with self._daemon_lock:
            proc = self._process
            self._process = None
            cfg = self._cfg_file
            self._cfg_file = None
        if proc is not None:
            try:
                if graceful and proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                        proc.wait(timeout=5.0)
                    except (OSError, subprocess.TimeoutExpired):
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

    def _run(self) -> None:
        with proc_mod.tracked(self._tracker):
            try:
                while True:
                    self._wake.wait(timeout=0.5)
                    self._wake.clear()
                    with self._lock:
                        if self._cancel:
                            return
                    batch = self._pop_batch()
                    if not batch:
                        if (
                            self._process is not None
                            and (time.monotonic() - self._last_active) >= self._idle_timeout
                        ):
                            self._stop_daemon(graceful=True)
                        continue
                    self._render_batch(batch)
                    self._last_active = time.monotonic()
            finally:
                self._stop_daemon(graceful=False)

    def _render_batch(self, batch: list[tuple[str, pb.WorldProp]]) -> None:
        completed: set[str] = set()
        try:
            proc = self._ensure_daemon()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return
            msg = {
                "cmd": "render",
                "items": [
                    {
                        "model_path": prop.model_path,
                        "package": prop.package,
                        "material_path": prop.material_path,
                        "thumb_name": tname,
                    }
                    for tname, prop in batch
                ],
            }
            proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
            proc.stdin.flush()

            expected = {tname for tname, _prop in batch}
            for raw_line in proc.stdout:
                if self._cancel:
                    self._stop_daemon(graceful=False)
                    break
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict) or ev.get("event") != "done":
                    continue
                tname = str(ev.get("thumb_name", ""))
                if tname in expected:
                    completed.add(tname)
                    ok = bool(ev.get("ok"))
                    with self._lock:
                        self._in_flight.discard(tname)
                        if not ok and not self._cancel:
                            target = self._thumb_dir / tname
                            if not (target.is_file() and target.stat().st_size > 0):
                                self._failed.add(tname)
                    if len(completed) >= len(expected):
                        break

            if len(completed) < len(expected):
                self._stop_daemon(graceful=False)
        except Exception:
            log_mod.logger.exception("persistent prop thumbnail daemon batch failed")
            self._stop_daemon(graceful=False)
        finally:
            with self._lock:
                for tname, _prop in batch:
                    self._in_flight.discard(tname)
                    if tname not in completed and not self._cancel:
                        target = self._thumb_dir / tname
                        if not (target.is_file() and target.stat().st_size > 0):
                            retries = self._crash_retries.get(tname, 0) + 1
                            self._crash_retries[tname] = retries
                            if retries >= 3:
                                self._failed.add(tname)


@dataclass
class PropBrowser:
    """State of the open CS2 World Prop Browser, independent of the modal operator."""

    items: list[pb.WorldProp]
    thumb_dir: Path | None = None
    worker: PropThumbWorker | None = None
    query: str = ""
    node: int = 0
    tree_scroll: float = 0.0
    list_scroll: float = 0.0
    show_technical: bool = False
    snap_floor: bool = True
    link_cache: bool = False
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None
    focus: int = 0
    shown: pb.WorldProp | None = None
    message: str = ""
    _last_click_time: float = 0.0
    _last_click_index: int = -1
    _thumb_images: OrderedDict[str, bpy.types.Image | None] = field(default_factory=OrderedDict)
    _thumb_textures: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.tree = pb.build_tree(self.items)
        self.refilter()
        if self.visible and self.shown is None:
            self.focus = 0
            self.show(self.visible[0])

    def refilter(self) -> None:
        self.visible = pb.filter_props(
            self.items,
            self.tree[self.node],
            self.query,
            show_technical=self.show_technical,
        )
        self.counts = pb.counts(
            self.items,
            self.tree,
            self.query,
            show_technical=self.show_technical,
        )
        if not self.visible:
            self.focus = -1
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))

    def show(self, prop: pb.WorldProp | None) -> None:
        if prop is not None:
            self.shown = prop
            if self.worker is not None:
                self.worker.request(prop, priority=True)
                self._prefetch_neighbors()

    def _prefetch_neighbors(self) -> None:
        if self.worker is None or not self.visible or self.focus < 0:
            return
        queued = 0
        for offset in (1, 2, 3, 4, -1):
            if queued >= _PREFETCH_NEIGHBORS:
                break
            idx = self.focus + offset
            if 0 <= idx < len(self.visible):
                neighbor = self.visible[idx]
                tname = pb.prop_thumb_name(neighbor.model_path, neighbor.material_path)
                if tname in self._thumb_textures:
                    continue
                if self.thumb_dir is not None:
                    p = self.thumb_dir / tname
                    if p.is_file() and p.stat().st_size > 0:
                        continue
                self.worker.request(neighbor, priority=False)
                queued += 1

    def thumbnail_texture(self, prop: pb.WorldProp):
        """Return a cached GPU texture for `prop`, or queue background rendering if uncached."""
        tname = pb.prop_thumb_name(prop.model_path, prop.material_path)
        if tname in self._thumb_textures:
            self._thumb_images.move_to_end(tname)
            return self._thumb_textures[tname]
        if self.thumb_dir is None:
            return None

        thumb_path = self.thumb_dir / tname
        if not (thumb_path.is_file() and thumb_path.stat().st_size > 0):
            if self.worker is not None:
                self.worker.request(prop)
            return None

        while len(self._thumb_images) >= _THUMB_CACHE_MAX:
            oldest_key = next(iter(self._thumb_images))
            self._drop_thumb_image(oldest_key)

        try:
            img = bpy.data.images.load(str(thumb_path), check_existing=False)
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            img[_PREVIEW_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._thumb_images[tname] = img
            self._thumb_textures[tname] = tex
            return tex
        except (RuntimeError, OSError):
            return None

    def _drop_thumb_image(self, key: str) -> None:
        self._thumb_textures.pop(key, None)
        img = self._thumb_images.pop(key, None)
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass

    def cleanup_thumbnails(self) -> None:
        """Stop background thumbnail worker and free all temporary preview images (0 orphans)."""
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
        for key in list(self._thumb_images.keys()):
            self._drop_thumb_image(key)
        self._thumb_textures.clear()
        self._thumb_images.clear()
        for img in [i for i in bpy.data.images if i.get(_PREVIEW_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


def draw_browser(
    p: clip_browser.Painter,
    b: PropBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> pb.Layout:
    """Draw the CS2 World Prop Browser into a region of `(width, height)`."""
    lay = pb.compute_layout(width, height, scale, covered)
    s = lay.scale
    p.rect(pb.Rect(0, 0, width, height), COLORS["shade"])
    p.rect(
        pb.Rect(lay.panel.x - 2 * s, lay.panel.y - 4 * s, lay.panel.w + 4 * s, lay.panel.h + 4 * s),
        (0.0, 0.0, 0.0, 0.35),
        10 * s,
    )
    p.rect(lay.panel, COLORS["panel"], 8 * s)
    _draw_header(p, b, lay)
    _draw_tree(p, b, lay)
    _draw_search(p, b, lay, now)
    _draw_list(p, b, lay)
    _draw_preview(p, b, lay)
    _draw_footer(p, b, lay)
    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout) -> None:
    s, h = lay.scale, lay.header
    p.rect(h, COLORS["header"], 8 * s)
    p.rect(pb.Rect(h.x, h.y, h.w, h.h / 2), COLORS["header"])
    p.rect(pb.Rect(h.x, h.y, h.w, max(1, round(s))), COLORS["rule"])
    x = h.x + lay.pad + 4 * s
    title = "CS2 World Props"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 14 * s
    total_all = b.counts.get(pb.ALL_NODE, len(b.items))
    summary = f"{total_all:,} props" + (" (incl. technical)" if b.show_technical else "")
    p.text(x, _baseline(h, lay.small), summary, lay.small, COLORS["dim"])

    hot = b.hover[0] == "close"
    c = lay.close
    if hot:
        p.rect(c.inset(5 * s), COLORS["hover"], 4 * s)
    arm = 5 * s
    colour = COLORS["text"] if hot else COLORS["dim"]
    cx, cy = c.x + c.w / 2, c.y + c.h / 2
    p.segment((cx - arm, cy - arm), (cx + arm, cy + arm), 1.6 * s, colour)
    p.segment((cx - arm, cy + arm), (cx + arm, cy - arm), 1.6 * s, colour)


def _draw_tree(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout) -> None:
    s, view = lay.scale, lay.tree
    with p.clipped(view):
        for index, node in enumerate(b.tree):
            r = pb.row_rect(view, lay.row, b.tree_scroll, index)
            if r.top < view.y or r.y > view.top:
                continue
            if index == b.node:
                p.rect(r, COLORS["selected"], 4 * s)
                p.rect(pb.Rect(r.x, r.y + 4 * s, 3 * s, r.h - 8 * s), COLORS["ct"], 1.5 * s)
            elif b.hover == ("tree", index):
                p.rect(r, COLORS["hover"], 4 * s)
            count = b.counts.get(node.key, 0)
            group = node.depth == 0
            colour = COLORS["text"] if group or count else COLORS["dim"]
            x = r.x + (8 + 14 * node.depth) * s
            number = f"{count:,}"
            number_w = p.width(number, lay.small)
            p.text(
                r.right - 12 * s - number_w,
                _baseline(r, lay.small),
                number,
                lay.small,
                COLORS["faint"] if not count else COLORS["dim"],
            )
            room = r.right - 12 * s - number_w - x - 8 * s
            label = node.label.upper() if group else node.label
            size = lay.small if group else lay.text
            p.text(x, _baseline(r, size), p.fit(label, size, room), size, colour)
    _scrollbar(p, b, lay, "tree", view, len(b.tree), b.tree_scroll)


def _draw_search(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout, now: float) -> None:
    s, r = lay.scale, lay.search
    p.rect(r, COLORS["rule"], 5 * s)
    p.rect(r.inset(max(1, round(s))), COLORS["field"], 4 * s)
    cx, cy = r.x + 13 * s, r.y + r.h / 2 + 1 * s
    p.ring(cx, cy, 4.2 * s, 1.4 * s, COLORS["dim"])
    p.segment((cx + 3.2 * s, cy - 3.2 * s), (cx + 6.5 * s, cy - 6.5 * s), 1.6 * s, COLORS["dim"])
    x = r.x + 26 * s
    shown = f"{len(b.visible):,} shown"
    shown_w = p.width(shown, lay.small)
    p.text(r.right - 8 * s - shown_w, _baseline(r, lay.small), shown, lay.small, COLORS["dim"])
    room = r.right - 16 * s - shown_w - x
    if b.query:
        text = p.fit(b.query, lay.text, room)
        p.text(x, _baseline(r, lay.text), text, lay.text, COLORS["text"])
        x += p.width(text, lay.text) + 1 * s
    else:
        p.text(x, _baseline(r, lay.text), p.fit("Type to search 13,000+ CS2 props", lay.text, room), lay.text, COLORS["faint"])
    if now % 1.0 < 0.6:
        p.rect(pb.Rect(x, r.y + 6 * s, max(1, round(1.2 * s)), r.h - 12 * s), COLORS["ct"])


def _badge_for_prop(prop: pb.WorldProp) -> tuple[str, tuple[float, float, float, float]]:
    if prop.is_technical:
        return ("TECH", COLORS["badge-tech"])
    if prop.prop_kind == props_core.KIND_UTILITY or prop.category == pb.UTILITY_NODE:
        return ("UTILITY", COLORS["badge-utility"])
    if prop.prop_kind == props_core.KIND_CHICKEN or prop.category == pb.CHICKENS_NODE:
        return ("SKIN" if prop.material_path else "CHICKEN", COLORS["badge-chicken"])
    if prop.package:
        return ("MAP VPK", COLORS["badge-map"])
    if prop.group == "map":
        return (prop.category_label.upper(), COLORS["badge-map"])
    return (prop.category_label.upper(), COLORS["badge-theme"])


def _draw_list(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout) -> None:
    s, view = lay.scale, lay.list
    with p.clipped(view):
        if not b.visible:
            message = f"No props match '{b.query}'" if b.query else "No props in this category"
            p.text(view.x + 10 * s, view.top - 28 * s, p.fit(message, lay.text, view.w - 20 * s), lay.text, COLORS["dim"])
        top = pb.row_at(view, lay.row, b.list_scroll, len(b.visible), view.top - 1)
        for index in range(max(0, top), len(b.visible)):
            r = pb.row_rect(view, lay.row, b.list_scroll, index)
            if r.top < view.y:
                break
            prop = b.visible[index]
            if index == b.focus:
                p.rect(r, COLORS["selected"], 4 * s)
            elif b.hover == ("list", index):
                p.rect(r, COLORS["hover"], 4 * s)

            x = r.x + 10 * s
            right = r.right - 16 * s

            badge_text, badge_col = _badge_for_prop(prop)
            size = round(lay.small * 0.85)
            bw = p.width(badge_text, size) + 10 * s
            bh = round(15 * s)
            br = pb.Rect(right - bw, r.y + (r.h - bh) / 2, bw, bh)
            p.rect(br, COLORS["badge"], bh / 2)
            p.text(br.x + 5 * s, _baseline(br, size), badge_text, size, badge_col)
            right = br.x - 8 * s

            name = p.fit(prop.label, lay.text, max(24 * s, right - x))
            p.text(x, _baseline(r, lay.text), name, lay.text, COLORS["text"])
            x += p.width(name, lay.text) + 10 * s
            if prop.subcategory and right - x > 40 * s:
                p.text(x, _baseline(r, lay.small), p.fit(prop.subcategory, lay.small, right - x), lay.small, COLORS["faint"])
    _scrollbar(p, b, lay, "list", view, len(b.visible), b.list_scroll)


def _scrollbar(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout, name: str, view: pb.Rect, rows: int, scroll: float) -> None:
    bar = pb.thumb(view, lay.row, scroll, rows, lay.scale)
    if bar is None:
        return
    s = lay.scale
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    w = (6 if hot else 4) * s
    p.rect(pb.Rect(view.right - w - 1 * s, bar.y, w, bar.h), COLORS["bar-hot" if hot else "bar"], w / 2)


def _draw_toggle(p: clip_browser.Painter, r: pb.Rect, label: str, active: bool, hot: bool, lay: pb.Layout) -> None:
    s = lay.scale
    bg = COLORS["hover"] if hot else COLORS["field"]
    p.rect(r, bg, 4 * s)
    box_s = round(12 * s)
    box = pb.Rect(r.x + 6 * s, r.y + (r.h - box_s) / 2, box_s, box_s)
    p.rect(box, COLORS["toggle-on"] if active else COLORS["toggle-off"], 2.5 * s)
    if active:
        p.segment((box.x + 2.5 * s, box.y + box.h * 0.48), (box.x + box.w * 0.44, box.y + 2.5 * s), 1.6 * s, COLORS["text"])
        p.segment((box.x + box.w * 0.44, box.y + 2.5 * s), (box.right - 2.2 * s, box.top - 2.5 * s), 1.6 * s, COLORS["text"])
    tx = box.right + 6 * s
    p.text(tx, _baseline(r, lay.small), p.fit(label, lay.small, max(10.0, r.right - tx - 4 * s)), lay.small, COLORS["text"] if active else COLORS["dim"])


def _draw_preview(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout) -> None:
    s, pane, stage, caption = lay.scale, lay.preview, lay.stage, lay.caption
    p.rect(pane, COLORS["pane"], 6 * s)
    # Pure black (#000000), ZERO-grid 3D preview stage!
    p.rect(stage, STAGE_BG, 4 * s)

    prop = b.shown
    if prop is None:
        msg = "Select a CS2 prop to preview"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) / 2, stage.y + stage.h / 2, msg, lay.text, COLORS["dim"])
    else:
        tex = b.thumbnail_texture(prop)
        if tex is not None:
            p.flush()
            pad = 6 * s
            avail_w = max(1.0, stage.w - 2 * pad)
            avail_h = max(1.0, stage.h - 2 * pad)
            aspect = 320.0 / 240.0
            if avail_w / avail_h >= aspect:
                img_h = avail_h
                img_w = img_h * aspect
            else:
                img_w = avail_w
                img_h = img_w / aspect
            img_rect = pb.Rect(
                stage.x + (stage.w - img_w) / 2,
                stage.y + (stage.h - img_h) / 2,
                img_w,
                img_h,
            )
            _draw_textured_rect(img_rect, tex)
        else:
            tname = pb.prop_thumb_name(prop.model_path, prop.material_path)
            if b.worker is not None and b.worker.has_failed(tname):
                status = "3D preview unavailable"
            else:
                status = "Rendering 3D preview..."
            p.text(
                stage.x + (stage.w - p.width(status, lay.small)) / 2,
                stage.y + stage.h * 0.5,
                status,
                lay.small,
                COLORS["dim"],
            )

        # Caption below stage.
        y = caption.top - lay.title * 0.9
        p.text(caption.x, y, p.fit(prop.label, lay.title, caption.w), lay.title, COLORS["text"])
        y -= 18 * s
        src_pkg = prop.package if prop.package else "pak01_dir.vpk"
        sub = f"{prop.category_label} · {src_pkg}"
        _, badge_col = _badge_for_prop(prop)
        p.text(caption.x, y, p.fit(sub, lay.small, caption.w), lay.small, badge_col)
        y -= 16 * s
        path_line = prop.material_path if prop.material_path else prop.model_path
        p.text(caption.x, y, p.fit(path_line, lay.small, caption.w), lay.small, COLORS["faint"])

    # Toggles row: Snap Floor, Link Cache & Technical.
    _draw_toggle(p, lay.snap_toggle, "Snap Floor", b.snap_floor, b.hover[0] == "snap_floor", lay)
    _draw_toggle(p, lay.link_toggle, "Link Cache", b.link_cache, b.hover[0] == "link_cache", lay)
    _draw_toggle(p, lay.tech_toggle, "Technical", b.show_technical, b.hover[0] == "show_technical", lay)

    # Action buttons: Import at Cursor (stays open) & Import & Close.
    if prop is not None:
        hot_cur = b.hover[0] == "import_cursor"
        p.rect(lay.import_cursor_btn, COLORS["btn-sec-hot"] if hot_cur else COLORS["btn-sec"], 4 * s)
        lbl_cur = "Import at Cursor"
        p.text(
            lay.import_cursor_btn.x + (lay.import_cursor_btn.w - p.width(lbl_cur, lay.text)) / 2,
            _baseline(lay.import_cursor_btn, lay.text),
            lbl_cur,
            lay.text,
            COLORS["text"],
        )

        hot_cls = b.hover[0] == "import_close"
        p.rect(lay.import_close_btn, COLORS["btn-hot"] if hot_cls else COLORS["btn"], 4 * s)
        lbl_cls = "Import & Close"
        p.text(
            lay.import_close_btn.x + (lay.import_close_btn.w - p.width(lbl_cls, lay.text)) / 2,
            _baseline(lay.import_close_btn, lay.text),
            lbl_cls,
            lay.text,
            COLORS["text"],
        )


def _draw_footer(p: clip_browser.Painter, b: PropBrowser, lay: pb.Layout) -> None:
    s, f = lay.scale, lay.footer
    p.rect(pb.Rect(f.x + lay.pad, f.top - 1, f.w - 2 * lay.pad, max(1, round(s))), COLORS["rule"])
    if b.message:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.58), lay.small, COLORS["warn"])
    else:
        hint = "Import at Cursor stays open · Double-click or Enter to import & close"
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.58), lay.small, COLORS["dim"])
    keys = "Up/Down · PgUp/PgDn · Enter · Esc"
    p.text(f.right - lay.pad - 4 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["faint"])


# Active modal browser state.
_open: dict = {}
_PASS = clip_browser._PASS


def _draw_callback() -> None:
    browser = _open.get("browser")
    area = bpy.context.area
    if browser is None or area is None or area.as_pointer() != _open.get("area"):
        return
    region = bpy.context.region
    draw_browser(
        clip_browser.Painter(),
        browser,
        region.width,
        region.height,
        clip_browser._ui_scale(bpy.context),
        time.monotonic(),
        clip_browser._covered(area, region),
    )


def close_browser() -> None:
    """Close the CS2 World Prop Browser cleanly, stopping the background worker and freeing preview images."""
    if not _open:
        return
    browser = _open.get("browser")
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if browser is not None:
        browser.cleanup_thumbnails()
    if handler is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handler, "WINDOW")
        except ValueError:
            pass
    if timer is not None:
        try:
            bpy.context.window_manager.event_timer_remove(timer)
        except (ReferenceError, ValueError, RuntimeError):
            pass
    try:
        windows = bpy.context.window_manager.windows if window is not None else ()
    except AttributeError:
        windows = ()
    for screen_window in windows:
        for area in screen_window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


@persistent
def _on_load_pre(*_args) -> None:
    close_browser()


def _resolve_chicken_skin(sess: session.Session, prop: pb.WorldProp) -> props_core.ChickenSkin | None:
    if not prop.material_path:
        return None
    skins = props_rt.available_chicken_skins(sess)
    found = props_core.skin_by_material(skins, prop.material_path)
    if found is not None:
        return found
    stem = prop.material_path.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".vmat_c").removesuffix(".vmat")
    return props_core.ChickenSkin(
        key=stem,
        label=prop.label,
        breed_key=prop.curated_key or "chicken",
        material_path=prop.material_path,
    )


def _import_selected(context: bpy.types.Context, browser: PropBrowser, prop: pb.WorldProp) -> bool:
    try:
        sess = session.get()
        if prop.curated_key:
            skin = _resolve_chicken_skin(sess, prop)
            root = props_rt.import_prop(context, sess, prop.curated_key, skin=skin)
            # Standalone curated props (not hand-attached defusers) follow the 3D cursor.
            if not (props_rt.defuser_is(root) and props_rt.defuser_attached(root)):
                cursor = context.scene.cursor.location
                root.location.x += cursor.x
                root.location.y += cursor.y
                if browser.snap_floor:
                    root.location.z += cursor.z
                root.update_tag()
                context.view_layer.update()
                if props_rt.defuser_is(root):
                    props_rt._place_target_at_rest(context, root)
                    props_rt._apply_defuser_sag(root)
            try:
                from . import _sync_prop_controls

                _sync_prop_controls(context)
            except Exception:
                pass
            browser.message = f"Imported: {props_rt.prop_label(root) or root.name}"
            return True
        root = world_props.import_world_prop(
            context,
            sess,
            prop,
            at_cursor=True,
            snap_floor=browser.snap_floor,
            link=browser.link_cache,
        )
        browser.message = f"Imported: {root.name}"
        return True
    except Exception as exc:
        log_mod.logger.exception("importing world prop %s failed", prop.model_path)
        browser.message = str(exc).splitlines()[0] if str(exc) else "Could not import prop."
        return False


class CS2RIG_OT_browse_world_props(bpy.types.Operator):
    bl_idname = "cs2rig.browse_world_props"
    bl_label = "Browse CS2 World Props"
    bl_description = "Browse, preview in 3D, and import any CS2 in-game world prop"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        clip_browser.close_all_browsers()

        try:
            sess = session.get()
        except RuntimeError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        thumb_dir = sess.cache.prop_thumb_dir
        items = sess.world_props()
        worker = PropThumbWorker(
            blender_bin=bpy.app.binary_path,
            cli=sess.converter.cli,
            main_package=sess.install.main_package,
            maps_dir=sess.install.maps_dir,
            cache_dir=sess.cache.version_dir,
            thumb_dir=thumb_dir,
        )
        browser = PropBrowser(
            items=items,
            thumb_dir=thumb_dir,
            worker=worker,
        )

        wm = context.window_manager
        _open.update(
            browser=browser,
            area=context.area.as_pointer(),
            window=context.window,
            handler=bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL"),
            timer=wm.event_timer_add(0.2, window=context.window),
        )
        self._region = clip_browser._window_region(context.area)
        wm.modal_handler_add(self)
        context.area.tag_redraw()
        log_mod.logger.info("world prop browser opened, %d props", len(items))
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        browser = _open.get("browser")
        region = self._region
        if browser is None or region is None or context.area is None:
            close_browser()
            return {"CANCELLED"}
        try:
            region.width
        except ReferenceError:
            close_browser()
            return {"CANCELLED"}
        if event.type in _PASS:
            if event.type == "TIMER":
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        lay = pb.compute_layout(
            region.width,
            region.height,
            clip_browser._ui_scale(context),
            clip_browser._covered(context.area, region),
        )
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        target = pb.hit_test(
            lay,
            x,
            y,
            len(browser.tree),
            browser.tree_scroll,
            len(browser.visible),
            browser.list_scroll,
            has_selection=browser.shown is not None,
        )
        context.area.tag_redraw()
        return self._handle(context, event, browser, lay, target)

    def _column(self, browser: PropBrowser, lay: pb.Layout, name: str):
        if name == "tree":
            return lay.tree, len(browser.tree), browser.tree_scroll
        return lay.list, len(browser.visible), browser.list_scroll

    def _drag(self, event, browser: PropBrowser, lay: pb.Layout):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        view, rows, _scroll = self._column(browser, lay, name)
        y = event.mouse_y - self._region.y
        new_scroll = pb.scroll_for_thumb(view, lay.row, rows, lay.scale, y + grab)
        if name == "tree":
            browser.tree_scroll = new_scroll
        else:
            browser.list_scroll = new_scroll
        return {"RUNNING_MODAL"}

    def _handle(self, context, event, browser: PropBrowser, lay: pb.Layout, target: tuple[str, int]):
        kind, index = target
        browser.hover = target
        if browser.dragging is not None:
            return self._drag(event, browser, lay)
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"RUNNING_MODAL"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            step = 3 * lay.row * (-1 if event.type == "WHEELUPMOUSE" else 1)
            if event.type == "TRACKPADPAN":
                step = event.mouse_prev_y - event.mouse_y
            if kind in {"tree", "tree_bar"}:
                browser.tree_scroll = pb.clamp_scroll(browser.tree_scroll + step, len(browser.tree), lay.row, lay.tree)
            else:
                browser.list_scroll = pb.clamp_scroll(browser.list_scroll + step, len(browser.visible), lay.row, lay.list)
            return {"RUNNING_MODAL"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            close_browser()
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE":
            if kind in {"close", "outside"}:
                close_browser()
                return {"CANCELLED"}
            if kind in {"tree_bar", "list_bar"}:
                name = kind.removesuffix("_bar")
                view, rows, scroll = self._column(browser, lay, name)
                bar = pb.thumb(view, lay.row, scroll, rows, lay.scale)
                if bar is not None:
                    y = event.mouse_y - self._region.y
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = (name, grab)
                    return self._drag(event, browser, lay)
                return {"RUNNING_MODAL"}
            if kind == "tree" and 0 <= index < len(browser.tree):
                browser.node = index
                browser.list_scroll = 0.0
                browser.focus = 0
                browser.refilter()
                if browser.visible:
                    browser.show(browser.visible[0])
                return {"RUNNING_MODAL"}
            if kind == "list" and 0 <= index < len(browser.visible):
                now = time.monotonic()
                is_double = index == browser._last_click_index and (now - browser._last_click_time) <= _DOUBLE_CLICK_SEC
                browser._last_click_time = now
                browser._last_click_index = index
                browser.focus = index
                browser.show(browser.visible[index])
                if is_double:
                    if _import_selected(context, browser, browser.visible[index]):
                        close_browser()
                        return {"FINISHED"}
                return {"RUNNING_MODAL"}
            if kind == "snap_floor":
                browser.snap_floor = not browser.snap_floor
                return {"RUNNING_MODAL"}
            if kind == "link_cache":
                browser.link_cache = not browser.link_cache
                browser.message = (
                    "Link to Cache enabled (0 KB in .blend)"
                    if browser.link_cache
                    else "Append + auto-instance enabled"
                )
                return {"RUNNING_MODAL"}
            if kind == "show_technical":
                browser.show_technical = not browser.show_technical
                browser.list_scroll = 0.0
                browser.refilter()
                if browser.visible:
                    browser.show(browser.visible[0])
                return {"RUNNING_MODAL"}
            if kind == "import_cursor" and browser.shown is not None:
                _import_selected(context, browser, browser.shown)
                return {"RUNNING_MODAL"}
            if kind == "import_close" and browser.shown is not None:
                if _import_selected(context, browser, browser.shown):
                    close_browser()
                    return {"FINISHED"}
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}
        if event.type in {"UP_ARROW", "DOWN_ARROW", "PAGE_UP", "PAGE_DOWN"} and browser.visible:
            page_rows = max(1, int(lay.list.h // max(1.0, lay.row)))
            if event.type == "UP_ARROW":
                step = -1
            elif event.type == "DOWN_ARROW":
                step = 1
            elif event.type == "PAGE_UP":
                step = -page_rows
            else:
                step = page_rows
            browser.focus = min(max(0, browser.focus + step), len(browser.visible) - 1)
            browser.list_scroll = pb.scroll_to_show(browser.list_scroll, browser.focus, lay.row, lay.list)
            browser.show(browser.visible[browser.focus])
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER"} and browser.shown is not None:
            if _import_selected(context, browser, browser.shown):
                close_browser()
                return {"FINISHED"}
            return {"RUNNING_MODAL"}
        if event.type == "BACK_SPACE":
            browser.query = "" if event.ctrl else browser.query[:-1]
            browser.list_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.show(browser.visible[0])
            return {"RUNNING_MODAL"}
        if event.unicode and event.unicode.isprintable() and not (event.ctrl or event.alt or event.oskey):
            browser.query += event.unicode
            browser.list_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.show(browser.visible[0])
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}


def _atexit_cancel() -> None:
    """Safe interpreter-exit hook: only cancels OS preview subprocesses (never touches bpy.data)."""
    try:
        prop_previews.cancel_all()
    except Exception:
        pass
    _open.clear()


atexit.register(_atexit_cancel)


def register() -> None:
    bpy.utils.register_class(CS2RIG_OT_browse_world_props)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister() -> None:
    close_browser()
    try:
        atexit.unregister(_atexit_cancel)
    except Exception:
        pass
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_world_props)
