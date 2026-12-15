"""CEA-708 (DTVCC) caption encoder and per-frame cc_data assembly.

Each video frame carries a ``cc_data`` block made of 3-byte constructs: the
CEA-608 compatibility bytes first, then DTVCC channel packet bytes.  The same
block is used for H.264/HEVC SEI (ATSC A/53) and for MCC caption files.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from . import cea608
from .cues import Cue

# cc_count and number of 608 constructs per frame, by frame rate (CEA-708-E)
_RATE_TABLE = [
    (Fraction(24000, 1001), 25, 3), (Fraction(24), 25, 3),
    (Fraction(25), 24, 2),
    (Fraction(30000, 1001), 20, 2), (Fraction(30), 20, 2),
    (Fraction(50), 12, 1),
    (Fraction(60000, 1001), 10, 1), (Fraction(60), 10, 1),
]


def rate_params(fps: Fraction) -> Tuple[int, int]:
    """Return (cc_count, 608 constructs per frame) for the nearest rate."""
    best = min(_RATE_TABLE, key=lambda r: abs(r[0] - fps))
    return best[1], best[2]


# ---------------------------------------------------------------- DTVCC

def _encode_text(text: str) -> bytes:
    out = bytearray()
    for ch in cea608.normalize_text(text):
        o = ord(ch)
        if ch == "♪":
            out.append(0x7F)
        elif 0x20 <= o <= 0x7E or 0xA0 <= o <= 0xFF:
            out.append(o)                     # G0 / G1 (Latin-1)
        else:
            fb = {"™": "TM", "█": "#"}.get(ch) or cea608._EXT_FALLBACK.get(ch, "?")
            out += fb.encode("ascii", "replace")
    return bytes(out)


_PLAIN = {"’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "…": "...", "–": "-", "—": "-", "―": "-",
          "\t": " ", "♫": "♪", "\u3000": " "}


def _encode_wide(text: str) -> bytes:
    """Text in any script: Latin-1 directly, everything else as 16-bit characters (P16)."""
    out = bytearray()
    for ch in "".join(_PLAIN.get(c, c) for c in text):
        o = ord(ch)
        if ch == "♪":
            out.append(0x7F)
        elif 0x20 <= o <= 0x7E or 0xA0 <= o <= 0xFF:
            out.append(o)
        elif 0x100 <= o <= 0xFFFF:
            out += bytes([0x18, o >> 8, o & 0xFF])
        else:
            out.append(0x3F)
    return bytes(out)


def _service_blocks(data: bytes, service: int = 1) -> bytes:
    out = bytearray()
    for i in range(0, len(data), 31):
        chunk = data[i:i + 31]
        out.append((service << 5) | len(chunk))
        out += chunk
    return bytes(out)


def _define_window(win: int, rows: int, cols: int, position: str, visible: bool = False) -> bytes:
    if position == "bottom":
        anchor_v, anchor_pt = 70, 7           # bottom centre
    else:
        anchor_v, anchor_pt = 4, 1            # top centre
    return bytes([
        0x98 + win,
        0x38 if visible else 0x18,            # visible?, row lock, column lock, priority 0
        anchor_v & 0x7F,                      # absolute positioning
        105,                                  # horizontal centre of the 210-cell grid
        (anchor_pt << 4) | ((rows - 1) & 0x0F),
        (cols - 1) & 0x3F,
        (2 << 3) | 1,                         # window style 2 (transparent pop-up), pen style 1
    ])


class DtvccEncoder:
    """Turns cues into timed DTVCC service-1 command blocks (pop-on style)."""

    def __init__(self, position: str = "bottom", align: str = "center", mode: str = "popon",
                 wide: bool = False):
        self.position = position
        self.align = align
        self.mode = mode
        self.wide = wide                 # a language CEA-608 cannot show: keep every character
        self.text = _encode_wide if wide else _encode_text

    def _rollup_events(self, cues: List[Cue], rows: int) -> List[Tuple[float, bytes]]:
        """One visible window; a carriage return scrolls it for every new row."""
        ev: List[Tuple[float, bytes]] = []
        fresh = True
        ordered = sorted(cues, key=lambda c: c.start)
        lines = cea608.rollup_lines(ordered)
        if self.wide:                                   # the same timing, with the untouched rows
            lines, k = [], 0
            for i, cue in enumerate(ordered):
                rows_ = cea608.layout_cue(cue, raw=True)
                nxt = ordered[i + 1].start if i + 1 < len(ordered) else None
                for k, text in enumerate(rows_):
                    lines.append((cue.start + k * cue.duration / len(rows_), text,
                                  k == len(rows_) - 1 and (nxt is None or nxt - cue.end > 2.0)))
        for t, text, clear in lines:
            data = bytearray()
            if fresh:                                   # (re)create the window empty
                data += bytes([0x8C, 0x01]) + _define_window(0, rows, 32, self.position, visible=True)
                data += bytes([0x92, (rows - 1) & 0x0F, 0])
                fresh = False
            else:
                data.append(0x0D)                       # CR: roll up one row
            data += self.text(text)
            ev.append((t, bytes(data)))
            if clear:
                end = max((c.end for c in ordered if c.start <= t + 1e-6), default=t)
                ev.append((end, bytes([0x8C, 0x01])))   # DeleteWindows(0)
                fresh = True
        return ev

    def events(self, cues: List[Cue]) -> List[Tuple[float, bytes]]:
        """Return (earliest time, service data) in transmission order."""
        if cea608.rollup_rows(self.mode):
            return self._rollup_events(cues, cea608.rollup_rows(self.mode))
        ev: List[Tuple[float, bytes]] = []
        cues = sorted(cues, key=lambda c: c.start)
        for i, cue in enumerate(cues):
            rows = cea608.layout_cue(cue, raw=self.wide)
            if not rows:
                continue
            win, other = i % 2, 1 - (i % 2)
            width = max(len(r) for r in rows)
            load = bytearray(_define_window(win, len(rows), max(width, 1), cue.position or self.position))
            for r, text in enumerate(rows):
                col = (width - len(text)) // 2 if self.align == "center" else 0
                load += bytes([0x92, r & 0x0F, col & 0x3F])      # SetPenLocation
                load += self.text(text)
            ev.append((max(0.0, cue.start - 0.5), bytes(load)))
            # DeleteWindows(other) + DisplayWindows(this) at the cue start
            ev.append((cue.start, bytes([0x8C, 1 << other, 0x89, 1 << win])))
            nxt = cues[i + 1].start if i + 1 < len(cues) else None
            if nxt is None or nxt - cue.end > 0.12:
                ev.append((cue.end, bytes([0x8C, 1 << win])))
        return ev


def _packets(service_data: bytes, seq: int, service: int = 1) -> Tuple[List[bytes], int]:
    """Wrap service data in DTVCC channel packets (max 127 bytes payload)."""
    blocks = _service_blocks(service_data, service)
    packets = []
    i = 0
    while i < len(blocks):
        # never cut a service block in half: gather whole blocks up to 126 bytes
        j = i
        while j < len(blocks):
            size = 1 + (blocks[j] & 0x1F)
            if j + size - i > 126:
                break
            j += size
        payload = bytearray(blocks[i:j])
        if len(payload) % 2 == 0:
            payload.append(0x00)                # null block pads to odd length
        size_code = (len(payload) + 1) // 2
        packets.append(bytes([((seq & 3) << 6) | (size_code & 0x3F)]) + bytes(payload))
        seq = (seq + 1) & 3
        i = j
    return packets, seq


# ---------------------------------------------------------------- frames

class CcDataBuilder:
    """Generates the cc_data constructs for every video frame."""

    def __init__(self, cues: List[Cue], fps: Fraction, position: str = "bottom",
                 align: str = "center", with_708: bool = True, mode: str = "popon",
                 second: Optional[List[Cue]] = None, second_lang: str = "es"):
        """``second`` is a second language: it goes out as CC3 (608 field 2) and 708 service 2.

        A language in a script CEA-608 has no characters for gets no CC3, only 708 service 2."""
        self.fps = Fraction(fps)
        self.cc_count, self.n608 = rate_params(self.fps)
        self.slots: Dict[int, cea608.Pair] = cea608.schedule(cues, position, align, mode)
        self.slots2: Dict[int, cea608.Pair] = {}
        if second and cea608.can_carry(second_lang):
            self.slots2 = cea608.to_field2(cea608.schedule(second, position, align, mode))
        self.waiting2: List[int] = []     # field-2 slots still to send
        # DTVCC queue: (earliest time in seconds, channel packet)
        self.queue: List[Tuple[Fraction, bytes]] = []
        if with_708:
            enc = DtvccEncoder(position, align, mode)
            events = [(t, data, 1) for t, data in enc.events(cues)]
            if second:
                enc2 = DtvccEncoder(position, align, mode, wide=second_lang not in cea608.FULL)
                events += [(t, data, 2) for t, data in enc2.events(second)]
                events.sort(key=lambda e: e[0])          # stable: each service keeps its own order
            seq = 0
            for t, data, service in events:
                pkts, seq = _packets(data, seq, service)
                when = Fraction(t).limit_denominator(100000)
                for p in pkts:
                    self.queue.append((when, p))
        self.qpos = 0
        self.next_slot = None       # first 608 slot not yet sent
        self.pending = b""          # rest of the packet being sent
        self.pending_start = False

    @staticmethod
    def _ceil(x: Fraction) -> int:
        return -((-x.numerator) // x.denominator)

    def frame(self, index: int) -> bytes:
        """cc_data for frame ``index`` of a constant frame rate video."""
        return self.span(index / self.fps, (index + 1) / self.fps)

    def span(self, start: Fraction, end: Fraction) -> bytes:
        """cc_data constructs (3 bytes each) for a frame shown from ``start``
        to ``end`` (seconds).  Must be called in presentation order."""
        out = bytearray()
        target = max(0, self._ceil(start / cea608.SLOT))
        first = target if self.next_slot is None else min(self.next_slot, target)
        while first < target and first not in self.slots and first not in self.slots2:
            first += 1                             # skip idle time after a gap
        last = max(first, self._ceil(end / cea608.SLOT))
        last = min(last, first + 4)                # never flood a single frame
        self.next_slot = last                      # anything left carries over
        n = 0
        for slot in range(first, last):
            a, b = self.slots.get(slot, (0x00, 0x00))
            out += bytes([0xFC, cea608.parity(a), cea608.parity(b)])
            n += 1
            if self.slots2:
                self.waiting2.append(slot)
        # field 2 (CC3): one pair for every field-1 slot, in the 608 places this frame rate has left,
        # and one extra construct when it would otherwise fall behind
        while self.waiting2 and (n < self.n608 or len(self.waiting2) > 1):
            a, b = self.slots2.get(self.waiting2.pop(0), (0x00, 0x00))
            out += bytes([0xFD, cea608.parity(a), cea608.parity(b)])
            n += 1
        while n < self.n608:                       # field-2 nulls fill the rest
            out += bytes([0xFD, 0x80, 0x80])
            n += 1
        room = max(0, self.cc_count - n)
        while room > 0:
            if not self.pending:
                if self.qpos < len(self.queue) and self.queue[self.qpos][0] < end:
                    self.pending = self.queue[self.qpos][1]
                    self.pending_start = True
                    self.qpos += 1
                else:
                    break
            a = self.pending[0]
            b = self.pending[1] if len(self.pending) > 1 else 0x00
            out += bytes([0xFF if self.pending_start else 0xFE, a, b])
            self.pending = self.pending[2:]
            self.pending_start = False
            room -= 1
        out += b"\xFA\x00\x00" * room              # padding
        return bytes(out)
