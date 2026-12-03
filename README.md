# SCMB-Cross

A port of **[Star Citizen Mining Buddy](https://github.com/stevenjblair/SCMB)** by Steven Blair (Randm978) that runs on **Linux (Wayland and X11) and Windows** from one codebase. All credit for the idea, the OCR approach and the mining signature table goes to him. If it helps you, support him on [Ko-fi](https://ko-fi.com/randm978).

> **Made with AI.** This port was written by an AI coding assistant (Anthropic's Claude), working from the original's source, then tested by a human player on Fedora KDE in Star Citizen. Read the code before you run it (about 1,000 lines of Python), and report anything odd as an issue.

Like the original, it never touches the game: it reads pixels from your screen (the same way screen sharing does), runs OCR on them, and draws text in a see-through window on top.

## What it does
- Reads the scanning signature on your HUD and shows what the rock is (e.g. `IRON x 3`) next to it. It stays up for 2 seconds after the last good read, so it doesn't flash.
- Shows server FPS with a traffic light (green 20+, yellow 10-19, red under 10). Needs `r_displayinfo 1` in the game console; the panel has a button that copies it. Don't want it? Untick **Server FPS** on the panel.

What's new in each version: [CHANGELOG.md](CHANGELOG.md).

## Which version runs
It picks by itself when it starts:

| You're on | It uses |
|---|---|
| **Linux, Wayland** (KDE Plasma, Hyprland, Sway) | GTK4 layer-shell overlays + your desktop's screen-share prompt |
| **Linux, X11** (any desktop with a compositor: KDE, Cinnamon, XFCE, MATE, GNOME on Xorg) | Tk overlays + direct screen reading |
| **Windows 10/11** | Tk overlays + direct screen reading |

On Linux, `--x11` or `--wayland` overrides the guess. **GNOME on Wayland** has no layer-shell support, so use a GNOME on Xorg session there.

Star Citizen should be in **borderless windowed** mode on every platform.

## Install

### Fedora (Wayland or X11)
```bash
sudo dnf install git tesseract tesseract-langpack-eng python3-numpy python3-opencv python3-tkinter
# Wayland only:
sudo dnf install gtk4-layer-shell python3-gobject python3-cairo python3-dbus pipewire-gstreamer gstreamer1-plugins-base
git clone https://github.com/bodyboarder2528/scmb-cross.git ~/scmb-cross
chmod +x ~/scmb-cross/scmb
# X11 only: the screen reader (mss) isn't packaged, so put it in a small private environment.
# The launcher uses it automatically; it still sees the system's OpenCV, NumPy and Tk.
python3 -m venv --system-site-packages ~/scmb-cross/.venv && ~/scmb-cross/.venv/bin/pip install mss
```

### Debian / Ubuntu / Mint (X11)
```bash
sudo apt install git tesseract-ocr python3-numpy python3-opencv python3-tk python3-venv
git clone https://github.com/bodyboarder2528/scmb-cross.git ~/scmb-cross
chmod +x ~/scmb-cross/scmb
# the screen reader (mss) isn't packaged, so put it in a small private environment the launcher uses:
python3 -m venv --system-site-packages ~/scmb-cross/.venv && ~/scmb-cross/.venv/bin/pip install mss
```

### Windows
1. Install **Python 3.10+** from [python.org](https://www.python.org/downloads/) (tick *Add python.exe to PATH*; Tk comes with it).
2. Install **Tesseract OCR** (the UB Mannheim build): `winget install UB-Mannheim.TesseractOCR`, or the installer from [their page](https://github.com/UB-Mannheim/tesseract/wiki). SCMB finds it in its usual folder by itself.
3. In a terminal: `pip install mss numpy opencv-python-headless`
4. Download this repo (Code → Download ZIP) and unzip it anywhere.

Optional on every platform: the original's font. Install **Electrolize** from Google Fonts. Without it, Arial/Sans is used.

## Run
- **Linux:** `~/scmb-cross/scmb`
- **Windows:** double-click `scmb.bat` (it keeps a console open so you can see any errors).

1. **Wayland only:** the first time, your desktop asks **which screen to share**. Pick the screen the game is on. It remembers, so you only see this once (`scmb --reset` asks again). On X11 and Windows there's no prompt; it reads your main screen (set `"monitor": 2` in the config for a second screen).
2. Click **Edit layout** on the panel. Drag the boxes into place: **SCANNER** (red) over the signature number, **SERVER FPS** (green) over the FPS readout, **OUTPUT TEXT** (blue) where you want the answer shown, and **PANEL** (yellow) where the panel should sit. Drag corners or edges to resize. Click **Save** (Esc cancels).
3. Mine. The text overlay is click-through, so it never steals your mouse.

### Lock the panel
**Lock** dims the panel and makes it click-through so it can't get in the way.
- **Windows and X11:** hold **Left Alt** to make it clickable again (the original's trick), then click **Unlock**. On X11 the Unlock button also stays clickable on its own.
- **Wayland:** apps can't see your keys while the game has focus, so the **Unlock** button stays clickable instead.
- **Linux, from a key:** `scmb --toggle-lock` locks/unlocks the running panel. In KDE: **System Settings → Keyboard → Shortcuts → Add New → Command or Script**, command `~/scmb-cross/scmb --toggle-lock`, and give it a key.

Quit with **Quit** on the panel, or Ctrl+C in the terminal.

## Options
| Option | What it does |
|---|---|
| `--x11` / `--wayland` | Linux: force the X11 or Wayland version |
| `--reset` | Wayland: forget which screen was shared and ask again |
| `--toggle-lock` | Linux: lock/unlock the running panel |
| `--debug` | Print what the OCR reads (blank reads too), and every 5 s save each box as an image: what was captured and what the OCR was given (`debug/` next to your settings file) |
| `--test-image PATH` | Read a screenshot (or a folder of them) instead of the screen |
| `--check-updates` | Say whether a newer release is out |
| `--update` | Install the newest release now |
| `--rollback` | Put back the version from before the last update |
| `--version` | Show the version |

### Updates (off unless you turn them on)
Two tick boxes on the panel:
- **Check for updates:** at start (at most every 12 hours) it asks GitHub for the newest release, and shows an **Update to x.y.z** button when there is one.
- **Install automatically:** installs a new release by itself at start, then restarts.

How it stays safe:
- Only tagged releases (`v0.2.3` and so on) count; everyday changes to the code never reach you.
- A git clone fast-forwards to the release tag, and won't touch a copy you've changed yourself.
- A zip install downloads the release, checks its version and that its code is valid, and backs up your current files to `.backup-<version>/` first.
- Your settings and `.venv` are never touched, and `scmb --rollback` puts the old version back.

The only network traffic is to GitHub, and only when one of the boxes is ticked.

Settings are saved in `~/.config/scmb-linux/config.json` (Linux) or `%APPDATA%\scmb\config.json` (Windows). Other settings in there: `"ore_hold_s"` (seconds the rock type stays up after the last good read, default `2.0`), `"monitor"` (X11/Windows screen number, 1 = main), `"tesseract"` (full path, if it isn't found by itself), `"font"`.

**Server FPS not reading?** Run with `--debug` and open `fps-captured.png` in the debug folder.
- If the picture doesn't show the "Server FPS" line, the box is in the wrong place, or the game isn't showing that line. Some players read it with `r_displayinfo 2` or `3` rather than `1`.
- If it does show the line but `fps-ocr-input.png` is blank or a mess, the OCR can't read it: open an issue with both pictures and the `[debug] fps raw=` lines.

**Coming from `scmb-linux`?** The project was renamed when Windows and X11 support landed. The old link still redirects. Point your copy at the new name with `git -C ~/scmb-linux remote set-url origin https://github.com/bodyboarder2528/scmb-cross.git`, then `git pull`. Your settings stay where they were (`~/.config/scmb-linux/`), so your box layout carries over.

## Differences from the original
| Original (Windows) | This port |
|---|---|
| Windows only | Linux Wayland, Linux X11 and Windows |
| `mss` screen grab of the whole screen | Wayland: the screen-share portal + PipeWire. X11/Windows: `mss`, reading only the boxes |
| Tk windows + Windows API | Wayland: GTK4 layer-shell. X11/Windows: Tk + click-through through the X Shape extension / Windows API |
| Hold Left Alt to move things | Edit layout mode; Lock with Left Alt (X11/Windows) or the Unlock button (all) |
| Rewrites `config.py` | A JSON settings file in your user folder |

Small fixes on the way: UI updates happen on the GUI thread, settings save no matter which folder you start it from, OCR doesn't flash console windows on Windows, the copy button keeps its label, boxes that start off-screen (the defaults are for 2560x1440) are pulled back onto smaller screens, and on Windows the app is DPI-aware so boxes line up at 125%/150% scaling.

## Tested
- **Wayland:** Fedora KDE Plasma, Star Citizen in borderless windowed: ore readout works (30-11-2026, v0.1). v0.2's Wayland code is the same as v0.1.2, moved into its own file; not re-run in game yet.
- **Windows 11 (v0.2.0):** a scripted test against a fake HUD screenshot: ore and server FPS read correctly, overlay click-through, Lock, Left-Alt unlock, the layout editor, and real screen capture on a 3440x1440 screen. Not yet run in game.
- **X11 (v0.2.0):** the same scripted test on a virtual X screen (Xvfb, Debian 12): readouts, click-through (input shape), Lock with the Unlock button kept clickable, `--toggle-lock`, the editor, screen capture, Ctrl+C. Not yet run on a real desktop or in game.
- Not tested: Hyprland, Sway, multiple monitors, display scaling on Linux.

## Known issues
- Same OCR limits as the original (bright backgrounds, the Aluminum x4 / Borase x2 clipping case).
- **X11:** the ore text sits on a small dark box (Tk on X11 can't make one colour see-through); it hides when there's nothing to show. The see-through panel and editor need a compositor; without one the editor covers the screen in black.
- **Wayland** with display scaling (e.g. 125%): boxes are in scaled pixels and the capture is in real pixels; the port converts between them, but very small boxes may read worse.

## Licence
GPL-3.0, same as the original.
