"""Project files (.sicap): the media path, the transcript, the edited captions
and the formatting choices, so a job can be reopened later.  Also the autosave
copy used to recover work after a crash."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List

from . import __version__, downloader
from .cues import Cue

EXT = ".sicap"
FILTER = "SI Caption Studio project (*.sicap)"


@dataclass
class Project:
    media: str = ""
    raw: List[Cue] = field(default_factory=list)       # transcript as Whisper gave it
    raw_words: bool = False                            # raw holds one word per cue
    cues: List[Cue] = field(default_factory=list)      # the edited captions
    options: Dict[str, object] = field(default_factory=dict)
    name: str = ""                                     # output file name


def _pack(cues: List[Cue]) -> list:
    return [[round(c.start, 3), round(c.end, 3), c.text]
            + ([c.position, c.text2] if c.text2 else [c.position] if c.position else [])
            for c in cues]


def _unpack(rows) -> List[Cue]:
    out = []
    for r in rows or []:
        try:
            out.append(Cue(float(r[0]), float(r[1]), str(r[2]), str(r[3]) if len(r) > 3 else "",
                           str(r[4]) if len(r) > 4 else ""))
        except (IndexError, TypeError, ValueError):
            continue
    return out


def save(proj: Project, path: str) -> None:
    data = {
        "app": "SI Caption Studio", "version": __version__, "format": 1,
        "media": proj.media, "name": proj.name, "options": proj.options,
        "raw_words": proj.raw_words, "raw": _pack(proj.raw), "cues": _pack(proj.cues),
    }
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)                              # never leave a half-written project


def load(path: str) -> Project:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "cues" not in data:
        raise ValueError("This is not a SI Caption Studio project.")
    media = data.get("media") or ""
    if media and not os.path.isfile(media):            # moved together with the project?
        beside = os.path.join(os.path.dirname(os.path.abspath(path)), os.path.basename(media))
        if os.path.isfile(beside):
            media = beside
    return Project(media=media, raw=_unpack(data.get("raw")), raw_words=bool(data.get("raw_words")),
                   cues=_unpack(data.get("cues")), options=dict(data.get("options") or {}),
                   name=str(data.get("name") or ""))


def options_from_spec(spec) -> Dict[str, object]:
    r = spec.reflow
    return {"max_chars": r.max_chars, "max_lines": r.max_lines, "min_dur": r.min_duration,
            "max_dur": r.max_duration, "upper": r.uppercase, "strip_music": r.strip_music,
            "position": spec.position, "mode": spec.mode, "second_lang": spec.second_lang}


# ---------------------------------------------------------------- autosave

def autosave_path() -> str:
    return os.path.join(downloader.data_dir(), "autosave" + EXT)


def clear_autosave() -> None:
    try:
        os.remove(autosave_path())
    except OSError:
        pass
