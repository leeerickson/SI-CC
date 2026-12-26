"""FFmpeg-driven work: probing, Whisper transcription, caption embedding."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from fractions import Fraction
from statistics import median
from typing import Callable, List, Optional

from . import cea708, formats, sei
from .cues import Cue, parse_srt_or_vtt, parse_whisper_json

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
IS_MAC = sys.platform == "darwin"
EXE = ".exe" if sys.platform == "win32" else ""

Progress = Callable[[str, Optional[float]], None]     # (status text, 0..1 or None)


class Cancelled(Exception):
    pass


class EngineError(Exception):
    pass


class Job:
    """Tracks child processes so a running task can be cancelled."""

    def __init__(self):
        self.cancelled = False
        self._procs: List[subprocess.Popen] = []
        self._lock = threading.Lock()

    def popen(self, cmd, **kw) -> subprocess.Popen:
        self.check()
        kw.setdefault("creationflags", _NO_WINDOW)
        kw.setdefault("stdin", subprocess.DEVNULL)
        p = subprocess.Popen(cmd, **kw)
        with self._lock:
            self._procs.append(p)
        return p

    def check(self):
        if self.cancelled:
            raise Cancelled()

    def cancel(self):
        self.cancelled = True
        with self._lock:
            for p in self._procs:
                if p.poll() is None:
                    try:
                        p.kill()
                    except OSError:
                        pass


# ---------------------------------------------------------------- tools

@dataclass
class Capabilities:
    path: str = ""
    version: str = ""
    whisper: bool = False
    whisper_words: bool = False         # the filter has max_len (word-level timing)
    whisper_translate: bool = False     # the filter can translate to English
    encoders: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.version)


def _run_text(cmd, timeout=30) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_NO_WINDOW, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL)
        return (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def capabilities(ffmpeg: str) -> Capabilities:
    caps = Capabilities(path=ffmpeg)
    if not ffmpeg or not os.path.isfile(ffmpeg):
        return caps
    m = re.search(r"ffmpeg version (\S+)", _run_text([ffmpeg, "-hide_banner", "-version"]))
    if not m:
        return caps
    caps.version = m.group(1)
    caps.whisper = bool(re.search(r"^\s*\S+\s+whisper\s", _run_text([ffmpeg, "-hide_banner", "-filters"]), re.M))
    if caps.whisper:
        opts = _run_text([ffmpeg, "-hide_banner", "-h", "filter=whisper"])
        caps.whisper_words = bool(re.search(r"^\s+max_len\s", opts, re.M))
        caps.whisper_translate = bool(re.search(r"^\s+translate\s", opts, re.M))
    enc = _run_text([ffmpeg, "-hide_banner", "-encoders"])
    caps.encoders = [e for e in ("h264_nvenc", "hevc_nvenc", "h264_videotoolbox", "hevc_videotoolbox",
                                 "libx264", "libx265", "h264_qsv", "h264_amf")
                     if re.search(rf"^\s*V\S*\s+{e}\s", enc, re.M)]
    return caps


def app_dir() -> str:
    """Folder the application lives in (next to the .exe when packaged)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir() -> str:
    """Folder holding bundled data files such as fonts."""
    return getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_ffmpeg(extra: List[str] = ()) -> List[str]:
    """Candidate ffmpeg executables, best guesses first."""
    here = app_dir()
    if IS_MAC:
        # order: one the user pointed at, the one inside the Mac app (Contents/Frameworks or Resources),
        # then Homebrew's (apps started from Finder don't get Homebrew on PATH)
        contents = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
        cands = list(extra) + [
            os.path.join(resource_dir(), "ffmpeg", "ffmpeg"),
            os.path.join(contents, "Resources", "ffmpeg", "ffmpeg"),
            os.path.join(here, "ffmpeg"),
            "/opt/homebrew/bin/ffmpeg",
            "/usr/local/bin/ffmpeg",
        ]
    else:
        downloaded = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                                  "SI Caption Studio", "ffmpeg", "ffmpeg.exe")
        # order: one the user pointed at, one downloaded by the updater, the one
        # embedded in the .exe, then anything lying next to the app
        cands = list(extra) + [
            downloaded,
            os.path.join(resource_dir(), "ffmpeg.exe"),
            os.path.join(here, "ffmpeg.exe"),
            os.path.join(here, "bin", "ffmpeg.exe"),
            r"F:\FFMPEG Tools\ffmpeg.exe",
        ]
    on_path = shutil.which("ffmpeg")
    if on_path:
        cands.append(on_path)
    seen, out = set(), []
    for c in cands:
        if c and os.path.isfile(c) and c.lower() not in seen:
            seen.add(c.lower())
            out.append(c)
    return out


