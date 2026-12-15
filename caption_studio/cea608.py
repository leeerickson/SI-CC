"""CEA-608 (line 21) pop-on caption encoder.

Produces a schedule of byte pairs for field 1 / channel CC1.  One "slot" is
one 608 frame: 1001/30000 s, the rate at which line-21 pairs are transmitted
regardless of the video frame rate.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Dict, List, Tuple

from .cues import Cue, wrap_words

SLOT = Fraction(1001, 30000)          # seconds per 608 pair
MAX_COLS = 32
MAX_ROWS = 4

Pair = Tuple[int, int]

# Control codes, channel 1 (without parity)
RCL = (0x14, 0x20)   # resume caption loading (pop-on)
EDM = (0x14, 0x2C)   # erase displayed memory
ENM = (0x14, 0x2E)   # erase non-displayed memory
EOC = (0x14, 0x2F)   # end of caption (flip memories)
CR = (0x14, 0x2D)    # carriage return (roll-up)
RU = {2: (0x14, 0x25), 3: (0x14, 0x26), 4: (0x14, 0x27)}   # roll-up captions, n rows

_PAC_ROW = {
    1: (0x11, 0x40), 2: (0x11, 0x60), 3: (0x12, 0x40), 4: (0x12, 0x60),
    5: (0x15, 0x40), 6: (0x15, 0x60), 7: (0x16, 0x40), 8: (0x16, 0x60),
    9: (0x17, 0x40), 10: (0x17, 0x60), 11: (0x10, 0x40), 12: (0x13, 0x40),
    13: (0x13, 0x60), 14: (0x14, 0x40), 15: (0x14, 0x60),
}

# Basic character set: ASCII except for these positions.
_BASIC_OVERRIDE = {
    "á": 0x2A, "é": 0x5C, "í": 0x5E, "ó": 0x5F, "ú": 0x60,
    "ç": 0x7B, "÷": 0x7C, "Ñ": 0x7D, "ñ": 0x7E, "█": 0x7F,
}
_NOT_BASIC = set("*\\^_`{|}~")

# Special characters: 0x11 0x30-0x3F
_SPECIAL = {ch: (0x11, 0x30 + i) for i, ch in enumerate("®°½¿™¢£♪à èâêîôû")}

# Extended characters (each replaces the preceding cell, so a fallback basic
# character is sent first): 0x12 0x20-0x3F and 0x13 0x20-0x3F
_EXT_12 = "ÁÉÓÚÜü‘¡*'—©℠•“”ÀÂÇÈÊËëÎÏïÔÙùÛ«»"
_EXT_13 = "ÃãÍÌìÒòÕõ{}\\^_¦~ÄäÖöß¥¤│ÅåØø┌┐└┘"
_EXT_FALLBACK = {
    "Á": "A", "É": "E", "Ó": "O", "Ú": "U", "Ü": "U", "ü": "u", "‘": "'",
    "¡": "!", "*": "#", "'": "'", "—": "-", "©": "c", "℠": "s", "•": ".",
    "“": '"', "”": '"', "À": "A", "Â": "A", "Ç": "C", "È": "E", "Ê": "E",
    "Ë": "E", "ë": "e", "Î": "I", "Ï": "I", "ï": "i", "Ô": "O", "Ù": "U",
    "ù": "u", "Û": "U", "«": "<", "»": ">", "Ã": "A", "ã": "a", "Í": "I",
    "Ì": "I", "ì": "i", "Ò": "O", "ò": "o", "Õ": "O", "õ": "o", "{": "(",
    "}": ")", "\\": "/", "^": " ", "_": "-", "¦": "!", "~": "-", "Ä": "A",
    "ä": "a", "Ö": "O", "ö": "o", "ß": "s", "¥": "Y", "¤": "o", "│": "!",
    "Å": "A", "å": "a", "Ø": "O", "ø": "o", "┌": "+", "┐": "+", "└": "+",
    "┘": "+",
}
_EXTENDED = {}
for _i, _ch in enumerate(_EXT_12):
    _EXTENDED.setdefault(_ch, (0x12, 0x20 + _i))
for _i, _ch in enumerate(_EXT_13):
    _EXTENDED.setdefault(_ch, (0x13, 0x20 + _i))
del _EXTENDED["'"]                 # the plain apostrophe is a basic character

# Anything else gets reduced to something representable.
_TRANSLATE = {
    "’": "'", "‚": ",", "„": '"', "…": "...", "–": "-", "―": "-", "♫": "♪",
    "\t": " ", "¼": "1/4", "¾": "3/4", "×": "x", "`": "'", "|": "!",
    "€": "EUR", "‹": "<", "›": ">", "™": "™",
}


def normalize_text(s: str) -> str:
    """Map text onto characters CEA-608 can carry."""
    out = []
    for ch in s:
        ch = _TRANSLATE.get(ch, ch)
        for c in ch:
            if c in _BASIC_OVERRIDE or c in _SPECIAL or c in _EXTENDED:
                out.append(c)
            elif 0x20 <= ord(c) <= 0x7A and c not in _NOT_BASIC:
                out.append(c)
            else:
                import unicodedata
                base = unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode()
                out.append(base if base and base not in _NOT_BASIC else "?")
    return "".join(out)


# Languages CEA-608 can show completely, and scripts it cannot show at all.
FULL = {"en", "es", "fr", "de", "pt", "it", "nl", "da", "sv", "no", "fi", "ca", "id", "ms", "tl", "sw"}
NOT_LATIN = {"ar", "bn", "bg", "zh", "el", "he", "hi", "ja", "ko", "fa", "ru", "sr", "th", "uk", "ur"}


def can_carry(lang: str) -> bool:
    """False for languages written in a script CEA-608 has no characters for."""
    return lang not in NOT_LATIN


def parity(b: int) -> int:
    """Apply odd parity to a 7-bit value."""
    b &= 0x7F
    return b | (0x80 if bin(b).count("1") % 2 == 0 else 0)


def layout_cue(cue: Cue, raw: bool = False) -> List[str]:
    """Return the rows of a cue, limited to 608 dimensions.

    ``raw`` keeps every character (for CEA-708, which can carry any script)."""
    rows: List[str] = []
    for ln in cue.lines:
        ln = " ".join(ln.split())
        if raw and len(ln) > MAX_COLS and " " not in ln:
            rows.extend(ln[i:i + MAX_COLS] for i in range(0, len(ln), MAX_COLS))
            continue
        if not raw:
            ln = normalize_text(ln)
        if len(ln) <= MAX_COLS:
            rows.append(ln)
        else:
            rows.extend(wrap_words(ln.split(), MAX_COLS))
    return rows[:MAX_ROWS]


def _text_units(text: str) -> List[List[Pair]]:
    """Encode one row of text as a list of units (a unit is never split)."""
    units: List[List[Pair]] = []
    pending: List[int] = []

    def flush():
        if pending:
            units.append([(pending[0], 0x00)])
            pending.clear()

    for ch in text:
        if ch in _SPECIAL:
            flush()
            units.append([_SPECIAL[ch], _SPECIAL[ch]])
        elif ch in _EXTENDED:
            fb = _EXT_FALLBACK.get(ch, "?")
            pending.append(ord(fb))
            if len(pending) == 2:
                units.append([(pending[0], pending[1])])
                pending.clear()
            flush()
            units.append([_EXTENDED[ch], _EXTENDED[ch]])
        else:
            code = _BASIC_OVERRIDE.get(ch, ord(ch))
            pending.append(code)
            if len(pending) == 2:
                units.append([(pending[0], pending[1])])
                pending.clear()
    flush()
    return units


def _pac_units(row: int, col: int) -> List[List[Pair]]:
    b1, b2 = _PAC_ROW[row]
    indent = min(col // 4, 7)
    pac = (b1, b2 + 0x10 + indent * 2)
    units = [[pac, pac]]
    rest = col - indent * 4
    if rest:
        tab = (0x17, 0x20 + rest)
        units.append([tab, tab])
    return units


def cue_units(cue: Cue, position: str = "bottom", align: str = "center") -> List[List[Pair]]:
    """Everything needed to load one pop-on caption into non-displayed memory."""
    rows = layout_cue(cue)
    if not rows:
        return []
    units: List[List[Pair]] = [[RCL, RCL], [ENM, ENM]]
    position = cue.position or position
    first_row = 15 - len(rows) + 1 if position == "bottom" else 2
    for i, text in enumerate(rows):
        col = (MAX_COLS - len(text)) // 2 if align == "center" else 0
        units.extend(_pac_units(first_row + i, col))
        units.extend(_text_units(text))
    return units


def to_field2(slots: Dict[int, Pair]) -> Dict[int, Pair]:
    """Re-address a channel-1 schedule for field 2, which makes it CC3 (the second language).

    Only the miscellaneous control codes differ: 0x14 becomes 0x15 in field 2.
    """
    return {k: ((0x15, b) if a == 0x14 and 0x20 <= b <= 0x2F else (a, b)) for k, (a, b) in slots.items()}


def rollup_rows(mode: str) -> int:
    """Number of rows for a roll-up mode name, or 0 for pop-on."""
    return {"rollup2": 2, "rollup3": 3, "rollup4": 4}.get(mode, 0)


def rollup_lines(cues: List[Cue]) -> List[Tuple[float, str, bool]]:
    """Roll-up text as (time, row text, clear screen afterwards).

    Each row of a caption scrolls in on its own; the rows of one caption share
    its time evenly.  The screen is cleared when nothing follows for a while.
    """
    out: List[Tuple[float, str, bool]] = []
    cues = sorted(cues, key=lambda c: c.start)
    for i, cue in enumerate(cues):
        rows = layout_cue(cue)
        if not rows:
            continue
        step = cue.duration / len(rows)
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        for k, text in enumerate(rows):
            clear = k == len(rows) - 1 and (nxt is None or nxt - cue.end > 2.0)
            out.append((cue.start + k * step, text, clear))
    return out


def _schedule_rollup(cues: List[Cue], position: str, rows: int) -> Dict[int, Pair]:
    slots: Dict[int, Pair] = {}

    def place(at: int, unit: List[Pair]) -> int:
        while any((at + k) in slots for k in range(len(unit))):
            at += 1
        for k, p in enumerate(unit):
            slots[at + k] = p
        return at + len(unit)

    base_row = 15 if position == "bottom" else rows      # top: the window ends on row `rows`
    cursor = 0
    for t, text, clear in rollup_lines(cues):
        at = max(cursor, int(Fraction(t).limit_denominator(100000) / SLOT))
        units = [[RU[rows], RU[rows]], [CR, CR]] + _pac_units(base_row, 0) + _text_units(text)
        for u in units:
            at = place(at, u)
        cursor = at
        if clear:
            end = max((c.end for c in cues if c.start <= t + 1e-6), default=t)
            place(max(cursor, int(Fraction(end).limit_denominator(100000) / SLOT)), [EDM, EDM])
    return slots


def schedule(cues: List[Cue], position: str = "bottom", align: str = "center",
             mode: str = "popon") -> Dict[int, Pair]:
    """Build the field-1 schedule: slot index -> byte pair (without parity).

    Pop-on captions are loaded ahead of time so they appear at the cue start;
    roll-up text is sent from the cue start and scrolls as it arrives.
    """
    if rollup_rows(mode):
        return _schedule_rollup(cues, position, rollup_rows(mode))
    slots: Dict[int, Pair] = {}

    def free(at: int, n: int) -> bool:
        return all((at + k) not in slots for k in range(n))

    def place(at: int, unit: List[Pair]) -> int:
        while not free(at, len(unit)):
            at += 1
        for k, p in enumerate(unit):
            slots[at + k] = p
        return at + len(unit)

    cues = sorted(cues, key=lambda c: c.start)
    floor = 0                      # first slot the next caption may load in
    for i, cue in enumerate(cues):
        units = cue_units(cue, position, align)
        if not units:
            continue
        need = sum(len(u) for u in units)
        start_slot = int(Fraction(cue.start).limit_denominator(100000) / SLOT)
        end_slot = int(Fraction(cue.end).limit_denominator(100000) / SLOT)
        cursor = max(floor, start_slot - need)
        for u in units:
            cursor = place(cursor, u)
        eoc_at = max(cursor, start_slot)
        cursor = place(eoc_at, [EOC, EOC])
        floor = cursor
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        # erase at the end unless the next caption replaces this one directly
        if nxt is None or nxt - cue.end > 0.12:
            place(max(end_slot, cursor), [EDM, EDM])
    return slots


def _channel2(unit: List[Pair]) -> List[Pair]:
    """The same codes addressed to channel 2 (CC2): control codes move up by 8."""
    return [((a + 8, b) if 0x10 <= a <= 0x17 else (a, b)) for a, b in unit]


def schedule_two(first: List[Cue], second: List[Cue], position: str = "bottom", align: str = "center",
                 mode: str = "popon") -> Dict[int, Pair]:
    """One field-1 schedule carrying two languages: ``first`` on CC1 and ``second`` on CC2.

    Both share the same two bytes a frame. Text belongs to whichever channel spoke last, so each
    caption is sent as one unbroken block that starts with its own channel's control code."""
    slots: Dict[int, Pair] = {}
    rows = rollup_rows(mode)

    def slot_of(t: float) -> int:
        return int(Fraction(t).limit_denominator(100000) / SLOT)

    def place(at: int, pairs: List[Pair]) -> int:
        while any((at + k) in slots for k in range(len(pairs))):
            at += 1
        for k, p in enumerate(pairs):
            slots[at + k] = p
        return at + len(pairs)

    def flat(units: List[List[Pair]], ch: int) -> List[Pair]:
        return [p for u in units for p in (_channel2(u) if ch else u)]

    tracks = [sorted(first, key=lambda c: c.start), sorted(second, key=lambda c: c.start)]
    if rows:
        base_row = 15 if position == "bottom" else rows
        lines = sorted(((t, ch, text, clear) for ch in (0, 1) for t, text, clear in rollup_lines(tracks[ch])),
                       key=lambda x: (x[0], x[1]))
        cursor = [0, 0]
        for t, ch, text, clear in lines:
            block = flat([[RU[rows], RU[rows]], [CR, CR]] + _pac_units(base_row, 0) + _text_units(text), ch)
            cursor[ch] = place(max(cursor[ch], slot_of(t)), block)
            if clear:
                end = max((c.end for c in tracks[ch] if c.start <= t + 1e-6), default=t)
                place(max(cursor[ch], slot_of(end)), flat([[EDM, EDM]], ch))
        return slots

    jobs = sorted(((c.start, ch, i) for ch in (0, 1) for i, c in enumerate(tracks[ch])))
    floor = [0, 0]                 # first slot each channel may load its next caption in
    for _, ch, i in jobs:
        cue = tracks[ch][i]
        units = cue_units(cue, position, align)
        if not units:
            continue
        block = flat(units, ch)
        start_slot, end_slot = slot_of(cue.start), slot_of(cue.end)
        # load in the latest free stretch that still ends before the caption is due, so the two
        # languages queue up ahead of time instead of one making the other late
        at = start_slot - len(block)
        while at >= floor[ch] and any((at + k) in slots for k in range(len(block))):
            at -= 1
        cursor = place(at if at >= floor[ch] else floor[ch], block)
        cursor = place(max(cursor, start_slot), flat([[EOC, EOC]], ch))
        floor[ch] = cursor
        nxt = tracks[ch][i + 1].start if i + 1 < len(tracks[ch]) else None
        if nxt is None or nxt - cue.end > 0.12:
            place(max(end_slot, cursor), flat([[EDM, EDM]], ch))
    return slots


