"""Cue model, parsing of Whisper / SRT / VTT input, and caption reflow."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Tuple


@dataclass
class Cue:
    start: float          # seconds
    end: float            # seconds
    text: str             # one or more lines separated by "\n"
    position: str = ""    # "" = the project default, or "top" / "bottom"
    text2: str = ""       # the same caption in the second language ("" = not translated yet)

    @property
    def lines(self) -> List[str]:
        return [ln for ln in self.text.split("\n") if ln.strip()]

    @property
    def lines2(self) -> List[str]:
        return [ln for ln in self.text2.split("\n") if ln.strip()]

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


def reflow(cues: Iterable[Cue], opt: ReflowOptions, words: bool = False) -> List[Cue]:
    """Re-segment cues into broadcast-sized captions.

    With ``words`` the input is word-level (see ``reflow_words``).

    Long Whisper segments are split into captions of at most ``max_lines`` x
    ``max_chars``; each piece gets a share of the segment's time in proportion
    to its length.
    """
    if words:
        return reflow_words(cues, opt)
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
        out.append(Cue(max(0.0, s), e, c.text, c.position, c.text2))
    return out


def second_cues(cues: Iterable[Cue]) -> List[Cue]:
    """The second-language captions as a caption list of their own."""
    return [Cue(c.start, c.end, c.text2.strip("\n"), c.position) for c in cues
            if c.text.strip() and c.text2.strip()]


# ---------------------------------------------------------------- word timing

_PAUSE = 0.7            # a silence this long starts a new caption
_LINGER = 0.35          # captions stay up this long after the last word


def _is_music(text: str) -> bool:
    return bool(_MUSIC_ONLY.match(text))


def reflow_words(words: Iterable[Cue], opt: ReflowOptions) -> List[Cue]:
    """Build captions from word-level cues (one word each).

    Each caption starts when its first word is spoken and ends shortly after
    its last word, so captions follow the speech instead of sharing out a long
    segment's time by text length.
    """
    # Whisper stretches the last word of a block to the end of the block:
    # a spoken word cannot plausibly last that long, so trim it.
    cleaned: List[Cue] = []
    for w in sorted(words, key=lambda c: c.start):
        text = " ".join(w.text.split())
        if not text:
            continue
        if _is_music(text):
            if opt.strip_music:
                continue
            cleaned.append(Cue(w.start, w.end, text))
            continue
        limit = 0.35 + 0.09 * len(text)
        cleaned.append(Cue(w.start, min(w.end, w.start + limit), text.upper() if opt.uppercase else text))

    out: List[Cue] = []
    cur: List[Cue] = []

    def flush():
        if cur:
            lines = _balance(wrap_words([w.text for w in cur], opt.max_chars), opt.max_chars)
            out.append(Cue(cur[0].start, cur[-1].end, "\n".join(lines)))
            cur.clear()

    room = opt.max_chars * opt.max_lines
    for w in cleaned:
        if _is_music(w.text):
            flush()
            out.append(Cue(w.start, min(w.end, w.start + opt.max_duration), w.text))
            continue
        if cur:
            trial = wrap_words([x.text for x in cur] + [w.text], opt.max_chars)
            filled = sum(len(x.text) + 1 for x in cur)
            last = cur[-1].text
            if (len(trial) > opt.max_lines
                    or w.start - cur[-1].end > _PAUSE
                    or w.end - cur[0].start > opt.max_duration
                    or (last[-1:] in ".!?" and filled >= room * 0.5)
                    or (last[-1:] in ",;:" and filled >= room * 0.8)):
                flush()
        cur.append(w)
    flush()

    for i, c in enumerate(out):                      # let each caption linger a moment
        nxt = out[i + 1].start if i + 1 < len(out) else None
        end = c.end + _LINGER
        c.end = min(end, nxt) if nxt is not None and nxt > c.start else end
    return fix_timing(out, opt)


# ---------------------------------------------------------------- word list

Rule = Tuple[str, str]          # (find, replace)


def parse_rules(text: str) -> List[Rule]:
    """One rule per line: ``find => replace``.  Lines starting with # are notes."""
    rules = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=>" not in line:
            continue
        a, _, b = line.partition("=>")
        if a.strip():
            rules.append((a.strip(), b.strip()))
    return rules