def find_models(folders: List[str]) -> List[str]:
    out = []
    for folder in folders:
        try:
            for name in sorted(os.listdir(folder)):
                if name.lower().startswith("ggml-") and name.lower().endswith(".bin"):
                    out.append(os.path.join(folder, name))
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- probe

@dataclass
class MediaInfo:
    path: str = ""
    duration: float = 0.0
    vcodec: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    acodec: str = ""
    has_cc: bool = False

    @property
    def has_video(self) -> bool:
        return bool(self.vcodec)

    def summary(self) -> str:
        parts = []
        if self.has_video:
            parts.append(f"{self.vcodec.upper()} {self.width}×{self.height}")
            if self.fps:
                parts.append(f"{self.fps:g} fps")
        if self.acodec:
            parts.append(self.acodec.upper())
        if self.duration:
            m, s = divmod(int(self.duration), 60)
            h, m = divmod(m, 60)
            parts.append(f"{h}:{m:02d}:{s:02d}")
        return "  ·  ".join(parts)


def probe(ffmpeg: str, path: str) -> MediaInfo:
    info = MediaInfo(path=path)
    text = _run_text([ffmpeg, "-hide_banner", "-i", path], timeout=60)
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in text.splitlines():
        if "Stream #" not in line:
            continue
        if " Video: " in line and not info.vcodec and "attached pic" not in line:
            info.vcodec = re.search(r"Video: (\w+)", line).group(1)
            m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if m:
                info.width, info.height = int(m.group(1)), int(m.group(2))
            m = re.search(r"([\d.]+) fps", line) or re.search(r"([\d.]+) tbr", line)
            if m:
                info.fps = float(m.group(1))
            info.has_cc = "Closed Captions" in line
        elif " Audio: " in line and not info.acodec:
            info.acodec = re.search(r"Audio: (\w+)", line).group(1)
    return info


# ---------------------------------------------------------------- helpers

def _filter_escape(path: str) -> str:
    """Quote a path for use as a filter option value."""
    p = path.replace("\\", "/").replace(":", "\\:")
    return "'" + p.replace("'", "'\\''") + "'"


