"""One file from start to finish: transcribe, format, check, export.

Shared by the batch queue and the command line so both behave like the main
window's Transcribe + Export.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import List, Optional

from . import engine, formats
from .cues import (CheckOptions, Cue, Issue, ReflowOptions, Rule, apply_rules, check, fix_timing,
                   load_caption_file, reflow, second_cues)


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
    second_lang: str = ""          # 'es': a translated second language in the captions and the video
    keep_terms: List[str] = field(default_factory=list)     # names and terms that are not translated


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


def fill_second(job: engine.Job, cues: List[Cue], spec: Spec, progress: engine.Progress,
                download: bool = False, everything: bool = False, gpu: bool = False) -> int:
    """Give every caption its second-language text (``text2``); returns how many were translated.

    Captions that already have one keep it unless ``everything`` is set."""
    todo = [c for c in cues if c.text.strip() and (everything or not c.text2.strip())]
    if not spec.second_lang or not todo:
        return 0
    from . import translate
    problem = translate.available()
    if problem:
        raise engine.EngineError(problem)
    model = translate.best_installed()
    if not model:
        if not download:
            raise engine.EngineError("No translation model is installed. Open the app, choose "
                                     "Translate captions, and download one first.")
        model = translate.MODELS[0]
        translate.download_model(job, model, progress)
    if gpu and translate.gpu_possible() and not translate.gpu_ready():
        translate.download_gpu(job, progress)
    progress("Loading the translation model", None)
    # 608 rows hold 32 characters, so the second language is never wrapped wider than that
    texts = translate.translate_second(job, model, cues, spec.translate_from, spec.second_lang,
                                       min(32, spec.reflow.max_chars), progress, spec.keep_terms,
                                       only_missing=not everything)
    for c, text in zip(cues, texts):
        c.text2 = text
    return len(todo)


def cea608_second(second: List[Cue], lang: str) -> List[Cue]:
    """The second language for a 608 file: nothing when 608 has no characters for its script."""
    from . import cea608
    return second if cea608.can_carry(lang) else []


def export_all(job: engine.Job, ffmpeg: str, media: Optional[engine.MediaInfo], cues: List[Cue],
               spec: Spec, outdir: str, name: str, progress: engine.Progress) -> Result:
    """Write the chosen caption files and the captioned video.

    With a second language set, the captions' second-language text gets its own caption files
    (name.es.srt), and rides in the MCC file and the video as CC3 / 708 service 2 / a second track.
    """
    res = Result(cues=cues)
    second = second_cues(cues) if spec.second_lang else None
    cues = [Cue(c.start, c.end, c.text, c.position) for c in cues if c.text.strip()]
    fps = nominal_fps(media.fps if media else 0)
    ctx = formats.ExportContext(fps=fps, frames=int(media.duration * fps) if media else 0,
                                position=spec.position, title=name, mode=spec.mode, second=second or None,
                                second_lang=spec.second_lang or "es")
    os.makedirs(outdir, exist_ok=True)
    for key in spec.formats:
        job.check()
        progress(f"Writing {formats.FORMATS[key].label}", None)
        path = os.path.join(outdir, name + formats.FORMATS[key].ext)
        formats.export(cues, key, path, ctx)
        res.written.append(os.path.normpath(path))
    if second:
        lang = spec.second_lang or "es"
        ctx2 = replace(ctx, title=f"{name} ({lang})", second=None)
        for key in spec.formats:
            if key == "mcc":                         # the MCC file above already carries both languages
                continue
            if key == "scc" and not cea608_second(second, lang):     # a script CEA-608 cannot show
                continue
            path = os.path.join(outdir, f"{name}.{lang}{formats.FORMATS[key].ext}")
            formats.export(second, key, path, ctx2)
            res.written.append(os.path.normpath(path))
            if key == "scc":                         # and one file with both: CC1 + CC2
                from . import cea608
                path = os.path.join(outdir, f"{name}.{spec.translate_from}-{lang}.scc")
                with open(path, "w", encoding="ascii", errors="replace", newline="") as fh:
                    fh.write(cea608.to_scc(cues, ctx.position, ctx.align, mode=ctx.mode,
                                           second=cea608_second(second, lang)))
                res.written.append(os.path.normpath(path))
    vopt = spec.video
    if vopt and second:
        vopt = replace(vopt, second=second, second_lang=spec.second_lang or "es", first_lang=spec.translate_from)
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
    fill_second(job, cues, spec, progress)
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
            if lang == spec.second_lang:             # already written as the second language
                continue
            done = translate.translate_cues(job, model, cues, spec.translate_from, lang,
                                            spec.reflow.max_chars, progress, spec.reflow.max_lines,
                                            spec.keep_terms)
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