def _rule_pattern(find: str) -> "re.Pattern":
    words = [re.escape(w) for w in find.split()]
    body = r"\s+".join(words)
    left = r"(?<![\w])" if find[:1].isalnum() else ""
    right = r"(?![\w])" if find[-1:].isalnum() else ""
    return re.compile(left + body + right, re.I)


def replace_text(text: str, rules: List[Rule]) -> str:
    """Apply the word list to one caption (whole words, any letter case)."""
    for find, repl in rules:
        text = _rule_pattern(find).sub(lambda m: repl, text)
    return text


def apply_rules(cues: List[Cue], rules: List[Rule], words: bool = False) -> List[Cue]:
    """Apply the word list to a transcript.  With ``words`` each cue is a single
    word, so a phrase that matches across several of them is merged into one."""
    if not rules:
        return cues
    if not words:
        out = []
        for c in cues:
            text = replace_text(c.text, rules)
            if text.strip():
                out.append(Cue(c.start, c.end, text, c.position))
        return out
    cues = list(cues)
    for find, repl in rules:
        pat = _rule_pattern(find)
        spans, pos = [], 0
        for c in cues:                                # character span of every word
            spans.append((pos, pos + len(c.text)))
            pos += len(c.text) + 1
        joined = " ".join(c.text for c in cues)
        out: List[Cue] = []
        i = 0
        last = 0
        for m in pat.finditer(joined):
            if m.start() < last:
                continue
            first = next(k for k, (a, b) in enumerate(spans) if b > m.start())
            final = next(k for k, (a, b) in enumerate(spans) if b >= m.end())
            out.extend(cues[i:first])
            a0, b1 = spans[first][0], spans[final][1]
            text = joined[a0:m.start()] + repl + joined[m.end():b1]
            if text.strip():
                out.append(Cue(cues[first].start, cues[final].end, text.strip()))
            i = final + 1
            last = b1
        out.extend(cues[i:])
        cues = out
    return cues


# ---------------------------------------------------------------- checking

@dataclass
class CheckOptions:
    max_cps: float = 20.0         # characters per second
    max_chars: int = 32
    max_lines: int = 2
    min_duration: float = 0.7
    max_duration: float = 8.0
    min_gap_frames: int = 0       # 0 = do not check
    fps: float = 29.97
    check_608: bool = True        # flag characters CEA-608 cannot show


@dataclass
class Issue:
    index: int                    # caption number, from 0
    kind: str
    message: str


def check(cues: List[Cue], opt: CheckOptions) -> List[Issue]:
    """Find captions that break common delivery rules."""
    from . import cea608
    issues: List[Issue] = []
    for i, c in enumerate(cues):
        lines = c.lines
        chars = sum(len(l) for l in lines)
        if not chars:
            issues.append(Issue(i, "empty", "No text"))
            continue
        if c.duration > 0 and chars / c.duration > opt.max_cps and not _is_music(c.text):
            issues.append(Issue(i, "speed", f"Reads at {chars / c.duration:.0f} characters per second "
                                                f"(limit {opt.max_cps:g})"))
        longest = max(len(l) for l in lines)
        if longest > opt.max_chars:
            issues.append(Issue(i, "width", f"A line has {longest} characters (limit {opt.max_chars})"))
        if len(lines) > opt.max_lines:
            issues.append(Issue(i, "lines", f"{len(lines)} lines (limit {opt.max_lines})"))
        if c.duration < opt.min_duration - 1e-6:
            issues.append(Issue(i, "short", f"On screen for {c.duration:.2f} s (minimum {opt.min_duration:g})"))
        if c.duration > opt.max_duration + 1e-6:
            issues.append(Issue(i, "long", f"On screen for {c.duration:.1f} s (maximum {opt.max_duration:g})"))
        if i + 1 < len(cues):
            gap = cues[i + 1].start - c.end
            if gap < -0.001:
                issues.append(Issue(i, "overlap", f"Overlaps the next caption by {-gap:.2f} s"))
            elif opt.min_gap_frames and 0.001 < gap < opt.min_gap_frames / opt.fps - 0.001:
                issues.append(Issue(i, "gap", f"Only {gap * opt.fps:.0f} frame(s) before the next caption "
                                              f"(minimum {opt.min_gap_frames})"))
        if opt.check_608:
            bad = sorted({ch for ch in c.text if ch not in "\n" and "?" in cea608.normalize_text(ch) and ch != "?"})
            if bad:
                issues.append(Issue(i, "chars", "CEA-608 cannot show: " + " ".join(bad)))
    return issues


