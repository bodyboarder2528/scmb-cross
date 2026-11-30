# SCMB-Linux

A Linux (Wayland, KDE Plasma) port of **[Star Citizen Mining Buddy](https://github.com/stevenjblair/SCMB)** by Steven Blair (Randm978). All credit for the idea, the OCR approach and the mining signature table goes to him. If it helps you, support him on [Ko-fi](https://ko-fi.com/randm978).

> **Made with AI.** This port was written by an AI coding assistant (Anthropic's Claude), working from the original's source, then tested by a human player on Fedora KDE in Star Citizen. Read the code before you run it (it's about 600 lines of Python), and report anything odd as an issue.

Like the original, it never touches the game: it reads pixels from your screen (the same way screen sharing does), runs OCR on them, and draws text in a see-through window on top.

## What it does
- Reads the scanning signature on your HUD and shows what the rock is (e.g. `IRON x 3`) next to it.
- Shows server FPS with a traffic light (green 20+, yellow 10-19, red under 10). Needs `r_displayinfo 1` in the game console; the panel has a button that copies it. Don't want it? Untick **Server FPS** on the panel.

## Needs
- **KDE Plasma on Wayland** (Hyprland and Sway should work too; **GNOME doesn't**: it has no layer-shell support for overlays).
- Star Citizen in **borderless windowed** mode.

## Install (Fedora)
```bash
sudo dnf install tesseract tesseract-langpack-eng gtk4-layer-shell python3-gobject python3-cairo \
                 python3-dbus python3-numpy python3-opencv pipewire-gstreamer gstreamer1-plugins-base
git clone https://github.com/bodyboarder2528/scmb-linux.git ~/scmb-linux
chmod +x ~/scmb-linux/scmb
```
Optional: the original's font. Download **Electrolize** from Google Fonts and put `Electrolize-Regular.ttf` in `~/.local/share/fonts/`. Without it, Arial/Sans is used.

## Run
```bash
~/scmb-linux/scmb
```
1. The first time, KDE asks **which screen to share**. Pick the screen the game is on. It remembers, so you only see this once. (`scmb --reset` asks again.)
2. Click **🔓 Edit layout** on the panel. Drag the boxes into place: **SCANNER** (red) over the signature number, **SERVER FPS** (green) over the FPS readout, **OUTPUT TEXT** (blue) where you want the answer shown, and **PANEL** (yellow) where the panel should sit. Drag corners or edges to resize. Click **🔒 Save** (Esc cancels).
3. Mine. The text overlay is click-through, so it never steals your mouse.

### Lock the panel (the original's Left-Alt trick)
Wayland doesn't let apps see your keys while the game has focus, so the hold-Left-Alt unlock can't work. Instead:
- **🔒 Lock** dims the panel and makes it click-through, except the button itself, which turns into **🔓 Unlock**. Click it to get the panel back.
- Optional: unlock from a key with `scmb --toggle-lock`. **System Settings → Keyboard → Shortcuts → Add New → Command or Script**, command `~/scmb-linux/scmb --toggle-lock`, and give it a key.

Quit with **✕ Quit** on the panel, or Ctrl+C in the terminal.

## Options
| Option | What it does |
|---|---|
| `--reset` | Forget which screen was shared and ask again |
| `--toggle-lock` | Lock/unlock the running panel |
| `--debug` | Print what the OCR reads (handy when lining up boxes) |
| `--test-image PATH` | Read a screenshot (or a folder of them) instead of the screen |

Settings are saved in `~/.config/scmb-linux/config.json`.

## Differences from the Windows version
| Windows original | This port |
|---|---|
| `mss` screen grab | KDE's screen-share prompt (xdg-desktop-portal + PipeWire) |
| Tk windows + Windows API for click-through and always-on-top | GTK4 layer-shell overlay surfaces |
| Hold Left Alt to move things | Edit layout mode, Lock button, `--toggle-lock` shortcut |
| Rewrites `config.py` | `~/.config/scmb-linux/config.json` |

Small fixes on the way: UI updates now happen on the GUI thread, settings save no matter which folder you start it from, the copy button keeps its label, and boxes that start off-screen (the defaults are for 2560x1440) are pulled back onto smaller screens.

## Tested
- Fedora KDE Plasma (Wayland), Star Citizen in borderless windowed: ore readout works (30-11-2026, v0.1).
- v0.1.2 fixes Lock leaving no way to unlock (reported by the tester); not yet re-tested.
- Not tested: Hyprland, Sway, multiple monitors, display scaling.

## Known issues
- Same OCR limits as the original (bright backgrounds, the Aluminum x4 / Borase x2 clipping case).
- With display scaling (e.g. 125%), boxes are in scaled pixels and the capture is in real pixels; the port converts between them, but very small boxes may read worse.

## Licence
GPL-3.0, same as the original.
