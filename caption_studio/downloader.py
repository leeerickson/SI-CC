"""Download and update FFmpeg and Whisper models.

Everything is stored under %LOCALAPPDATA%\\SI Caption Studio so the packaged
.exe never has to modify itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import re
import shutil
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from . import engine

USER_AGENT = "si-caption-studio"
RELEASES_API = "https://api.github.com/repos/GyanD/codexffmpeg/releases?per_page=30"

Progress = Callable[[str, Optional[float]], None]


# ---------------------------------------------------------------- locations

def data_dir() -> str:
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "SI Caption Studio")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SI Caption Studio")


def ffmpeg_dir() -> str:
    return os.path.join(data_dir(), "ffmpeg")


def ffmpeg_path() -> str:
    return os.path.join(ffmpeg_dir(), "ffmpeg.exe")


def ffmpeg_previous_path() -> str:
    return os.path.join(ffmpeg_dir(), "ffmpeg.previous.exe")


def models_dir() -> str:
    return os.path.join(data_dir(), "models")


def installed_ffmpeg_tag() -> str:
    try:
        with open(os.path.join(ffmpeg_dir(), "version.txt"), "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- http

def _open(url: str, headers: Optional[Dict[str, str]] = None, method: str = "GET", timeout: int = 30):
    req = urllib.request.Request(url, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return urllib.request.urlopen(req, timeout=timeout)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


def _friendly(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        if e.code == 403:
            return "The download server refused the request (rate limit). Try again in a few minutes."
        return f"The download server answered with error {e.code}."
    return "Could not reach the download server. Check the internet connection."


def _mb(n: float) -> str:
    return f"{n / 1048576:,.0f} MB" if n < 1048576 * 1000 else f"{n / 1073741824:.2f} GB"


def download(job: engine.Job, url: str, dest: str, label: str, progress: Progress,
             sha256: str = "", size: int = 0) -> None:
    """Download ``url`` to ``dest`` with resume, cancel and checksum check."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if size and have > size:
        os.remove(part)
        have = 0
    try:
        if not (size and have == size):
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                resp = _open(url, headers, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code == 416 and have:                 # range not satisfiable: start over
                    os.remove(part)
                    have = 0
                    resp = _open(url, timeout=60)
                else:
                    raise
            with resp:
                if have and resp.status != 206:            # server ignored the range
                    have = 0
                total = have + int(resp.headers.get("Content-Length") or 0) or size
                with open(part, "ab" if have else "wb") as out:
                    done = have
                    while True:
                        job.check()
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        if total:
                            progress(f"{label}  ({_mb(done)} of {_mb(total)})", min(1.0, done / total))
                        else:
                            progress(f"{label}  ({_mb(done)})", None)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        if isinstance(e, OSError) and not isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
            raise engine.EngineError(f"Could not save the download.\n\n{e}")
        raise engine.EngineError(_friendly(e) + "\n\nThe partial download is kept and will resume next time.")

    if sha256:
        progress(f"Checking {label}", None)
        h = hashlib.sha256()
        with open(part, "rb") as fh:
            while True:
                job.check()
                block = fh.read(4 << 20)
                if not block:
                    break
                h.update(block)
        if h.hexdigest().lower() != sha256.lower():
            os.remove(part)
            raise engine.EngineError("The downloaded file is damaged (checksum mismatch). Please try again.")
    os.replace(part, dest)


# ---------------------------------------------------------------- ffmpeg

@dataclass
class FfmpegBuild:
    tag: str
    url: str
    size: int
    sha256: str
    nightly: bool

    @property
    def label(self) -> str:
        return ("nightly " if self.nightly else "") + self.tag.split("-git")[0]


def ffmpeg_builds() -> Dict[str, FfmpegBuild]:
    """Latest stable release and latest nightly full builds (gyan.dev, via GitHub)."""
    try:
        with _open(RELEASES_API, {"Accept": "application/vnd.github+json"}) as resp:
            releases = json.load(resp)
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
        raise engine.EngineError(_friendly(e))
    out: Dict[str, FfmpegBuild] = {}
    for rel in releases:
        tag = rel.get("tag_name", "")
        nightly = "git" in tag
        key = "nightly" if nightly else "release"
        if key in out or (not nightly and not re.match(r"^\d+(\.\d+)+$", tag)):
            continue
        for asset in rel.get("assets", []):
            if asset.get("name", "").endswith("-full_build.zip"):
                digest = asset.get("digest") or ""
                out[key] = FfmpegBuild(tag, asset["browser_download_url"], int(asset.get("size") or 0),
                                       digest.split(":", 1)[1] if digest.startswith("sha256:") else "", nightly)
                break
    if not out:
        raise engine.EngineError("No FFmpeg builds were found on the download server.")
    return out


def install_ffmpeg(job: engine.Job, build: FfmpegBuild, progress: Progress) -> engine.Capabilities:
    """Download a build, check it has the Whisper filter, then switch to it."""
    folder = ffmpeg_dir()
    os.makedirs(folder, exist_ok=True)
    archive = os.path.join(folder, "download.zip")
    download(job, build.url, archive, f"Downloading FFmpeg {build.label}", progress, build.sha256, build.size)

    progress("Unpacking FFmpeg", None)
    candidate = os.path.join(folder, "ffmpeg.new.exe")
    try:
        with zipfile.ZipFile(archive) as z:
            name = next((n for n in z.namelist() if n.lower().endswith("/bin/ffmpeg.exe")), None)
            if not name:
                raise engine.EngineError("The download did not contain ffmpeg.exe.")
            with z.open(name) as src, open(candidate, "wb") as dst:
                shutil.copyfileobj(src, dst, 4 << 20)
    except zipfile.BadZipFile:
        raise engine.EngineError("The downloaded archive could not be opened. Please try again.")
    finally:
        try:
            os.remove(archive)
        except OSError:
            pass
    job.check()

    progress("Testing the new FFmpeg", None)
    caps = engine.capabilities(candidate)
    if not caps.ok:
        os.remove(candidate)
        raise engine.EngineError("The new FFmpeg would not run on this PC (Windows may have blocked it). "
                                 "The current version is unchanged.")
    if not caps.whisper:
        os.remove(candidate)
        raise engine.EngineError("That FFmpeg build has no Whisper filter, so it was not installed. "
                                 "The current version is unchanged.")

    current, previous = ffmpeg_path(), ffmpeg_previous_path()
    if os.path.exists(current):
        old_tag = installed_ffmpeg_tag()
        os.replace(current, previous)
        with open(os.path.join(folder, "previous.txt"), "w", encoding="utf-8") as fh:
            fh.write(old_tag)
    os.replace(candidate, current)
    with open(os.path.join(folder, "version.txt"), "w", encoding="utf-8") as fh:
        fh.write(build.tag)
    caps.path = current
    return caps


def can_roll_back() -> bool:
    return os.path.exists(ffmpeg_path())


def roll_back_ffmpeg() -> str:
    """Go back one step: to the previously downloaded build, or, when there is
    none, remove the downloaded build so the built-in FFmpeg is used again."""
    folder = ffmpeg_dir()
    current, previous = ffmpeg_path(), ffmpeg_previous_path()
    if os.path.exists(previous):
        os.replace(previous, current)
        tag = ""
        try:
            with open(os.path.join(folder, "previous.txt"), "r", encoding="utf-8") as fh:
                tag = fh.read().strip()
            os.remove(os.path.join(folder, "previous.txt"))
        except OSError:
            pass
        with open(os.path.join(folder, "version.txt"), "w", encoding="utf-8") as fh:
            fh.write(tag)
        return "Went back to the previously downloaded FFmpeg."
    for name in ("ffmpeg.exe", "version.txt"):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    return "Removed the downloaded FFmpeg; the built-in one is used again."


# ---------------------------------------------------------------- models

@dataclass
class ModelEntry:
    key: str
    label: str
    filename: str
    url: str
    size: int                 # bytes, approximate (for display before download)
    note: str
    vad: bool = False


_HF = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
MODELS: List[ModelEntry] = [
    ModelEntry("large-v3", "Large v3", "ggml-large-v3.bin", _HF + "ggml-large-v3.bin",
               3095 << 20, "Most accurate"),
    ModelEntry("large-v3-turbo", "Large v3 Turbo", "ggml-large-v3-turbo.bin", _HF + "ggml-large-v3-turbo.bin",
               1624 << 20, "Much faster, slightly less accurate"),
    ModelEntry("medium", "Medium", "ggml-medium.bin", _HF + "ggml-medium.bin",
               1534 << 20, "For GPUs with less memory"),
    ModelEntry("small", "Small", "ggml-small.bin", _HF + "ggml-small.bin",
               488 << 20, "Quick drafts, CPU-friendly"),
    ModelEntry("base", "Base", "ggml-base.bin", _HF + "ggml-base.bin",
               148 << 20, "Fastest, least accurate"),
    ModelEntry("silero-vad", "Silero VAD", "ggml-silero-v5.1.2.bin",
               "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin",
               1 << 20, "Cuts at pauses for tighter timing; slower", vad=True),
]


def model_location(entry: ModelEntry, extra_folders: List[str] = ()) -> str:
    """Path of an installed copy of the model, or '' when it is not present."""
    for folder in [models_dir()] + list(extra_folders):
        path = os.path.join(folder, entry.filename)
        if os.path.isfile(path):
            return path
    return ""


def download_model(job: engine.Job, entry: ModelEntry, progress: Progress) -> str:
    dest = os.path.join(models_dir(), entry.filename)
    sha, size = "", 0
    # Hugging Face answers the un-redirected request with the file's SHA-256
    # (X-Linked-ETag) and size; other ETags are not content hashes.
    try:
        req = urllib.request.Request(entry.url, method="HEAD", headers={"User-Agent": USER_AGENT})
        try:
            resp = _NO_REDIRECT.open(req, timeout=30)
            headers = resp.headers
            resp.close()
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            headers = e.headers
        etag = (headers.get("X-Linked-ETag") or "").strip('"')
        if re.fullmatch(r"[0-9a-fA-F]{64}", etag):
            sha = etag
        size = int(headers.get("X-Linked-Size") or 0)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise engine.EngineError(_friendly(e))
    download(job, entry.url, dest, f"Downloading {entry.label}", progress, sha, size)
    return dest
