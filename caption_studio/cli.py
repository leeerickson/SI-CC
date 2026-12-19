"""Command-line mode: caption files without opening the window.

    "SI Caption Studio.exe" video.mp4 --srt --scc --embed
    "SI Caption Studio.exe" D:\\Recital --formats srt,vtt --outdir D:\\Captions

Options that are not given fall back to what is set in the app.  The exe is a
windowed program, so a batch file must wait for it explicitly:

    start /wait "" "SI Caption Studio.exe" video.mp4 --srt --log captions.log
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from typing import List

from . import __version__, cues as cuemod, downloader, engine, formats, pipeline

MEDIA_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".ts", ".mts", ".m2ts", ".mxf", ".wmv",
             ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

# flags that switch the program into command-line mode
_TRIGGERS = ("--help", "-h", "--version", "--formats", "--embed", "--soft", "--burn", "--outdir",
             "--captions", "--project", "--check", "--watch", "--translate-to", "--spanish", "--second-language") + tuple("--" + k for k in formats.FORMATS)


def wants_cli(argv: List[str]) -> bool:
    return any(a.split("=", 1)[0] in _TRIGGERS for a in argv)


def _attach_console() -> None:
    """A windowed exe has no stdout: borrow the console it was started from."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
            return
    except Exception:
        pass
    sys.stdout = sys.stderr = open(os.devnull, "w")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="SI Caption Studio", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Transcribe media with Whisper and write caption files or captioned video.",
        epilog="Options that are not given use the values last set in the app.\n"
               'From a batch file: start /wait "" "SI Caption Studio.exe" in.mp4 --srt --log out.log')
    p.add_argument("inputs", nargs="*", help="media files, or folders of media files")
    p.add_argument("--version", action="version", version=__version__)
    g = p.add_argument_group("caption files")
    for f in formats.FORMATS.values():
        g.add_argument("--" + f.key, action="store_true", help=f"{f.label} ({f.ext})")
    g.add_argument("--formats", metavar="LIST", help="the same as a list, e.g. srt,vtt,scc")
    g = p.add_argument_group("captioned video")
    g.add_argument("--embed", action="store_true", help="embed CEA-608/708 closed captions in the video")
    g.add_argument("--no-708", action="store_true", help="with --embed: 608 only")
    g.add_argument("--soft", action="store_true", help="add a selectable subtitle track")
    g.add_argument("--burn", action="store_true", help="burn the captions into the picture")
    g.add_argument("--container", choices=["mp4", "mov", "mkv", "ts"])
    g.add_argument("--encoder", choices=["copy", "h264_nvenc", "h264_videotoolbox", "libx264", "hevc_nvenc", "hevc_videotoolbox", "libx265"])
    g.add_argument("--quality", type=int, metavar="N", help="CQ / CRF, lower is better (default 20)")
    g = p.add_argument_group("transcription")
    g.add_argument("--captions", metavar="FILE", help="use this SRT/VTT file instead of transcribing")
    g.add_argument("--model", metavar="FILE", help="Whisper model (ggml-*.bin)")
    g.add_argument("--language", metavar="CODE", help="en, es, fr ... or auto")
    g.add_argument("--translate", action="store_true", help="translate the speech to English")
    g.add_argument("--words", dest="words", action="store_true", default=None, help="word-level timing")
    g.add_argument("--no-words", dest="words", action="store_false", help="segment timing")
    g.add_argument("--vad", metavar="FILE", help="Silero VAD model, or 'off'")
    g.add_argument("--queue", type=int, metavar="SEC", help="seconds of audio per Whisper pass")
    g.add_argument("--cpu", action="store_true", help="do not use the GPU")
    g.add_argument("--word-list", metavar="FILE", help="text file of 'find => replace' corrections")
    g.add_argument("--translate-to", metavar="LIST",
                   help="also write caption files in these languages, e.g. es,fr (name.es.srt). "
                        "Needs a translation model downloaded in the app")
    g.add_argument("--second-language", metavar="CODE",
                   help="add a second language, e.g. es: CC3 and 708 service 2 with --embed, a second "
                        "track with --soft, in the MCC file, name.es.* caption files, and name.en-es.scc "
                        "(CC1 + CC2) with --scc")
    g.add_argument("--spanish", action="store_true", help="the same as --second-language es")
    g.add_argument("--burn-language", choices=["first", "second", "both"],
                   help="with --burn and a second language: which one is burned in (default: first)")
    g.add_argument("--translate-from", metavar="CODE", help="language of the captions (default: --language, or en)")
    g = p.add_argument_group("formatting")
    g.add_argument("--chars", type=int, metavar="N", help="characters per line")
    g.add_argument("--lines", type=int, metavar="N", help="lines per caption")
    g.add_argument("--min", type=float, metavar="SEC", help="shortest caption")
    g.add_argument("--max", type=float, metavar="SEC", help="longest caption")
    g.add_argument("--caps", action="store_true", help="ALL CAPS")
    g.add_argument("--no-music", action="store_true", help="drop music-only captions")
    g.add_argument("--top", action="store_true", help="captions at the top of the picture")
    g.add_argument("--rollup", type=int, choices=[2, 3], metavar="ROWS",
                   help="roll-up captions with 2 or 3 rows (SCC, MCC and embedded)")
    g = p.add_argument_group("output")
    g.add_argument("--outdir", metavar="DIR", help="where to write (default: beside each source)")
    g.add_argument("--project", action="store_true", help="also save a .sicap project file")
    g.add_argument("--check", action="store_true", help="list captions that break delivery rules")
    g.add_argument("--skip-existing", action="store_true", help="skip sources whose first output exists")
    g.add_argument("--watch", action="store_true",
                   help="keep running: caption new files as they arrive in the given folders")
    g.add_argument("--interval", type=int, default=10, metavar="SEC", help="with --watch: seconds between looks")
    g.add_argument("--log", metavar="FILE", help="also write progress to this file")
    g.add_argument("--ffmpeg", metavar="FILE", help="ffmpeg.exe to use")
    return p