# ---------------------------------------------------------------- SCC

def _df_timecode(slot: int) -> str:
    """29.97 drop-frame timecode for a 608 slot index."""
    d, m = divmod(slot, 17982)
    if m < 2:
        frames = slot + 18 * d
    else:
        frames = slot + 18 * d + 2 * ((m - 2) // 1798)
    ff = frames % 30
    ss = frames // 30 % 60
    mm = frames // 1800 % 60
    hh = frames // 108000
    return f"{hh:02d}:{mm:02d}:{ss:02d};{ff:02d}"


def to_scc(cues: List[Cue], position: str = "bottom", align: str = "center",
           hour_offset: int = 0, mode: str = "popon", second: List[Cue] = None) -> str:
    """``second`` adds a second language on CC2 (an SCC file holds one field, so not CC3)."""
    slots = schedule_two(cues, second, position, align, mode) if second else schedule(cues, position, align, mode)
    out = ["Scenarist_SCC V1.0", ""]
    keys = sorted(slots)
    i = 0
    offset = hour_offset * 107892       # drop-frame frames per hour
    while i < len(keys):
        j = i
        while j + 1 < len(keys) and keys[j + 1] == keys[j] + 1:
            j += 1
        words = " ".join(
            f"{parity(slots[k][0]):02x}{parity(slots[k][1]):02x}" for k in keys[i:j + 1]
        )
        out.append(f"{_df_timecode(keys[i] + offset)}\t{words}")
        out.append("")
        i = j + 1
    return "\r\n".join(out)
