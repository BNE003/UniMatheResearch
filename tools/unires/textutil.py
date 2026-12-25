import re
import unicodedata

from rapidfuzz import fuzz

_UML = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_TITLES = re.compile(
    r"\b(prof(essor(in)?)?|dr|dipl|ing|rer|nat|habil|phil|h|c|mult|m\.?sc|b\.?sc|ph\.?d|math|phys|inform|univ|apl|em)\b\.?",
    re.I,
)


def fold(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").casefold().translate(_UML)
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")


_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}


def title_key(s: str | None) -> str:
    return "-".join(_ROMAN.get(p, p) for p in slugify(s or "").split("-"))


def person_key(name: str) -> str:
    """'Prof. Dr.-Ing. Müller, Anna' und 'Anna Müller' ergeben denselben Schlüssel."""
    s = _TITLES.sub(" ", name.replace("-Ing", " Ing"))
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first} {last}"
    key = slugify(s)
    if (m := re.search(r"(?:^|\s)([CH])\. ?([A-ZÄÖÜ][\w-]+)$", name)) and slugify(m[2]) == key:  # „C. Neumann“: Vorname, nicht „h. c.“
        return f"{m[1].lower()}-{key}"
    return key


def semester_key(v: str | None) -> tuple[int, int]:
    """Sortierbar: SoSe 2026 -> (2026,1), WiSe 2026/27 -> (2026,2)."""
    if not v:
        return (0, 0)
    m = re.search(r"(20\d{2})", v) or re.search(r"\b(\d{2})(?:/\d{2})?\b", v)
    if not m:
        return (0, 0)
    y = int(m.group(1))
    y = y if y > 100 else 2000 + y
    if re.search(r"wi|ws|winter", v, re.I):
        return (y, 2)
    return (y, 1 if re.search(r"so|ss|sommer", v, re.I) else 0)


_UMLAUT = dict(zip("aouAOU", "äöüÄÖÜ"))


def fix_umlauts(s: str) -> str:
    """LaTeX-PDFs liefern Umlaute zerlegt: 'fu¨r' oder 'f¨ur' statt 'für'."""
    if "\u00a8" in s:
        s = re.sub(r"([aouAOU]) ?\u00a8", lambda m: _UMLAUT[m[1]], s)
        s = re.sub(r"\u00a8 ?([aouAOU])", lambda m: _UMLAUT[m[1]], s)
    return unicodedata.normalize("NFC", s)


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", fix_umlauts(s or "")).replace("\u00ad", "")
    s = re.sub(r"(\w)-\s*\n\s*(?=[a-zäöüß])", r"\1", s)
    s = re.sub(r"[‐‑‒–—]", "-", s)
    s = re.sub(r"[„“”«»\"'’‚‘]", "", s)
    return re.sub(r"\s+", " ", s).casefold().strip()


def _numbers(s: str) -> list[str]:
    return sorted(re.findall(r"\d+", s))


def quote_in_text(quote: str, text: str) -> bool:
    """Exakt oder fast exakt (OCR, Umbrüche), Zahlen müssen aber stimmen."""
    q, t = norm_text(quote), norm_text(text)
    if not q or not t:
        return False
    if q in t:
        return True
    if len(q) < 15 or len(q) > len(t):
        return False
    a = fuzz.partial_ratio_alignment(q, t, score_cutoff=92)
    if a is None:
        return False
    window = t[max(0, a.dest_start - 3): a.dest_end + 3]
    have = _numbers(window)
    for n in _numbers(q):
        if n not in have:
            return False
        have.remove(n)
    return True
