"""Sidecar caption file writers."""
from __future__ import annotations

import datetime
import html
import uuid
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable, Dict, List, Optional

from . import cea608, cea708
from .cues import Cue


@dataclass
class ExportContext:
    fps: Fraction = Fraction(30000, 1001)
    frames: int = 0                 # video length in frames (0 = from cues)
    position: str = "bottom"        # bottom | top
    align: str = "center"           # center | left
    title: str = ""
    mode: str = "popon"             # popon | rollup2 | rollup3 (SCC and MCC only)
    second: Optional[List[Cue]] = None   # second language: CC3 and 708 service 2 (MCC only)
    second_lang: str = "es"


def _ts(t: float, sep: str = ",", hours: bool = True) -> str:
    ms = max(0, int(round(t * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    if hours:
        return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"
    return f"{h}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(cues: List[Cue], ctx: ExportContext) -> str:
    out = []
    for i, c in enumerate(cues, 1):
        out.append(f"{i}\n{_ts(c.start)} --> {_ts(c.end)}\n{c.text}\n")
    return "\n".join(out)


def to_vtt(cues: List[Cue], ctx: ExportContext) -> str:
    out = ["WEBVTT", ""]
    for i, c in enumerate(cues, 1):
        line = " line:10%" if (c.position or ctx.position) == "top" else ""
        out.append(f"{i}\n{_ts(c.start, '.')} --> {_ts(c.end, '.')}{line}\n{html.escape(c.text, quote=False)}\n")
    return "\n".join(out)


def to_sbv(cues: List[Cue], ctx: ExportContext) -> str:
    out = []
    for c in cues:
        out.append(f"{_ts(c.start, '.', False)},{_ts(c.end, '.', False)}\n{c.text}\n")
    return "\n".join(out)


def to_txt(cues: List[Cue], ctx: ExportContext) -> str:
    """Plain transcript, one paragraph per pause."""
    paras, cur, last_end = [], [], None
    for c in cues:
        if last_end is not None and c.start - last_end > 2.0 and cur:
            paras.append(" ".join(cur))
            cur = []
        cur.append(" ".join(c.text.split()))
        last_end = c.end
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras) + "\n"


def to_ttml(cues: List[Cue], ctx: ExportContext) -> str:
    top, bottom = "10% 10%", "10% 80%"
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling" xml:lang="en">',
        "  <head>",
        "    <styling>",
        '      <style xml:id="s1" tts:fontFamily="monospaceSansSerif" tts:fontSize="100%" '
        'tts:color="white" tts:backgroundColor="black" tts:textAlign="center"/>',
        "    </styling>",
        "    <layout>",
        f'      <region xml:id="r1" tts:origin="{bottom}" tts:extent="80% 10%" '
        'tts:displayAlign="after" tts:textAlign="center"/>',
        f'      <region xml:id="r2" tts:origin="{top}" tts:extent="80% 10%" '
        'tts:displayAlign="before" tts:textAlign="center"/>',
        "    </layout>",
        "  </head>",
        "  <body>",
        "    <div>",
    ]
    for c in cues:
        body = "<br/>".join(html.escape(l, quote=False) for l in c.lines)
        region = "r2" if (c.position or ctx.position) == "top" else "r1"
        out.append(f'      <p begin="{_ts(c.start, ".")}" end="{_ts(c.end, ".")}" '
                   f'region="{region}" style="s1">{body}</p>')
    out += ["    </div>", "  </body>", "</tt>", ""]
    return "\n".join(out)


@dataclass
class AssStyle:
    font: str = "Arial"
    size: int = 54               # at 1080p
    primary: str = "#FFFFFF"
    outline_colour: str = "#000000"
    outline: float = 2.5
    shadow: float = 0.0
    box: bool = False            # opaque background box
    bold: bool = False
    margin_v: int = 60
    position: str = "bottom"


def _ass_colour(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _ass_ts(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def to_ass(cues: List[Cue], ctx: ExportContext, style: AssStyle | None = None,
           second: Optional[List[Cue]] = None) -> str:
    """``second`` adds a second language, shown together with the first and a little smaller."""
    st = style or AssStyle(position=ctx.position)
    align = 8 if st.position == "top" else 2
    border = 3 if st.box else 1
    back = _ass_colour("#000000", 0x40) if st.box else _ass_colour("#000000", 0x80)
    outline_col = _ass_colour("#000000", 0x40) if st.box else _ass_colour(st.outline_colour)
    out = [
        "[Script Info]",
        f"Title: {ctx.title or 'Captions'}",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{st.font},{st.size},{_ass_colour(st.primary)},&H000000FF,{outline_col},{back},"
        f"{-1 if st.bold else 0},0,0,0,100,100,0,0,{border},{st.outline},{st.shadow},{align},"
        f"80,80,{st.margin_v},1",
        f"Style: Second,{st.font},{int(st.size * 0.86)},{_ass_colour('#FFE680')},&H000000FF,{outline_col},{back},"
        f"{-1 if st.bold else 0},0,0,0,100,100,0,0,{border},{st.outline},{st.shadow},{align},"
        f"80,80,{st.margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for c in cues:
        text = "\\N".join(l.replace("{", "(").replace("}", ")") for l in c.lines)
        if c.position and c.position != st.position:
            text = ("{\\an8}" if c.position == "top" else "{\\an2}") + text
        out.append(f"Dialogue: 0,{_ass_ts(c.start)},{_ass_ts(c.end)},Default,,0,0,0,,{text}")
    for c in second or []:               # listed after the first language, so it is stacked beside it
        text = "\\N".join(l.replace("{", "(").replace("}", ")") for l in c.lines)
        if c.position and c.position != st.position:
            text = ("{\\an8}" if c.position == "top" else "{\\an2}") + text
        out.append(f"Dialogue: 0,{_ass_ts(c.start)},{_ass_ts(c.end)},Second,,0,0,0,,{text}")
    return "\n".join(out) + "\n"


def to_scc(cues: List[Cue], ctx: ExportContext) -> str:
    return cea608.to_scc(cues, ctx.position, ctx.align, mode=ctx.mode)


# ---------------------------------------------------------------- MCC

_MCC_HEADER = """File Format=MacCaption_MCC V1.0

///////////////////////////////////////////////////////////////////////////////////
// Computer Prompting and Captioning Company
// Ancillary Data Packet Transfer File
//
// Permission to generate this format is granted provided that
//   1. This ANC Transfer file format is used on an as-is basis and no warranty is given, and
//   2. This entire descriptive information text is included in a generated .mcc file.
//
// General file format:
//   HH:MM:SS:FF(tab)[Hexadecimal ANC data in groups of 2 characters]
//     Hexadecimal data starts with the Ancillary Data Packet DID (Data ID defined in S291M)
//       and concludes with the Check Sum following the User Data Words.
//     Each time code line must contain at most one complete ancillary data packet.
//     To transfer additional ANC Data successive lines may contain identical time code.
//     Time Code Rate=[24, 25, 30, 30DF, 50, 60]
//
//   ANC data bytes may be represented by one ASCII character according to the following schema:
//     G  FAh 00h 00h
//     H  2 x (FAh 00h 00h)
//     I  3 x (FAh 00h 00h)
//     J  4 x (FAh 00h 00h)
//     K  5 x (FAh 00h 00h)
//     L  6 x (FAh 00h 00h)
//     M  7 x (FAh 00h 00h)
//     N  8 x (FAh 00h 00h)
//     O  9 x (FAh 00h 00h)
//     P  FBh 80h 80h
//     Q  FCh 80h 80h
//     R  FDh 80h 80h
//     S  96h 69h
//     T  61h 01h
//     U  E1h 00h 00h 00h
//     Z  00h
//
///////////////////////////////////////////////////////////////////////////////////
"""

# (fps, CDP frame-rate code, MCC rate label, timecode base, drop-frame)
_MCC_RATES = [
    (Fraction(24000, 1001), 1, "24", 24, False),
    (Fraction(24), 2, "24", 24, False),
    (Fraction(25), 3, "25", 25, False),
    (Fraction(30000, 1001), 4, "30DF", 30, True),
    (Fraction(30), 5, "30", 30, False),
    (Fraction(50), 6, "50", 50, False),
    (Fraction(60000, 1001), 7, "60DF", 60, True),
    (Fraction(60), 8, "60", 60, False),
]


def _mcc_compress(data: bytes) -> str:
    out = []
    i, n = 0, len(data)
    while i < n:
        if data[i:i + 3] == b"\xFA\x00\x00":
            run = 1
            while run < 9 and data[i + run * 3:i + run * 3 + 3] == b"\xFA\x00\x00":
                run += 1
            out.append("GHIJKLMNO"[run - 1])
            i += run * 3
        elif data[i:i + 3] == b"\xFB\x80\x80":
            out.append("P"); i += 3
        elif data[i:i + 3] == b"\xFC\x80\x80":
            out.append("Q"); i += 3
        elif data[i:i + 3] == b"\xFD\x80\x80":
            out.append("R"); i += 3
        elif data[i:i + 2] == b"\x96\x69":
            out.append("S"); i += 2
        elif data[i:i + 2] == b"\x61\x01":
            out.append("T"); i += 2
        elif data[i] == 0:
            out.append("Z"); i += 1
        else:
            out.append(f"{data[i]:02X}"); i += 1
    return "".join(out)


def _timecode(frame: int, base: int, drop: bool) -> str:
    if drop:
        per_min = 2 * (base // 30)                 # frames dropped per minute
        per_10min = base * 600 - per_min * 9
        d, m = divmod(frame, per_10min)
        frame += per_min * 9 * d
        if m >= per_min:
            frame += per_min * ((m - per_min) // (base * 60 - per_min))
    ff = frame % base
    ss = frame // base % 60
    mm = frame // (base * 60) % 60
    hh = frame // (base * 3600)
    return f"{hh:02d}:{mm:02d}:{ss:02d}{';' if drop else ':'}{ff:02d}"


def to_mcc(cues: List[Cue], ctx: ExportContext) -> str:
    """MacCaption file carrying CEA-708 CDPs (with 608 compatibility bytes)."""
    rate = min(_MCC_RATES, key=lambda r: abs(r[0] - ctx.fps))
    fps, code, label, base, drop = rate
    builder = cea708.CcDataBuilder(cues, fps, ctx.position, ctx.align, with_708=True, mode=ctx.mode,
                                   second=ctx.second, second_lang=ctx.second_lang)
    last = max((c.end for c in list(cues) + list(ctx.second or [])), default=0.0)
    frames = max(ctx.frames, int(last * fps) + int(fps) + 1)
    now = datetime.datetime.now()
    lines = [
        _MCC_HEADER.replace("V1.0", "V2.0") if drop and base == 60 else _MCC_HEADER,
        f"UUID={str(uuid.uuid4()).upper()}",
        "Creation Program=SI Caption Studio",
        f"Creation Date={now.strftime('%A, %B %d, %Y')}",
        f"Creation Time={now.strftime('%H:%M:%S')}",
        f"Time Code Rate={label}",
        "",
    ]
    for i in range(frames):
        cc = builder.frame(i)
        seq = i & 0xFFFF
        cdp = bytearray([0x96, 0x69, 0, (code << 4) | 0x0F, 0x43, seq >> 8, seq & 0xFF,
                         0x72, 0xE0 | (len(cc) // 3)])
        cdp += cc
        cdp += bytes([0x74, seq >> 8, seq & 0xFF, 0])
        cdp[2] = len(cdp)
        cdp[-1] = (256 - sum(cdp) % 256) % 256
        anc = bytearray([0x61, 0x01, len(cdp)]) + cdp
        anc.append(sum(anc) & 0xFF)
        lines.append(f"{_timecode(i, base, drop)}\t{_mcc_compress(bytes(anc))}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- registry

@dataclass
class Format:
    key: str
    label: str
    ext: str
    writer: Callable[[List[Cue], ExportContext], str]
    note: str = ""
    encoding: str = "utf-8"


FORMATS: Dict[str, Format] = {f.key: f for f in [
    Format("srt", "SubRip", ".srt", to_srt, "Universal subtitle file"),
    Format("vtt", "WebVTT", ".vtt", to_vtt, "HTML5 video, web players"),
    Format("scc", "Scenarist SCC", ".scc", to_scc, "CEA-608 broadcast captions", "ascii"),
    Format("mcc", "MacCaption MCC", ".mcc", to_mcc, "CEA-708 with 608 compatibility", "ascii"),
    Format("ttml", "TTML / DFXP", ".ttml", to_ttml, "Streaming services, IMSC"),
    Format("ass", "Advanced SubStation", ".ass", to_ass, "Styled subtitles"),
    Format("sbv", "YouTube SBV", ".sbv", to_sbv, "YouTube caption upload"),
    Format("txt", "Transcript", ".txt", to_txt, "Plain text, no timing"),
]}


def export(cues: List[Cue], key: str, path: str, ctx: ExportContext) -> None:
    fmt = FORMATS[key]
    text = fmt.writer(cues, ctx)
    with open(path, "w", encoding=fmt.encoding, errors="replace", newline="") as fh:
        fh.write(text if fmt.key == "scc" else text.replace("\r\n", "\n").replace("\n", "\r\n"))
