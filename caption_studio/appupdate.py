"""Update SI Caption Studio itself from its GitHub releases.

Two kinds of copy exist:
  installed  - put in place by the Setup program (unins000.exe sits beside the
               exe). Updated by downloading the new Setup and running it silently.
  portable   - a single exe. Updated by swapping the exe file: Windows lets a
               running exe be renamed, so the old one is moved aside and removed
               on the next start.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import zipfile
from dataclasses import dataclass
from typing import Optional, Tuple

from . import __version__, downloader, engine

REPO = "leeerickson/SI-CC"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
EXE_NAME = "SI Caption Studio.exe"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def is_installed() -> bool:
    return frozen() and os.path.exists(os.path.join(os.path.dirname(sys.executable), "unins000.exe"))


def kind() -> str:
    if not frozen():
        return "source"
    if sys.platform == "darwin":
        return "mac"
    return "installed" if is_installed() else "portable"


def can_self_update() -> bool:
    """The Windows copies replace themselves; the Mac app is updated from its disk image by hand."""
    return frozen() and sys.platform == "win32"


def version_tuple(text: str) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:4])


@dataclass
class Release:
    version: str
    notes: str
    page: str
    url: str = ""          # asset for this kind of copy ('' when the release has none)
    size: int = 0
    sha256: str = ""

    @property
    def newer(self) -> bool:
        return version_tuple(self.version) > version_tuple(__version__)


def latest_release() -> Release:
    try:
        with downloader._open(LATEST_API, {"Accept": "application/vnd.github+json"}) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise engine.EngineError("No releases have been published yet.")
        raise engine.EngineError(downloader._friendly(e))
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
        raise engine.EngineError(downloader._friendly(e))
    rel = Release(data.get("tag_name", "").lstrip("vV"), (data.get("body") or "").strip(),
                  data.get("html_url") or RELEASES_PAGE)
    if sys.platform == "darwin":
        import platform
        suffix = "-mac-apple-silicon.dmg" if platform.machine() == "arm64" else "-mac-intel.dmg"
    else:
        suffix = "-setup.exe" if is_installed() else "-portable.zip"
    for asset in data.get("assets", []):
        if asset.get("name", "").lower().endswith(suffix):
            digest = asset.get("digest") or ""
            rel.url = asset["browser_download_url"]
            rel.size = int(asset.get("size") or 0)
            rel.sha256 = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
            break
    return rel


def _update_dir() -> str:
    return os.path.join(downloader.data_dir(), "update")


def download_update(job: engine.Job, rel: Release, progress: downloader.Progress) -> str:
    """Download the update and get it ready. Returns what ``apply_and_restart`` needs."""
    if not frozen():
        raise engine.EngineError("This copy runs from source code; update it with git instead.")
    if not rel.url:
        raise engine.EngineError("That release has no download for this kind of copy.\n\n"
                                 f"Get it by hand from {rel.page}")
    folder = _update_dir()
    os.makedirs(folder, exist_ok=True)
    if is_installed():
        setup = os.path.join(folder, f"SI-Caption-Studio-{rel.version}-Setup.exe")
        downloader.download(job, rel.url, setup, f"Downloading version {rel.version}", progress,
                            rel.sha256, rel.size)
        return setup

    archive = os.path.join(folder, "portable.zip")
    downloader.download(job, rel.url, archive, f"Downloading version {rel.version}", progress,
                        rel.sha256, rel.size)
    progress("Unpacking the update", None)
    new = sys.executable + ".new"
    try:
        with zipfile.ZipFile(archive) as z:
            name = next((n for n in z.namelist() if n.lower().endswith(".exe")), None)
            if not name:
                raise engine.EngineError("The download did not contain the program.")
            with z.open(name) as src, open(new, "wb") as dst:
                while True:
                    job.check()
                    block = src.read(4 << 20)
                    if not block:
                        break
                    dst.write(block)
    except zipfile.BadZipFile:
        raise engine.EngineError("The downloaded update could not be opened. Please try again.")
    except PermissionError:
        raise engine.EngineError("The program's folder cannot be written to, so it cannot update itself.\n\n"
                                 f"Download the new version by hand from {rel.page}")
    finally:
        try:
            os.remove(archive)
        except OSError:
            pass
    return new


def apply_and_restart(ready: str) -> None:
    """Start the new version. The caller must quit the app right after."""
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"        # let the new exe unpack itself afresh
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    if ready.lower().endswith("-setup.exe"):
        subprocess.Popen([ready, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                         env=env, creationflags=flags, close_fds=True)
        return
    exe = sys.executable
    old = exe + ".old"
    try:
        if os.path.exists(old):
            os.remove(old)
        os.replace(exe, old)
        try:
            os.replace(ready, exe)
        except OSError:
            os.replace(old, exe)                      # put the running one back
            raise
    except OSError as e:
        raise engine.EngineError(f"Could not replace the program file.\n\n{e}")
    subprocess.Popen([exe], env=env, creationflags=flags, close_fds=True, cwd=os.path.dirname(exe))


def clean_up() -> None:
    """Remove what a finished update left behind (called at start)."""
    if not frozen():
        return
    leftovers = [sys.executable + ".old", sys.executable + ".new"]
    try:
        folder = _update_dir()
        leftovers += [os.path.join(folder, n) for n in os.listdir(folder) if not n.endswith(".part")]
    except OSError:
        pass
    for path in leftovers:
        try:
            os.remove(path)
        except OSError:
            pass


def release_if_newer() -> Optional[Release]:
    """For the quiet check at start: the newer release, or None (never raises)."""
    try:
        rel = latest_release()
    except engine.EngineError:
        return None
    return rel if rel.newer else None
