"""Translate captions into other languages on this computer (no internet service).

Uses Meta's M2M-100 (MIT licence) or Google's MADLAD-400 (Apache 2.0) through CTranslate2. The model is not part of the
program; it is downloaded once into the app's data folder, like the Whisper models.

Captions are translated a sentence at a time, not a caption at a time: a sentence that runs
over several captions is joined, translated, and shared out again over the same captions
in proportion to the original text, so timing is kept.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional

from . import downloader, engine
from .cues import SPEAKER, Cue, _balance, _is_music, wrap_words
from .engine import Progress


@dataclass
class TranslationModel:
    key: str
    label: str
    note: str
    repo: str
    revision: str
    files: Dict[str, str]         # file name -> sha256 ('' = small file, not checked)
    size: int                     # bytes, for display
    kind: str = "m2m"             # "m2m" or "madlad": how the languages are given to the model


MODELS: List[TranslationModel] = [           # best first
    TranslationModel(
        "madlad400_3b", "Best (2.8 GB)", "Most accurate; recommended. About 2.8 GB to download.",
        "Nextcloud-AI/madlad400-3b-mt-ct2-int8", "aa32bbdeba7880eff2096ec044cb155a340a9400",
        {"model.bin": "77b9fd9ab97c1259d07089b5f854393dad81bc5fb5647d3f9a5d101c94f40daa",
         "spiece.model": "ef11ac9a22c7503492f56d48dce53be20e339b63605983e9f27d2cd0e0f3922c",
         "shared_vocabulary.json": "", "config.json": ""}, 2_960_000_000, "madlad"),
    TranslationModel(
        "m2m100_1.2B", "Good (1.2 GB)", "A smaller download; makes more mistakes.",
        "jncraton/m2m100_1.2B-ct2-int8", "e50078df6be13a88592b70ea42f4d74c2082e448",
        {"model.bin": "c97df052a558895317312470e1ff7cb8eae5416f7ae16214a2983c6853dd3ce5",
         "sentencepiece.bpe.model": "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a",
         "shared_vocabulary.json": "", "config.json": ""}, 1_255_000_000),
    TranslationModel(
        "m2m100_418M", "Basic (470 MB)", "Smallest and fastest; drops or changes words more often.",
        "jncraton/m2m100_418M-ct2-int8", "7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0",
        {"model.bin": "d6703dd9f920ff896e45c3d97b490761bed5944937b90bbe6a7245f5652542d4",
         "sentencepiece.bpe.model": "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a",
         "shared_vocabulary.json": "", "config.json": ""}, 496_000_000),
]

# name, M2M-100 code (a useful subset of the 100 languages the model knows)
LANGUAGES = [
    ("Arabic", "ar"), ("Bengali", "bn"), ("Bulgarian", "bg"), ("Catalan", "ca"), ("Chinese", "zh"),
    ("Croatian", "hr"), ("Czech", "cs"), ("Danish", "da"), ("Dutch", "nl"), ("English", "en"),
    ("Estonian", "et"), ("Finnish", "fi"), ("French", "fr"), ("German", "de"), ("Greek", "el"),
    ("Hebrew", "he"), ("Hindi", "hi"), ("Hungarian", "hu"), ("Indonesian", "id"), ("Italian", "it"),
    ("Japanese", "ja"), ("Korean", "ko"), ("Latvian", "lv"), ("Lithuanian", "lt"), ("Malay", "ms"),
    ("Norwegian", "no"), ("Persian", "fa"), ("Polish", "pl"), ("Portuguese", "pt"), ("Romanian", "ro"),
    ("Russian", "ru"), ("Serbian", "sr"), ("Slovak", "sk"), ("Slovenian", "sl"), ("Spanish", "es"),
    ("Swahili", "sw"), ("Swedish", "sv"), ("Tagalog", "tl"), ("Thai", "th"), ("Turkish", "tr"),
    ("Ukrainian", "uk"), ("Urdu", "ur"), ("Vietnamese", "vi"),
]
CODES = {code for _, code in LANGUAGES}
_NO_SPACES = {"zh", "ja", "th"}                 # written without spaces between words
_cache: Dict[str, object] = {}


def language_name(code: str) -> str:
    return next((n for n, c in LANGUAGES if c == code), code)


def models_dir() -> str:
    return os.path.join(downloader.data_dir(), "translate")


def model_dir(model: TranslationModel) -> str:
    return os.path.join(models_dir(), model.key)


def installed(model: TranslationModel) -> bool:
    return all(os.path.isfile(os.path.join(model_dir(model), f)) for f in model.files)


def best_installed() -> Optional[TranslationModel]:
    return next((m for m in MODELS if installed(m)), None)


def _tokens(model: TranslationModel, sp, text: str, src: str, tgt: str):
    """(source tokens, target prefix) in the form each model family expects."""
    if model.kind == "madlad":                  # the language tag has to go through the tokenizer
        tag = f"<2{'fil' if tgt == 'tl' else tgt}> "
        return sp.encode(tag + text, out_type=str)[:202] + ["</s>"], None
    pieces = sp.encode(text, out_type=str)[:200]
    return [f"__{src}__"] + pieces + ["</s>"], [f"__{tgt}__"]


def by_key(key: str) -> Optional[TranslationModel]:
    return next((m for m in MODELS if m.key == key), None)


def download_model(job: engine.Job, model: TranslationModel, progress: Progress) -> None:
    for name, sha in model.files.items():
        dest = os.path.join(model_dir(model), name)
        if os.path.isfile(dest):
            continue
        url = f"https://huggingface.co/{model.repo}/resolve/{model.revision}/{name}"
        downloader.download(job, url, dest, f"Downloading translation model, {name}", progress, sha)
    _cache.clear()


def available() -> str:
    """'' when the translation engine can be loaded, else why not."""
    try:
        import ctranslate2      # noqa: F401
        import sentencepiece    # noqa: F401
        return ""
    except Exception as e:      # missing or blocked DLL
        return f"The translation engine could not be loaded on this computer.\n\n{e}"


def _load(model: TranslationModel):
    if model.key in _cache:
        return _cache[model.key]
    problem = available()
    if problem:
        raise engine.EngineError(problem)
    if not installed(model):
        raise engine.EngineError("The translation model has not been downloaded yet.")
    import ctranslate2
    import sentencepiece
    folder = model_dir(model)
    sp = sentencepiece.SentencePieceProcessor(
        model_file=os.path.join(folder, next(f for f in model.files if f.endswith(".model"))))
    probe, prefix = _tokens(model, sp, "Hi", "en", "es")
    tr = None
    try:                                        # graphics card when its libraries are present
        if ctranslate2.get_cuda_device_count() > 0:
            tr = ctranslate2.Translator(folder, device="cuda", compute_type="int8_float16")
            tr.translate_batch([probe], target_prefix=[prefix] if prefix else None, max_decoding_length=8)
    except Exception:
        tr = None
    if tr is None:
        try:
            tr = ctranslate2.Translator(folder, device="cpu", compute_type="int8",
                                        inter_threads=1, intra_threads=max(1, min(8, (os.cpu_count() or 4) - 1)))
        except Exception as e:
            raise engine.EngineError(f"The translation model could not be opened.\n\n{e}")
    _cache.clear()
    _cache[model.key] = (tr, sp)
    return tr, sp


def translate_texts(job: engine.Job, model: TranslationModel, texts: List[str], src: str, tgt: str,
                    progress: Progress, label: str = "Translating") -> List[str]:
    """Translate whole sentences. Empty strings come back empty."""
    tr, sp = _load(model)
    out = [""] * len(texts)
    todo = [i for i, t in enumerate(texts) if t.strip()]
    todo.sort(key=lambda i: len(texts[i]))      # similar lengths together = faster batches
    for n in range(0, len(todo), 8):
        job.check()
        progress(label, n / max(1, len(todo)))
        idx = todo[n:n + 8]
        toks = [_tokens(model, sp, texts[i], src, tgt) for i in idx]
        prefix = [t[1] for t in toks] if toks[0][1] else None
        res = tr.translate_batch([t[0] for t in toks], target_prefix=prefix, beam_size=4,
                                 repetition_penalty=1.1, no_repeat_ngram_size=4,
                                 max_decoding_length=256)
        for i, r in zip(idx, res):
            out[i] = sp.decode(r.hypotheses[0][1 if prefix else 0:]).strip()
    progress(label, 1.0)
    return out


def _wrap(units: List[str], tgt: str, max_chars: int) -> str:
    if tgt in _NO_SPACES:
        text, width = "".join(units), max(4, max_chars // 2)       # full-width characters
        return "\n".join(text[i:i + width] for i in range(0, len(text), width))
    return "\n".join(_balance(wrap_words(units, max_chars), max_chars))


def translate_cues(job: engine.Job, model: TranslationModel, cues: List[Cue], src: str, tgt: str,
                   max_chars: int, progress: Progress, max_lines: int = 2) -> List[Cue]:
    """A translated copy of ``cues`` with the same timing.

    A caption whose translation needs more than ``max_lines`` lines is split in two or
    more, sharing its time."""
    if src == tgt:
        raise engine.EngineError("The captions are already in that language.")
    if src not in CODES or tgt not in CODES:
        raise engine.EngineError("That language is not supported by the translation model.")
    # sentences: runs of captions up to sentence-ending punctuation, a pause or a new speaker
    groups: List[List[int]] = []
    cur: List[int] = []
    for i, c in enumerate(cues):
        text = c.text.strip()
        if not text or _is_music(text):
            if cur:
                groups.append(cur)
                cur = []
            continue
        if cur and (SPEAKER.match(text) or c.start - cues[cur[-1]].end > 1.5):
            groups.append(cur)
            cur = []
        cur.append(i)
        if text[-1] in ".!?…。！？" or len(cur) >= 6 or sum(len(cues[j].text) for j in cur) > 320:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    marks, sources = [], []
    for g in groups:
        first = cues[g[0]].text.strip()
        m = SPEAKER.match(first)
        marks.append(m.group(0).strip() if m else "")
        parts = [first[m.end():] if m else first] + [cues[j].text.strip() for j in g[1:]]
        sources.append(" ".join(" ".join(p.split()) for p in parts))
    label = f"Translating to {language_name(tgt)}"
    results = translate_texts(job, model, sources, src, tgt, progress, label)

    def nlines(units: List[str]) -> int:
        return _wrap(units, tgt, max_chars).count(chr(10)) + 1 if units else 0

    def even_split(units: List[str], n: int) -> List[List[str]]:
        """n runs of units with about the same number of characters each."""
        total, parts, cur, done = sum(len(u) + 1 for u in units), [], [], 0
        for u in units:
            cur.append(u)
            done += len(u) + 1
            if len(parts) < n - 1 and done >= total * (len(parts) + 1) / n:
                parts.append(cur)
                cur = []
        if cur:
            parts.append(cur)
        return parts

    final: List[Cue] = []
    pieces: Dict[int, List[str]] = {}
    for g, mark, text in zip(groups, marks, results):
        units = list(text) if tgt in _NO_SPACES else text.split()
        if not units:
            for j in g:
                pieces[j] = cues[j].text.split()          # nothing came back: keep the original
            continue
        if mark:
            units = [mark + (" " if tgt in _NO_SPACES else "")] + units
        weights = [max(1, len(cues[j].text)) for j in g]
        total, used, acc, ps = sum(weights), 0, 0, []
        for k in range(len(g)):                           # share out in proportion to the original
            acc += weights[k]
            upto = len(units) if k == len(g) - 1 else max(used, round(len(units) * acc / total))
            ps.append(units[used:upto])
            used = upto
        for k in range(len(ps) - 1):                      # too full: pass words on to the next caption
            while len(ps[k]) > 1 and nlines(ps[k]) > max_lines:
                ps[k + 1].insert(0, ps[k].pop())
        for k in range(len(ps) - 1, 0, -1):               # ... or back to the one before
            while len(ps[k]) > 1 and nlines(ps[k]) > max_lines and nlines(ps[k - 1] + [ps[k][0]]) <= max_lines:
                ps[k - 1].append(ps[k].pop(0))
        for j, piece in zip(g, ps):
            pieces[j] = piece

    for i, c in enumerate(cues):
        if i not in pieces:                               # music, empty: unchanged
            final.append(Cue(c.start, c.end, c.text, c.position))
            continue
        units = pieces[i]
        if not units:                                     # fewer words than captions: the one before stays up
            if final:
                final[-1].end = max(final[-1].end, c.end)
            continue
        n = max(1, -(-nlines(units) // max_lines))
        parts = even_split(units, n)
        while n < 6 and len(units) > n and any(nlines(part) > max_lines for part in parts):
            n += 1
            parts = even_split(units, n)
        total = sum(sum(len(u) + 1 for u in part) for part in parts) or 1
        t = c.start
        for part in parts:
            d = c.duration * sum(len(u) + 1 for u in part) / total
            final.append(Cue(t, t + d, _wrap(part, tgt, max_chars), c.position))
            t += d
    return final