def _settings():
    from PySide6.QtCore import QSettings
    return QSettings("StreamingIdiot", "SI Caption Studio")


def _collect(inputs: List[str]) -> List[str]:
    out = []
    for item in inputs:
        if os.path.isdir(item):
            for name in sorted(os.listdir(item)):
                if os.path.splitext(name)[1].lower() in MEDIA_EXT and "_captioned" not in name:
                    out.append(os.path.abspath(os.path.join(item, name)))
        elif os.path.isfile(item):
            out.append(os.path.abspath(item))   # FFmpeg runs in a work folder, so relative paths would break
        else:
            raise SystemExit(f"Not found: {item}")
    return out


def build_spec(a, s) -> pipeline.Spec:
    """Combine the command line with the app's saved settings."""
    flag = lambda key, default: (s.value(key, default) or default) == "true"
    keys = [k for k in formats.FORMATS if getattr(a, k)]
    if a.formats:
        keys += [k.strip().lower() for k in a.formats.split(",") if k.strip()]
    bad = [k for k in keys if k not in formats.FORMATS]
    if bad:
        raise SystemExit(f"Unknown caption format: {', '.join(bad)}")
    keys = list(dict.fromkeys(keys))

    vad = a.vad if a.vad is not None else (s.value("vad_model", "") or "")
    if vad.lower() == "off":
        vad = ""
    model = a.model or s.value("model", "") or ""
    if not model or not os.path.isfile(model):
        found = engine.find_models([downloader.models_dir(), engine.app_dir(),
                                    os.path.join(engine.app_dir(), "models"), r"F:\FFMPEG Tools"])
        found = [m for m in found if "silero" not in os.path.basename(m).lower()]
        model = model if os.path.isfile(model) else (found[0] if found else "")
    words = a.words if a.words is not None else flag("word_timing", "true")
    whisper = engine.WhisperOptions(
        model=model, language=a.language or s.value("language", "en"),
        queue=a.queue or int(s.value("queue", 20)), use_gpu=not a.cpu and flag("gpu", "true"),
        vad_model=vad, word_timing=words, translate=a.translate)
    reflow = cuemod.ReflowOptions(
        max_chars=a.chars or int(s.value("max_chars", 32)), max_lines=a.lines or int(s.value("max_lines", 2)),
        min_duration=a.min or float(s.value("min_dur", 1.0)), max_duration=a.max or float(s.value("max_dur", 7.0)),
        uppercase=a.caps or flag("upper", "false"), strip_music=a.no_music or flag("strip_music", "false"))
    position = "top" if a.top else s.value("position", "bottom")
    mode = f"rollup{a.rollup}" if a.rollup else s.value("mode", "popon")
    if a.word_list:
        with open(a.word_list, "r", encoding="utf-8-sig") as fh:
            rules = cuemod.parse_rules(fh.read())
    else:
        rules = cuemod.parse_rules(s.value("word_list", "") or "")
    video = None
    if a.embed or a.soft or a.burn:
        video = engine.VideoOptions(
            container=a.container or s.value("container", "mp4"), sei=a.embed, with_708=not a.no_708,
            soft_track=a.soft, burn_in=a.burn, encoder=a.encoder or s.value("encoder", "copy"),
            quality=a.quality or int(s.value("quality", 20)), position=position, mode=mode,
            style=formats.AssStyle(font=s.value("burn_font", "Arial"), size=int(s.value("burn_size", 54)),
                                   box=flag("burn_box", "false"), bold=flag("burn_bold", "false")))
    if not keys and not video and not a.project:
        keys = ["srt"]
    to = [c.strip().lower() for c in (a.translate_to or "").split(",") if c.strip()]
    src = (a.translate_from or ("en" if whisper.translate else whisper.language) or "en").lower()
    second = (a.second_language or ("es" if a.spanish else "")).strip().lower()
    keep = []
    if to or second:
        from . import translate
        if src not in translate.CODES:
            src = "en"
        if second and second not in translate.CODES:
            raise SystemExit("Unknown language for --second-language: " + second
                             + "\nUse one of: " + " ".join(sorted(translate.CODES)))
        keep = translate.keep_terms(s.value("keep_terms", "") or "", rules)
        if video and second and second != src:
            video.burn_lang = a.burn_language or "first"
        bad = [c for c in to if c not in translate.CODES]
        if bad:
            raise SystemExit("Unknown language for --translate-to: " + ", ".join(bad)
                             + "\nUse one of: " + " ".join(sorted(translate.CODES)))
    return pipeline.Spec(whisper=whisper, reflow=reflow, rules=rules, formats=keys, video=video,
                         position=position, mode=mode, outdir=a.outdir or "", captions=a.captions or "",
                         project=a.project, translate_to=to, translate_from=src,
                         second_lang=second if second != src else "", keep_terms=keep,
                         check=cuemod.CheckOptions(max_cps=float(s.value("check_cps", 20))))


