"""Shared, toolkit-free parts of SCMB: config, OCR, the capture + OCR worker, and the layout-editor maths.

Used by both front ends: ui_gtk.py (Wayland, layer-shell) and ui_tk.py (X11 and Windows).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2

from signatures import MINING_DB

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    CONF_DIR = Path(os.environ.get("APPDATA", Path.home())) / "scmb"
else:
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
    "ore_hold_s": 2.0,        # keep the rock type on screen at least this long after the last good read
    "font": "Electrolize",
    "tesseract": "",          # empty = find it on PATH (or the usual install folder on Windows)
    "monitor": 1,             # X11/Windows: which screen to read (1 = main screen, 2 = second, ...)
    "restore_token": None,    # Wayland: remembers which screen was shared
    "update_check": False,    # opt-in: look for a newer tagged release on GitHub (at most every 12 h)
    "auto_update": False,     # opt-in: install it by itself at start, then restart
    "update_last_check": 0,
    "update_rollback": None,
    "update_previous_version": None,
}
FPS_RE = re.compile(r"(?:Server\s+FPS:?\s*|FPS:?\s*)([0-9.]+)", re.IGNORECASE)
STICKY_S = 5.0      # keep the last server FPS on screen this long when the readout is unreadable
BLANK_FRAMES = 4    # clear the ore text after this many frames with no match (and ore_hold_s has passed)
LOOP_S = 0.04
BOX_KEYS = ("scanner", "output", "fps", "panel")


# ---------------------------------------------------------------- config
def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        cfg.update(json.loads(CONF_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONF_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    tmp.replace(CONF_FILE)


def fit_to_screen(cfg, mw, mh):
    """Pull any box that's off this screen back onto it. The defaults are for 2560x1440, so on a
    1920x1080 screen the FPS box started off the right edge and couldn't be dragged (Rodson, 30-11)."""
    for k in BOX_KEYS:
        b = cfg[k]
        w, h = b.get("w", 200), b.get("h", 40)
        b["x"] = int(max(0, min(b["x"], mw - min(w, mw))))
        b["y"] = int(max(0, min(b["y"], mh - min(h, mh))))


# ---------------------------------------------------------------- OCR
def find_tesseract(configured):
    if configured:
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            exe = os.path.join(base, "Tesseract-OCR", "tesseract.exe")
            if os.path.isfile(exe):
                return exe
    return "tesseract"


# Windows: stop every OCR call flashing a console window.
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


def prep(img_gray, threshold):
    """The image Tesseract actually sees: 3x larger, then black and white at `threshold`."""
    big = cv2.resize(img_gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    _, th = cv2.threshold(big, threshold, 255, cv2.THRESH_BINARY)
    return th


DEBUG_DIR = CONF_DIR / "debug"
DEBUG_EVERY_S = 5.0


def ocr(img_gray, tess, threshold, extra_args):
    th = prep(img_gray, threshold)
    ok, png = cv2.imencode(".png", th)
    if not ok:
        return ""
    try:
        r = subprocess.run([tess, "stdin", "stdout", "--psm", "6", *extra_args], input=png.tobytes(),
                           capture_output=True, timeout=5, creationflags=_NO_WINDOW)
        return r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------------------------------------------------------------- worker
class Engine:
    """Reads the boxes off the screen and OCRs them on a worker thread.

    The front end passes on_ore(text) and on_fps(value or None); both are called FROM THE WORKER
    THREAD, so each front end hands them to its own GUI loop. Set `paused` while the editor is open.
    """

    def __init__(self, cfg, capture, on_ore, on_fps, debug=False):
        self.cfg = cfg
        self.capture = capture
        self.on_ore = on_ore
        self.on_fps = on_fps
        self.debug = debug
        self.paused = False
        self.running = False
        self.tess = find_tesseract(cfg.get("tesseract"))

    def start(self):
        if not self.tess or (not shutil.which(self.tess) and not os.path.isfile(self.tess)):
            print("[SCMB] Can't find Tesseract OCR. Install it (see the README) or set \"tesseract\" in "
                  f"{CONF_FILE}.", file=sys.stderr)
        self.running = True
        threading.Thread(target=self.loop, daemon=True).start()

    def stop(self):
        self.running = False

    def dump(self, name, gray, threshold):
        """--debug: save what a box captured and what Tesseract was given, overwriting each time."""
        try:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(DEBUG_DIR / f"{name}-captured.png"), gray)
            cv2.imwrite(str(DEBUG_DIR / f"{name}-ocr-input.png"), prep(gray, threshold))
        except Exception as e:  # noqa: BLE001
            print(f"[debug] couldn't save {name} images: {e}")

    def loop(self):
        current, blanks, last_ore_t = "", 0, 0.0
        last_fps, last_fps_t = None, 0.0
        last_dump = 0.0
        if self.debug:
            print(f"[debug] saving box images every {DEBUG_EVERY_S:.0f} s to {DEBUG_DIR}")
        while self.running:
            t0 = time.monotonic()
            dump_now = self.debug and t0 - last_dump >= DEBUG_EVERY_S
            if self.paused or not self.capture.ready():
                time.sleep(0.1)
                continue
            try:
                g = self.capture.crop(self.cfg["scanner"])
                raw = ocr(g, self.tess, 125, ["-c", "tessedit_char_whitelist=0123456789,"]) if g is not None else ""
                sig = "".join(c for c in raw if c.isdigit())
                name = MINING_DB.get(sig) if len(sig) >= 3 else None
                if self.debug and raw:
                    print(f"[debug] scanner raw={raw!r} sig={sig} -> {name}")
                if dump_now:
                    last_dump = t0
                    if g is not None:
                        self.dump("scanner", g, 125)
                if name:
                    blanks, last_ore_t = 0, time.monotonic()
                    if name != current:
                        current = name
                        self.on_ore(name)
                else:
                    blanks += 1
                    # Rodson, 03-12-2026: the rock type flashed on and off between reads, so hold it on screen.
                    held = time.monotonic() - last_ore_t < float(self.cfg.get("ore_hold_s", 2.0))
                    if blanks >= BLANK_FRAMES and current and not held:
                        current = ""
                        self.on_ore("")

                if not self.cfg.get("fps_enabled", True):
                    last_fps = None
                    time.sleep(max(0.0, LOOP_S - (time.monotonic() - t0)))
                    continue
                g = self.capture.crop(self.cfg["fps"])
                raw = ocr(g, self.tess, 120, []) if g is not None else ""
                m = FPS_RE.search(raw)
                whole = m.group(1).rstrip(".").split(".")[0] if m else ""
                if self.debug and (raw or dump_now):  # a blank read is shown too, once per snapshot
                    print(f"[debug] fps raw={raw!r} -> {whole or '-'}")
                if dump_now:
                    if g is not None:
                        self.dump("fps", g, 120)
                    else:
                        print(f"[debug] the FPS box is outside the captured screen: {self.cfg['fps']}")
                if whole:
                    last_fps, last_fps_t = whole, time.monotonic()
                    self.on_fps(whole)
                elif last_fps is not None and time.monotonic() - last_fps_t > STICKY_S:
                    last_fps = None
                    self.on_fps(None)
            except Exception as e:  # noqa: BLE001
                print(f"[SCMB] loop error: {e}", file=sys.stderr)
            time.sleep(max(0.0, LOOP_S - (time.monotonic() - t0)))


