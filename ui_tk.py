"""X11 and Windows front end: Tk windows (the toolkit the Windows original uses) + mss capture.

Platform bits, all through ctypes (no extra packages):
  * Windows: click-through with WS_EX_TRANSPARENT, the ore text on a see-through colour key,
    per-monitor DPI awareness so window and capture pixels match, Left Alt read with GetAsyncKeyState.
  * X11: click-through with an XShape input region, Left Alt read with XQueryKeymap.
    The see-through windows need a compositor (KDE, Cinnamon, XFCE and GNOME have one on by default).

Lock: the panel goes click-through. Hold Left Alt to make it clickable again (the original's trick,
which works here because X11 and Windows let apps see keys). On X11 the Unlock button also stays
clickable on its own, and `scmb --toggle-lock` works too.
"""
import ctypes
import ctypes.util
import os
import queue
import signal
import sys
import tkinter as tk
import tkinter.font as tkfont
import webbrowser

import core

WIN = core.IS_WINDOWS
KEY_COLOUR = "#010101"   # Windows: pixels this colour are see-through on the ore overlay
BG = "#0d0d0d"
FG = "#ffffff"
BTN = "#222222"


# ---------------------------------------------------------------- platform helpers
class WinAPI:
    GWL_EXSTYLE = -20
    WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
    WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x08000000
    VK_LMENU = 0xA4

    def __init__(self):
        self.u = ctypes.windll.user32
        self.u.GetWindowLongW.restype = ctypes.c_long
        self.u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.u.SetWindowLongW.restype = ctypes.c_long
        self.u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        self.u.GetParent.restype = ctypes.c_void_p
        self.u.GetParent.argtypes = [ctypes.c_void_p]

    @staticmethod
    def dpi_aware():
        """Window positions and screen captures in the same (physical) pixels, even at 125%/150%."""
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass

    def hwnd(self, win):
        win.update_idletasks()
        return self.u.GetParent(win.winfo_id()) or win.winfo_id()

    def _ex(self, win, add=0, remove=0):
        h = self.hwnd(win)
        style = self.u.GetWindowLongW(h, self.GWL_EXSTYLE)
        self.u.SetWindowLongW(h, self.GWL_EXSTYLE, (style | add) & ~remove)

    def tool_window(self, win):
        self._ex(win, add=self.WS_EX_TOOLWINDOW)

    def click_through(self, win, on, keep=None):
        # Windows can only make the whole window click-through; Left Alt brings it back.
        if on:
            self._ex(win, add=self.WS_EX_LAYERED | self.WS_EX_TRANSPARENT)
        else:
            self._ex(win, remove=self.WS_EX_TRANSPARENT)

    def left_alt(self):
        return bool(self.u.GetAsyncKeyState(self.VK_LMENU) & 0x8000)


