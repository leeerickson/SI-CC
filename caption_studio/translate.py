"""Translate captions into other languages on this computer (no internet service).

Uses Meta's M2M-100 (MIT licence) or Google's MADLAD-400 (Apache 2.0) through CTranslate2. The model is not part of the
program; it is downloaded once into the app's data folder, like the Whisper models.

Captions are translated a sentence at a time, not a caption at a time: a sentence that runs
over several captions is joined, translated, and shared out again over the same captions
in proportion to the original text, so timing is kept.
"""
from __future__ import annotations

import os
import shutil
import re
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


# ---------------------------------------------------------------- graphics card

# NVIDIA's cuBLAS library, which the translation engine needs to run on an NVIDIA graphics card.
# It is not shipped with the app: it is fetched from NVIDIA's own package on PyPI when asked for.
CUBLAS_URL = ("https://files.pythonhosted.org/packages/20/e2/fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/"
              "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl")
CUBLAS_SHA256 = "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661"
CUBLAS_SIZE = 553_162_896
_CUBLAS_FILES = ("cublas64_12.dll", "cublasLt64_12.dll")
device_used = ""                 # "graphics card" or "processor", once a model is loaded
_dll_dir_added = False


def gpu_dir() -> str:
    return os.path.join(downloader.data_dir(), "cuda")


def gpu_possible() -> bool:
    """True when this computer has an NVIDIA graphics card the engine can use."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def gpu_ready() -> bool:
    return all(os.path.isfile(os.path.join(gpu_dir(), f)) for f in _CUBLAS_FILES)


def download_gpu(job: engine.Job, progress: Progress) -> None:
    """Fetch NVIDIA's cuBLAS library (once) so translation can run on the graphics card."""
    import zipfile
    os.makedirs(gpu_dir(), exist_ok=True)
    whl = os.path.join(gpu_dir(), "cublas.whl")
    try:
        downloader.download(job, CUBLAS_URL, whl, "Downloading the graphics card library", progress, CUBLAS_SHA256)
        progress("Unpacking the graphics card library", None)
        with zipfile.ZipFile(whl) as z:
            for name in z.namelist():
                base = os.path.basename(name)
                if base in _CUBLAS_FILES:
                    job.check()
                    tmp = os.path.join(gpu_dir(), base + ".part")
                    with z.open(name) as src, open(tmp, "wb") as dst:
                        shutil.copyfileobj(src, dst, 4 << 20)
                    os.replace(tmp, os.path.join(gpu_dir(), base))
    finally:
        for name in os.listdir(gpu_dir()):
            if name.endswith((".whl", ".part")):
                try:
                    os.remove(os.path.join(gpu_dir(), name))
                except OSError:
                    pass
    if not gpu_ready():
        raise engine.EngineError("The graphics card library could not be unpacked.")
    _cache.clear()


def _load(model: TranslationModel):
    global device_used, _dll_dir_added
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
    _cache.clear()                              # let go of the previous model before loading another
    tr = None
    if gpu_ready() or shutil.which("cublas64_12.dll"):      # only try when its library is really there
        if gpu_ready() and not _dll_dir_added:
            os.add_dll_directory(gpu_dir())
            os.environ["PATH"] = gpu_dir() + os.pathsep + os.environ.get("PATH", "")
            _dll_dir_added = True
        try:
            if ctranslate2.get_cuda_device_count() > 0:
                tr = ctranslate2.Translator(folder, device="cuda", compute_type="int8_float16")
                tr.translate_batch([probe], target_prefix=[prefix] if prefix else None, max_decoding_length=8)
                device_used = "graphics card"
        except Exception:
            tr = None                           # no room on the card, old driver: use the processor
    if tr is None:
        try:
            tr = ctranslate2.Translator(folder, device="cpu", compute_type="int8",
                                        inter_threads=1, intra_threads=max(1, min(8, (os.cpu_count() or 4) - 1)))
            device_used = "processor"
        except Exception as e:
            raise engine.EngineError(f"The translation model could not be opened.\n\n{e}")
    _cache[model.key] = (tr, sp)
    return tr, sp


# ---------------------------------------------------------------- names that stay as they are