def fps_colour(val):
    """(text, (r, g, b) 0-1, '#hex') for the panel's FPS readout and traffic light."""
    if val is None:
        return None
    v = int(val)
    if v >= 20:
        return f"Server FPS: {v}", (0, 1, 0.27), "#00ff44"
    if v < 10:
        return f"Server FPS: {v}", (1, 0.2, 0.2), "#ff3333"
    return f"Server FPS: {v}", (1, 0.8, 0), "#ffcc00"


# ---------------------------------------------------------------- layout editor maths (shared by both editors)
class EditorModel:
    """Draggable/resizable boxes for SCANNER, OUTPUT TEXT, SERVER FPS and the panel position."""
    COLORS = {"scanner": (1, 0.2, 0.2), "output": (0, 0.33, 1), "fps": (0, 1, 0.27), "panel": (1, 0.8, 0)}
    HEX = {"scanner": "#ff3333", "output": "#0055ff", "fps": "#00ff44", "panel": "#ffcc00"}
    LABELS = {"scanner": "SCANNER", "output": "OUTPUT TEXT", "fps": "SERVER FPS", "panel": "PANEL"}
    GRIP = 8
    MIN_W, MIN_H = 40, 20

    def __init__(self, cfg, panel_w, panel_h):
        self.boxes = {k: dict(cfg[k]) for k in ("scanner", "output", "fps")}
        self.boxes["panel"] = {"x": cfg["panel"]["x"], "y": cfg["panel"]["y"],
                               "w": max(panel_w, 120), "h": max(panel_h, 32)}
        self.target = None

    def handles(self, b):
        x, y, w, h = b["x"], b["y"], b["w"], b["h"]
        return {"nw": (x, y), "n": (x + w / 2, y), "ne": (x + w, y), "w": (x, y + h / 2), "e": (x + w, y + h / 2),
                "sw": (x, y + h), "s": (x + w / 2, y + h), "se": (x + w, y + h)}

    def begin(self, x, y):
        self.target = None
        for k in ("scanner", "output", "fps"):  # handles first, so small boxes stay resizable
            for side, (hx, hy) in self.handles(self.boxes[k]).items():
                if abs(x - hx) <= self.GRIP and abs(y - hy) <= self.GRIP:
                    self.target = (k, side, dict(self.boxes[k]))
                    return
        for k in BOX_KEYS:
            b = self.boxes[k]
            if b["x"] <= x <= b["x"] + b["w"] and b["y"] <= y <= b["y"] + b["h"]:
                self.target = (k, "move", dict(b))
                return

    def update(self, dx, dy):
        """Drag by (dx, dy) from where begin() was called. Returns True if something moved."""
        if not self.target:
            return False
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
        return True

    def save_into(self, cfg):
        for k in ("scanner", "output", "fps"):
            cfg[k] = {kk: int(v) for kk, v in self.boxes[k].items()}
        cfg["panel"] = {"x": int(self.boxes["panel"]["x"]), "y": int(self.boxes["panel"]["y"])}