class X11API:
    SHAPE_INPUT, SHAPE_SET, UNSORTED = 2, 0, 0
    XK_ALT_L = 0xFFE9

    class XRect(ctypes.Structure):
        _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short),
                    ("width", ctypes.c_ushort), ("height", ctypes.c_ushort)]

    def __init__(self):
        x11 = ctypes.util.find_library("X11")
        xext = ctypes.util.find_library("Xext")
        if not x11 or not xext:
            raise OSError("libX11 / libXext not found")
        self.x = ctypes.CDLL(x11)
        self.xe = ctypes.CDLL(xext)
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x.XFlush.argtypes = [ctypes.c_void_p]
        self.x.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self.x.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.xe.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self.xe.XShapeCombineMask.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_ulong, ctypes.c_int]
        self.dpy = self.x.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("can't open the X display")
        self.alt_kc = self.x.XKeysymToKeycode(self.dpy, self.XK_ALT_L)

    @staticmethod
    def xid(win):
        win.update_idletasks()
        try:
            return int(win.wm_frame(), 16)  # the real top-level window, not Tk's inner one
        except (ValueError, tk.TclError):
            return win.winfo_id()

    def tool_window(self, win):
        pass

    def click_through(self, win, on, keep=None):
        w = self.xid(win)
        if not on:
            self.xe.XShapeCombineMask(self.dpy, w, self.SHAPE_INPUT, 0, 0, 0, self.SHAPE_SET)  # back to normal
        else:
            rects, n = None, 0
            if keep is not None:
                keep.update_idletasks()
                r = self.XRect(keep.winfo_rootx() - win.winfo_rootx(), keep.winfo_rooty() - win.winfo_rooty(),
                               keep.winfo_width(), keep.winfo_height())
                rects, n = ctypes.byref(r), 1
            self.xe.XShapeCombineRectangles(self.dpy, w, self.SHAPE_INPUT, 0, 0, rects, n,
                                            self.SHAPE_SET, self.UNSORTED)
        self.x.XFlush(self.dpy)

    def left_alt(self):
        if not self.alt_kc:
            return False
        keys = ctypes.create_string_buffer(32)
        self.x.XQueryKeymap(self.dpy, keys)
        return bool(keys.raw[self.alt_kc // 8] >> (self.alt_kc % 8) & 1)


class NoAPI:
    """Fallback if the X libraries can't be loaded: everything works except click-through and Left Alt."""
    def tool_window(self, win):
        pass

    def click_through(self, win, on, keep=None):
        pass

    def left_alt(self):
        return False


# ---------------------------------------------------------------- app
class App:
    def __init__(self, args):
        self.args = args
        self.cfg = core.load_config()
        self.q = queue.Queue()
        self.capture = None
        self.engine = None
        self.mon = (0, 0)
        self.mon_size = None
        self.locked = False
        self.alt_down = False
        self.minimised = False
        self.editor = None
        self.overlay = self.panel = None
        self._toggle_flag = False

        if WIN:
            WinAPI.dpi_aware()
        self.root = tk.Tk()
        self.root.withdraw()
        if WIN:
            self.api = WinAPI()
        else:
            try:
                self.api = X11API()
            except OSError as e:
                print(f"[SCMB] {e}: click-through and Left Alt are off.", file=sys.stderr)
                self.api = NoAPI()
        fams = set(tkfont.families(self.root))
        want = self.cfg.get("font") or "Electrolize"
        self.family = want if want in fams else ("Arial" if "Arial" in fams else "Helvetica")

    def run(self):
        if not WIN:
            core.PID_FILE.write_text(str(os.getpid()))
            signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "_toggle_flag", True))
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: self.root.after(0, self.on_quit))
        if self.args.test_image:
            from capture import FileCapture
            self.capture = FileCapture(self.args.test_image)
        else:
            from capture import MssCapture
            try:
                self.capture = MssCapture(self.cfg.get("monitor", 1))
            except ImportError:
                print("[SCMB] The `mss` package is missing: pip install mss (see the README).", file=sys.stderr)
                return 1
        self.capture.start(self.on_capture_ready, self.on_capture_error)
        if self.capture.ready():
            self.root.mainloop()
        return 0

    def on_capture_error(self, msg):
        print(f"[SCMB] {msg}", file=sys.stderr)
        self.on_quit()

    def on_capture_ready(self, info):
        if info.get("position"):
            self.mon = tuple(info["position"])
        if info.get("size"):
            self.mon_size = tuple(info["size"])
            core.fit_to_screen(self.cfg, *self.mon_size)
        self.build_overlay()
        self.build_panel()
        self.engine = core.Engine(self.cfg, self.capture,
                                  on_ore=lambda t: self.q.put(("ore", t)),
                                  on_fps=lambda v: self.q.put(("fps", v)),
                                  debug=self.args.debug)
        self.engine.start()
        self.root.after(50, self.pump)
        self.root.after(100, self.watch_keys)
        self.root.after(1000, self.keep_on_top)
        print(f"[SCMB] Running ({'Windows' if WIN else 'X11'}). Use Edit layout on the panel to line the "
              "boxes up with your HUD.")

    # ---------- window helpers
    def toplevel(self, alpha=None):
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        if alpha is not None:
            try:
                w.attributes("-alpha", alpha)
            except tk.TclError:
                pass
        return w

    def at(self, win, x, y, w=None, h=None):
        X, Y = self.mon[0] + int(x), self.mon[1] + int(y)
        win.geometry(f"{int(w)}x{int(h)}+{X}+{Y}" if w and h else f"+{X}+{Y}")

    def keep_on_top(self):
        # a borderless game raised over us would hide the overlay; put it back on top now and then
        for w in (self.overlay, self.panel):
            if w is not None and w.winfo_viewable():
                w.lift()
        if self.editor is not None:
            self.editor.win.lift()
        self.root.after(1000, self.keep_on_top)

    # ---------- ore text overlay
    def build_overlay(self):
        o = self.cfg["output"]
        if WIN:
            self.overlay = self.toplevel()
            bg = KEY_COLOUR
            self.overlay.configure(bg=bg)
            self.overlay.attributes("-transparentcolor", KEY_COLOUR)
        else:
            self.overlay = self.toplevel(alpha=0.8)  # X11 Tk has no colour key: a dark box, hidden when empty
            bg = "#000000"
        self.at(self.overlay, o["x"], o["y"], o["w"], o["h"])
        self.ore_canvas = tk.Canvas(self.overlay, bg=bg, highlightthickness=0, bd=0)
        self.ore_canvas.pack(fill="both", expand=True)
        self.ore_text = ""
        self.overlay.update_idletasks()
        self.api.tool_window(self.overlay)
        self.api.click_through(self.overlay, True)
        if not WIN:
            self.overlay.withdraw()

    def draw_ore(self):
        c = self.ore_canvas
        c.delete("all")
        if not self.ore_text:
            return
        f = (self.family, int(self.cfg.get("font_size", 14)), "bold")  # points, like the GTK side
        y = int(self.cfg["output"]["h"]) // 2
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
            c.create_text(10 + dx, y + dy, text=self.ore_text, anchor="w", font=f, fill="#000000")
        c.create_text(10, y, text=self.ore_text, anchor="w", font=f, fill=FG)

    def set_ore(self, text):
        self.ore_text = text
        self.draw_ore()
        if not WIN and self.editor is None:
            if text:
                self.overlay.deiconify()
                self.api.click_through(self.overlay, True)  # re-apply: mapping can reset the shape
            else:
                self.overlay.withdraw()

    # ---------- control panel
    def button(self, parent, text, cmd, fg=FG):
        return tk.Button(parent, text=text, command=cmd, bg=BTN, fg=fg, activebackground="#333333",
                         activeforeground=fg, relief="flat", bd=0, padx=8, pady=2,
                         font=(self.family, 9, "bold"), highlightthickness=0, cursor="hand2")

    def build_panel(self):
        p = self.cfg["panel"]
        self.panel = self.toplevel(alpha=0.9)
        self.panel.configure(bg=BG)
        self.at(self.panel, p["x"], p["y"])
        f = (self.family, 9)
        box = tk.Frame(self.panel, bg=BG, padx=10, pady=6)
        box.pack(fill="both", expand=True)

        head = tk.Frame(box, bg=BG)
        head.pack(fill="x")
        self.light = tk.Canvas(head, width=12, height=12, bg=BG, highlightthickness=0)
        self.light_dot = self.light.create_oval(1, 1, 11, 11, fill="#555555", outline="")
        self.light.pack(side="left", padx=(0, 6))
        self.fps_label = tk.Label(head, text="Server FPS: --", bg=BG, fg="#555555", font=(self.family, 10, "bold"))
        self.fps_label.pack(side="left", fill="x", expand=True, anchor="w")
        self.min_btn = self.button(head, "–", self.toggle_minimise)
        self.min_btn.pack(side="right")

        self.body = tk.Frame(box, bg=BG)
        self.body.pack(fill="x", pady=(6, 0))
        row1 = tk.Frame(self.body, bg=BG)
        row1.pack(fill="x", pady=2)
        tk.Label(row1, text="UI calibration layout:", bg=BG, fg=FG, font=f).pack(side="left")
        self.lock_btn = self.button(row1, "Lock", self.toggle_lock)
        self.lock_btn.pack(side="right", padx=(6, 0))
        self.button(row1, "Edit layout", self.open_editor).pack(side="right")

        row2 = tk.Frame(self.body, bg=BG)
        row2.pack(fill="x", pady=2)
        tk.Label(row2, text="HUD font size:", bg=BG, fg=FG, font=f).pack(side="left")
        self.fps_var = tk.BooleanVar(value=bool(self.cfg.get("fps_enabled", True)))
        tk.Checkbutton(row2, text="Server FPS", variable=self.fps_var, command=self.on_fps_toggle, bg=BG, fg=FG,
                       selectcolor=BTN, activebackground=BG, activeforeground=FG, font=f,
                       highlightthickness=0, bd=0).pack(side="right")
        scale = tk.Scale(row2, from_=10, to=32, orient="horizontal", showvalue=True, command=self.on_font,
                         bg=BG, fg=FG, troughcolor=BTN, highlightthickness=0, bd=0, length=120, font=f)
        scale.set(int(self.cfg.get("font_size", 14)))
        scale.pack(side="left", fill="x", expand=True, padx=6)

        row3 = tk.Frame(self.body, bg=BG)
        row3.pack(fill="x", pady=(4, 0))
        self.copy_btn = self.button(row3, "Copy r_displayinfo", self.copy_cmd, fg="#00ffcc")
        for b in (self.button(row3, "GitHub", lambda: webbrowser.open(core.REPO_URL), fg="#94a3b8"),
                  self.button(row3, "Ko-fi", lambda: webbrowser.open(core.KOFI_URL), fg="#ff5e5b"),
                  self.copy_btn,
                  self.button(row3, "Quit", self.on_quit)):
            b.pack(side="left", expand=True, fill="x", padx=2)

        row4 = tk.Frame(self.body, bg=BG)
        row4.pack(fill="x", pady=(4, 0))
        self.upd_var = tk.BooleanVar(value=bool(self.cfg.get("update_check")))
        self.auto_var = tk.BooleanVar(value=bool(self.cfg.get("auto_update")))
        for text, var, which in (("Check for updates", self.upd_var, "check"),
                                 ("Install automatically", self.auto_var, "auto")):
            tk.Checkbutton(row4, text=text, variable=var, command=lambda w=which: self.on_update_ticks(w), bg=BG, fg=FG,
                           selectcolor=BTN, activebackground=BG, activeforeground=FG, font=f,
                           highlightthickness=0, bd=0).pack(side="left", padx=(0, 8))
        rel = getattr(self.args, "update_available", None)
        if rel:
            self.upd_btn = self.button(row4, f"Update to {rel[0]}", lambda: self.do_update(rel), fg="#ffcc00")
            self.upd_btn.pack(side="right")

        self.set_fps(None)
        self.panel.update_idletasks()
        self.api.tool_window(self.panel)

    def on_update_ticks(self, which):
        if which == "auto" and self.auto_var.get():
            self.upd_var.set(True)    # installing automatically needs the check on
        if which == "check" and not self.upd_var.get():
            self.auto_var.set(False)  # no check, nothing to install
        self.cfg["update_check"] = bool(self.upd_var.get())
        self.cfg["auto_update"] = bool(self.auto_var.get())
        core.save_config(self.cfg)

    def do_update(self, rel):
        import updater
        self.upd_btn.configure(text="Updating...")
        self.root.update_idletasks()
        try:
            updater.install(rel[0], rel[1], self.args.version, self.cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[SCMB] Update failed, still on {self.args.version}: {e}", file=sys.stderr)
            self.upd_btn.configure(text="Update failed (see terminal)")
            return
        core.save_config(self.cfg)
        print(f"[SCMB] Updated to {rel[0]}, restarting. `scmb --rollback` puts {self.args.version} back.")
        self.on_quit()
        updater.restart()

    def set_fps(self, val):
        c = core.fps_colour(val)
        if c is None:
            off = not self.cfg.get("fps_enabled", True)
            text, hexc = ("Server FPS: off" if off else "Server FPS: --"), "#555555"
        else:
            text, _, hexc = c
        self.fps_label.configure(text=text, fg=hexc)
        self.light.itemconfigure(self.light_dot, fill=hexc)

    def toggle_minimise(self):
        self.minimised = not self.minimised
        if self.minimised:
            self.body.pack_forget()
        else:
            self.body.pack(fill="x", pady=(6, 0))
        self.min_btn.configure(text="▢" if self.minimised else "–")
        self.panel.geometry("")  # shrink/grow to fit

    def on_fps_toggle(self):
        self.cfg["fps_enabled"] = bool(self.fps_var.get())
        core.save_config(self.cfg)
        self.set_fps(None)

    def on_font(self, value):
        size = int(float(value))
        if size != self.cfg.get("font_size"):
            self.cfg["font_size"] = size
            core.save_config(self.cfg)
            self.draw_ore()

    def copy_cmd(self):
        self.root.clipboard_clear()
        self.root.clipboard_append("r_displayinfo = 1")
        self.copy_btn.configure(text="COPIED!")
        self.root.after(1500, lambda: self.copy_btn.configure(text="Copy r_displayinfo"))

    # ---------- lock + Left Alt
    def apply_lock(self):
        through = self.locked and not self.alt_down
        self.api.click_through(self.panel, through, keep=None if WIN else self.lock_btn)

    def toggle_lock(self):
        self.locked = not self.locked
        if self.locked and self.minimised:
            self.toggle_minimise()  # the Unlock button lives in the body; keep it on screen
        hint = "Unlock (hold L-Alt)" if WIN else "Unlock"
        self.lock_btn.configure(text=hint if self.locked else "Lock",
                                bg="#ff5500" if self.locked else BTN)
        try:
            self.panel.attributes("-alpha", 0.55 if self.locked else 0.9)
        except tk.TclError:
            pass
        self.root.after(20, self.apply_lock)  # let the button's new size settle first
        print(f"[SCMB] Panel {'locked (click-through)' if self.locked else 'unlocked'}")

    def watch_keys(self):
        if self._toggle_flag:
            self._toggle_flag = False
            self.toggle_lock()
        alt = self.api.left_alt()
        if alt != self.alt_down:
            self.alt_down = alt
            if self.locked:
                self.apply_lock()
        self.root.after(100, self.watch_keys)

    # ---------- queue from the worker
    def pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "ore":
                    self.set_ore(val)
                else:
                    self.set_fps(val)
        except queue.Empty:
            pass
        self.root.after(50, self.pump)

    # ---------- layout editor
    def open_editor(self):
        if self.editor is not None:
            return
        self.engine.paused = True
        self.editor = Editor(self)

    def editor_closed(self, saved):
        self.editor = None
        self.engine.paused = False
        if saved:
            core.save_config(self.cfg)
            o, p = self.cfg["output"], self.cfg["panel"]
            self.at(self.overlay, o["x"], o["y"], o["w"], o["h"])
            self.at(self.panel, p["x"], p["y"])
        self.panel.deiconify()
        if WIN or self.ore_text:
            self.overlay.deiconify()
        self.root.after(50, lambda: (self.api.click_through(self.overlay, True), self.apply_lock(), self.draw_ore()))

    def on_quit(self):
        if self.engine:
            self.engine.stop()
        if self.capture:
            self.capture.stop()
        if not WIN:
            try:
                core.PID_FILE.unlink()
            except OSError:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


class Editor:
    """A dimmed full-screen layer over the game with draggable/resizable boxes.
    Save writes them to the config; Esc or Cancel throws the changes away."""

    def __init__(self, app):
        self.app = app
        app.panel.update_idletasks()
        self.m = core.EditorModel(app.cfg, app.panel.winfo_width(), app.panel.winfo_height())
        app.overlay.withdraw()
        app.panel.withdraw()
        w, h = app.mon_size or (app.root.winfo_screenwidth(), app.root.winfo_screenheight())
        self.win = app.toplevel(alpha=0.55)
        self.win.configure(bg="#000000")
        app.at(self.win, 0, 0, w, h)
        self.c = tk.Canvas(self.win, bg="#000000", highlightthickness=0, cursor="fleur")
        self.c.pack(fill="both", expand=True)
        bar = tk.Frame(self.c, bg="#111111", padx=12, pady=8)
        tk.Label(bar, text="Drag the boxes over your HUD. Corners and edges resize.", bg="#111111", fg=FG,
                 font=(app.family, 10)).pack(side="left", padx=(0, 8))
        app.button(bar, "Save", lambda: self.close(True)).pack(side="left", padx=4)
        app.button(bar, "Cancel", lambda: self.close(False)).pack(side="left", padx=4)
        self.c.create_window(w // 2, 40, window=bar, anchor="n")
        self.c.bind("<ButtonPress-1>", self.press)
        self.c.bind("<B1-Motion>", self.drag)
        self.win.bind("<Escape>", lambda e: self.close(False))
        self.win.update_idletasks()
        self.win.focus_force()
        self.start = (0, 0)
        self.draw()

    def press(self, e):
        self.start = (e.x, e.y)
        self.m.begin(e.x, e.y)

    def drag(self, e):
        if self.m.update(e.x - self.start[0], e.y - self.start[1]):
            self.draw()

    def draw(self):
        c, m = self.c, self.m
        c.delete("box")
        for k, b in m.boxes.items():
            col = m.HEX[k]
            x0, y0, x1, y1 = b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]
            c.create_rectangle(x0, y0, x1, y1, outline=col, width=3, tags="box")
            c.create_rectangle(x0 + 3, y0 + 3, x0 + 12 + 7 * len(m.LABELS[k]), y0 + 19, fill="#000000",
                               outline="", tags="box")
            c.create_text(x0 + 7, y0 + 11, text=m.LABELS[k], anchor="w", fill=FG,
                          font=("Helvetica", 8, "bold"), tags="box")
            if k == "panel":
                continue
            g = m.GRIP / 2
            for hx, hy in m.handles(b).values():
                c.create_rectangle(hx - g, hy - g, hx + g, hy + g, fill=FG, outline="#000000", tags="box")

    def close(self, saved):
        if saved:
            self.m.save_into(self.app.cfg)
        self.win.destroy()
        self.app.editor_closed(saved)


def run(args):
    return App(args).run()
