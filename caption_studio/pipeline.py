"""One file from start to finish: transcribe, format, check, export.

Shared by the batch queue and the command line so both behave like the main
window's Transcribe + Export.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from fractions import Fraction
from typing import List, Optional

from . import engine, formats
from .cues import (CheckOptions, Cue, Issue, ReflowOptions, Rule, apply_rules, check, fix_timing,
                   load_caption_file, reflow)


def nominal_fps(fps: float) -> Fraction:
    """Snap a measured frame rate to the nearest standard one."""
    if not fps or fps <= 0:
        return Fraction(30000, 1001)
    table = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
             Fraction(50), Fraction(60000, 1001), Fraction(60)]
    best = min(table, key=lambda r: abs(float(r) - fps))
    if abs(float(best) - fps) / fps < 0.01:
        return best
    return Fraction(fps).limit_denominator(1001)


@dataclass
class Spec:
    """Everything that decides what is made from a media file."""
    whisper: engine.WhisperOptions = field(default_factory=engine.WhisperOptions)
    reflow: ReflowOptions = field(default_factory=ReflowOptions)
    rules: List[Rule] = field(default_factory=list)
    formats: List[str] = field(default_factory=lambda: ["srt"])
    video: Optional[engine.VideoOptions] = None      # None = caption files only
    position: str = "bottom"
    mode: str = "popon"
    outdir: str = ""                                 # '' = beside the source
    captions: str = ""                               # use this caption file instead of transcribing
    project: bool = False                            # also save a .sicap project
    check: CheckOptions = field(default_factory=CheckOptions)
    translate_to: List[str] = field(default_factory=list)   # also write caption files in these languages
    translate_from: str = "en"


@dataclass
class Result:
    cues: List[Cue] = field(default_factory=list)
    raw: List[Cue] = field(default_factory=list)
    written: List[str] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    verified: Optional[int] = None                   # captions read back from the video


def make_cues(job: engine.Job, ffmpeg: str, media: engine.MediaInfo, spec: Spec,
              progress: engine.Progress, on_cues=None):
    """Transcribe (or load) and format. Returns (raw, formatted)."""
    words = spec.whisper.word_timing
    if spec.captions:
        raw = load_caption_file(spec.captions)
        cues = fix_timing([Cue(c.start, c.end, c.text, c.position) for c in apply_rules(raw, spec.rules)],
                          ReflowOptions(min_duration=0.1, max_duration=3600))
        return raw, cues
    live = None
    if on_cues:
        live = lambda found: on_cues(reflow(apply_rules(found, spec.rules, words), spec.reflow, words))
    raw = engine.transcribe(job, ffmpeg, media, spec.whisper, progress, live)
    return raw, reflow(apply_rules(raw, spec.rules, words), spec.reflow, words)


def export_all(job: engine.Job, ffmpeg: str, media: Optional[engine.MediaInfo], cues: List[Cue],
               spec: Spec, outdir: str, name: str, progress: engine.Progress) -> Result:
    """Write the chosen caption files and the captioned video."""
    res = Result(cues=cues)
    cues = [Cue(c.start, c.end, c.text, c.position) for c in cues if c.text.strip()]
    fps = nominal_fps(media.fps if media else 0)
    ctx = formats.ExportContext(fps=fps, frames=int(media.duration * fps) if media else 0,
                                position=spec.position, title=name, mode=spec.mode)
    os.makedirs(outdir, exist_ok=True)
    for key in spec.formats:
        job.check()
        progress(f"Writing {formats.FORMATS[key].label}", None)
        path = os.path.join(outdir, name + formats.FORMATS[key].ext)
        formats.export(cues, key, path, ctx)
        res.written.append(os.path.normpath(path))
    vopt = spec.video
    if vopt and media and media.has_video:
        out = os.path.join(outdir, f"{name}_captioned.{vopt.container}")
        if os.path.normcase(out) == os.path.normcase(media.path):
            out = os.path.join(outdir, f"{name}_captioned_1.{vopt.container}")
        engine.make_video(job, ffmpeg, media, cues, vopt, out, progress)
        res.written.append(os.path.normpath(out))
        h264 = "264" in vopt.encoder or (vopt.encoder == "copy" and media.vcodec != "hevc")
        if vopt.sei and h264 and vopt.mode == "popon":
            progress("Verifying embedded captions", None)
            res.verified = len(engine.read_embedded(ffmpeg, out))
    return res


def process_file(job: engine.Job, ffmpeg: str, path: str, spec: Spec,
                 progress: engine.Progress) -> Result:
    """Run the whole job for one media file."""
    media = engine.probe(ffmpeg, path)
    if not media.vcodec and not media.acodec:
        raise engine.EngineError("That file could not be read as video or audio.")
    if not spec.captions and not media.acodec:
        raise engine.EngineError("The file has no audio track to transcribe.")
    raw, cues = make_cues(job, ffmpeg, media, spec, progress)
    if not cues:
        raise engine.EngineError("No speech was found in this file.")
    outdir = spec.outdir or os.path.dirname(os.path.abspath(path))
    name = os.path.splitext(os.path.basename(path))[0]
    res = export_all(job, ffmpeg, media, cues, spec, outdir, name, progress)
    res.raw = raw
    if spec.translate_to:
        from . import translate
        model = translate.best_installed()
        if not model:
            raise engine.EngineError("No translation model is installed. Open the app, choose "
                                     "Translate captions, and download one first.")
        fps = nominal_fps(media.fps)
        for lang in spec.translate_to:
            done = translate.translate_cues(job, model, cues, spec.translate_from, lang,
                                            spec.reflow.max_chars, progress, spec.reflow.max_lines)
            ctx = formats.ExportContext(fps=fps, frames=int(media.duration * fps), position=spec.position,
                                        title=f"{name} ({lang})", mode=spec.mode)
            for key in spec.formats or ["srt"]:
                dest = os.path.join(outdir, f"{name}.{lang}{formats.FORMATS[key].ext}")
                formats.export(done, key, dest, ctx)
                res.written.append(os.path.normpath(dest))
    chk = spec.check
    chk.max_chars, chk.max_lines = spec.reflow.max_chars, spec.reflow.max_lines
    chk.fps = float(nominal_fps(media.fps))
    res.issues = check(cues, chk)
    if spec.project:
        from . import project
        proj = project.Project(media=path, raw=raw, raw_words=spec.whisper.word_timing and not spec.captions,
                               cues=cues, options=project.options_from_spec(spec))
        dest = os.path.join(outdir, name + project.EXT)
        project.save(proj, dest)
        res.written.append(dest)
    return res
