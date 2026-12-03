#!/usr/bin/env python3
"""SCMB-Cross: Star Citizen Mining Buddy for Linux (Wayland and X11) and Windows.

Original: Star Citizen Mining Buddy (SCMB) by Steven Blair (Randm978),
https://github.com/stevenjblair/SCMB. GPL-3.0; this port is GPL-3.0 too.

One program, three ways to run, picked at start:
  * Wayland (KDE Plasma, Hyprland, Sway): GTK4 layer-shell overlays + the screen-share portal  -> ui_gtk.py
  * X11 (any desktop with a compositor): Tk overlays + mss                                        -> ui_tk.py
  * Windows: Tk overlays + mss                                                                    -> ui_tk.py
`--x11` / `--wayland` override the guess on Linux.

Shared parts (config, OCR, the worker, editor maths) live in core.py; capture sources in capture.py.
On Linux run it with the `scmb` launcher (it preloads gtk4-layer-shell for the Wayland side).
"""
import argparse
import os
import signal
import sys

VERSION = "0.2.4"


def pick_backend(args):
    if sys.platform == "win32":
        return "windows"
    if args.x11:
        return "x11"
    if args.wayland:
        return "wayland"
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return None


def send_toggle():
    import core
    if core.IS_WINDOWS:
        print("On Windows, hold Left Alt to unlock the panel instead.", file=sys.stderr)
        return 1
    try:
        pid = int(core.PID_FILE.read_text().strip())
        os.kill(pid, signal.SIGUSR1)
        return 0
    except (OSError, ValueError):
        print("SCMB isn't running.", file=sys.stderr)
        return 1


def update_command(args):
    import core
    import updater
    cfg = core.load_config()
    if args.rollback:
        print(updater.rollback(cfg))
        core.save_config(cfg)
        return 0
    try:
        rel = updater.newer_than(VERSION)
    except Exception as e:  # noqa: BLE001
        print(f"Couldn't reach GitHub to check for updates: {e}", file=sys.stderr)
        return 1
    if not rel:
        print(f"You're up to date ({VERSION}).")
        return 0
    if args.check_updates:
        print(f"Version {rel[0]} is out (you have {VERSION}). Run with --update to install it.")
        return 0
    try:
        updater.install(rel[0], rel[1], VERSION, cfg)
    except Exception as e:  # noqa: BLE001
        print(f"Update failed, still on {VERSION}: {e}", file=sys.stderr)
        return 1
    core.save_config(cfg)
    print(f"Updated to {rel[0]}. `--rollback` puts {VERSION} back.")
    return 0


def startup_update_check(args):
    """Opt-in only. Returns (version, tag) of a newer release for the panel, or None.
    With auto_update on, installs it and restarts instead of returning."""
    import time
    import core
    import updater
    cfg = core.load_config()
    if args.test_image or not cfg.get("update_check") or not updater.due(cfg):
        return None
    cfg["update_last_check"] = time.time()
    try:
        rel = updater.newer_than(VERSION)
    except Exception as e:  # noqa: BLE001
        print(f"[SCMB] Update check skipped (couldn't reach GitHub: {e})")
        core.save_config(cfg)
        return None
    if rel and cfg.get("auto_update"):
        print(f"[SCMB] Installing {rel[0]} (automatic updates are on)...")
        try:
            updater.install(rel[0], rel[1], VERSION, cfg)
            core.save_config(cfg)
            print(f"[SCMB] Updated to {rel[0]}, restarting. `scmb --rollback` puts {VERSION} back.")
            updater.restart()
        except Exception as e:  # noqa: BLE001
            print(f"[SCMB] Automatic update failed, carrying on with {VERSION}: {e}", file=sys.stderr)
    core.save_config(cfg)
    if rel:
        print(f"[SCMB] Version {rel[0]} is out (you have {VERSION}).")
    return rel


def main():
    ap = argparse.ArgumentParser(description="Star Citizen Mining Buddy for Linux (Wayland / X11) and Windows")
    ap.add_argument("--version", action="version", version=f"SCMB-Cross {VERSION}")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--x11", action="store_true", help="force the X11 version (Linux)")
    mode.add_argument("--wayland", action="store_true", help="force the Wayland version (Linux)")
    ap.add_argument("--toggle-lock", action="store_true", help="lock/unlock the running panel (Linux; bind to a shortcut)")
    ap.add_argument("--reset", action="store_true", help="Wayland: forget which screen was shared and ask again")
    ap.add_argument("--test-image", metavar="PATH", help="read a screenshot (or folder of them) instead of the screen")
    ap.add_argument("--debug", action="store_true", help="print what the OCR reads")
    ap.add_argument("--check-updates", action="store_true", help="say whether a newer release is out, then exit")
    ap.add_argument("--update", action="store_true", help="install the newest release now, then exit")
    ap.add_argument("--rollback", action="store_true", help="put back the version from before the last update")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)  # messages show up straight away, even in a log
    except (AttributeError, ValueError):
        pass
    if args.toggle_lock:
        return send_toggle()
    if args.check_updates or args.update or args.rollback:
        return update_command(args)
    args.version = VERSION
    args.update_available = startup_update_check(args)

    backend = pick_backend(args)
    if backend is None:
        print("[SCMB] No desktop found (neither WAYLAND_DISPLAY nor DISPLAY is set).", file=sys.stderr)
        return 1
    print(f"[SCMB] {VERSION}, {backend} mode")
    if backend == "wayland":
        import ui_gtk
        return ui_gtk.run(args)
    import ui_tk
    return ui_tk.run(args)


if __name__ == "__main__":
    sys.exit(main())
