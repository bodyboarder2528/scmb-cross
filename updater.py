"""Update check and (opt-in) self-update for SCMB-Cross.

Only **tagged releases** count (tags named like v0.2.3 on GitHub); ordinary pushes never reach users.
Nothing here runs unless the user turned it on ("update_check" / "auto_update" in the settings, or the
panel tick boxes). It talks to GitHub only: api.github.com for the tag list, codeload.github.com for a zip.

Two ways a copy can be installed:
  * a git clone  -> fetch the tag and fast-forward to it (refused if you changed files yourself)
  * a zip / plain folder -> download the tag's zip, check it, back up the current files to
    .backup-<old version>/, then copy the new program files in. Settings and .venv are never touched.
`scmb --rollback` puts the previous version back.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = "bodyboarder2528/scmb-cross"
HERE = Path(__file__).resolve().parent
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
CHECK_EVERY_S = 12 * 3600
# the only files an update may write (a zip containing anything else outside this list is ignored)
PROGRAM_FILES = ("scmb", "scmb.bat", "scmb.py", "core.py", "capture.py", "ui_gtk.py", "ui_tk.py",
                 "updater.py", "signatures.py", "README.md", "LICENSE", "CHANGELOG.md")
EXECUTABLE = {"scmb", "scmb.py"}
UA = {"User-Agent": "scmb-cross-update-check", "Accept": "application/vnd.github+json"}
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def parse(v):
    m = TAG_RE.match(v if v.startswith("v") else "v" + v)
    return tuple(int(x) for x in m.groups()) if m else None


def latest_release(timeout=6):
    """(version 'x.y.z', tag name) of the newest vX.Y.Z tag on GitHub, or None. Raises on network errors."""
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/tags?per_page=100", headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        tags = json.loads(r.read().decode("utf-8"))
    best = None
    for t in tags:
        v = parse(t.get("name", ""))
        if v and (best is None or v > best[0]):
            best = (v, t["name"])
    return (".".join(map(str, best[0])), best[1]) if best else None


def newer_than(current, timeout=6):
    """The newer release as (version, tag), or None if we're up to date."""
    rel = latest_release(timeout)
    if rel and parse(rel[0]) > parse(current):
        return rel
    return None


def due(cfg):
    return time.time() - float(cfg.get("update_last_check") or 0) >= CHECK_EVERY_S


# ---------------------------------------------------------------- install
def is_git_checkout():
    return (HERE / ".git").exists() and shutil.which("git") is not None


def _git(*args):
    return subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)


def _install_git(tag, cfg):
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    if dirty.returncode:
        raise RuntimeError(f"git status failed: {dirty.stderr.strip()[:200]}")
    if dirty.stdout.strip():
        raise RuntimeError("you've changed files in this copy, so it won't update itself (run `git status`)")
    before = _git("rev-parse", "HEAD").stdout.strip()
    r = _git("fetch", "--no-tags", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
    if r.returncode:
        raise RuntimeError(f"git fetch failed: {r.stderr.strip()[:200]}")
    r = _git("merge", "--ff-only", tag)
    if r.returncode:
        raise RuntimeError(f"can't fast-forward to {tag}: {r.stderr.strip()[:200]}")
    cfg["update_rollback"] = {"kind": "git", "commit": before}


def _check_zip(data, version):
    """Open the downloaded zip and return {name: bytes} for the program files, after sanity checks."""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    top = names[0].split("/")[0] + "/" if names else ""
    files = {}
    for n in PROGRAM_FILES:
        if top + n in names:
            files[n] = z.read(top + n)
    if "scmb.py" not in files or "core.py" not in files:
        raise RuntimeError("the download doesn't look like SCMB-Cross")
    m = re.search(rb'^VERSION = "([0-9.]+)"', files["scmb.py"], re.M)
    if not m or m.group(1).decode() != version:
        raise RuntimeError("the download's version doesn't match the release tag")
    for n, b in files.items():
        if n.endswith(".py"):
            compile(b, n, "exec")  # refuse a broken download before touching anything
    return files


def _install_zip(version, tag, current, cfg, data=None):
    if data is None:
        req = urllib.request.Request(f"https://codeload.github.com/{REPO}/zip/refs/tags/{tag}", headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
    files = _check_zip(data, version)
    backup = HERE / f".backup-{current}"
    if backup.exists():
        shutil.rmtree(backup)
    backup.mkdir()
    for n in PROGRAM_FILES:
        if (HERE / n).exists():
            shutil.copy2(HERE / n, backup / n)
    try:
        for n, b in files.items():
            tmp = HERE / (n + ".new")
            tmp.write_bytes(b)
            if n in EXECUTABLE and os.name != "nt":
                tmp.chmod(0o755)
            os.replace(tmp, HERE / n)
    except Exception:
        for n in PROGRAM_FILES:  # put the old files back if the copy failed half way
            if (backup / n).exists():
                shutil.copy2(backup / n, HERE / n)
        raise
    cfg["update_rollback"] = {"kind": "zip", "folder": str(backup)}


def install(version, tag, current, cfg):
    """Install release `tag`. Raises RuntimeError with a plain reason on failure (old version kept)."""
    if is_git_checkout():
        _install_git(tag, cfg)
    else:
        _install_zip(version, tag, current, cfg)
    cfg["update_previous_version"] = current


def rollback(cfg):
    rb = cfg.get("update_rollback")
    if not rb:
        return "Nothing to roll back to."
    if rb["kind"] == "git":
        r = _git("reset", "--keep", rb["commit"])
        if r.returncode:
            return f"Rollback failed: {r.stderr.strip()[:200]}"
    else:
        folder = Path(rb["folder"])
        if not folder.exists():
            return f"Rollback failed: {folder} is gone."
        for n in PROGRAM_FILES:
            if (folder / n).exists():
                shutil.copy2(folder / n, HERE / n)
    prev = cfg.get("update_previous_version", "the previous version")
    cfg["update_rollback"] = None
    cfg["auto_update"] = False  # don't immediately re-install what was just rolled back
    return f"Rolled back to {prev}. Automatic install is now off; turn it back on when you're ready."


def restart():
    """Start the program again with the same arguments (after an install)."""
    os.execv(sys.executable, [sys.executable, str(HERE / "scmb.py"), *sys.argv[1:]])