_HOLD = "Xqz{}"                                  # reads like a name, so the model copies it through


def keep_terms(text: str, rules=()) -> List[str]:
    """The names and terms that must not be translated.

    ``text`` is the user's own list, one per line; the corrected side of every word-list
    rule that starts with a capital letter (a name) is added."""
    terms = [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    terms += [b for _, b in rules if b[:1].isupper() and len(b) > 2]
    seen, out = set(), []
    for t in sorted(terms, key=len, reverse=True):      # longest first: "Summer Breeze" before "Summer"
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _protect(text: str, terms: List[str]):
    """Swap each kept term for a stand-in. Returns (text, [term for stand-in 1, 2, ...])."""
    from .cues import _rule_pattern
    held: List[str] = []

    for term in terms:
        def swap(m, term=term):
            held.append(term)
            return _HOLD.format(len(held))
        text = _rule_pattern(term).sub(swap, text)
    return text, held


def _restore(text: str, held: List[str]):
    """Put the kept terms back. Returns (text, True when every one of them came through)."""
    ok = True
    for n in range(len(held), 0, -1):
        pat = re.compile(r"xqz\s?%d(?!\d)" % n, re.I)
        if not pat.search(text):
            ok = False
        text = pat.sub(lambda m, n=n: held[n - 1], text)
    return text, ok and not re.search(r"xqz\s?\d", text, re.I)


def _run(job, model, texts: List[str], src: str, tgt: str, progress: Progress, label: str) -> List[str]:
    tr, sp = _load(model)
    out = [""] * len(texts)
    todo = [i for i, t in enumerate(texts) if t.strip()]
    todo.sort(key=lambda i: len(texts[i]))      # similar lengths together = faster batches
    size = 16 if device_used == "graphics card" else 8
    for n in range(0, len(todo), size):
        job.check()
        progress(label, n / max(1, len(todo)))
        idx = todo[n:n + size]
        toks = [_tokens(model, sp, texts[i], src, tgt) for i in idx]
        prefix = [t[1] for t in toks] if toks[0][1] else None
        res = tr.translate_batch([t[0] for t in toks], target_prefix=prefix, beam_size=4,
                                 repetition_penalty=1.1, no_repeat_ngram_size=4,
                                 max_decoding_length=256)
        for i, r in zip(idx, res):
            out[i] = sp.decode(r.hypotheses[0][1 if prefix else 0:]).strip()
    progress(label, 1.0)
    return out


def translate_texts(job: engine.Job, model: TranslationModel, texts: List[str], src: str, tgt: str,
                    progress: Progress, label: str = "Translating", keep: List[str] = ()) -> List[str]:
    """Translate whole sentences. Empty strings come back empty. Terms in ``keep`` are not translated."""
    if not keep:
        return _run(job, model, texts, src, tgt, progress, label)
    guarded = [_protect(t, list(keep)) for t in texts]
    out = _run(job, model, [g[0] for g in guarded], src, tgt, progress, label)
    redo = []
    for i, (_, held) in enumerate(guarded):
        if held:
            out[i], ok = _restore(out[i], held)
            if not ok:
                redo.append(i)                  # a stand-in got lost: translate that sentence as it is
    if redo:
        again = _run(job, model, [texts[i] for i in redo], src, tgt, progress, label)
        for i, t in zip(redo, again):
            out[i] = t
    return out


# ---------------------------------------------------------------- sound tags

_TAG = re.compile(r"^([♪♫\s]*)([\[(])\s*([^\[\]()\n]+?)\s*([\])])([♪♫\s]*)$")
#             es            fr                 de            pt            it
_SOUNDS = {
    "music":            ("música", "musique", "Musik", "música", "musica"),
    "music playing":    ("suena música", "musique", "Musik spielt", "música tocando", "musica in sottofondo"),
    "music continues":  ("continúa la música", "la musique continue", "Musik spielt weiter", "a música continua", "la musica continua"),
    "music ends":       ("termina la música", "fin de la musique", "Musik endet", "a música termina", "la musica finisce"),
    "music stops":      ("se detiene la música", "la musique s'arrête", "Musik stoppt", "a música para", "la musica si ferma"),
    "upbeat music":     ("música alegre", "musique entraînante", "fröhliche Musik", "música animada", "musica allegra"),
    "applause":         ("aplausos", "applaudissements", "Applaus", "aplausos", "applausi"),
    "cheering":         ("ovación", "acclamations", "Jubel", "aclamações", "acclamazioni"),
    "cheers and applause": ("ovación y aplausos", "acclamations et applaudissements", "Jubel und Applaus", "aclamações e aplausos", "acclamazioni e applausi"),
    "laughter":         ("risas", "rires", "Gelächter", "risos", "risate"),
    "laughs":           ("ríe", "rit", "lacht", "ri", "ride"),
    "laughing":         ("risas", "rires", "Gelächter", "risos", "risate"),
    "audience laughs":  ("el público ríe", "le public rit", "Publikum lacht", "a plateia ri", "il pubblico ride"),
    "singing":          ("canto", "chant", "Gesang", "canto", "canto"),
    "silence":          ("silencio", "silence", "Stille", "silêncio", "silenzio"),
    "inaudible":        ("inaudible", "inaudible", "unverständlich", "inaudível", "incomprensibile"),
    "no audio":         ("sin audio", "pas de son", "kein Ton", "sem áudio", "nessun audio"),
    "speaking spanish": ("habla en español", "parle espagnol", "spricht Spanisch", "fala em espanhol", "parla spagnolo"),
    "crosstalk":        ("hablan a la vez", "brouhaha", "Durcheinanderreden", "falas simultâneas", "voci sovrapposte"),
    "sighs":            ("suspira", "soupire", "seufzt", "suspira", "sospira"),
    "gasps":            ("exclamación", "exclamation de surprise", "erschrickt", "arfa", "sussulta"),
    "crying":           ("llanto", "pleurs", "Weinen", "choro", "pianto"),
    "whistling":        ("silbidos", "sifflements", "Pfeifen", "assobios", "fischi"),
    "bell rings":       ("suena una campana", "une cloche sonne", "Glocke läutet", "sino toca", "suona una campana"),
    "phone rings":      ("suena el teléfono", "le téléphone sonne", "Telefon klingelt", "telefone toca", "squilla il telefono"),
    "door closes":      ("se cierra una puerta", "une porte se ferme", "Tür schließt sich", "porta fecha", "una porta si chiude"),
}
_SOUND_LANGS = ("es", "fr", "de", "pt", "it")


def _dress(inner_src: str, word: str, m) -> str:
    """Put a translated sound tag back in its brackets, in the letter case of the original."""
    word = word.strip().rstrip(".")
    if inner_src.isupper():
        word = word.upper()
    elif inner_src[:1].islower() and word[:1].isupper() and not word[1:2].isupper() and m.group(2) == "[":
        word = word[:1].lower() + word[1:]
    return f"{m.group(1)}{m.group(2)}{word}{m.group(4)}{m.group(5)}"


def sound_tag(text: str, tgt: str):
    """A caption that is only a sound tag: (match, translation or None when it is not in the table)."""
    m = _TAG.match(text.strip())
    if not m:
        return None, None
    row = _SOUNDS.get(" ".join(m.group(3).lower().split()))
    if row and tgt in _SOUND_LANGS:
        word = row[_SOUND_LANGS.index(tgt)]
        if tgt == "de" and not m.group(3).isupper():       # German nouns keep their capital
            return m, f"{m.group(1)}{m.group(2)}{word}{m.group(4)}{m.group(5)}"
        return m, _dress(m.group(3), word, m)
    return m, None


# ---------------------------------------------------------------- captions

def _width(text: str) -> int:
    """Columns a piece of text takes: full-width characters count as two."""
    return sum(1 if ord(ch) < 0x2E80 else 2 for ch in text)


def _units(text: str, tgt: str) -> List[str]:
    """The pieces a translation may be broken between: words, or for languages written without
    spaces single characters (a name in Latin letters stays in one piece)."""
    if tgt in _NO_SPACES:
        return re.findall(r"[A-Za-z0-9][A-Za-z0-9'’.\-]* ?|\S ?", text)
    return text.split()


def _wrap(units: List[str], tgt: str, max_chars: int) -> str:
    if tgt in _NO_SPACES:
        total = _width("".join(units).rstrip())
        rows = max(1, -(-total // max_chars))
        limit = max_chars if rows == 1 else min(max_chars, -(-total // rows) + 2)     # even lines, no orphan
        lines, cur = [], ""
        for u in units:
            if cur and _width((cur + u).rstrip()) > limit:
                lines.append(cur.rstrip())
                cur = ""
            cur += u
        return "\n".join(lines + ([cur.rstrip()] if cur.strip() else []))
    return "\n".join(_balance(wrap_words(units, max_chars), max_chars))


def _pieces(job, model, cues: List[Cue], src: str, tgt: str, max_chars: int, progress: Progress,
            max_lines: int, keep=(), skip=frozenset(), spread: bool = False):
    """Translate sentence by sentence and share the words back out over the captions.

    Returns (words for each caption index, finished text for captions that are only a sound tag).
    Captions in ``skip`` are left out. With ``spread`` every caption of a sentence gets at
    least one word when there are enough to go round."""
    if src == tgt:
        raise engine.EngineError("The captions are already in that language.")
    if src not in CODES or tgt not in CODES:
        raise engine.EngineError("That language is not supported by the translation model.")
    # sentences: runs of captions up to sentence-ending punctuation, a pause or a new speaker
    groups: List[List[int]] = []
    tags: List[tuple] = []                  # (caption index, match) for sound tags the table does not know
    fixed: Dict[int, str] = {}
    cur: List[int] = []
    for i, c in enumerate(cues):
        text = c.text.strip()
        m, known = (None, None) if i in skip else sound_tag(text, tgt)
        if i in skip or not text or m or _is_music(text):
            if cur:
                groups.append(cur)
                cur = []
            if known:
                fixed[i] = known
            elif m and any(ch.isalpha() for ch in m.group(3)):
                tags.append((i, m))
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
    results = translate_texts(job, model, sources + [m.group(3) for _, m in tags], src, tgt, progress, label, keep)
    for (i, m), word in zip(tags, results[len(sources):]):
        fixed[i] = _dress(m.group(3), word, m) if word.strip() else cues[i].text

    def nlines(units: List[str]) -> int:
        return _wrap(units, tgt, max_chars).count(chr(10)) + 1 if units else 0

    pieces: Dict[int, List[str]] = {}
    for g, mark, text in zip(groups, marks, results):
        units = _units(text, tgt)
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
            if spread and len(units) >= len(g):
                upto = min(max(upto, used + 1), len(units) - (len(g) - 1 - k))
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
    return pieces, fixed


def translate_cues(job: engine.Job, model: TranslationModel, cues: List[Cue], src: str, tgt: str,
                   max_chars: int, progress: Progress, max_lines: int = 2, keep=()) -> List[Cue]:
    """A translated copy of ``cues`` with the same timing.

    A caption whose translation needs more than ``max_lines`` lines is split in two or
    more, sharing its time."""
    pieces, fixed = _pieces(job, model, cues, src, tgt, max_chars, progress, max_lines, keep)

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
    for i, c in enumerate(cues):
        if i in fixed:                                    # a sound tag
            final.append(Cue(c.start, c.end, fixed[i], c.position))
            continue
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


def translate_second(job: engine.Job, model: TranslationModel, cues: List[Cue], src: str, tgt: str,
                     max_chars: int, progress: Progress, keep=(), only_missing: bool = False) -> List[str]:
    """The second-language text for every caption, one for one (captions are never split).

    With ``only_missing`` captions that already have a second-language text keep it."""
    skip = frozenset(i for i, c in enumerate(cues) if only_missing and c.text2.strip())
    pieces, fixed = _pieces(job, model, cues, src, tgt, max_chars, progress, 3, keep, skip, spread=True)
    out = []
    for i, c in enumerate(cues):
        if i in skip:
            out.append(c.text2)
        elif i in fixed:
            out.append(fixed[i])
        elif i in pieces:
            out.append(_wrap(pieces[i], tgt, max_chars))
        else:
            out.append(c.text if c.text.strip() else "")      # music notes: the same in every language
    return out
