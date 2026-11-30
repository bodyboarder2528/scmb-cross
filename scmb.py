#!/usr/bin/env python3
"""SCMB-Linux: a Wayland (KDE Plasma) port of Star Citizen Mining Buddy.

Original: Star Citizen Mining Buddy (SCMB) by Steven Blair (Randm978),
https://github.com/stevenjblair/SCMB. GPL-3.0; this port is GPL-3.0 too.

What changed for Linux/Wayland:
  * screen capture: the desktop's screen-share prompt (xdg-desktop-portal + PipeWire) instead of mss
  * overlay windows: layer-shell surfaces (gtk4-layer-shell) instead of Tk + Windows API calls
  * click-through: an empty input region instead of WS_EX_TRANSPARENT
  * Left-Alt unlock: a Lock button + `scmb --toggle-lock` (bind it to a KDE shortcut), because
    Wayland apps can't see keys while the game has focus
  * settings live in ~/.config/scmb-linux/config.json instead of rewriting config.py
  * UI updates are handed to the GTK main loop (the original updated Tk from a worker thread)

Run with the `scmb` launcher (it preloads gtk4-layer-shell, which Python needs).
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_foreign("cairo")
import cairo  # noqa: E402
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LS  # noqa: E402

from signatures import MINING_DB  # noqa: E402

APP_ID = "io.github.scmb_linux"
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "scmb-linux"
CONF_FILE = CONF_DIR / "config.json"
PID_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "scmb-linux.pid"
REPO_URL = "https://github.com/stevenjblair/SCMB"
KOFI_URL = "https://ko-fi.com/randm978"

# Defaults from the original config.py (set for a 2560x1440 screen); drag them into place with Edit layout.
DEFAULTS = {
    "scanner": {"x": 1273, "y": 453, "w": 71, "h": 41},
    "output": {"x": 1310, "y": 450, "w": 220, "h": 65},
    "fps": {"x": 2238, "y": 76, "w": 110, "h": 25},
    "panel": {"x": 807, "y": 929},
    "font_size": 14,
    "fps_enabled": True,
    "font": "Electrolize",
    "tesseract": "tesseract",
    "restore_token": None,
}
FPS_RE = re.compile(r"(?:Server\s+FPS:?\s*|FPS:?\s*)([0-9.]+)", re.IGNORECASE)
STICKY_S = 5.0      # keep the last server FPS on screen this long when the readout is unreadable
BLANK_FRAMES = 4    # clear the ore text after this many frames with no match
LOOP_S = 0.04


# ---------------------------------------------------------------- config
def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        cfg.update(json.loads(CONF_FILE.read_text()))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONF_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    tmp.replace(CONF_FILE)


# ---------------------------------------------------------------- OCR
def ocr(img_gray, tess, threshold, psm_args):
    big = cv2.resize(img_gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    _, th = cv2.threshold(big, threshold, 255, cv2.THRESH_BINARY)
    ok, png = cv2.imencode(".png", th)
    if not ok:
        return ""
    try:
        r = subprocess.run([tess, "stdin", "stdout", "--psm", "6", *psm_args], input=png.tobytes(),
                           capture_output=True, timeout=5)
        return r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def crop(frame, box, scale):
    """Cut a box (logical px, relative to the shared monitor) out of a physical-pixel frame, as grayscale."""
    x, y = int(round(box["x"] * scale)), int(round(box["y"] * scale))
    w, h = max(1, int(round(box["w"] * scale))), max(1, int(round(box["h"] * scale)))
    H, W = frame.shape[:2]
    x, y = max(0, min(x, W - 1)), max(0, min(y, H - 1))
    part = frame[y:y + h, x:x + w]
    if part.size == 0:
        return None
    gray = cv2.cvtColor(part, cv2.COLOR_BGRA2GRAY)
    if abs(scale - 1.0) > 0.01:  # keep the OCR input the size the thresholds were tuned for
        gray = cv2.resize(gray, (max(1, int(round(box["w"]))), max(1, int(round(box["h"])))),
                          interpolation=cv2.INTER_AREA)
    return gray


# ---------------------------------------------------------------- layer-shell helpers
def layer_window(app, namespace, monitor, interactive=False):
    win = Gtk.Window(application=app)
    win.set_decorated(False)
    win.add_css_class("scmb-clear")
    LS.init_for_window(win)
    LS.set_namespace(win, namespace)
    LS.set_layer(win, LS.Layer.OVERLAY)
    LS.set_exclusive_zone(win, -1)
    LS.set_keyboard_mode(win, LS.KeyboardMode.ON_DEMAND if interactive else LS.KeyboardMode.NONE)
    if monitor is not None:
        LS.set_monitor(win, monitor)
    return win


def place(win, x, y, w=None, h=None):
    LS.set_anchor(win, LS.Edge.TOP, True)
    LS.set_anchor(win, LS.Edge.LEFT, True)
    LS.set_margin(win, LS.Edge.LEFT, int(x))
    LS.set_margin(win, LS.Edge.TOP, int(y))
    if w and h:
        win.set_default_size(int(w), int(h))
        win.set_size_request(int(w), int(h))


def set_click_through(win, on, keep=None):
    """on=True makes the window click-through. `keep` is a widget that stays clickable
    (the Unlock button), so a locked panel can always be unlocked with the mouse."""
    surf = win.get_surface()
    if surf is None:
        return
    if not on:
        surf.set_input_region(cairo.Region(cairo.RectangleInt(0, 0, 32767, 32767)))
        return
    region = cairo.Region()
    if keep is not None:
        ok, r = keep.compute_bounds(win)
        if ok:
            region = cairo.Region(cairo.RectangleInt(int(r.get_x()), int(r.get_y()),
                                                     int(r.get_width()) + 1, int(r.get_height()) + 1))
    surf.set_input_region(region)


CSS = """
window.scmb-clear { background: transparent; }
.scmb-panel { background: rgba(0,0,0,0.85); border-radius: 8px; padding: 6px 10px; color: #fff; }
.scmb-panel.locked { opacity: 0.55; }
.scmb-panel button { background: #222; color: #fff; border: 1px solid #333; border-radius: 5px;
                     padding: 2px 10px; min-height: 0; font-weight: bold; box-shadow: none; }
.scmb-panel button:hover { background: #333; }
.scmb-panel button.copy { color: #00ffcc; }
.scmb-panel button.kofi { color: #ff5e5b; }
.scmb-panel button.gh { color: #94a3b8; }
.scmb-panel button.unlock.active { background: #ff5500; }
.scmb-fps { font-weight: bold; }
.scmb-edit { background: rgba(0,0,0,0.15); }
.scmb-editbar { background: rgba(0,0,0,0.85); border-radius: 8px; padding: 8px 12px; color: #fff; }
.scmb-editbar button { font-weight: bold; }
"""


class App(Gtk.Application):
    def __init__(self, args):
        super().__init__(application_id=APP_ID)
        self.args = args
        self.cfg = load_config()
        self.capture = None
        self.monitor = None
        self.logical_w = None
        self.overlay = None
        self.panel = None
        self.editor = None
        self.locked = False
        self.minimised = False
        self.running = True
        self.font_css = Gtk.CssProvider()

    # ---------- startup
    def do_activate(self):
        if getattr(self, "_activated", False):
            return
        self._activated = True
        self.hold()
        if not LS.is_supported():
            print("[SCMB] This desktop doesn't support layer-shell overlays (KDE Plasma, Hyprland and Sway do;"
                  " GNOME doesn't). Exiting.", file=sys.stderr)
            self.quit()
            return
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        disp = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(disp, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_display(disp, self.font_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.apply_font()
        PID_FILE.write_text(str(os.getpid()))
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.toggle_lock)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self.on_quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.on_quit)

        if self.args.test_image:
            from capture import FileCapture
            self.capture = FileCapture(self.args.test_image)
        else:
            from capture import PortalCapture
            token = None if self.args.reset else self.cfg.get("restore_token")
            self.capture = PortalCapture(token)
        print("[SCMB] Starting screen capture (KDE will ask which screen to share the first time)...")
        self.capture.start(self.on_capture_ready, self.on_capture_error)

    def on_capture_error(self, msg):
        print(f"[SCMB] {msg}", file=sys.stderr)
        self.on_quit()

    def on_capture_ready(self, info):
        if info.get("restore_token"):
            self.cfg["restore_token"] = info["restore_token"]
            save_config(self.cfg)
        self.monitor = self.pick_monitor(info.get("position"), info.get("size"))
        mw = mh = None
        if self.monitor is not None:
            g = self.monitor.get_geometry()
            mw, mh = g.width, g.height
        elif info.get("size"):
            mw, mh = info["size"]
        self.logical_w = mw
        if mw and mh:
            self.fit_to_screen(mw, mh)
        self.build_overlay()
        self.build_panel()
        threading.Thread(target=self.loop, daemon=True).start()
        print("[SCMB] Running. Use Edit layout on the panel to line the boxes up with your HUD.")

    def fit_to_screen(self, mw, mh):
        """Pull any box that's off this screen back onto it. The defaults are for 2560x1440, so on a
        1920x1080 screen the FPS box started off the right edge and couldn't be dragged (Rodson, 30-11)."""
        for k in ("scanner", "output", "fps", "panel"):
            b = self.cfg[k]
            w, h = b.get("w", 200), b.get("h", 40)
            b["x"] = int(max(0, min(b["x"], mw - min(w, mw))))
            b["y"] = int(max(0, min(b["y"], mh - min(h, mh))))

    def pick_monitor(self, pos, size):
        mons = Gdk.Display.get_default().get_monitors()
        items = [mons.get_item(i) for i in range(mons.get_n_items())]
        if not items:
            return None
        if pos is not None:
            for m in items:
                g = m.get_geometry()
                if (g.x, g.y) == tuple(pos):
                    return m
        if size is not None:
            for m in items:
                g = m.get_geometry()
                if (g.width, g.height) == tuple(size):
                    return m
        return items[0]

    # ---------- ore text overlay
    def build_overlay(self):
        o = self.cfg["output"]
        self.overlay = layer_window(self, "scmb-overlay", self.monitor)
        place(self.overlay, o["x"], o["y"], o["w"], o["h"])
        self.ore_label = Gtk.Label(label="", xalign=0, yalign=0.5)
        self.ore_label.add_css_class("scmb-ore")
        self.ore_label.set_margin_start(10)
        self.overlay.set_child(self.ore_label)
        self.overlay.connect("map", lambda w: set_click_through(w, True))
        self.overlay.present()

    def apply_font(self):
        size = int(self.cfg.get("font_size", 14))
        fam = self.cfg.get("font") or "Electrolize"
        self.font_css.load_from_string(
            f'.scmb-ore {{ font-family: "{fam}", "Arial", sans-serif; font-size: {size}pt; font-weight: bold;'
            " color: #ffffff; text-shadow: 0 0 2px #000, 0 0 2px #000, 1px 1px 2px #000; }"
            f' .scmb-panel, .scmb-panel button, .scmb-editbar {{ font-family: "{fam}", "Arial", sans-serif; }}')

    # ---------- control panel
    def build_panel(self):
        p = self.cfg["panel"]
        self.panel = layer_window(self, "scmb-panel", self.monitor, interactive=True)
        place(self.panel, p["x"], p["y"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("scmb-panel")
        self.panel_box = box

        head = Gtk.Box(spacing=6)
        self.light = Gtk.DrawingArea(content_width=12, content_height=12, valign=Gtk.Align.CENTER)
        self.light_rgb = (0.33, 0.33, 0.33)
        self.light.set_draw_func(self.draw_light)
        self.fps_label = Gtk.Label(label="Server FPS: --", hexpand=True, xalign=0)
        self.fps_label.add_css_class("scmb-fps")
        self.min_btn = Gtk.Button(label="–", tooltip_text="Minimise / restore")
        self.min_btn.connect("clicked", self.toggle_minimise)
        head.append(self.light)
        head.append(self.fps_label)
        head.append(self.min_btn)
        box.append(head)

        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        row1 = Gtk.Box(spacing=6)
        row1.append(Gtk.Label(label="UI calibration layout:", hexpand=True, xalign=0))
        edit = Gtk.Button(label="🔓 Edit layout")
        edit.connect("clicked", lambda b: self.open_editor())
        self.lock_btn = Gtk.Button(label="🔒 Lock", tooltip_text="Make the panel click-through (this button stays clickable)")
        self.lock_btn.connect("clicked", lambda b: self.toggle_lock())
        row1.append(edit)
        row1.append(self.lock_btn)

        row2 = Gtk.Box(spacing=6)
        row2.append(Gtk.Label(label="HUD font size:", xalign=0))
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 10, 32, 1)
        scale.set_value(int(self.cfg.get("font_size", 14)))
        scale.set_hexpand(True)
        scale.set_draw_value(True)
        scale.connect("value-changed", self.on_font)
        row2.append(scale)
        fps_chk = Gtk.CheckButton(label="Server FPS", active=bool(self.cfg.get("fps_enabled", True)),
                                  tooltip_text="Read the server FPS (needs r_displayinfo 1 in the game console)")
        fps_chk.connect("toggled", self.on_fps_toggle)
        row2.append(fps_chk)

        row3 = Gtk.Box(spacing=6, homogeneous=True)
        for text, css, cb in (("🤝 GitHub", "gh", lambda b: self.open_url(REPO_URL)),
                              ("☕ Ko-fi", "kofi", lambda b: self.open_url(KOFI_URL)),
                              ("📋 r_displayinfo", "copy", self.copy_cmd),
                              ("✕ Quit", "quit", lambda b: self.on_quit())):
            b = Gtk.Button(label=text)
            b.add_css_class(css)
            b.connect("clicked", cb)
            row3.append(b)

        for r in (row1, row2, row3):
            self.body.append(r)
        box.append(self.body)
        self.panel.set_child(box)
        self.set_fps(None)
        self.panel.present()

    def draw_light(self, area, cr, w, h):
        cr.set_source_rgb(*self.light_rgb)
        cr.arc(w / 2, h / 2, min(w, h) / 2, 0, 6.283)
        cr.fill()

    def set_fps(self, val):
        if val is None:
            off = not self.cfg.get("fps_enabled", True)
            text, rgb, css = ("Server FPS: off" if off else "Server FPS: --"), (0.33, 0.33, 0.33), "#555555"
        else:
            v = int(val)
            text = f"Server FPS: {v}"
            rgb, css = ((0, 1, 0.27), "#00ff44") if v >= 20 else ((1, 0.2, 0.2), "#ff3333") if v < 10 else ((1, 0.8, 0), "#ffcc00")
        self.fps_label.set_markup(f'<span foreground="{css}">{GLib.markup_escape_text(text)}</span>')
        self.light_rgb = rgb
        self.light.queue_draw()
        return False

    def toggle_minimise(self, *_):
        self.minimised = not self.minimised
        self.body.set_visible(not self.minimised)
        self.min_btn.set_label("▢" if self.minimised else "–")
        self.panel.set_default_size(1, 1)  # let the window shrink/grow to fit

    def on_fps_toggle(self, chk):
        self.cfg["fps_enabled"] = chk.get_active()
        save_config(self.cfg)
        self.set_fps(None)

    def on_font(self, scale):
        self.cfg["font_size"] = int(scale.get_value())
        self.apply_font()
        save_config(self.cfg)

    def copy_cmd(self, btn):
        btn.get_clipboard().set("r_displayinfo = 1")
        btn.set_label("COPIED!")
        GLib.timeout_add(1500, lambda: (btn.set_label("📋 r_displayinfo"), False)[1])

    def open_url(self, url):
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def toggle_lock(self, *_):
        if self.panel is None:
            return True
        self.locked = not self.locked
        if self.locked and self.minimised:
            self.toggle_minimise()  # the Unlock button lives in the body; keep it on screen
        self.lock_btn.set_label("🔓 Unlock" if self.locked else "🔒 Lock")
        (self.panel_box.add_css_class if self.locked else self.panel_box.remove_css_class)("locked")
        # wait one frame so the button's new size is laid out before the input region is cut
        GLib.idle_add(lambda: (set_click_through(self.panel, self.locked, self.lock_btn), False)[1])
        print(f"[SCMB] Panel {'locked (click-through)' if self.locked else 'unlocked'}")
        return True  # keep the signal handler

    # ---------- layout editor (replaces the original's three draggable Tk boxes)
    def open_editor(self):
        if self.editor is not None:
            return
        self.editor = Editor(self)

    def editor_closed(self, saved):
        self.editor = None
        if saved:
            save_config(self.cfg)
            o, p = self.cfg["output"], self.cfg["panel"]
            place(self.overlay, o["x"], o["y"], o["w"], o["h"])
            place(self.panel, p["x"], p["y"])
        self.overlay.set_visible(True)
        self.panel.set_visible(True)
        GLib.idle_add(lambda: (set_click_through(self.overlay, True),
                               set_click_through(self.panel, self.locked, self.lock_btn), False)[2])

    # ---------- capture + OCR loop (worker thread)
    def loop(self):
        tess = self.cfg.get("tesseract") or "tesseract"
        current, blanks = "", 0
        last_fps, last_fps_t = None, 0.0
        while self.running:
            t0 = time.monotonic()
            frame = self.capture.grab()
            if frame is None or self.editor is not None:
                time.sleep(0.1)
                continue
            fw = frame.shape[1]
            scale = (fw / self.logical_w) if self.logical_w else 1.0
            try:
                g = crop(frame, self.cfg["scanner"], scale)
                raw = ocr(g, tess, 125, ["-c", "tessedit_char_whitelist=0123456789,"]) if g is not None else ""
                sig = "".join(c for c in raw if c.isdigit())
                name = MINING_DB.get(sig) if len(sig) >= 3 else None
                if self.args.debug and raw:
                    print(f"[debug] scanner raw={raw!r} sig={sig} -> {name}")
                if name:
                    blanks = 0
                    if name != current:
                        current = name
                        GLib.idle_add(self.ore_label.set_label, name)
                else:
                    blanks += 1
                    if blanks >= BLANK_FRAMES and current:
                        current = ""
                        GLib.idle_add(self.ore_label.set_label, "")

                if not self.cfg.get("fps_enabled", True):
                    last_fps = None
                    time.sleep(max(0.0, LOOP_S - (time.monotonic() - t0)))
                    continue
                g = crop(frame, self.cfg["fps"], scale)
                raw = ocr(g, tess, 120, []) if g is not None else ""
                m = FPS_RE.search(raw)
                whole = m.group(1).rstrip(".").split(".")[0] if m else ""
                if self.args.debug and raw:
                    print(f"[debug] fps raw={raw!r} -> {whole or '-'}")
                if whole:
                    last_fps, last_fps_t = whole, time.monotonic()
                    GLib.idle_add(self.set_fps, whole)
                elif last_fps is not None and time.monotonic() - last_fps_t > STICKY_S:
                    last_fps = None
                    GLib.idle_add(self.set_fps, None)
            except Exception as e:  # noqa: BLE001
                print(f"[SCMB] loop error: {e}", file=sys.stderr)
            time.sleep(max(0.0, LOOP_S - (time.monotonic() - t0)))

    def on_quit(self, *_):
        self.running = False
        if self.capture:
            self.capture.stop()
        try:
            PID_FILE.unlink()
        except OSError:
            pass
        self.release()
        self.quit()
        return False


class Editor:
    """Full-screen see-through layer with draggable/resizable boxes for SCANNER, OUTPUT TEXT, SERVER FPS
    and the panel position. Save writes them to the config; Esc or Cancel throws the changes away."""
    COLORS = {"scanner": (1, 0.2, 0.2), "output": (0, 0.33, 1), "fps": (0, 1, 0.27), "panel": (1, 0.8, 0)}
    LABELS = {"scanner": "SCANNER", "output": "OUTPUT TEXT", "fps": "SERVER FPS", "panel": "PANEL"}
    GRIP = 8
    MIN_W, MIN_H = 40, 20

    def __init__(self, app):
        self.app = app
        pw = max(app.panel.get_width(), 120)
        ph = max(app.panel.get_height(), 32)
        self.boxes = {k: dict(app.cfg[k]) for k in ("scanner", "output", "fps")}
        self.boxes["panel"] = {"x": app.cfg["panel"]["x"], "y": app.cfg["panel"]["y"], "w": pw, "h": ph}
        app.overlay.set_visible(False)
        app.panel.set_visible(False)

        self.win = layer_window(app, "scmb-editor", app.monitor, interactive=True)
        LS.set_keyboard_mode(self.win, LS.KeyboardMode.EXCLUSIVE)
        for e in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(self.win, e, True)
        ov = Gtk.Overlay()
        self.area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.area.add_css_class("scmb-edit")
        self.area.set_draw_func(self.draw)
        ov.set_child(self.area)
        bar = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=40)
        bar.add_css_class("scmb-editbar")
        bar.append(Gtk.Label(label="Drag the boxes over your HUD. Corners and edges resize."))
        save = Gtk.Button(label="🔒 Save")
        save.connect("clicked", lambda b: self.close(True))
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda b: self.close(False))
        bar.append(save)
        bar.append(cancel)
        ov.add_overlay(bar)
        self.win.set_child(ov)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.update)
        self.area.add_controller(drag)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda c, kv, kc, st: (self.close(False), True)[1] if kv == Gdk.KEY_Escape else False)
        self.win.add_controller(keys)
        self.target = None
        self.win.present()

    def handles(self, b):
        x, y, w, h = b["x"], b["y"], b["w"], b["h"]
        return {"nw": (x, y), "n": (x + w / 2, y), "ne": (x + w, y), "w": (x, y + h / 2), "e": (x + w, y + h / 2),
                "sw": (x, y + h), "s": (x + w / 2, y + h), "se": (x + w, y + h)}

    def draw(self, area, cr, W, H):
        for k, b in self.boxes.items():
            r, g, bl = self.COLORS[k]
            cr.set_source_rgba(r, g, bl, 0.25)
            cr.rectangle(b["x"], b["y"], b["w"], b["h"])
            cr.fill_preserve()
            cr.set_source_rgba(r, g, bl, 1)
            cr.set_line_width(2)
            cr.stroke()
            cr.set_source_rgba(0, 0, 0, 0.8)
            cr.rectangle(b["x"] + 3, b["y"] + 3, 9 + 7 * len(self.LABELS[k]), 16)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11)
            cr.move_to(b["x"] + 7, b["y"] + 15)
            cr.show_text(self.LABELS[k])
            if k == "panel":
                continue
            for hx, hy in self.handles(b).values():
                cr.set_source_rgb(1, 1, 1)
                cr.rectangle(hx - self.GRIP / 2, hy - self.GRIP / 2, self.GRIP, self.GRIP)
                cr.fill_preserve()
                cr.set_source_rgb(0, 0, 0)
                cr.set_line_width(1)
                cr.stroke()

    def begin(self, gesture, x, y):
        self.target = None
        for k in ("scanner", "output", "fps", "panel"):  # handles first, so small boxes stay resizable
            if k == "panel":
                continue
            for side, (hx, hy) in self.handles(self.boxes[k]).items():
                if abs(x - hx) <= self.GRIP and abs(y - hy) <= self.GRIP:
                    self.target = (k, side, dict(self.boxes[k]))
                    return
        for k in ("scanner", "output", "fps", "panel"):
            b = self.boxes[k]
            if b["x"] <= x <= b["x"] + b["w"] and b["y"] <= y <= b["y"] + b["h"]:
                self.target = (k, "move", dict(b))
                return

    def update(self, gesture, dx, dy):
        if not self.target:
            return
        k, side, o = self.target
        b = self.boxes[k]
        if side == "move":
            b["x"], b["y"] = round(o["x"] + dx), round(o["y"] + dy)
        else:
            if "e" in side:
                b["w"] = max(self.MIN_W, round(o["w"] + dx))
            if "s" in side:
                b["h"] = max(self.MIN_H, round(o["h"] + dy))
            if "w" in side:
                nx = min(o["x"] + o["w"] - self.MIN_W, round(o["x"] + dx))
                b["x"], b["w"] = nx, o["w"] + (o["x"] - nx)
            if "n" in side:
                ny = min(o["y"] + o["h"] - self.MIN_H, round(o["y"] + dy))
                b["y"], b["h"] = ny, o["h"] + (o["y"] - ny)
        b["x"], b["y"] = max(0, b["x"]), max(0, b["y"])
        self.area.queue_draw()

    def close(self, saved):
        if saved:
            for k in ("scanner", "output", "fps"):
                self.app.cfg[k] = {kk: int(v) for kk, v in self.boxes[k].items()}
            self.app.cfg["panel"] = {"x": int(self.boxes["panel"]["x"]), "y": int(self.boxes["panel"]["y"])}
        self.win.destroy()
        self.app.editor_closed(saved)


def send_toggle():
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, signal.SIGUSR1)
        return 0
    except (OSError, ValueError):
        print("SCMB isn't running.", file=sys.stderr)
        return 1


def main():
    ap = argparse.ArgumentParser(description="Star Citizen Mining Buddy for Linux (Wayland / KDE Plasma)")
    ap.add_argument("--toggle-lock", action="store_true", help="lock/unlock the running panel (bind to a KDE shortcut)")
    ap.add_argument("--reset", action="store_true", help="forget which screen was shared and ask again")
    ap.add_argument("--test-image", metavar="PATH", help="read a screenshot (or folder of them) instead of the screen")
    ap.add_argument("--debug", action="store_true", help="print what the OCR reads")
    args = ap.parse_args()
    if args.toggle_lock:
        return send_toggle()
    return App(args).run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
