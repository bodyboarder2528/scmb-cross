# Patch notes

Newest first. Only tagged versions (`vX.Y.Z`) reach the update check.

## 0.2.4 (03-12-2026)
- **The rock type no longer flashes on and off.** It now stays on screen for at least 2 seconds after the last good read, so a frame or two the OCR can't read doesn't blank it. A new rock still replaces it straight away. Change the time with `"ore_hold_s"` in the settings file (default `2.0`). Asked for by a tester.
- Patch notes added (this file), and the updater now installs them with the program.

## 0.2.3 (01-12-2026)
- **Update check and automatic updates**, both opt-in (tick boxes on the panel, off by default).
- Only tagged releases count, so everyday changes to the code never reach you.
- Git copies fast-forward to the new tag, and refuse if you've changed files yourself.
- Zip installs download the release, check its version and that the code compiles, and back up your current files to `.backup-<version>/` first. Settings and `.venv` are never touched.
- New options: `--check-updates`, `--update`, `--rollback`.

## 0.2.2 (01-12-2026)
- `--debug` now saves what each box captured (`<box>-captured.png`) and what OCR was given (`<box>-ocr-input.png`) every 5 seconds, and shows Server FPS reads even when they're blank. For finding out why Server FPS won't read.
- README: troubleshooting steps for Server FPS.

## 0.2.1 (01-12-2026)
- Renamed to **SCMB-Cross** (README links and version string). The settings folder, PID file and Wayland app ID keep the old `scmb-linux` name, so existing setups carry over.

## 0.2.0 (01-12-2026)
- **One app for Linux Wayland, Linux X11 and Windows.** It picks the right version when it starts; on Linux, `--x11` / `--wayland` override the guess.
- X11 and Windows: see-through overlays that read only the boxes off the screen, click-through, and hold Left Alt to unlock a locked panel (the original's trick).
- Windows: sharp on high-DPI screens, no console windows flashing during OCR, and a `scmb.bat` launcher.
- Wayland works the same as before.
- The Linux launcher uses a bundled `.venv` if there is one (the screen reader isn't packaged on Fedora or Debian).
- README: install and run steps for all three.

## 0.1.2 (30-11-2026)
- **Fixed: Lock locked everything, the Lock button too,** so there was no way back without force-closing. The button now stays clickable and turns into Unlock. Reported by a tester.

## 0.1.1 (30-11-2026)
- Boxes that would sit off your screen (the defaults are set for 2560 wide) are pulled back on at start, so you can always drag them into place.
- New **Server FPS** tick box on the panel to switch the FPS readout off. Asked for by a tester.
- First version on GitHub.

## 0.1 (30-11-2026)
- First test version for Linux (Wayland, KDE Plasma): shows the ore from the scanner signature in a see-through overlay, plus optional server FPS. A port of [Star Citizen Mining Buddy](https://github.com/stevenjblair/SCMB) by Steven Blair.