def _drain(pipe, sink: List[str]):
    def run():
        try:
            for raw in pipe:
                sink.append(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
                if len(sink) > 400:
                    del sink[:200]
        except (OSError, ValueError):
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _tail(lines: List[str], n: int = 12) -> str:
    text = "".join(lines).replace("\r", "\n")
    return "\n".join([l for l in text.split("\n") if l.strip()][-n:])


def _run_with_progress(job: Job, cmd: List[str], duration: float, status: str,
                       progress: Progress, cwd: Optional[str] = None,
                       on_tick: Optional[Callable[[], None]] = None) -> None:
    """Run ffmpeg, reporting progress from ``-progress pipe:1``."""
    full = cmd[:1] + ["-hide_banner", "-nostdin", "-nostats", "-progress", "pipe:1"] + cmd[1:]
    p = job.popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
    err: List[str] = []
    t = _drain(p.stderr, err)
    progress(status, 0.0 if duration else None)
    for raw in p.stdout:
        line = raw.decode("ascii", "replace").strip()
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                us = int(line.split("=", 1)[1])
            except ValueError:
                continue
            if duration > 0:
                progress(status, max(0.0, min(1.0, us / 1e6 / duration)))
            if on_tick:
                on_tick()
    p.wait()
    t.join(timeout=2)
    job.check()
    if p.returncode != 0:
        raise EngineError(f"FFmpeg failed ({status}).\n\n{_tail(err)}")


# ---------------------------------------------------------------- whisper

@dataclass
class WhisperOptions:
    model: str = ""
    language: str = "en"
    queue: int = 20             # seconds of audio handed to Whisper at a time
    use_gpu: bool = True
    vad_model: str = ""
    word_timing: bool = False   # one cue per word (needs FFmpeg 9 or newer)
    translate: bool = False     # translate the speech to English


def transcribe(job: Job, ffmpeg: str, media: MediaInfo, opt: WhisperOptions,
               progress: Progress, on_cues: Optional[Callable[[List[Cue]], None]] = None) -> List[Cue]:
    if not os.path.isfile(opt.model):
        raise EngineError("The Whisper model file was not found. Choose it in Settings.")
    work = tempfile.mkdtemp(prefix="sicaption_")
    dest = os.path.join(work, "whisper.json")
    try:
        args = [
            f"model={_filter_escape(opt.model)}",
            f"language={opt.language or 'auto'}",
            f"queue={max(1, int(opt.queue))}",
            f"use_gpu={'1' if opt.use_gpu else '0'}",
            "destination=whisper.json",
            "format=json",
        ]
        if opt.vad_model and os.path.isfile(opt.vad_model):
            args.append(f"vad_model={_filter_escape(opt.vad_model)}")
        if opt.word_timing:
            args.append("max_len=1")
        if opt.translate:
            args.append("translate=1")
        cmd = [ffmpeg, "-y", "-i", media.path, "-vn", "-map", "0:a:0",
               "-af", "whisper=" + ":".join(args), "-f", "null", "-"]
        seen = [0]

        def tick():
            if not on_cues:
                return
            try:
                with open(dest, "r", encoding="utf-8", errors="replace") as fh:
                    cues = parse_whisper_json(fh.read())
            except OSError:
                return
            if len(cues) != seen[0]:
                seen[0] = len(cues)
                on_cues(cues)

        _run_with_progress(job, cmd, media.duration, "Transcribing", progress, cwd=work, on_tick=tick)
        try:
            with open(dest, "r", encoding="utf-8", errors="replace") as fh:
                return parse_whisper_json(fh.read())
        except OSError:
            raise EngineError("Whisper produced no output. Check that the audio track has speech.")
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- embedding

@dataclass
class VideoOptions:
    container: str = "mp4"          # mp4 | mov | mkv | ts
    sei: bool = True                # CEA-608/708 in the video stream
    with_708: bool = True
    soft_track: bool = False        # selectable subtitle track
    burn_in: bool = False           # open captions
    encoder: str = "copy"           # copy | h264_nvenc | libx264 | hevc_nvenc | libx265
    quality: int = 20
    position: str = "bottom"
    align: str = "center"
    mode: str = "popon"             # popon | rollup2 | rollup3 (608/708 only)
    style: formats.AssStyle = field(default_factory=formats.AssStyle)
    second: Optional[List[Cue]] = None      # second language: CC3, 708 service 2, second subtitle track
    second_lang: str = "es"
    first_lang: str = "en"
    burn_lang: str = "first"                # first | second | both: which language is burned in


# ISO 639-2 codes for subtitle track tags
LANG3 = {"ar": "ara", "bn": "ben", "bg": "bul", "ca": "cat", "zh": "zho", "hr": "hrv", "cs": "ces", "da": "dan",
         "nl": "nld", "en": "eng", "et": "est", "fi": "fin", "fr": "fra", "de": "deu", "el": "ell", "he": "heb",
         "hi": "hin", "hu": "hun", "id": "ind", "it": "ita", "ja": "jpn", "ko": "kor", "lv": "lav", "lt": "lit",
         "ms": "msa", "no": "nor", "fa": "fas", "pl": "pol", "pt": "por", "ro": "ron", "ru": "rus", "sr": "srp",
         "sk": "slk", "sl": "slv", "es": "spa", "sw": "swa", "sv": "swe", "tl": "tgl", "th": "tha", "tr": "tur",
         "uk": "ukr", "ur": "urd", "vi": "vie"}
LANG_TITLE = {"en": "English", "es": "Español", "fr": "Français", "de": "Deutsch", "pt": "Português",
              "it": "Italiano", "nl": "Nederlands", "zh": "中文", "ja": "日本語", "ko": "한국어", "ru": "Русский",
              "ar": "العربية", "hi": "हिन्दी", "pl": "Polski", "tr": "Türkçe", "uk": "Українська", "vi": "Tiếng Việt",
              "sv": "Svenska", "da": "Dansk", "no": "Norsk", "fi": "Suomi", "el": "Ελληνικά", "he": "עברית"}


def _subtitle_inputs(work: str, cues: List[Cue], opt: "VideoOptions", first_input: int):
    """Subtitle files for the selectable tracks: (input args, map args, codec/metadata args)."""
    sub_codec = _SUB_CODEC.get(opt.container)
    if not (opt.soft_track and sub_codec):
        return [], [], []
    tracks = [("track.srt", cues, opt.first_lang)]
    if opt.second:
        tracks.append(("track2.srt", opt.second, opt.second_lang))
    inputs, maps, meta = [], [], ["-c:s", sub_codec]
    for i, (name, rows, lang) in enumerate(tracks):
        with open(os.path.join(work, name), "w", encoding="utf-8") as fh:
            fh.write(formats.to_srt(rows, formats.ExportContext()))
        inputs += ["-i", os.path.join(work, name)]
        maps += ["-map", f"{first_input + i}:0"]
        meta += [f"-metadata:s:s:{i}", f"language={LANG3.get(lang, 'und')}",
                 f"-metadata:s:s:{i}", f"title={LANG_TITLE.get(lang, lang)}",
                 f"-metadata:s:s:{i}", f"handler_name={LANG_TITLE.get(lang, lang)}"]
    if len(tracks) > 1:
        meta += ["-disposition:s:0", "default", "-disposition:s:1", "0"]
    return inputs, maps, meta


_SUB_CODEC = {"mp4": "mov_text", "mov": "mov_text", "mkv": "subrip"}
_MUX_FORMAT = {"mp4": "mp4", "mov": "mov", "mkv": "matroska", "ts": "mpegts"}


def default_encoder() -> str:
    """The hardware encoder used when a re-encode is needed but 'copy' was picked."""
    return "h264_videotoolbox" if IS_MAC else "h264_nvenc"


def _encode_args(encoder: str, quality: int) -> List[str]:
    # H.264 is kept 8-bit for compatibility; HEVC keeps the source bit depth (HDR)
    pix = ["-pix_fmt", "yuv420p"] if "264" in encoder else []
    if encoder.endswith("_videotoolbox"):
        import platform
        if platform.machine() == "arm64":   # constant quality needs Apple Silicon; map the CRF-style number
            rate = ["-q:v", str(max(1, min(100, int(round(105 - 2.5 * quality)))))]
        else:
            rate = ["-b:v", f"{max(4, int(round(40 * 0.88 ** (quality - 14))))}M"]
        if "hevc" in encoder:
            rate += ["-tag:v", "hvc1"]
        return ["-c:v", encoder] + rate + pix
    if encoder.endswith("_nvenc"):
        return ["-c:v", encoder, "-preset", "p5", "-rc", "vbr", "-cq", str(quality), "-b:v", "0"] + pix
    if encoder in ("libx264", "libx265"):
        return ["-c:v", encoder, "-preset", "medium", "-crf", str(quality)] + pix
    return ["-c:v", encoder] + pix


def _scan_packets(job: Job, ffmpeg: str, path: str, progress: Progress):
    """Read codec, time base and the presentation time of every video packet."""
    progress("Reading frame timing", None)
    p = job.popen([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-map", "0:v:0",
                   "-c", "copy", "-f", "framecrc", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err: List[str] = []
    t = _drain(p.stderr, err)
    tb = Fraction(1, 1000)
    codec, width, height = "", 0, 0
    pts: List[int] = []
    for raw in p.stdout:
        line = raw.decode("ascii", "replace")
        if line.startswith("#"):
            if line.startswith("#tb "):
                num, den = line.split(":", 1)[1].strip().split("/")
                tb = Fraction(int(num), int(den))
            elif line.startswith("#codec_id "):
                codec = line.split(":", 1)[1].strip()
            elif line.startswith("#dimensions "):
                w, h = line.split(":", 1)[1].strip().split("x")
                width, height = int(w), int(h)
            continue
        parts = line.split(",")
        if len(parts) < 5:
            continue
        try:
            pts.append(int(parts[2]))
        except ValueError:
            raise EngineError("The video has frames without timestamps; re-encode it to embed captions.")
    p.wait()
    t.join(timeout=2)
    job.check()
    if p.returncode != 0 or not pts:
        raise EngineError("Could not read the video stream.\n\n" + _tail(err))
    return codec, width, height, tb, pts


def _inject_and_mux(job: Job, ffmpeg: str, video: str, source: MediaInfo, cues: List[Cue],
                    opt: VideoOptions, out_path: str, work: str, progress: Progress) -> None:
    codec, width, height, tb, pts = _scan_packets(job, ffmpeg, video, progress)
    if codec not in ("h264", "hevc"):
        raise EngineError(f"Embedded captions need H.264 or HEVC video (found {codec}).")
    hevc = codec == "hevc"
    if min(pts) < 0:                                 # keep container timestamps non-negative
        base = min(pts)
        pts = [p - base for p in pts]

    # presentation order and frame timing
    order = sorted(range(len(pts)), key=pts.__getitem__)
    deltas = [pts[order[i + 1]] - pts[order[i]] for i in range(len(order) - 1)]
    frame_dur = Fraction(int(median(deltas)) if deltas else 1) * tb or Fraction(1001, 30000)
    fps = 1 / frame_dur
    builder = cea708.CcDataBuilder(cues, fps, opt.position, opt.align, opt.with_708, opt.mode,
                                   second=opt.second, second_lang=opt.second_lang)
    cc: List[bytes] = [b""] * len(pts)
    for rank, idx in enumerate(order):
        start = max(Fraction(0), pts[idx] * tb)
        nxt = pts[order[rank + 1]] * tb if rank + 1 < len(order) else start + frame_dur
        cc[idx] = builder.span(start, max(nxt, start))

    bsf = f"{codec}_mp4toannexb,{codec}_metadata=aud=insert"
    ext = job.popen([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", video, "-map", "0:v:0",
                     "-c", "copy", "-bsf:v", bsf, "-f", codec, "-"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ext_err: List[str] = []
    _drain(ext.stderr, ext_err)

    cmd = [ffmpeg, "-hide_banner", "-y", "-v", "error", "-f", "ivf", "-c:v", codec, "-i", "-",
           "-i", source.path]
    maps = ["-map", "0:v:0", "-map", "1:a?"]
    codecs = ["-c", "copy"]
    sub_in, sub_maps, sub_meta = _subtitle_inputs(work, cues, opt, 2)
    cmd += sub_in
    maps += sub_maps
    codecs += sub_meta
    cmd += maps + codecs + ["-map_metadata", "1"]
    if opt.container in ("mp4", "mov"):
        if tb.denominator < 2 ** 31:
            cmd += ["-video_track_timescale", str(tb.denominator)]
        if hevc:
            cmd += ["-tag:v", "hvc1"]
        cmd += ["-movflags", "+faststart"]
    cmd += ["-f", _MUX_FORMAT[opt.container], out_path]
    mux = job.popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    mux_err: List[str] = []
    _drain(mux.stderr, mux_err)

    total = len(pts)
    n = 0
    try:
        writer = sei.IvfWriter(mux.stdin, hevc, width, height, tb.numerator, tb.denominator)
        for au in sei.access_units(ext.stdout, lambda k: cc[k] if k < total else b"", hevc):
            if n >= total:
                raise EngineError("The video stream has an unexpected structure (more pictures than "
                                  "packets). Re-encode it to embed captions.")
            writer.write(au, pts[n])
            n += 1
            if n % 200 == 0:
                job.check()
                progress("Embedding CEA-608/708 captions", n / total)
        mux.stdin.close()
    except (BrokenPipeError, OSError):
        pass                                         # the muxer quit; reported below
    except BaseException:
        for p in (ext, mux):
            p.kill()
        raise
    if mux.poll() is not None and n != total:
        ext.kill()
    ext.wait()
    mux.wait()
    job.check()
    if mux.returncode != 0:
        raise EngineError("FFmpeg could not write the captioned video.\n\n" + _tail(mux_err))
    if n != total:
        raise EngineError(f"Only {n} of {total} frames were processed.\n\n" + _tail(ext_err))
    progress("Embedding CEA-608/708 captions", 1.0)


def make_video(job: Job, ffmpeg: str, source: MediaInfo, cues: List[Cue], opt: VideoOptions,
               out_path: str, progress: Progress) -> None:
    """Create the captioned video file according to ``opt``."""
    if not source.has_video:
        raise EngineError("The source has no video stream.")
    work = tempfile.mkdtemp(prefix="sicaption_")
    try:
        can_copy = source.vcodec in ("h264", "hevc")
        encoder = opt.encoder
        if opt.burn_in and encoder == "copy":
            encoder = default_encoder()
        if opt.sei and encoder == "copy" and not can_copy:
            encoder = default_encoder()
        vf: List[str] = []
        if opt.burn_in:
            with open(os.path.join(work, "burn.ass"), "w", encoding="utf-8") as fh:
                from dataclasses import replace as _replace
                burn_second = opt.burn_lang in ("second", "both") and bool(opt.second)
                fh.write(formats.to_ass(opt.second if burn_second and opt.burn_lang == "second" else cues,
                                        formats.ExportContext(position=opt.position),
                                        _replace(opt.style, position=opt.position),
                                        opt.second if burn_second and opt.burn_lang == "both" else None))
            vf = ["-vf", "subtitles=burn.ass"]

        if opt.sei:
            video = source.path
            if encoder != "copy":
                video = os.path.join(work, "video.mp4")
                cmd = [ffmpeg, "-y", "-i", source.path, "-map", "0:v:0", "-an", "-sn"] + vf \
                    + _encode_args(encoder, opt.quality) + [video]
                _run_with_progress(job, cmd, source.duration, "Encoding video", progress, cwd=work)
            _inject_and_mux(job, ffmpeg, video, source, cues, opt, out_path, work, progress)
            return

        # no SEI: a single FFmpeg pass
        cmd = [ffmpeg, "-y", "-i", source.path]
        maps = ["-map", "0:v:0", "-map", "0:a?"]
        codecs = (["-c:v", "copy"] if encoder == "copy" else _encode_args(encoder, opt.quality)) + ["-c:a", "copy"]
        sub_in, sub_maps, sub_meta = _subtitle_inputs(work, cues, opt, 1)
        cmd += sub_in
        maps += sub_maps
        codecs += sub_meta
        cmd += maps + vf + codecs
        if opt.container in ("mp4", "mov"):
            cmd += ["-movflags", "+faststart"]
        cmd += ["-f", _MUX_FORMAT[opt.container], out_path]
        _run_with_progress(job, cmd, source.duration, "Writing video", progress, cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def read_embedded(ffmpeg: str, path: str) -> List[Cue]:
    """Decode CEA-608 captions back out of a video (used to verify exports)."""
    work = tempfile.mkdtemp(prefix="sicaption_")
    try:
        name = os.path.basename(path)
        esc = re.sub(r"([\\':,;\[\]= ])", r"\\\1", name)
        out = os.path.join(work, "cc.srt")
        subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-f", "lavfi",
                        "-i", f"movie={esc}[out0+subcc]", "-map", "0:1", out],
                       cwd=os.path.dirname(os.path.abspath(path)), creationflags=_NO_WINDOW,
                       capture_output=True, timeout=3600)
        with open(out, "r", encoding="utf-8", errors="replace") as fh:
            return parse_srt_or_vtt(fh.read())
    except (OSError, subprocess.SubprocessError):
        return []
    finally:
        shutil.rmtree(work, ignore_errors=True)
