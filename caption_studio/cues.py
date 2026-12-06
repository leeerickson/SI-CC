"""Cue model, parsing of Whisper / SRT / VTT input, and caption reflow."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List


@dataclass
class Cue:
    start: float          # seconds
    end: float            # seconds
    text: str             # one or more lines separated by "\n"

    @property
    def lines(self) -> List[str]:
        return [ln for ln in self.text.split("\n") if ln.strip()]

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class ReflowOptions:
    max_chars: int = 32        # per line (32 is the CEA-608 limit)
    max_lines: int = 2         # per caption
    min_duration: float = 1.0  # seconds
    max_duration: float = 7.0  # seconds
    gap: float = 0.0           # forced gap between cues, seconds
    uppercase: bool = False
    strip_music: bool = False  # drop cues that are only music notes


# ---------------------------------------------------------------- parsing

# FFmpeg 8 writes {"start":..,"end":..,"text":".."}; FFmpeg 9 appends ,"language":"en"
_WHISPER_LINE = re.compile(
    r'^\{"start":(-?\d+),"end":(-?\d+),"text":"(.*?)"(?:,"[a-z_]+":(?:"[^"]*"|[\w.\-]+))*\}\s*$')
_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})")
_TIME_SHORT = re.compile(r"(\d+):(\d\d)[,.](\d{1,3})")


def parse_whisper_json(text: str) -> List[Cue]:
    """Parse the line-per-segment output of FFmpeg's whisper filter.

    The filter does not escape quotes inside the text, so this is parsed by
    pattern rather than as JSON.
    """
    cues = []
    for line in text.splitlines():
        m = _WHISPER_LINE.match(line.strip())
        if not m:
            continue
        body = m.group(3).replace('\\"', '"').replace("\\n", " ").strip()
        if not body:
            continue
        start, end = int(m.group(1)) / 1000.0, int(m.group(2)) / 1000.0
        if end <= start:
            end = start + 0.5
        cues.append(Cue(max(0.0, start), end, body))
    return cues


def _parse_time(s: str) -> float | None:
    m = _TIME.search(s)
    if m:
        h, mi, se, ms = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(se) + int(ms.ljust(3, "0")) / 1000.0
    m = _TIME_SHORT.search(s)
    if m:
        mi, se, ms = m.groups()
        return int(mi) * 60 + int(se) + int(ms.ljust(3, "0")) / 1000.0
    return None


def parse_srt_or_vtt(text: str) -> List[Cue]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if idx is None:
            continue
        left, _, right = lines[idx].partition("-->")
        start, end = _parse_time(left), _parse_time(right)
        if start is None or end is None:
            continue
        body = "\n".join(lines[idx + 1:])
        body = re.sub(r"<[^>]+>", "", body)          # strip tags
        body = re.sub(r"\{\\[^}]*\}", "", body)      # strip ASS overrides
        if body.strip():
            cues.append(Cue(start, max(end, start + 0.05), body.strip()))
    return cues


def load_caption_file(path: str) -> List[Cue]:
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    if text.lstrip().startswith("{"):
        cues = parse_whisper_json(text)
        if cues:
            return cues
    return parse_srt_or_vtt(text)


# ---------------------------------------------------------------- reflow

_MUSIC_ONLY = re.compile(r"^[\s♪♫\[\]()*]*(music|musik|applause)?[\s♪♫\[\]()*]*$", re.I)


def wrap_words(words: List[str], max_chars: int) -> List[str]:
    """Greedy wrap; words longer than a line are hard-split."""
    lines, cur = [], ""
    for w in words:
        while len(w) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:max_chars])
            w = w[max_chars:]
        if not w:
            continue
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _balance(lines: List[str], max_chars: int) -> List[str]:
    """Even out a two-line caption so the lines are similar in length."""
    if len(lines) != 2:
        return lines
    words = " ".join(lines).split()
    best, best_score = lines, abs(len(lines[0]) - len(lines[1]))
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        if len(a) <= max_chars and len(b) <= max_chars:
            score = abs(len(a) - len(b))
            # prefer breaking after punctuation
            if a[-1] in ",.;:!?":
                score -= 4
            if score < best_score:
                best, best_score = [a, b], score
    return best


def _chunk_words(words: List[str], opt: ReflowOptions) -> List[List[str]]:
    """Split a word list into caption-sized groups, preferring sentence ends."""
    lines = wrap_words(words, opt.max_chars)
    if len(lines) <= opt.max_lines:
        return [lines]
    chunks: List[List[str]] = []
    cur: List[str] = []
    cur_words: List[str] = []
    for w in words:
        trial = wrap_words(cur_words + [w], opt.max_chars)
        if len(trial) > opt.max_lines:
            chunks.append(wrap_words(cur_words, opt.max_chars))
            cur_words = [w]
            continue
        cur_words.append(w)
        # break early at a sentence end once the caption is reasonably full
        filled = sum(len(x) for x in trial)
        if w[-1:] in ".!?" and filled >= opt.max_chars * opt.max_lines * 0.55:
            chunks.append(trial)
            cur_words = []
    if cur_words:
        chunks.append(wrap_words(cur_words, opt.max_chars))
    return [c for c in chunks if c]


def reflow(cues: Iterable[Cue], opt: ReflowOptions) -> List[Cue]:
    """Re-segment cues into broadcast-sized captions.

    Long Whisper segments are split into captions of at most ``max_lines`` x
    ``max_chars``; each piece gets a share of the segment's time in proportion
    to its length.
    """
    out: List[Cue] = []
    for cue in sorted(cues, key=lambda c: c.start):
        text = " ".join(cue.text.split())
        if not text:
            continue
        if opt.strip_music and _MUSIC_ONLY.match(text):
            continue
        if opt.uppercase:
            text = text.upper()
        chunks = _chunk_words(text.split(), opt)
        total = sum(sum(len(l) for l in ch) + len(ch) for ch in chunks) or 1
        dur = max(cue.duration, 0.2)
        t = cue.start
        for ch in chunks:
            share = (sum(len(l) for l in ch) + len(ch)) / total
            d = dur * share
            out.append(Cue(t, t + d, "\n".join(_balance(ch, opt.max_chars))))
            t += d
    return fix_timing(out, opt)


def fix_timing(cues: List[Cue], opt: ReflowOptions) -> List[Cue]:
    """Sort, remove overlaps and enforce min / max durations."""
    cues = sorted(cues, key=lambda c: c.start)
    for i, c in enumerate(cues):
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        if c.duration > opt.max_duration:
            c.end = c.start + opt.max_duration
        if c.duration < opt.min_duration:
            c.end = c.start + opt.min_duration
        if nxt is not None and c.end > nxt - opt.gap:
            c.end = max(c.start + 0.1, nxt - opt.gap)
    return cues


def shift(cues: Iterable[Cue], offset: float) -> List[Cue]:
    out = []
    for c in cues:
        s, e = c.start + offset, c.end + offset
        if e <= 0:
            continue
        out.append(Cue(max(0.0, s), e, c.text))
    return out
