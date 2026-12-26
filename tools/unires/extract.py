import json
from concurrent.futures import ThreadPoolExecutor

from . import config
from .textutil import fix_umlauts

MIN_CHARS = 40
REST_MARK = "--- Navigation und Rahmen der Seite ---"


def _ocr(png: bytes) -> str:
    import io

    import pytesseract
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        return pytesseract.image_to_string(im, lang="deu+eng", timeout=90)


def extract_pdf(path, force_ocr: bool = False) -> list[dict]:
    import pymupdf

    try:
        doc = pymupdf.open(path)
        if doc.needs_pass:
            raise RuntimeError("PDF ist passwortgeschützt")
    except RuntimeError:
        raise
    except Exception:
        return _extract_pypdf(path)
    pages, todo = [], []
    with doc:
        for i, page in enumerate(doc):
            text = page.get_text("text", sort=True)
            pages.append({"page": i + 1, "method": "text", "text": text})
            if force_ocr or (len(text.strip()) < MIN_CHARS and (page.get_images() or page.get_drawings())):
                todo.append(i)
        # In Portionen rendern, damit große Scans den Speicher nicht füllen.
        with ThreadPoolExecutor(4) as pool:
            for s in range(0, len(todo), 8):
                part = todo[s:s + 8]
                pngs = [doc[i].get_pixmap(dpi=300, colorspace=pymupdf.csGRAY).tobytes("png") for i in part]
                for i, text in zip(part, pool.map(_ocr, pngs)):
                    if len(text.strip()) > len(pages[i]["text"].strip()) or force_ocr:
                        pages[i] = {"page": i + 1, "method": "ocr", "text": text}
    return pages


def _extract_pypdf(path) -> list[dict]:
    from pypdf import PdfReader

    return [{"page": i + 1, "method": "pypdf", "text": p.extract_text() or ""}
            for i, p in enumerate(PdfReader(path).pages)]


def html_soup(html: str | bytes):
    """Seite samt eingebetteter Rahmen, deren Inhalt im Attribut srcdoc steht (Prüfungsamt der TU Braunschweig)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for f in soup.find_all("iframe", srcdoc=True):
        inner = BeautifulSoup(f["srcdoc"], "lxml")
        f.replace_with(inner.body or inner)
    return soup


def extract_html(html: str | bytes) -> tuple[str, str]:
    soup = html_soup(html)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for t in soup(["script", "style", "noscript", "template", "svg"]):
        t.decompose()
    # Hauptinhalt nach vorn, Navigation dahinter: gut lesbar, aber nichts geht verloren
    # (Adressen oder Trägerangaben stehen oft nur im Seitenfuß).
    main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.find("article")
    if main and len(main.get_text(strip=True)) >= 200:
        body = _lines(main)
        main.decompose()
        return title, f"{body}\n{REST_MARK}\n{_lines(soup)}"
    return title, _lines(soup)


def _lines(node) -> str:
    return "\n".join(s for ln in node.get_text("\n").splitlines() if (s := ln.strip()))


def extract_links(html: str | bytes, base: str) -> list[dict]:
    from urllib.parse import urldefrag, urljoin

    from bs4 import BeautifulSoup

    seen, out = set(), []
    for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
        url = urldefrag(urljoin(base, a["href"]))[0]
        if url.startswith("http") and url not in seen:
            seen.add(url)
            out.append({"url": url, "text": a.get_text(" ", strip=True)[:120]})
    return out


def tables(path, page: int) -> list:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return pdf.pages[page - 1].extract_tables()


def save_text(sha: str, pages: list[dict]) -> str:
    p = config.TEXTS / f"{sha}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return p.name


# Manche PDFs setzen „ff“, „fi“ als ein Zeichen: „Diﬀerentialgleichung“ fände sonst niemand.
LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "Ɵ": "ti"})


def load_text(name: str) -> list[dict]:
    pages = json.loads((config.TEXTS / name).read_text(encoding="utf-8"))
    for p in pages:
        p["text"] = fix_umlauts(p["text"]).translate(LIGATURES)
    return pages


def extract_xlsx(path) -> list[dict]:
    """Tabellenblätter als Text, Spalten durch vier Leerzeichen getrennt. Ein Blatt ist eine Seite."""
    import datetime
    from openpyxl import load_workbook
    show = lambda v: v.strftime("%d.%m.%Y" if (v.hour, v.minute) == (0, 0) else "%d.%m.%Y %H:%M") if isinstance(v, datetime.datetime) else v.strftime("%d.%m.%Y") if isinstance(v, datetime.date) else v.strftime("%H:%M") if isinstance(v, datetime.time) else " ".join(str(v).split())
    book = load_workbook(path, read_only=True, data_only=True)
    return [{"page": n, "method": "xlsx", "text": "\n".join(row for r in sheet.iter_rows(values_only=True) if (row := "    ".join(show(v) for v in r if v is not None)))} for n, sheet in enumerate(book.worksheets, 1) if sheet.sheet_state == "visible"]