def fix_issues(cues: List[Cue], opt: CheckOptions) -> List[Cue]:
    """Repair what ``check`` finds where that can be done safely.

    Empty captions are dropped, text is re-wrapped (or the caption split) to fit
    the line limits, overlaps and too-small gaps are trimmed, and captions that
    are too short or too fast are stretched into the free time around them or
    merged with a neighbour. Returns a new list; the input is not changed.
    """
    gap = opt.min_gap_frames / opt.fps if opt.min_gap_frames else 0.0
    ropt = ReflowOptions(max_chars=opt.max_chars, max_lines=opt.max_lines)
    out: List[Cue] = []
    for c in sorted(cues, key=lambda c: c.start):
        if not c.text.strip():
            continue
        lines = c.lines
        if max(len(l) for l in lines) <= opt.max_chars and len(lines) <= opt.max_lines:
            out.append(Cue(c.start, c.end, c.text, c.position, c.text2))
            continue
        chunks = _chunk_words(c.text.split(), ropt)
        total = sum(sum(len(l) for l in ch) + len(ch) for ch in chunks) or 1
        t = c.start
        # the second language is shared out over the pieces by words, in the same proportions
        words2, used2, acc = c.text2.split(), 0, 0
        for k, ch in enumerate(chunks):
            size = sum(len(l) for l in ch) + len(ch)
            d = c.duration * size / total
            acc += size
            upto = len(words2) if k == len(chunks) - 1 else max(used2, round(len(words2) * acc / total))
            text2 = "\n".join(_balance(wrap_words(words2[used2:upto], opt.max_chars), opt.max_chars))
            used2 = upto
            out.append(Cue(t, t + d, "\n".join(_balance(ch, opt.max_chars)), c.position, text2))
            t += d

    def need(c: Cue) -> float:
        chars = sum(len(l) for l in c.lines)
        return max(opt.min_duration, 0.0 if _is_music(c.text) else chars / opt.max_cps)

    def stretch():
        for i, c in enumerate(out):
            nxt = out[i + 1].start - gap if i + 1 < len(out) else float("inf")
            prev = out[i - 1].end + gap if i else 0.0
            if c.end > nxt:                                   # overlap or gap too small
                c.end = max(c.start + 0.05, nxt)
            if c.duration > opt.max_duration:
                c.end = c.start + opt.max_duration
            want = min(need(c), opt.max_duration)
            if c.duration < want - 1e-6:
                c.end = min(c.start + want, max(nxt, c.end))
            if c.duration < want - 1e-6:
                c.start = max(min(prev, c.start), c.end - want, c.start - 0.5, 0.0)   # at most 0.5 s early

    stretch()
    i = 0
    while i < len(out):                                       # still too short: join a neighbour
        c = out[i]
        if c.duration >= opt.min_duration - 1e-6:
            i += 1
            continue
        for j in (i + 1, i - 1):
            if not (0 <= j < len(out)):
                continue
            a, b = (c, out[j]) if j > i else (out[j], c)
            lines = wrap_words((a.text + " " + b.text).split(), opt.max_chars)
            if b.start - a.end <= 1.0 and len(lines) <= opt.max_lines:
                a.end, a.text = b.end, "\n".join(_balance(lines, opt.max_chars))
                both = (a.text2 + " " + b.text2).split()
                a.text2 = "\n".join(_balance(wrap_words(both, opt.max_chars), opt.max_chars)) if both else ""
                out.remove(b)
                i = max(0, min(i, j) - 1)
                break
        else:
            i += 1
    stretch()
    return out


SPEAKER = re.compile(r"^>>[ \t]*(?:[^\n:]{1,24}:[ \t]+)?")


def set_speaker(text: str, name: Optional[str], max_chars: int = 0) -> str:
    """Mark a caption as a change of speaker (``>>``, optionally with a name); None removes the mark."""
    body = SPEAKER.sub("", text.lstrip(), count=1)
    if name is None:
        return body
    out = ">> " + (name.strip() + ": " if name.strip() else "") + body
    if max_chars and any(len(l) > max_chars for l in out.split("\n")):
        out = "\n".join(wrap_words(out.split(), max_chars))
    return out
