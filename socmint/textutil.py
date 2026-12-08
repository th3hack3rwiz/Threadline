"""Deterministic text helpers: normalisation (Arabic-aware), hashing, link extraction."""
from __future__ import annotations

import hashlib
from functools import lru_cache
import re
import unicodedata

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
TG_LINK_RE = re.compile(r"(?:https?://)?t\.me/(?:s/)?([A-Za-z0-9_]{4,})(?:/(\d+))?", re.I)
YT_LINK_RE = re.compile(r"(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/shorts/)([A-Za-z0-9_-]{11})", re.I)
HASHTAG_RE = re.compile(r"#([\w؀-ۿ]+)", re.U)
ARABIC_RE = re.compile(r"[؀-ۿ]")
LATIN_RE = re.compile(r"[A-Za-z]")
TOKEN_RE = re.compile(r"[\w؀-ۿ]+", re.U)

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_NORMALISE = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

STOPWORDS = set(
    """a an the and or but if of to in on at by for with from as is are was were be been being this that these those
    it its they them their we our you your he she his her i me my not no yes do does did have has had will would can
    could should may might just than then there here what which who whom whose when where why how all any some more
    most other such only own same so too very s t now about after before over under again further once into out up
    down off above below also via amp rt per new says said get got via https http www com us don won doesn isn
    didn aren wasn weren ll ve re im it's let
    في من على الى إلى عن ان أن إن ما لا لم لن هذا هذه ذلك التي الذي الذين هو هي هم كان كانت يكون مع او أو ثم قد كل
    بعد قبل حتى عند بين اي أي ايضا أيضا وهو وهي وفي ومن انه أنه""".split()
)


def normalize(text: str) -> str:
    """Lower-case, strip URLs/diacritics, unify Arabic letter variants and digits, collapse whitespace."""
    t = unicodedata.normalize("NFKC", text or "")
    t = URL_RE.sub(" ", t)
    t = _AR_DIACRITICS.sub("", t).translate(_AR_NORMALISE).translate(_AR_DIGITS)
    t = t.lower()
    t = re.sub(r"[^\w؀-ۿ%]+", " ", t, flags=re.U)
    return re.sub(r"\s+", " ", t).strip()


def tokens(text: str, drop_stopwords: bool = True) -> list[str]:
    toks = TOKEN_RE.findall(normalize(text))
    if drop_stopwords:
        toks = [t for t in toks if t not in STOPWORDS and len(t) > 1]
    return toks


def detect_lang(text: str) -> str | None:
    """Script-based language hint: 'ar', 'en' (Latin), 'mixed' or None. Not a full language identifier."""
    ar = len(ARABIC_RE.findall(text or ""))
    la = len(LATIN_RE.findall(text or ""))
    if ar + la < 3:
        return None
    if ar > 0.7 * (ar + la):
        return "ar"
    if la > 0.7 * (ar + la):
        return "en"
    return "mixed"


def content_hash(text: str) -> str | None:
    n = normalize(text)
    return hashlib.sha1(n.encode("utf-8")).hexdigest() if len(n) >= 12 else None


def _shingles(text: str, k: int = 3) -> list[str]:
    toks = tokens(text, drop_stopwords=False)
    if len(toks) < k:
        return [" ".join(toks)] if toks else []
    return [" ".join(toks[i:i + k]) for i in range(len(toks) - k + 1)]


def simhash(text: str) -> str | None:
    """64-bit SimHash over word 3-shingles. Hamming distance <= ~8 indicates near-identical text."""
    sh = _shingles(text)
    if not sh:
        return None
    v = [0] * 64
    for s in sh:
        h = int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big")
        for i in range(64):
            v[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(64):
        if v[i] > 0:
            out |= 1 << i
    return f"{out:016x}"


def hamming_hex(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")


@lru_cache(maxsize=65536)
def shingle_set(text: str, k: int = 3) -> frozenset[str]:
    """Cached: coordination compares each text with many others (Artex: 1.1 million pairs); recomputing the
    normalised shingles every time was 94 % of the step's 10 minutes."""
    return frozenset(_shingles(text, k))


def jaccard_shingles(a: str, b: str, k: int = 3) -> float:
    sa, sb = shingle_set(a, k), shingle_set(b, k)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def extract_links(text: str) -> list[str]:
    return sorted(set(URL_RE.findall(text or "")))


def youtube_ids_in(text: str) -> list[str]:
    return sorted(set(YT_LINK_RE.findall(text or "")))


def telegram_refs_in(text: str) -> list[tuple[str, str | None]]:
    return sorted({(m.group(1).lower(), m.group(2)) for m in TG_LINK_RE.finditer(text or "")}, key=str)


def hashtags(text: str) -> list[str]:
    return sorted({h.lower() for h in HASHTAG_RE.findall(text or "")})


SENT_SPLIT_RE = re.compile(r"(?<=[.!?؟。])\s+|\n+")


def sentences(text: str) -> list[str]:
    out = []
    for s in SENT_SPLIT_RE.split(URL_RE.sub("", text or "")):
        s = s.strip(" -•*\t")
        if len(s) >= 12:
            out.append(s)
    return out