def main(argv: List[str]) -> int:
    _attach_console()
    try:
        a = _parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    log = open(a.log, "a", encoding="utf-8") if a.log else None

    def say(text: str = ""):
        print(text, flush=True)
        if log:
            log.write(text + "\n")
            log.flush()

    from . import licensing
    from .licensing import LIC, is_pro
    st = LIC.status() if licensing.ENABLED else None
    if st and not st.allowed:
        say(st.message + " Open SI Caption Studio to register.")
        return 3
    if not is_pro():
        say("The command line is part of the Pro edition. Open SI Caption Studio and use Register to upgrade.")
        return 3

    try:
        files = _collect(a.inputs)
        if not files:
            say("No media files given. Use --help for the options.")
            return 2
        s = _settings()
        spec = build_spec(a, s)
        custom = a.ffmpeg or s.value("ffmpeg_custom", "") or ""
        ffmpeg = ""
        for cand in engine.find_ffmpeg([custom] if custom else []):
            caps = engine.capabilities(cand)
            if caps.ok and (caps.whisper or spec.captions):
                ffmpeg = cand
                break
        if not ffmpeg:
            say("No FFmpeg with the Whisper filter was found. Open the app and use Settings > Update.")
            return 2
        if not spec.captions:
            if not os.path.isfile(spec.whisper.model):
                say("No Whisper model was found. Download one in Settings, or pass --model.")
                return 2
            spec.whisper.word_timing = spec.whisper.word_timing and caps.whisper_words
            if spec.whisper.translate and not caps.whisper_translate:
                say("This FFmpeg cannot translate; update FFmpeg in Settings.")
                return 2
    except SystemExit as e:
        say(str(e))
        return 2

    say(f"SI Caption Studio {__version__}  -  {len(files)} file(s)")
    failed = 0
    job = engine.Job()
    skip_existing = a.skip_existing or a.watch

    def first_output(path: str) -> str:
        outdir = spec.outdir or os.path.dirname(os.path.abspath(path))
        stem = os.path.splitext(os.path.basename(path))[0]
        if spec.formats:
            return os.path.join(outdir, stem + formats.FORMATS[spec.formats[0]].ext)
        return os.path.join(outdir, f"{stem}_captioned.{spec.video.container}" if spec.video else stem + ".sicap")

    def run_one(label: str, path: str) -> bool:
        """Caption one file; False when it failed."""
        name = os.path.basename(path)
        if skip_existing and os.path.exists(first_output(path)):
            if not a.watch:
                say(f"[{label}] {name}: skipped (already done)")
            return True
        say(f"[{label}] {name}")
        shown = [("", -1)]
        began = time.time()

        def progress(status, frac):
            step = -1 if frac is None else int(frac * 10)
            if (status, step) != shown[0]:
                shown[0] = (status, step)
                say(f"    {status}" + ("" if frac is None else f" {step * 10}%"))

        try:
            res = pipeline.process_file(job, ffmpeg, path, spec, progress)
        except (engine.EngineError, OSError) as e:
            say("    FAILED: " + str(e).replace("\n\n", "\n").replace("\n", "\n            "))
            return False
        say(f"    {len(res.cues)} captions in {time.time() - began:.0f} s")
        for w in res.written:
            say(f"    wrote {w}")
        if res.verified is not None:
            say(f"    verified: {res.verified} embedded captions read back")
        if res.issues:
            say(f"    {len(res.issues)} caption(s) need attention" + ("" if a.check else " (use --check to list)"))
            if a.check:
                for i in res.issues:
                    say(f"      #{i.index + 1}  {i.message}")
        return True

    for n, path in enumerate(files, 1):
        if not run_one(f"{n}/{len(files)}", path):
            failed += 1
    if a.watch:
        folders = [os.path.abspath(i) for i in a.inputs if os.path.isdir(i)]
        if not folders:
            say("--watch needs at least one folder.")
            return 2
        say(f"Watching {len(folders)} folder(s) every {max(2, a.interval)} s. Close this window or press Ctrl+C to stop.")
        tried, sizes = set(os.path.abspath(f) for f in files), {}
        try:
            while True:
                time.sleep(max(2, a.interval))
                for path in _collect(folders):
                    path = os.path.abspath(path)
                    if path in tried:
                        continue
                    try:
                        size = os.path.getsize(path)
                        if not size or sizes.get(path) != size:   # new or still being copied
                            sizes[path] = size
                            continue
                        open(path, "rb").close()
                    except OSError:
                        continue
                    tried.add(path)
                    if not run_one(time.strftime("%H:%M"), path):
                        failed += 1
        except KeyboardInterrupt:
            say("Stopped watching.")
    say(f"Finished: {len(files) - failed} ok, {failed} failed")
    if log:
        log.close()
    return 1 if failed else 0
