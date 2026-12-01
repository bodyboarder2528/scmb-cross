"""Wayland front end (KDE Plasma, Hyprland, Sway): GTK4 + gtk4-layer-shell overlays.

  * overlay windows: layer-shell surfaces instead of Tk + Windows API calls
  * click-through: an empty input region
  * Left-Alt unlock: a Lock button + `scmb --toggle-lock` (bind it to a KDE shortcut), because
    Wayland apps can't see keys while the game has focus
"""
import os
import signal
import subprocess
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_foreign("cairo")
import cairo  # noqa: E402
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LS  # noqa: E402

import core  # noqa: E402

APP_ID = "io.github.scmb_linux"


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
        self.cfg = core.load_config()
        self.capture = None
        self.engine = None
        self.monitor = None
        self.overlay = None
        self.panel = None
        self.editor = None
        self.locked = False
        self.minimised = False
        self._ticking = False
        self.font_css = Gtk.CssProvider()

    # ---------- startup
    def do_activate(self):
        if getattr(self, "_activated", False):
            return
        self._activated = True
        self.hold()
        if not LS.is_supported():
            print("[SCMB] This desktop doesn't support layer-shell overlays (KDE Plasma, Hyprland and Sway do;"
                  " GNOME doesn't). On GNOME, log in to an X11 session, or try `scmb --x11`. Exiting.",
                  file=sys.stderr)
            self.quit()
            return
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        disp = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(disp, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_display(disp, self.font_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.apply_font()
        core.PID_FILE.write_text(str(os.getpid()))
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
            core.save_config(self.cfg)
        self.monitor = self.pick_monitor(info.get("position"), info.get("size"))
        mw = mh = None
        if self.monitor is not None:
            g = self.monitor.get_geometry()
            mw, mh = g.width, g.height
        elif info.get("size"):
            mw, mh = info["size"]
        self.capture.logical_w = mw
        if mw and mh:
            core.fit_to_screen(self.cfg, mw, mh)
        self.build_overlay()
        self.build_panel()
        self.engine = core.Engine(
            self.cfg, self.capture,
            on_ore=lambda t: GLib.idle_add(self.ore_label.set_label, t),
            on_fps=lambda v: GLib.idle_add(self.set_fps, v),
            debug=self.args.debug)
        self.engine.start()
        print("[SCMB] Running (Wayland). Use Edit layout on the panel to line the boxes up with your HUD.")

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
        for text, css, cb in (("🤝 GitHub", "gh", lambda b: self.open_url(core.REPO_URL)),
                              ("☕ Ko-fi", "kofi", lambda b: self.open_url(core.KOFI_URL)),
                              ("📋 r_displayinfo", "copy", self.copy_cmd),
                              ("✕ Quit", "quit", lambda b: self.on_quit())):
            b = Gtk.Button(label=text)
            b.add_css_class(css)
            b.connect("clicked", cb)
            row3.append(b)

        row4 = Gtk.Box(spacing=6)
        self.upd_chk = Gtk.CheckButton(label="Check for updates", active=bool(self.cfg.get("update_check")))
        self.auto_chk = Gtk.CheckButton(label="Install automatically", active=bool(self.cfg.get("auto_update")))
        self.upd_chk.connect("toggled", self.on_update_ticks)
        self.auto_chk.connect("toggled", self.on_update_ticks)
        row4.append(self.upd_chk)
        row4.append(self.auto_chk)
        rel = getattr(self.args, "update_available", None)
        if rel:
            self.upd_btn = Gtk.Button(label=f"Update to {rel[0]}", hexpand=True, halign=Gtk.Align.END)
            self.upd_btn.connect("clicked", lambda b: self.do_update(rel))
            row4.append(self.upd_btn)

        for r in (row1, row2, row3, row4):
            self.body.append(r)
        box.append(self.body)
        self.panel.set_child(box)
        self.set_fps(None)
        self.panel.present()

    def on_update_ticks(self, chk):
        if self._ticking:
            return
        self._ticking = True
        try:
            if chk is self.auto_chk and self.auto_chk.get_active():
                self.upd_chk.set_active(True)   # installing automatically needs the check on
            if chk is self.upd_chk and not self.upd_chk.get_active():
                self.auto_chk.set_active(False)
            self.cfg["update_check"] = self.upd_chk.get_active()
            self.cfg["auto_update"] = self.auto_chk.get_active()
            core.save_config(self.cfg)
        finally:
            self._ticking = False

    def do_update(self, rel):
        import updater
        self.upd_btn.set_label("Updating...")
        try:
            updater.install(rel[0], rel[1], self.args.version, self.cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[SCMB] Update failed, still on {self.args.version}: {e}", file=sys.stderr)
            self.upd_btn.set_label("Update failed (see terminal)")
            return
        core.save_config(self.cfg)
        print(f"[SCMB] Updated to {rel[0]}, restarting. `scmb --rollback` puts {self.args.version} back.")
        if self.engine:
            self.engine.stop()
        if self.capture:
            self.capture.stop()
        updater.restart()

    def draw_light(self, area, cr, w, h):
        cr.set_source_rgb(*self.light_rgb)
        cr.arc(w / 2, h / 2, min(w, h) / 2, 0, 6.283)
        cr.fill()

    def set_fps(self, val):
        c = core.fps_colour(val)
        if c is None:
            off = not self.cfg.get("fps_enabled", True)
            c = ("Server FPS: off" if off else "Server FPS: --"), (0.33, 0.33, 0.33), "#555555"
        text, rgb, css = c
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
        core.save_config(self.cfg)
        self.set_fps(None)

    def on_font(self, scale):
        self.cfg["font_size"] = int(scale.get_value())
        self.apply_font()
        core.save_config(self.cfg)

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
            place(self.overlay, o["x"], o["y"], o["w"], o["h"])
            place(self.panel, p["x"], p["y"])
        self.overlay.set_visible(True)
        self.panel.set_visible(True)
        GLib.idle_add(lambda: (set_click_through(self.overlay, True),
                               set_click_through(self.panel, self.locked, self.lock_btn), False)[2])

    def on_quit(self, *_):
        if self.engine:
            self.engine.stop()
        if self.capture:
            self.capture.stop()
        try:
            core.PID_FILE.unlink()
        except OSError:
            pass
        self.release()
        self.quit()
        return False


class Editor:
    """Full-screen see-through layer with draggable/resizable boxes. Save writes them to the config;
    Esc or Cancel throws the changes away."""

    def __init__(self, app):
        self.app = app
        self.m = core.EditorModel(app.cfg, app.panel.get_width(), app.panel.get_height())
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
        drag.connect("drag-begin", lambda g, x, y: self.m.begin(x, y))
        drag.connect("drag-update", lambda g, dx, dy: self.m.update(dx, dy) and self.area.queue_draw())
        self.area.add_controller(drag)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda c, kv, kc, st: (self.close(False), True)[1] if kv == Gdk.KEY_Escape else False)
        self.win.add_controller(keys)
        self.win.present()

    def draw(self, area, cr, W, H):
        m = self.m
        for k, b in m.boxes.items():
            r, g, bl = m.COLORS[k]
            cr.set_source_rgba(r, g, bl, 0.25)
            cr.rectangle(b["x"], b["y"], b["w"], b["h"])
            cr.fill_preserve()
            cr.set_source_rgba(r, g, bl, 1)
            cr.set_line_width(2)
            cr.stroke()
            cr.set_source_rgba(0, 0, 0, 0.8)
            cr.rectangle(b["x"] + 3, b["y"] + 3, 9 + 7 * len(m.LABELS[k]), 16)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11)
            cr.move_to(b["x"] + 7, b["y"] + 15)
            cr.show_text(m.LABELS[k])
            if k == "panel":
                continue
            for hx, hy in m.handles(b).values():
                cr.set_source_rgb(1, 1, 1)
                cr.rectangle(hx - m.GRIP / 2, hy - m.GRIP / 2, m.GRIP, m.GRIP)
                cr.fill_preserve()
                cr.set_source_rgb(0, 0, 0)
                cr.set_line_width(1)
                cr.stroke()

    def close(self, saved):
        if saved:
            self.m.save_into(self.app.cfg)
        self.win.destroy()
        self.app.editor_closed(saved)


def run(args):
    return App(args).run([sys.argv[0]])
