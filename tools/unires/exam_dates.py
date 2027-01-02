"""Prüfungstermine: Tabellen aus Prüfungsplänen lesen, zusammenführen, Änderungen festhalten.

Grundsätze: nichts hochrechnen, Unbekanntes bleibt NULL. Eine gemeinsame Klausur mehrerer Studiengänge ist ein Datensatz.
"""
import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import config
from .db import dumps, log, now, rows, tx
from .extract import html_soup, load_text
from .store import UserError, check_quote, find_lecturer, override
from .textutil import norm_text, person_key, semester_key, slugify, title_key

TZ = "Europe/Berlin"
STATUS = {"confirmed": "Offiziell bestätigt", "provisional": "Vorläufig veröffentlicht", "changed": "Geändert", "postponed": "Verschoben", "cancelled": "Abgesagt",
          "conflicting": "Widersprüchliche Angaben", "not_published": "Noch nicht veröffentlicht", "not_public": "Nicht öffentlich zugänglich", "past": "Vergangen"}
CURRENT = ("confirmed", "provisional", "changed", "postponed")  # gelten, solange das Datum nicht vorbei ist
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
FACTS = ("date", "start_time", "duration_min", "room", "aids", "aids_note", "exam_form", "attempt", "code", "registration_deadline", "end_time", "regulation", "faculty")
CORE = ("date", "start_time", "duration_min", "aids", "room")  # Änderungen daran sind für Studierende wichtig
# Nur mathematische Prüfungen speichern, der Rest des Plans wird nicht gebraucht.
MATH = re.compile(r"(?<!studierende der )(?<!stud. der )mathe|statisti|stochasti|numeri|algebra|(?<!textual )analysis\b(?!.*(business|daten|system|\bin fi))|wahrscheinlichkeit|optimierung|operations research|optimal control|kryptogra|diskrete strukturen", re.I)
_HEAD = [("second", r"zweitpr|beisitz"), ("aids", r"hilfsmittel"), ("code", r"(fach|modul|prüfungs)-?\s?(nr|nummer)|^nr\.?$|kennnummer"), ("form", r"prüfungsart|prüfungsform|^art$|^kl ?/ ?pg"),
         ("date", r"datum|^tag$|termin"), ("time", r"zeit|beginn|^start$"), ("room", r"raum|^ort$|hörsaal"), ("duration", r"dauer|^länge in"), ("examiner", r"prüfer|prüfende"),
         ("title", r"fach|modul|prüfung|veranstaltung|bezeichnung")]


# --- Zellen lesen ----------------------------------------------------------

def parse_date(s: str) -> str | None:
    if m := re.search(r"\b(20\d\d)-(\d\d)-(\d\d)\b", s):
        y, mo, d = map(int, m.groups())
    elif m := re.search(r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d|\d\d)\b", s):
        d, mo, y = map(int, m.groups())
        y += 2000 if y < 100 else 0
    else:
        return None
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def parse_time(s: str) -> str | None:
    m = re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b(?!\.)", re.sub(r"\d{1,2}\.\d{1,2}\.\d{2,4}|20\d\d-\d\d-\d\d", " ", s))
    return f"{int(m[1]):02d}:{m[2]}" if m else None


def parse_minutes(s: str) -> int | None:
    m = re.search(r"(\d{2,3})\s*min", s, re.I)
    return int(m[1]) if m else None


def weekday(iso: str | None) -> str | None:
    return WEEKDAYS[date.fromisoformat(iso).weekday()] if iso else None


def _clean(s) -> str:
    s = re.sub(r"(\w)-\s*\n\s*(?=[a-zäöüß])", r"\1", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def header(row: list) -> dict[int, str] | None:
    """Spalten einer Kopfzeile. Kurze Großbuchstaben (auch senkrecht gesetzt) sind Studiengangskürzel."""
    out, last = {}, None
    for i, c in enumerate(row):
        t = _clean(c)
        if not t:
            if c is None and last in ("date", "time"):
                out[i] = last  # verbundene Zelle "Datum und Uhrzeit"
            continue
        key = next((k for k, rx in _HEAD if re.search(rx, t, re.I)), None)
        squeezed = re.sub(r"\s", "", str(c))
        if t == "Plansemester":
            key = "terms"  # THWS: „BIN2, BWI2“
        if key is None and squeezed not in ("WH", "HS") and len(squeezed) <= 6 and re.fullmatch(r"[A-ZÄÖÜ][A-Za-zÄÖÜ]*[A-ZÄÖÜ][A-Za-zÄÖÜ]*", squeezed):
            key = "program:" + squeezed
        if key:
            out[i] = last = key
    return out if {"date", "title"} <= set(out.values()) else None


def parse_row(cols: dict[int, str], row: list) -> dict | None:
    get = lambda k: _clean(" ".join(str(row[i]) for i, x in cols.items() if x == k and i < len(row) and row[i]))
    when = get("date") + " " + get("time")
    d, title = parse_date(when), get("title")
    if not d or not title or re.match(r"(?:Prof\. )?Dr\. ", title) or len(set(re.findall(r"\d\d\.\d\d\.\d{2,4}", get("date")))) > 3:  # ganze Spalte in einer Zelle: Zuordnung unklar
        return None
    form = get("form")
    wd = re.search(r"\b(Mo|Di|Mi|Do|Fr|Sa|So)\b", when)
    people = lambda s: [p.strip() for p in re.split(r"[/;,]| und ", s) if re.fullmatch(r"[A-ZÄÖÜ][\w.\- ]+", p.strip())]
    if m := re.fullmatch(r"KL (\d{2,3})", form):  # TH Brandenburg
        form = f"Klausur {m[1]} min"
    title = re.sub(r"(?<=Mathematik )l(?= |$)", "I", title)  # kleines L statt römischer Eins (TH Brandenburg)
    title = re.sub(r"^Angewandte Mathematik (\d) /? ?(Ingenieurmathematik \1)$", r"\2", title)  # Name nach alter und neuer Ordnung
    title = re.sub(r"^[A-Z]{3,4}\d? (?=[A-ZÄÖÜ][a-zäöü])| (?:Posthalle|[A-Z]\.\d\.\d+)$", "", title)  # Kürzel davor, Raum dahinter (THWS)
    kind = re.sub(r"\d{2,3}\s*min\.?.*$", "", form).strip() or None
    return {"date": d, "start_time": parse_time(when), "title": title, "code": ", ".join(get("code").split()) or None, "duration_min": parse_minutes(form) or parse_minutes(get("duration")) or (int(get("duration")) if re.fullmatch(r"\d{2,3}", get("duration").strip()) and 30 <= int(get("duration")) <= 300 else None),
            "exam_form": "mündlich" if re.search(r"\bm(ü|u)?e?ndl", form, re.I) or form.startswith("mdl") else kind, "room": get("room") or None, "aids": get("aids") or None,
            "examiners": people(get("examiner")), "second_examiners": people(get("second")), "weekday": wd[1] if wd else None,
            "programs": [x.split(":", 1)[1] for i, x in cols.items() if x.startswith("program:") and i < len(row) and _clean(row[i])] or list(dict.fromkeys(re.findall(r"\bB([A-Z]{2,3})\d", get("terms"))))}


def _pdf_tables(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        for n, page in enumerate(doc, 1):
            marks = [x["rect"] for x in page.get_drawings() if x.get("fill") and x["fill"][0] > .9 and x["fill"][1] > .8 and x["fill"][2] < .6]
            bottom = 0
            for t in sorted(page.find_tables().tables, key=lambda t: t.bbox[1]):
                above = page.get_text("text", clip=pymupdf.Rect(0, max(bottom, t.bbox[1] - 60), page.rect.width, t.bbox[1])).strip().splitlines()
                bottom = t.bbox[3]
                # Mindestens halbe Zeilenhöhe, sonst färbt die Nachbarzeile ab.
                lit = [any((r & (b := pymupdf.Rect(row.bbox))).height > b.height / 2 and (r & b).width > 5 for r in marks) for row in t.rows]
                yield n, (above or [""])[-1], t.extract(), lit


def _html_tables(path):
    from lxml import html
    for t in html.fromstring(str(html_soup(path.read_bytes()))).iter("table"):
        prev = t.getprevious()
        body = [[c.text_content() for c in r.iter("td", "th")] for r in t.iter("tr")]
        yield 1, _clean(prev.text_content()) if prev is not None and isinstance(prev.tag, str) else "", body, [False] * len(body)


def footnote(text: str, aids: str | None) -> str | None:
    """'***' in der Hilfsmittelspalte verweist auf eine Fußnote im selben Dokument."""
    m = re.search(r"(?<!\*)(\*+)$", aids or "")
    if not m:
        return None
    hit = re.search(rf"(?<!\*){re.escape(m[1])}(?!\*)[ \t]+(?=[A-ZÄÖÜ])([^\n*]{{15,}})", text)
    return _clean(hit[1])[:300] if hit else None


def _source_line(pages: list[dict], page: int, r: dict) -> tuple[str | None, bool]:
    """Zweiter, unabhängiger Leseweg: Textzeile mit demselben Datum, derselben Uhrzeit und demselben Titelanfang."""
    y, m, d = r["date"].split("-")
    stamps = {r["date"], f"{d}.{m}.{y[2:]}", f"{d}.{m}.{y}", f"{int(d)}.{int(m)}.{y}"}
    text = next((p["text"] for p in pages if p["page"] == page), "")
    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines()]
    dated = [x for x in lines if any(s in x for s in stamps) and (not r["start_time"] or r["start_time"] in x or r["start_time"].lstrip("0") in x)]
    first = norm_text(r["title"])
    for x, after, *more in zip(lines, lines[1:], lines[2:]):  # Webtabelle: Titel, Datum und Prüfer in aufeinanderfolgenden Zeilen
        if after in stamps and norm_text(x) == first and (not r["start_time"] or r["start_time"] in more[0]):
            return " ".join((x, after, *more))[:300], True
    for x in dated:
        if first in norm_text(x):
            return x[:300], True
    for x in dated:
        if first.split(" ")[0] in norm_text(x):
            return x[:300], False
    return (dated[0][:300] if dated else None), False


def published(pages: list[dict]) -> str | None:
    for p in pages:
        if m := re.search(r"\bstand\b[: ]*(\d{1,2}\.\d{1,2}\.\d{2,4}|20\d\d-\d\d-\d\d)", p["text"], re.I):
            return parse_date(m[1])
    return None


def read_plan(src: dict) -> dict:
    """Liest alle Prüfungen eines Plans. Gibt mathematische Zeilen zurück und zählt den Rest nur."""
    path, pages = config.DOCUMENTS / src["path"], load_text(src["text_path"])
    text = "\n".join(p["text"] for p in pages)
    prov = bool(re.search(r"vorläufig|(?<!maschinenelemente )entwurf|unverbindlich", text, re.I))
    highlight = bool(re.search(r"(änderung|anpassung)\w*[^.\n]{0,40}(gelb|markiert|farbig)", text, re.I))
    out, total, cols, width = [], 0, None, 0
    if blocks := session_rows(path, pages, "confirmed") or organizer_rows(pages, "provisional" if prov else "confirmed") or numbered_rows(pages, "provisional" if prov else "confirmed") or column_rows(pages, "provisional" if prov else "confirmed", src["url"]) or stacked_rows(pages, "provisional" if prov else "confirmed"):
        return {"listings": blocks, "total": len(blocks), "published": published(pages) or src["published"]}
    for page, above, body, lit in (_pdf_tables if path.suffix == ".pdf" else _html_tables)(path):
        for i, row in enumerate(body):
            if h := header(row):
                cols, width = h, len(row)
                continue
            r = parse_row(cols, row) if cols and len(row) == width else None
            if not r:
                continue
            total += 1
            flat = _clean(" ".join(str(c or "") for c in row))
            r["status"] = "cancelled" if re.search(r"entfällt|abgesagt|fällt aus", flat, re.I) else "postponed" if re.search(r"verschoben|verlegt", flat, re.I) \
                else "changed" if highlight and lit[i] else "provisional" if prov else "confirmed"
            r["notes"] = "Im Plan als angepasst markiert" if r["status"] == "changed" else None
            r["attempt"] = "retake" if re.search(r"wiederhol|nachprüfung|nachklausur", f"{above} {r['title']}", re.I) else None
            r["heading"], r["page"] = above[:120] or None, page
            r["aids_note"] = footnote(text, r["aids"])
            if r["aids"] and not r["aids"].strip("* "):
                r["aids"] = None
            r["quote"], r["agrees"] = _source_line(pages, page, r)
            if not r["quote"]:  # Webtabelle: jede Zelle steht im Text in einer eigenen Zeile
                y, mo, d = r["date"].split("-")
                hit = re.search(rf"{d}\.{mo}\.(?:{y}|{y[2:]}).{{0,40}}?{re.escape(_clean(r['title']))}", re.sub(r"\s+", " ", " ".join(p["text"] for p in pages)))
                r["quote"] = hit[0][:300] if hit else ""
            if r["weekday"] and r["weekday"] != weekday(r["date"]):
                r["agrees"], r["problem"] = False, f"Wochentag {r['weekday']} passt nicht zum Datum {r['date']}"
            out.append(r)
    seen = set()  # Pläne, die dieselbe Liste mehrfach sortiert enthalten (nach Name, Prüfer, Datum)
    out = [r for r in _by_curriculum(out) if (k := (r["date"], r["start_time"], r["title"], r["code"], *r["examiners"], *r["programs"])) not in seen and not seen.add(k)]
    if not total:
        out = text_rows(pages, "provisional" if prov else "confirmed")
        total = len(out)
    return {"listings": out, "total": total, "published": published(pages) or src["published"]}


_DATE = r"\d{1,2}\. ?(?:[A-Za-zä]+\.? ?|\d{1,2}\.)\d{2,4}"
_ROW = re.compile(rf"(?:(?P<wd>[A-Z][a-z]+tag|Mittwoch|Mo|Di|Mi|Do|Fr|Sa)\.?,?\s+)?(?P<date>{_DATE}),?\s+(?:(?P<min>\d{{2,3}})(?: ?Min\w*\.?)?\s+)?(?P<a>\d{{1,2}}[:.]\d\d(?!\d|\.\d))(?:\s*(?:-|–|—|bis)\s*(?P<b>\d{{1,2}}[:.]\d\d))?(?: ?Uhr)?")
_LONG = re.compile(r"\s*(?P<code>M\.\d{3}\.\d{4})\s+(?P<title>\S.*?)\s{3,}(?P<nach>[\w -]+), (?P<vor>[\w.-]+(?: [\w.-]+)?)\s{3,}(?P<wd>[A-Z][a-z]+), (?P<d>\d{1,2})\. (?P<mon>[A-Za-zä]+) (?P<y>\d{4})\s+Klausur\b")
_MONTHS = {m[:3].lower(): i for i, m in enumerate("Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split(), 1)}


def _by_curriculum(rows_: list[dict]) -> list[dict]:
    """Hannover: eine Zeile je Studiengang mit Kennung „MAB-101“ am Ende. Gleiche Prüfung zur gleichen Zeit wird ein Eintrag mit allen Kennungen."""
    out, seen = [], {}
    for r in rows_:
        ids = re.findall(r"\b[A-Z]{3}-\d{3}\b", (r["quote"] or "") if re.search(r" [A-Z]{3}-\d{3}$", r["title"]) or r["title"].startswith("Modul: ") else "")
        own = re.search(r" ([A-Z]{3}-\d{3})$", r["title"])
        if len(r["examiners"]) == 2 and re.search(rf"\b[A-Z]{{2,3}} {re.escape(', '.join(r['examiners']))} \d\d\.", r["quote"] or ""):
            r["examiners"] = [f"{r['examiners'][1]} {r['examiners'][0]}"]  # „HAN Hanauska, Franz 15.01.2027“
        if not own and not ids and not r["title"].startswith("Modul: "):
            out.append(r)
            continue
        if len(r["examiners"]) == 2 and own and all(" " not in x for x in r["examiners"]):
            r["examiners"] = [f"{r['examiners'][1]} {r['examiners'][0]}"]  # Zitatzeile gehört zu einer Nachbarzeile
        ids = [own[1]] if own else ids[:1]
        r["title"] = re.sub(r"^Modul: | [A-Z]{3}-\d{3}$", "", r["title"])
        if e := seen.get((r["date"], r["start_time"], r["title"])):
            e["codes"] += [x for x in ids if x not in e["codes"]]
            e["examiners"] += [x for x in r["examiners"] if x not in e["examiners"]]
            e["agrees"] = e["agrees"] or r["agrees"]
        else:
            seen[(r["date"], r["start_time"], r["title"])] = r | {"codes": ids}
            out.append(seen[(r["date"], r["start_time"], r["title"])])
    for r in out:
        c = r.pop("codes", None)
        if c == []:
            r["code"] = None
        elif c:
            r["code"], r["programs"], r["agrees"] = ", ".join(c), sorted({x[:3] for x in c}), True
    return out


def organizer_rows(pages: list[dict], status: str) -> list[dict]:
    """THM Organizer: je Prüfung ein Block mit einem Feld je Zeile (Datum, Uhrzeit, Titel, „Klausur“, Personen, Gruppen, Räume)."""
    out = []
    for p in pages:
        ln = [x.strip() for x in p["text"].splitlines() if x.strip()]
        at = [i for i in range(len(ln) - 3) if re.fullmatch(r"\d\d\.\d\d\.20\d\d", ln[i]) and re.fullmatch(r"\d\d:\d\d - \d\d:\d\d", ln[i + 1])]
        for i, end in zip(at, at[1:] + [len(ln)]):
            block = ln[i + 3:min(end, i + 60)]
            if "Klausur" not in block[:2]:
                continue
            day, (a, b) = parse_date(ln[i]), ln[i + 1].split(" - ")
            staff = block[block.index("Lehrende:"):] if "Lehrende:" in block else [] if "Aufsichten:" in block else block
            mins = int(b[:2]) * 60 + int(b[3:]) - int(a[:2]) * 60 - int(a[3:])
            out.append({k: None for k in FACTS} | {
                "title": ln[i + 2], "date": day, "start_time": a, "end_time": b, "duration_min": mins if 30 <= mins <= 300 else None, "second_examiners": [], "exam_form": "Klausur",
                "examiners": [x.split(",")[0] for x in staff if re.fullmatch(r"[A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w-]+)?, [A-Z]\.", x)], "tags": [],
                "programs": sorted({x.split(".")[0] for x in block if re.fullmatch(r"[A-Z]{2,5}(?:\.[A-Z])?\.(?:\d|K\w+)", x)}), "status": status, "page": p["page"], "quote": " ".join(ln[i:i + 4]),
                "attempt": "retake" if "Klausur ohne Veranstaltung" in block else None, "heading": None, "weekday": None, "notes": None, "agrees": True})
    merged = {}
    for r in out:  # dieselbe Klausur steht je Veranstaltung noch einmal da
        k = (r["date"], r["start_time"], r["title"], tuple(r["examiners"]))
        if k in merged:
            merged[k]["programs"] = sorted({*merged[k]["programs"], *r["programs"]})
        else:
            merged[k] = r
    return list(merged.values())


_NUMBERED = re.compile(r"^(?:\d{1,3} \d\d(?P<prog>[A-Z]{3})\S*?\(\w+\)(?: ?(?P=prog))?|(?P<short>[A-Z]{3})(?= \d{4} [A-Z]\d{3}))(?: [A-Z]{2,3}(?= (?:\d{4}|[A-Z]\d{3})\b))?(?: \d{4})?(?: [A-Z]\d{3}(?:\.\d+)?)?(?P<title> .*?)? (?:PF|WP)(?: \d)? (?P<form>P[A-Z]) (?P<who>.+?) (?P<date>\d\d\.\d\d\.20\d\d) (?P<time>\d\d:\d\d) (?P<min>\d{2,3})\b")


def numbered_rows(pages: list[dict], status: str) -> list[dict]:
    """HTWK Leipzig: eine Textzeile je Studiengang und Prüfung, „83 19EIB1011(N021) EIB N021 Mathematik I PF 1 PK Prof. … 25.02.2027 08:30 120“."""
    out, total = {}, 0
    for p in pages:
        ln = [re.sub(r"\s+", " ", x).strip() for x in p["text"].splitlines() if x.strip()]
        for i, x in enumerate(ln):
            if not (m := _NUMBERED.match(x)):
                continue
            total += 1
            title = (m["title"] or "").strip()
            if not title and 0 < i < len(ln) - 1 and not re.search(r"\d\d\.\d\d\.", ln[i - 1] + ln[i + 1]):  # umbrochener Titel: eine Hälfte darüber, eine darunter, rechts jeweils Räume
                title = " ".join(re.split(r" (?=[A-Z]+_?[A-Z]*\d{3}|H,)", ln[k])[0] for k in (i - 1, i + 1))
            who = [re.sub(r"^(?:(?:Prof|Dr|Dipl|Ing|rer|nat|habil)\.?(?:-\w+\.?)* ?)+", "", w).strip() for w in re.split(r"(?<=[a-zäöüß]) (?=(?:Prof|Dr|Dipl)\.)", m["who"])]
            day = parse_date(m["date"])
            r = out.setdefault((day, m["time"], title), {k: None for k in FACTS} | {
                "title": title, "date": day, "start_time": m["time"], "duration_min": int(m["min"]) if 30 <= int(m["min"]) <= 300 else None, "second_examiners": [], "exam_form": "Klausur",
                "examiners": [], "programs": [], "tags": [], "status": status, "page": p["page"], "quote": x[:300], "attempt": None, "heading": None, "weekday": None, "notes": None, "agrees": True})
            r["examiners"] += [w for w in who[:1] if w not in r["examiners"]]
            r["second_examiners"] += [w for w in who[1:] if w not in r["second_examiners"]]
            prog = m["prog"] or m["short"]
            r["programs"] += [prog] * (prog not in r["programs"])
    return list(out.values()) if total >= 3 else []


_W = r"[ \t]{2,}"
_C = r"\S+(?: \S+)*"  # eine Zelle: Wörter mit genau einem Leerzeichen. Eindeutig, sonst dauert die Suche ewig
# Je Hochschule das Muster einer Textzeile. Alle nennen Titel, Termin und Prüfende in festen Spalten.
_COLUMNS = (
    # FH Südwestfalen, Soest: „Mathematik 1   MA2010   Modul+V   Schülke   Schaaf   1   FPO 26   Klausur   29.01.2027   12.03.2027“, je Prüfungszeitraum ein Datum
    re.compile(rf"^\s*(?P<title>{_C}){_W}(?P<code>[A-Z]{{2}}\d{{4,5}}){_W}Modul(?: ?\+ ?V)?{_W}(?P<who>{_C}){_W}(?P<second>{_C}){_W}\d{_W}FPO \d\d{_W}(?P<form>Klausur)\b(?P<days>.*)$"),
    # FH Südwestfalen, Hagen: „Analysis 2   Mo 25.01.2027   8:30   10:00   1,5   KL   Hüser   Meyer   Grohs   Audimax“
    re.compile(rf"^\s*(?P<title>{_C}){_W}(?:Mo|Di|Mi|Do|Fr|Sa) (?P<days>\d\d\.\d\d\.20\d\d){_W}(?P<a>\d{{1,2}}:\d\d){_W}(?P<b>\d{{1,2}}:\d\d){_W}\d,\d{_W}(?P<form>KL)\w?{_W}(?P<who>{_C}){_W}(?P<second>{_C}){_W}"),
    # HAW Kiel: „Bachelor Elektrotechnik   1   MA1   Mathematik 1   Neumann C.   13.01.2027 13:00-15:00“
    re.compile(rf"^\s*(?P<prog>{_C}){_W}\d\S*{_W}(?:\d{{5}} +)?(?P<code>{_C}){_W}(?P<title>{_C}){_W}(?P<who>{_C}){_W}(?P<days>\d\d\.\d\d\.20\d\d) (?P<a>\d\d:\d\d)-(?P<b>\d\d:\d\d)"),
    # Westfälische Hochschule: „SLA-2023   SLA   2023   6   2027-02-02 11:00   Klausur   60 Statistik und Lineare Algebra   Laura Anderle   Michael Schmeing“
    re.compile(rf"^(?P<code>\S+-20\d\d)\s+\S+\s+20\d\d\s+\d+\s+(?P<days>20\d\d-\d\d-\d\d) (?P<a>\d\d:\d\d)\s+(?P<form>{_C}){_W}(?P<min>\d{{2,3}}) (?P<title>{_C}){_W}(?P<who>{_C}){_W}(?P<second>{_C})(?:{_W}|$)"),
    # Hochschule Trier: „19520   523   Lineare Algebra   Prof. Muster   1   WS+SS Mo. 01.02.2027   Aula   08:00   K (90)“, dahinter Anmeldefristen
    re.compile(rf"^\s*(?:[\d+]+\s+)+(?P<title>{_C}){_W}(?P<who>(?:Prof|Hr|Fr)\. \S+)\s+\d\s+WS(?:\+SS)?\s+(?:Mo|Di|Mi|Do|Fr|Sa)\. (?P<days>\d\d\.\d\d\.20\d\d)\s+\S+\s+(?P<a>\d\d:\d\d)\s+(?P<form>K) \((?P<min>\d{{2,3}})\)"),
    # Hochschule Kaiserslautern: „Statistik   Ba   1456   2249   --   Do   25.02.2027   90 min   11:00   12:30   Muster   Beispiel“
    re.compile(rf"^\s*(?P<title>{_C}){_W}Ba{_W}(?P<code>\d{{4}})\s+\S+\s+\S+\s+(?:Mo|Di|Mi|Do|Fr|Sa)\s+(?P<days>\d\d\.\d\d\.20\d\d)\s+(?P<min>\d{{2,3}}) min\s+(?P<a>\d{{1,2}}:\d\d)\s+\d{{1,2}}:\d\d\s+(?P<who>{_C})(?:{_W}(?P<second>[^\W\d]{_C}))?"),
    # Hochschule Düsseldorf, Maschinenbau: „Bachelor EUT   2   10021 Mathematik II   Muster   Beispiel   25.01.2027   11:00   2 SK“, nur Zeilen mit Dauer (ohne: semesterbegleitend)
    re.compile(rf"^\s*Bachelor (?P<prog>[A-Z]{{3}}){_W}\d\s+(?P<code>\d{{5}}) (?P<title>{_C}){_W}(?P<who>{_C}){_W}(?P<second>{_C}){_W}(?P<days>\d\d\.\d\d\.20\d\d)\s+(?P<a>\d{{1,2}}:\d\d)\s+(?P<std>\d(?:,\d)?) (?P<form>S[ABK])\b"),
    # Hochschule Düsseldorf, Elektrotechnik: „12011   Mathematik I   Bachelor EI (PI) 1   2022   5   22.02.27   Mo   15:30   1:30   Mensa   Muster   KL   Beispiel“
    re.compile(rf"^\s*(?P<code>\d{{5}})\s+(?P<title>{_C}){_W}Bachelor (?P<prog>[A-Z]{{2,3}})(?: \(PI\))?\s+\d\s+20\d\d\s+\d\s+(?P<days>\d\d\.\d\d\.\d\d)\s+(?:Mo|Di|Mi|Do|Fr|Sa)\s+(?P<a>\d\d:\d\d)\s+(?P<std>\d:\d\d)\s+\S.*?\s(?P<who>[A-ZÄÖÜ][\w-]+){_W}(?P<form>KL){_W}(?P<second>{_C})(?:{_W}|$)"),
)
_PROGRAM_OF = ((r"_ET_PZ\d", "Elektrotechnik"), (r"_MB_PZ\d", "Maschinenbau"), (r"/MB-Pruefungsplan", "Maschinenbau"), (r"/WIM-Pruefungsplan", "Wirtschaftsingenieurwesen Maschinenbau"), (r"/AInf-DTB-", "Angewandte Informatik/Digitale Technologien"))


def column_rows(pages: list[dict], status: str, url: str = "") -> list[dict]:
    """Pläne mit festen Textspalten (siehe _COLUMNS). Gleiche Prüfung mehrerer Studiengänge oder Ordnungen: ein Eintrag."""
    found, total = {}, 0
    plan = next((name for rx, name in _PROGRAM_OF if re.search(rx, url)), None)
    for p in pages:
        for ln in p["text"].splitlines():
            m = next((m for rx in _COLUMNS if (m := rx.match(ln))), None)
            if not m or (m.groupdict().get("form") or "Klausur") not in ("Klausur", "KL", "K", "SK", "SA", "SB") and "Klausur" not in m["form"]:
                continue
            g = m.groupdict()
            total += 1
            minutes = int(g["min"]) if g.get("min") else None
            if g.get("std"):  # „2“ oder „1:30“ Stunden
                h, _, rest = g["std"].partition(":")
                minutes = int(h) * 60 + int(rest) if rest else int(float(h.replace(",", ".")) * 60)
            if g.get("b"):
                minutes = (lambda a, b: int(b[0]) * 60 + int(b[1]) - int(a[0]) * 60 - int(a[1]))(g["a"].split(":"), g["b"].split(":"))
            for d in re.findall(rf"20\d\d-\d\d-\d\d|{_DATE}", g["days"]):
                day = d if d[4] == "-" else parse_date(re.sub(r"([A-Za-zä]{3})[a-zä]*\.? ?", lambda x: f"{_MONTHS.get(x[1].lower(), 99)}.", d).replace(" ", ""))
                if not day:
                    continue
                r = found.setdefault((day, g.get("a"), g["title"]), {k: None for k in FACTS} | {
                    "title": g["title"], "code": g.get("code"), "date": day, "start_time": parse_time(g["a"]) if g.get("a") else None, "duration_min": minutes if minutes and 30 <= minutes <= 300 else None,
                    "exam_form": f"Schriftliche Prüfung, im Plan „{g['form']}“" if g.get("form") in ("SA", "SB") else "Klausur", "examiners": [], "second_examiners": [], "programs": [plan] if plan else [], "tags": [], "status": status, "page": p["page"], "quote": re.sub(r"\s+", " ", ln).strip()[:300],
                    "attempt": None, "heading": None, "weekday": None, "notes": None, "agrees": True})
                for key, who in (("examiners", g["who"]), ("second_examiners", g.get("second"))):
                    who = re.sub(r"^([A-ZÄÖÜ][\w-]+) ([A-Z])\.$", r"\2. \1", who or "")  # „Neumann C.“
                    who = re.split(r"(?<=[a-zß])(?=[A-ZÄÖÜ])", who)[0] if " / " in who else who  # „Muster / KernKern / Muster“: Spalten kleben zusammen
                    r[key] += [w for w in who.split(" / ") if w and w not in r[key]]
                if g.get("code") and g["code"] not in r["code"].split(", "):
                    r["code"] += f", {g['code']}"
                if (prog := re.sub(r"^Bach(?:elor|\.)?[ -]", "", g.get("prog") or "")) and prog not in r["programs"]:
                    r["programs"].append(prog)
    return list(found.values()) if total >= 5 else []


def _stacked(found: dict, page: int, quote: str, status: str, **x) -> None:
    """Legt eine Prüfung an oder ergänzt bei derselben Prüfung Studiengang, Nummer und Prüfende."""
    r = found.setdefault((x["date"], x["start_time"], x["title"], tuple(x["examiners"])), {k: None for k in FACTS} | {
        "title": x["title"], "code": None, "date": x["date"], "start_time": x["start_time"], "duration_min": x.get("minutes"), "exam_form": "Klausur", "examiners": x["examiners"], "second_examiners": [],
        "programs": [], "tags": [], "status": status, "page": page, "quote": re.sub(r"\s+", " ", quote).strip()[:300], "attempt": None, "heading": None, "weekday": x.get("weekday"), "notes": x.get("notes"), "agrees": True})
    if x.get("code") and x["code"] not in (r["code"] or "").split(", "):
        r["code"] = f"{r['code']}, {x['code']}" if r["code"] else x["code"]
    r["programs"] += [p for p in x["programs"] if p not in r["programs"]]


def stacked_rows(pages: list[dict], status: str) -> list[dict]:
    """Pläne, in denen Jahr, Datum, Uhrzeit oder Studiengang nicht in der Zeile der Prüfung stehen, sondern darüber."""
    text, found = "\n".join(p["text"] for p in pages), {}
    if "Prüfungsplan für Studiengang" in text and (m := re.search(r"Prüfungszeitraum\s+(WiSe|SoSe) (20\d\d)", text)):  # Stralsund: „Maschinenbau  19.01.  14:00FMBMB1000  Mathematik I  Muster, Kim  Bachelor  1  K  120“
        row = re.compile(rf"^(?P<prog>[A-Z].*?)\s*(?P<d>\d\d)\.(?P<m>\d\d)\.\s+(?P<a>\d\d:\d\d)\s*(?P<code>[A-Z]{{2,6}}\d{{4}}){_W}(?P<title>[A-Z]{_C}(?: +/ +{_C})?){_W}(?P<nach>[^\W\d][\w-]*(?: [\w-]+)*), (?P<vor>{_C}){_W}Bachelor\s+\d+\s+K[A-Z]?\s+(?P<min>\d{{2,3}})\b")
        for p in pages:
            for ln in p["text"].splitlines():
                if not (g := row.match(ln)):
                    continue
                year = int(m[2]) + (m[1] == "WiSe" and int(g["m"]) < 9)
                if not (day := parse_date(f"{g['d']}.{g['m']}.{year}")):
                    continue
                prog = {"Electrical Engineering": "Elektrotechnik", "Wirtschaftsingenieurwes": "Wirtschaftsingenieurwesen"}.get(g["prog"].strip(), g["prog"].strip(" /"))
                _stacked(found, p["page"], ln, status, date=day, start_time=g["a"], minutes=int(g["min"]), title=re.sub(r"\s+", " ", g["title"]), code=g["code"], examiners=[f"{g['vor']} {g['nach']}"], programs=[prog], notes=f"Jahr laut Überschrift: {_clean(m[0])}")
    elif re.search(r"HS Flensburg|in den Gebäuden der Hochschule", text) and re.search(r"Fachabschlussklausuren|Klausurtermine", text):  # Datum nur in der ersten Zeile eines Tages, darüber der Studiengang
        for p in pages:
            prog = day = wd = None
            for ln in p["text"].splitlines():
                if h := re.match(r"\s*(Bachelor|Master)[- ]Studiengang\b:?\s*(.*)", ln):
                    name = re.sub(r"\s*\(.*", "", h[2]).strip()
                    prog, day = (name.title() if name.isupper() else name) if h[1] == "Bachelor" else None, None
                elif re.fullmatch(r"\s*(Mo|Di|Die|Mi|Do|Fr|Sa)\.\s*", ln):
                    wd, day = ln.strip()[:2], None
                elif g := re.match(rf"\s*(?:(?P<wd>Mo|Die?|Mi|Do|Fr|Sa)\s+)?(?P<date>\d\d\.\d\d\.(?:20)?\d\d)?\s+(?P<a>\d\d) [–-] (?P<b>\d\d)(?::(?P<bm>\d\d))?\s+(?P<code>\d{{3}} ?\d{{3}})\s+(?P<title>[A-ZÄÖÜ]{_C})", ln):
                    if g["date"]:
                        day, wd = parse_date(g["date"]), (g["wd"] or wd or "")[:2] or None
                        wd = wd if not day or wd == weekday(day) else None
                    if not (prog and day):
                        continue
                    first = f"{g['date']} " if g["date"] else ""
                    _stacked(found, p["page"], ln, status, date=day, start_time=f"{g['a']}:00", minutes=(int(g["b"]) - int(g["a"])) * 60 + int(g["bm"] or 0), title=g["title"], code=g["code"].replace(" ", ""), examiners=[], programs=[prog], weekday=wd,
                             notes=None if first else f"Datum steht im Plan in der ersten Zeile des Tages: {day}")
    elif "Prüfungsplanung Bachelor BWL" in text:  # Albstadt-Sigmaringen: Uhrzeit steht als Blocknummer in der Zeile
        start = {b: f"{int(h):02d}:{mi}" for b, h, mi in re.findall(r"Block (\d): Registrierung[^\n]*?Klausurbeginn: (\d{1,2})\.(\d\d) Uhr", text)}
        names = {"BWL": "Betriebswirtschaft"}
        for p in pages:
            lines = [ln for ln in p["text"].splitlines() if ln.strip()]
            for i, ln in enumerate(lines):
                if not (g := re.match(rf"\s*(?P<wd>[A-Z][a-z]+tag|Mittwoch)\s+(?P<date>\d\d\.\d\d\.20\d\d)\s+(?:(?P<block>\d)(?={_W}))?(?P<mid>.*?)(?:{_W}|(?<=\d [A-Z]{{3}})\s+)(?P<title>[A-ZÄÖÜ][^\s\d]\S*(?: \S+)*){_W}(?:S{_W})?(?P<who>[A-ZÄÖÜ][\w/ -]+?)\s*$", ln)):
                    continue
                part = [lines[i - 1].strip()] if i and re.search(r"\d [A-Z]{3},$", lines[i - 1].strip()) and not re.search(r"20\d\d", lines[i - 1]) else []
                part.append(g["mid"].strip())
                if (part[-1] or part[0]).endswith(",") and i + 1 < len(lines):
                    part.append(lines[i + 1].strip())
                mins = re.search(r" \((\d{2,3}) Min\)$", g["title"])
                _stacked(found, p["page"], ln, status, date=parse_date(g["date"]), start_time=start.get(g["block"] or ""), minutes=int(mins[1]) if mins else None, title=re.sub(r" \(\d+ Min\)$", "", g["title"]), examiners=re.split(r"\s*/\s*", g["who"]),
                         programs=[names.get(x, x) for x in re.findall(r"\d ([A-Z]{3})\b", " ".join(part))], weekday=g["wd"][:2])
    return list(found.values())


def session_rows(path, pages: list[dict], status: str) -> list[dict]:
    """Suchmaske der HTW Dresden: Datum ohne Jahr, das Jahr nennt die Überschrift „Prüfungsabschnitt 01.02.-20.02.2027“.
    Liegt ein Tag außerhalb dieses Abschnitts, bleibt er weg. Eine Zeile je Jahrgang, dieselbe Prüfung zählt einmal."""
    text = _clean(" ".join(p["text"] for p in pages))
    if path.suffix == ".pdf" or not (m := re.search(r"Prüfungsabschnitt (\d\d)\.(\d\d)\.\s?-\s?(\d\d)\.(\d\d)\.(20\d\d)", text)):
        return []
    first, last = f"{m[5]}-{m[2]}-{m[1]}", f"{m[5]}-{m[4]}-{m[3]}"
    found = {}
    for _, _, body, _ in _html_tables(path):
        for row in body:
            c = [_clean(x) for x in row]
            if len(c) < 8 or not (d := re.fullmatch(r"(\d\d)\.(\d\d)\.", c[2])) or not (h := re.fullmatch(r"(\d\d):(\d\d) - (\d\d):(\d\d)", c[3])) or not c[1].startswith("SP"):
                continue
            day, code, title = f"{m[5]}-{d[2]}-{d[1]}", *(c[0].split(" ", 1) if re.match(r"[A-Z]\d{3}\w? ", c[0]) else ("", c[0]))
            if not first <= day <= last:
                continue
            minutes = int(h[3]) * 60 + int(h[4]) - int(h[1]) * 60 - int(h[2])
            quote = _clean(" ".join(c[:4]))
            r = found.setdefault((day, h[1], h[2], code, title), {
                "date": day, "start_time": f"{h[1]}:{h[2]}", "duration_min": minutes, "title": title, "code": code or None, "exam_form": "schriftlich", "room": c[4] or None,
                "aids": None, "examiners": re.findall(r"(?:Prof\. |Dr\. )*[A-ZÄÖÜ]\. ?(?:[A-Z]\. ?)?[A-ZÄÖÜ][\w-]+", c[5]), "second_examiners": [], "weekday": None, "programs": [], "heading": None, "page": 1,
                "aids_note": None, "notes": f"Jahr laut Überschrift: {m[0]}", "status": status, "attempt": "retake", "quote": quote, "agrees": quote in text})
            if "N/W" not in c[1]:
                r["attempt"] = None
            for name in re.findall(r"[A-Z]\d\d - ([^(#]+?) \(", " ".join(c[6:])):
                r["programs"] += [name] * (name not in r["programs"])
    return list(found.values())


def text_rows(pages: list[dict], status: str) -> list[dict]:
    """Pläne ohne Tabellenlinien: jede Zeile mit Datum und Uhrzeit, Spalten durch mindestens zwei Leerzeichen getrennt."""
    from .harvest import PERSON
    out, above = [], ""
    for p in pages:
        for ln in p["text"].splitlines():
            m = _ROW.search(ln)
            if not m:
                above = ln.strip() if re.search(r"klausur|prüfungen", ln, re.I) else above
                continue
            d = re.sub(r"([A-Za-zä]{3})[a-zä]*\.? ?", lambda x: f"{_MONTHS.get(x[1].lower(), 99)}.", m["date"]).replace(" ", "")
            day, start = parse_date(d), parse_time(m["a"])
            left, right = [[c.strip() for c in re.split(r"\s{2,}", x) if c.strip()] for x in (ln[:m.start()], ln[m.end():])]
            code = next((c for c in left + right if re.fullmatch(r"[A-Z]{2,4}\d{3,8}|\d{4,7}[A-Z]?", c)), None)
            title = next((c for c in left + right if c != code and not re.fullmatch(r"(W?P\d+(\+\d+)?\s*)+", c) and len(c) > 4 and re.search(r"[a-zäöü]{3}", c) and not PERSON.search(c)), None)
            if not day or not start or not title:
                continue
            staff = [re.sub(r"\s+", " ", x[2]) for x in PERSON.finditer(" ".join(left + right))]
            if not staff:  # nur Nachname in der Spalte nach dem Titel
                rest = [c for c in left + right if c not in (code, title)]
                staff = next(([c] for c in rest if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]{2,}(?:[-–][A-ZÄÖÜ][a-zäöüß]+)?", c)), [])
            legend = re.search(r"\bW ?= ?Wiederholungsklausur", p["text"])
            wd = next((w for w in ("Mo", "Di", "Mi", "Do", "Fr", "Sa") if (m["wd"] or "").startswith(w)), None)
            end = parse_time(m["b"]) if m["b"] else None
            mins = int(m["min"]) if m["min"] else (int(end[:2]) * 60 + int(end[3:]) - int(start[:2]) * 60 - int(start[3:])) if end else None
            out.append({k: None for k in FACTS} | {
                "title": title.rstrip(" /"), "code": code, "date": day, "start_time": start, "end_time": end, "duration_min": mins if mins and 30 <= mins <= 300 else None, "programs": [], "second_examiners": [],
                "tags": re.findall(r"\bW?P\d+(?:\+\d+)?\b", " ".join(left + right)), "examiners": staff, "status": status, "page": p["page"], "quote": re.sub(r"\s+", " ", ln).strip()[:300],
                "attempt": "retake" if re.search(r"wiederhol", f"{above} {title}", re.I) or (legend and right[-1:] == ["W"]) else None, "heading": above[:120] or None, "weekday": wd, "notes": None,
                "agrees": bool(wd) and wd == (weekday(day) or "")[:2], **({} if not wd or wd == (weekday(day) or "")[:2] else {"problem": "Wochentag passt nicht zum Datum"})})
    if not out:  # Paderborn: „Nummer Titel   Muster, Kim   Donnerstag, 18. Februar 2027   Klausur“, ohne Uhrzeit
        for p in pages:
            for ln in p["text"].splitlines():
                if not (m := _LONG.match(ln)):
                    continue
                day = parse_date(f"{int(m['d'])}.{_MONTHS.get(m['mon'][:3].lower(), 99)}.{m['y']}")
                if day:
                    wd = m["wd"][:2]
                    out.append({k: None for k in FACTS} | {
                        "title": m["title"].strip(), "code": m["code"], "date": day, "start_time": None, "end_time": None, "duration_min": None, "programs": [], "second_examiners": [], "tags": [],
                        "examiners": [f"{m['vor']} {m['nach']}"], "status": status, "page": p["page"], "quote": re.sub(r"\s+", " ", ln).strip()[:300], "attempt": None, "heading": None, "weekday": wd, "notes": None,
                        "agrees": wd == (weekday(day) or "")[:2], **({} if wd == (weekday(day) or "")[:2] else {"problem": "Wochentag passt nicht zum Datum"})})
    # Manche Pläne wiederholen alle Prüfungen in einer Gesamtliste.
    seen = {}
    for r in out:
        k = (r["date"], r["start_time"], r["code"] or r["title"][:20], tuple(r["examiners"]))
        if k not in seen or len(r["title"]) > len(seen[k]["title"]):
            seen[k] = r | ({"attempt": seen[k]["attempt"]} if k in seen else {})
    return list(seen.values())


# --- Zuordnung -------------------------------------------------------------

def _is_code_of(code: str, name: str) -> bool:
    """'WIF' passt zu 'Wirtschaftsinformatik': gleicher Anfang, Buchstaben in Reihenfolge."""
    c, n = slugify(code).replace("-", ""), slugify(name).replace("-", "")
    if not c or not n.startswith(c[0]):
        return False
    it = iter(n)
    return all(ch in it for ch in c)


def _programs(con, uid: int) -> list[dict]:
    return rows(con, "SELECT p.id,p.name,p.degree,p.abbreviation,x.module_id,m.name AS module,m.code,m.faculty FROM programs p JOIN module_programs x ON x.program_id=p.id JOIN modules m ON m.id=x.module_id WHERE p.university_id=?", (uid,))


def _confirmed_by(con, mid: int, r: dict) -> str | None:
    """Zweites, unabhängiges Merkmal neben dem gleichen Namen: Modulnummer der Studienordnung oder die verantwortliche Person."""
    heads = [q for q, in con.execute("SELECT quote FROM evidence WHERE entity_type='module' AND entity_id=? AND field='name'", (mid,))]
    for tag in r.get("tags") or []:
        if any(re.match(rf"{re.escape(tag.split('+')[0])}\b", q) for q in heads):
            return f"Name und Modulnummer {tag} stimmen mit dem Handbuch überein"
    if any(title_key(a) == title_key(r["title"]) for v, in con.execute("SELECT aliases FROM modules WHERE id=? AND aliases IS NOT NULL", (mid,)) for a in json.loads(v)) and \
            con.execute("SELECT 1 FROM evidence WHERE entity_type='module' AND entity_id=? AND field='aliases'", (mid,)).fetchone():
        return "Das Handbuch nennt diese Bezeichnung für das Modul"
    staff = {person_key(n) for v in con.execute("SELECT responsible,lecturers FROM module_versions WHERE module_id=?", (mid,)) for x in v if x for n in json.loads(x)}
    last = {slugify(k.split()[-1]) for v in con.execute("SELECT responsible,lecturers FROM module_versions WHERE module_id=?", (mid,)) for x in v if x for k in json.loads(x) if k.split()}
    hit = next((n for n in r["examiners"] if (person_key(n) in staff if " " in n else slugify(n) in last)), None)  # Pläne nennen oft nur den Nachnamen
    return f"Name und Prüfer {hit} stimmen mit dem Handbuch überein" if hit else None


_SAME = ((r"\bmathematics\b", "mathematik"), (r"\bstatistics\b", "statistik"), (r"ingenieurwesen\b", "ingenieure"), (r"^ingenieurmathematik", "mathematik"), (r"-fuer-ingenieure\b", ""), (r"(?<=\d)[ab]$", ""))


def _german(title: str) -> str:
    """Zweisprachige Pläne nennen den Titel doppelt: „Statistik 1 für … Statistics 1 for …“. Der deutsche Teil genügt."""
    m = re.match(r"(.*\b(?:mathematik|statistik|analysis|algebra)\b.*?)(?:\s+|/)(?=(?:Mathematics|Statistics|Linear Algebra|Calculus)\b)", title, re.I)
    return m[1] if m else title


def _course_key(name: str) -> str:
    """„Mathematics 2“, „Mathematik II“ und „Mathematik für Ingenieure 2“ meinen innerhalb eines Studiengangs dasselbe Modul."""
    k = title_key(re.sub(r"\(.*?\)", "", name))
    for a, b in _SAME:
        k = re.sub(a, b, k)
    return k


def link(con, uid: int, r: dict) -> list[dict]:
    """Bezüge zu Modul, Studiengang und Prüfenden. Unsichere Zuordnungen bleiben gekennzeichnet und werden nie exportiert."""
    base = lambda s: title_key(re.sub(r"\(.*?\)", "", s))
    mods, progs, out = rows(con, "SELECT * FROM modules WHERE university_id=?", (uid,)), _programs(con, uid), []
    key, codes = base(_german(r["title"])), {slugify(c) for c in re.split(r"[,\s]+", r["code"] or "") if c}
    exact = [m for m in mods if m["code"] and slugify(m["code"]) in codes]
    named = exact or [m for m in mods if key in {base(m["name"]), title_key(m["name"]), *(base(a) for a in m["aliases"] or [])}]  # „Mathematik 3 Numerik“ und „Mathematik 3 (Numerik)“
    if not exact and r["programs"]:  # andere Schreibweise, aber nur innerhalb des genannten Studiengangs
        labels, want = {slugify(x) for x in r["programs"]}, _course_key(_german(r["title"]))
        ids = {p["module_id"] for p in progs if slugify(p["name"]) in labels}
        own = [m for m in mods if m["id"] in ids]
        named = [m for m in own if _course_key(m["name"]) == want] or [m for m in own if re.search(r"\d$", want) and _course_key(m["name"]).startswith(want + "-")] or named
    near = [p for p in progs if p["module_id"] in {m["id"] for m in named}]
    scope = {p["id"]: p for p in progs if p["faculty"] in {m["faculty"] for m in named}} if named else {}
    known = {}
    for label in r["programs"]:
        hit = [p for p in scope.values() if (p["abbreviation"] or "").lower() == label.lower() or slugify(label) in (slugify(f"{p['name']} {p['degree']}"), slugify(p["name"]))] or \
              [p for p in scope.values() if not p["abbreviation"] and label.isupper() and len(label) <= 4 and _is_code_of(label, p["name"])]  # bekanntes Kürzel schlägt Raten
        known[label] = hit[0] if len(hit) == 1 else None
        out.append({"kind": "program", "label": label, "ref_id": known[label] and known[label]["id"], "certain": int(bool(known[label])), "note": None if known[label] else "Bezeichnung laut Plan, Studiengang noch nicht erfasst"})
    for m in named:
        own = {p["id"] for p in near if p["module_id"] == m["id"]}
        fits = {lb for lb, p in known.items() if p and p["id"] in own}
        why = None
        if not exact and not fits and len(named) == 1:
            why = _confirmed_by(con, m["id"], r)
        sure = bool(exact) or bool(fits) or bool(why)
        if not sure and len(named) > 1 and any(p["id"] in {k["id"] for k in known.values() if k} for p in near):
            # Ein gleichnamiges Modul eines anderen Studiengangs passt besser.
            continue
        foreign = [lb for lb, p in known.items() if p and p["id"] not in own]
        note = why if why else None if sure and not foreign else f"Für {', '.join(foreign)} führt das Handbuch dieses Modul nicht" if sure else \
            "Nur über den Modulnamen zugeordnet" + (f", Nummer im Plan: {r['code']}" if r["code"] else "") + (f", Studiengänge im Plan: {', '.join(r['programs'])}" if r["programs"] else "")
        shared = sure and len([x for x in named if {p["id"] for p in near if p["module_id"] == x["id"]} & {k["id"] for k in known.values() if k}]) > 1
        doubt = shared and any(p["module_id"] != m["id"] and p["id"] in {k["id"] for k in known.values() if k} for p in near) and base(m["name"]) != title_key(m["name"])
        out.append({"kind": "module", "label": m["code"] or m["name"], "ref_id": m["id"], "certain": int(sure and not doubt),
                    "note": "Plan nennt den Studiengang, das Handbuch führt aber ein eigenes Modul mit anderem Inhalt. Klärung offen" if doubt else note})
    for role, names in (("examiner", r["examiners"]), ("second_examiner", r["second_examiners"])):
        for n in dict.fromkeys(names):
            p = find_lecturer(con, uid, n)
            out.append({"kind": role, "label": p["name"] if p else n, "ref_id": p and p["id"], "certain": 1, "note": None})
    return out


# --- Speichern und Änderungen ----------------------------------------------

def _tokens(s: str | None) -> set[str]:
    return {x for x in re.split(r"[,;+]| und ", (s or "").replace(" ", "").lower()) if x}


def _series(url: str) -> str:
    if "/organizer/" in url:  # THM: je Fachbereich eine eigene Liste, auf mehrere Seiten verteilt
        return url.split("/organizer/", 1)[1]
    if m := re.search(r"[?&]studiengang=(\w+)", url):  # HTW Dresden: je Studiengang ein eigener Plan
        return f"studiengang{m[1]}"
    path = urlsplit(url).path.lower().rstrip("/")
    name = path.rsplit("/", 1)[-1] if "." in path.rsplit("/", 1)[-1] else path  # Webseite: „…/informatik-bsc/pruefungsamt“, der ganze Pfad zählt
    part = re.search(r"(?:phase|teil|block)[-_ ]*(\d)", name)  # „Phase 1“ und „Phase 2“ ergänzen sich, keine ersetzt die andere
    return re.sub(r"[^a-z]+", "", name) + (part[1] if part else "")


def _end(start: str | None, minutes: int | None) -> str | None:
    if not (start and minutes):
        return None
    return (datetime.strptime(start, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")


def _pairs(listings, events, sid, series):
    """Mögliche Zuordnungen neuer Zeilen zu bekannten Terminen, beste zuerst."""
    out = []
    for i, r in enumerate(listings):
        for e in events:
            if title_key(e["title"]) != title_key(r["title"]):
                continue
            progs, exs = bool(set(r["programs"]) & e["programs"]), bool({slugify(x) for x in r["examiners"]} & e["examiners"])
            room, same = bool(_tokens(r["room"]) & _tokens(e["room"])), (e["date"], e["start_time"]) == (r["date"], r["start_time"])
            if same:  # „J. Merker“ im Plan, „Jochen Merker“ im Handbuch
                exs = exs or bool({slugify(x.split()[-1]) for x in r["examiners"] if x.split()} & e["examiners"])
            elif r.get("code") and e.get("code") and not {slugify(x) for x in r["code"].split(", ")} & {slugify(x) for x in e["code"].split(", ")}:
                continue  # gleicher Titel, andere Modulnummer: andere Prüfung, keine Verschiebung (HTW Dresden)
            if not same and (e["attempt"] == "retake") != (r.get("attempt") == "retake"):
                continue  # Wiederholungsklausur ist eine eigene Prüfung, keine Verschiebung
            own = sid in e["sources"] or series in e["series"]
            if (same and (progs or exs or room)) or (not same and progs) or (own and (exs or (not r["programs"] and not e["programs"]))):
                out.append((8 * same + 4 * progs + 3 * exs + 2 * room + own, i, e["id"]))
    return sorted(out, key=lambda x: (-x[0], x[1], x[2]))


def _events(con, uid, semester) -> list[dict]:
    ev = rows(con, "SELECT * FROM exam_dates WHERE university_id=? AND semester=?", (uid, semester))
    for e in ev:
        ls = con.execute("SELECT kind,label FROM exam_date_links WHERE exam_date_id=?", (e["id"],)).fetchall()
        e["programs"] = {x["label"] for x in ls if x["kind"] == "program"}
        e["examiners"] = {slugify(x["label"]) for x in ls if x["kind"] == "examiner"} | {slugify(x["label"].split()[-1]) for x in ls if x["kind"] == "examiner"}
        ss = con.execute("SELECT x.source_id,x.published,s.url FROM exam_date_sources x JOIN sources s ON s.id=x.source_id WHERE exam_date_id=?", (e["id"],)).fetchall()
        e["sources"], e["series"], e["stand"] = {x["source_id"] for x in ss}, {_series(x["url"]) for x in ss}, max((x["published"] or "" for x in ss), default="")
    return ev


def _change(con, eid, field, old, new, sid, note=None):
    con.execute("INSERT INTO exam_date_changes(exam_date_id,at,field,old,new,source_id,note) VALUES(?,?,?,?,?,?,?)", (eid, now(), field, old, new, sid, note))


def ingest(con, uni: dict, src: dict, semester: str, listings: list[dict], stand: str | None, complete: bool = True, faculty: str | None = None) -> dict:
    """Übernimmt gelesene Zeilen. complete: der Plan ist vollständig, verschwundene Prüfungen fallen auf."""
    uid, sid, res = uni["id"], src["id"], {"new": 0, "unchanged": 0, "changed": 0, "merged": 0, "conflicting": 0, "missing": 0}
    official = (src.get("quality") or "").startswith("official") or _own_site(src["url"], uni["website"])
    with tx(con):
        events = _events(con, uid, semester)
        by, used, target = {e["id"]: e for e in events}, set(), {}
        for _, i, eid in _pairs(listings, events, sid, _series(src["url"])):
            if i not in target and eid not in used:
                target[i] = eid
                used.add(eid)
        for i, r in enumerate(listings):
            r["end_time"] = r.get("end_time") or _end(r["start_time"], r["duration_min"])
            r["faculty"] = r.get("faculty") or faculty
            facts = {k: r.get(k) for k in FACTS} | {k: r.get(k) for k in ("programs", "examiners", "second_examiners", "heading", "weekday")}
            state = check_quote(src["text_path"], r["page"], r["quote"])[0] if r.get("quote") else "unchecked"
            sure = r.get("agrees") and state == "passed"
            review, rnote = ("verified", "Tabelle und Textebene stimmen überein") if sure else ("open", r.get("problem") or "Bitte gegen das Original prüfen")
            eid, e = target.get(i), by.get(target.get(i))
            if e is None:
                key = "|".join([slugify(semester), title_key(r["title"]), "+".join(sorted(map(slugify, r["programs"]))) or "+".join(sorted(map(slugify, r["examiners"]))) or slugify(r["code"] or "")])
                key += "|retake" if r.get("attempt") == "retake" else ""
                while con.execute("SELECT 1 FROM exam_dates WHERE university_id=? AND key=?", (uid, key)).fetchone():
                    key += "+"
                cols = {k: r.get(k) for k in FACTS} | {"university_id": uid, "key": key, "title": r["title"], "semester": semester, "status": r["status"], "published": stand, "last_checked": src["fetched_at"],
                                                         "review": review, "review_note": rnote, "first_seen": now(), "updated_at": now(), "notes": r.get("notes")}
                eid = con.execute(f"INSERT INTO exam_dates({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values())).lastrowid
                res["new"] += 1
            else:
                res[_update(con, e, r, sid, _series(src["url"]), stand, src["fetched_at"], review, rnote)] += 1
            con.execute("DELETE FROM exam_date_links WHERE exam_date_id=? AND source_id=?", (eid, sid))
            con.executemany("INSERT OR REPLACE INTO exam_date_links VALUES(?,?,?,?,?,?,?)", [(eid, x["kind"], x["label"], x["ref_id"], sid, x["certain"], x["note"]) for x in link(con, uid, r)])
            con.execute("INSERT OR REPLACE INTO exam_date_sources VALUES(?,?,?,?,?,?,?,?,1,?)", (eid, sid, src["document_id"], r["page"], r.get("quote") or "", state, dumps(facts), stand, now()))
            _rate(con, eid, official)
        if complete:
            for e in events:  # im selben Plan früher genannt, jetzt nicht mehr: nie still als abgesagt werten
                if "/organizer/" in src["url"]:
                    break  # Einträge wandern zwischen den Seiten, ihr Fehlen sagt nichts
                if e["id"] in used or not (sid in e["sources"] or _series(src["url"]) in e["series"]) or e["status"] == "cancelled" or (stand and e["stand"] > stand):
                    continue
                if (stand or "") <= (e["stand"] or "") and con.execute("SELECT 1 FROM exam_date_sources WHERE exam_date_id=? AND source_id=? AND document_id=?", (e["id"], sid, src["document_id"])).fetchone():
                    continue  # dieselbe Ausgabe erneut gelesen: von Hand erfasst, das Programm erkennt die Zeile nur nicht
                gone = con.execute("UPDATE exam_date_sources SET listed=0 WHERE exam_date_id=? AND listed=1 AND source_id IN (SELECT id FROM sources WHERE id=? OR id IN (%s))" % ",".join(map(str, e["sources"])), (e["id"], sid)).rowcount
                if gone and not con.execute("SELECT 1 FROM exam_date_sources WHERE exam_date_id=? AND listed=1", (e["id"],)).fetchone():
                    con.execute("UPDATE exam_dates SET review='open',review_note='Im neueren Plan nicht mehr aufgeführt, bitte klären',changed_at=?,updated_at=? WHERE id=?", (now(), now(), e["id"]))
                    _change(con, e["id"], "listed", "ja", "nein", sid, "Im neueren Plan nicht mehr aufgeführt")
                    res["missing"] += 1
        log(con, f"Prüfungstermine {semester}: " + ", ".join(f"{k} {v}" for k, v in res.items() if v), uid)
    return res


def _update(con, e: dict, r: dict, sid: int, series: str, stand, checked, review, rnote) -> str:
    locked = {x["field"] for x in con.execute("SELECT field FROM overrides WHERE entity_type='exam_date' AND entity_key=?", (f"{e['university_id']}|{e['key']}",))}
    first = sid not in e["sources"]
    own = not first or series in e["series"]
    newer = (stand or "") > e["stand"] or (own and (stand or "") >= e["stand"])
    diff = {k: r.get(k) for k in CORE if r.get(k) and e[k] and str(r[k]) != str(e[k])}
    if not own and "room" in diff and _tokens(r["room"]) & _tokens(e["room"]):
        diff.pop("room")  # anderer Plan nennt nur einen Teil der Räume
    fill = {k: r[k] for k in FACTS if r.get(k) and not e[k] and k not in locked and not (k == "attempt" and r.get("code") and r["code"] != e["code"])}
    result = "merged" if first else "unchanged"
    new = dict(fill)
    if e["attempt"] == "retake" and not r.get("attempt") and r["quote"].startswith(f"{r.get('code')} ") and "attempt" not in locked:
        new["attempt"] = None  # HTW Dresden: ein anderer Studiengang schreibt denselben Termin regulär
    if diff and newer:
        for k, v in diff.items():
            if k not in locked:
                new[k] = v
                _change(con, e["id"], k, str(e[k]), str(v), sid)
        moved = {"date", "start_time"} & new.keys() & diff.keys()
        if new.keys() & diff.keys():
            new["end_time"] = _end(new.get("start_time", e["start_time"]), new.get("duration_min", e["duration_min"])) or e["end_time"]
            new["changed_at"], result = now(), "changed"
            if "status" not in locked:
                new["status"] = "postponed" if moved else "changed"
    elif {"date", "start_time"} & diff.keys() and (stand or "") == e["stand"] or ({"date", "start_time"} & diff.keys() and not (stand and e["stand"])):
        note = "Andere offizielle Quelle nennt " + " ".join(str(r[k]) for k in ("date", "start_time") if r.get(k))
        if e["status"] != "conflicting" and "status" not in locked:
            new["status"], new["changed_at"] = "conflicting", now()
            _change(con, e["id"], "status", e["status"], "conflicting", sid, note)
        result = "conflicting"
    if newer and r["status"] in ("cancelled", "postponed") and e["status"] != r["status"] and "status" not in locked:
        _change(con, e["id"], "status", e["status"], r["status"], sid)
        new["status"], new["changed_at"], result = r["status"], now(), "changed"
    if newer:
        new |= {"published": stand or e["published"], "review": review, "review_note": rnote}
    new |= {"last_checked": max(checked or "", e["last_checked"] or ""), "updated_at": now()}
    con.execute(f"UPDATE exam_dates SET {','.join(k + '=?' for k in new)} WHERE id=?", (*new.values(), e["id"]))
    return result


def correct(con, eid: int, field: str, value, reason: str) -> None:
    """Manuelle Korrektur eines Termins mit Eintrag in der Änderungshistorie."""
    value = str(value).strip() if value not in (None, "") else None
    ok = {"status": lambda v: v in STATUS and v != "past", "date": lambda v: parse_date(v) == v, "start_time": lambda v: bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v)),
          "duration_min": lambda v: v.isdigit() and 10 <= int(v) <= 480, "registration_deadline": lambda v: parse_date(v) == v, "aids": lambda v: len(v) <= 300, "room": lambda v: len(v) <= 100}
    row = next(iter(rows(con, "SELECT * FROM exam_dates WHERE id=?", (eid,))), None)
    if not row or field not in ok or (value is None and field == "status") or (value is not None and not ok[field](value)):
        raise UserError("Termin, Feld oder Wert ungültig (Datum JJJJ-MM-TT, Uhrzeit HH:MM)")
    with tx(con):
        override(con, "exam_date", eid, field, int(value) if value and field == "duration_min" else value, reason)
        _change(con, eid, field, None if row[field] is None else str(row[field]), value, None, "Manuell: " + reason)
        e = rows(con, "SELECT * FROM exam_dates WHERE id=?", (eid,))[0]
        con.execute("UPDATE exam_dates SET end_time=?,changed_at=?,review='verified',review_note='Manuell geprüft' WHERE id=?", (_end(e["start_time"], e["duration_min"]), now(), eid))
        _rate(con, eid)


def _own_site(url: str, website: str | None) -> bool:
    """Gleiche Domain wie die Hochschule, auch auf Unterseiten der Fakultäten („maschinenbau.uni-hannover.de“)."""
    own, host = ".".join((urlsplit(website or "").hostname or "").split(".")[-2:]), urlsplit(url).hostname or ""
    return bool(own) and (host == own or host.endswith("." + own))


def _rate(con, eid: int, official: bool | None = None) -> None:
    e = rows(con, "SELECT * FROM exam_dates WHERE id=?", (eid,))[0]
    official = "keine offizielle Quelle der Hochschule" not in e["trust_reasons"] if official is None else official
    ss = con.execute("SELECT quote_check,published FROM exam_date_sources WHERE exam_date_id=? AND listed=1", (eid,)).fetchall()
    why = ["Prüfungsplan der Hochschule" if official else "keine offizielle Quelle der Hochschule"]
    if len(ss) > 1:
        why.append(f"in {len(ss)} Plänen aufgeführt")
    why.append(f"Stand {date.fromisoformat(e['published']).strftime('%d.%m.%Y')}" if e["published"] else "Plan ohne Datum")
    why.append("Tabelle und Text stimmen überein" if e["review"] == "verified" else "noch zu prüfen")
    if con.execute("SELECT 1 FROM overrides WHERE entity_type='exam_date' AND entity_key=?", (f"{e['university_id']}|{e['key']}",)).fetchone():
        why.append("manuell korrigiert")
    trust = "low" if e["status"] == "conflicting" or not official else "high" if e["review"] == "verified" else "medium"
    con.execute("UPDATE exam_dates SET trust=?,trust_reasons=? WHERE id=?", (trust, dumps(why), eid))


def sources(con, unis: list[dict], ref: str | None = None) -> list[dict]:
    ids = [u["id"] for u in unis]
    return [dict(r) for r in con.execute(
        "SELECT d.semester,s.*,d.path,d.text_path,d.program,d.published,d.quality FROM sources s JOIN documents d ON d.id=s.document_id "
        f"WHERE s.type='pruefungsplan' AND s.university_id IN ({','.join('?' * len(ids))}) ORDER BY d.published IS NOT NULL,d.published,s.id", ids)
        if not ref or ref in (str(r["id"]), r["url"])]


def extract(con, unis: list[dict], ref: str | None = None) -> list[dict]:
    """Wertet lokal gespeicherte Prüfungspläne aus, ohne Internetzugriff."""
    by, out = {u["id"]: u for u in unis}, []
    for s in sources(con, unis, ref):
        uni = by[s["university_id"]]
        plan = read_plan(s)
        semester = s["semester"]
        if not semester and (m := re.search(r"(Winter|Sommer)semester\s+(20\d\d)(?:\s?[/–-]\s?(?:20)?(\d\d))?", "\n".join(p["text"] for p in load_text(s["text_path"])[:2]), re.I)):
            semester = f"WiSe {m[2]}/{m[3]}" if m[1].lower() == "winter" and m[3] else f"SoSe {m[2]}" if m[1].lower() == "sommer" else None
        if not semester and (m := re.search(r"\b(WiSe|WS|SoSe|SS)\s*(?:20)?(\d\d)(?:\s?/\s?(?:20)?(\d\d))?\b", "\n".join(p["text"] for p in load_text(s["text_path"])[:1])[:1500])):
            semester = f"WiSe 20{m[2]}/{m[3]}" if m[1][0] == "W" and m[3] else f"SoSe 20{m[2]}" if m[1][0] == "S" else None
        own = con.execute("SELECT d.program FROM documents d JOIN sources s ON s.document_id=d.id WHERE s.id=?", (s["id"],)).fetchone()
        for r in plan["listings"]:
            r["title"] = re.sub(r"^(?:Mon|Diens|Donners|Frei|Sams)tag\s+|^Mittwoch\s+", "", r["title"])  # Wochentag aus der Nachbarspalte
            if m := re.search(r"\s+(\d{5,6})$", r["title"]):  # Veranstaltungsnummer hinter dem Titel
                r["title"], r["code"] = r["title"][:m.start()], r["code"] or m[1]
            r["examiners"] = [x.strip() for e in r["examiners"] for x in re.split(r"(?<=\w)\s+(?=(?:Prof|Dr|PD)\b\.?)(?<!Prof\.\s)", e) if x.strip()] if any(e.count("Prof.") > 1 for e in r["examiners"]) else r["examiners"]
        if re.search(r"/Fachbereich_\w+/(?:np_\w+|[A-Z]{2,4}-ws\d\d-n)\.pdf", s["url"]):  # TH Brandenburg: Plan der Nachprüfungen
            for r in plan["listings"]:
                r["attempt"] = "retake"
        for r in plan["listings"]:  # Plan eines einzelnen Studiengangs: gilt für jede Zeile, Spaltenkürzel sind keine Studiengänge
            if m := re.search(r"^Mathematik \w+ \((Informatik|ACS)\)$", r["title"]):  # TH Brandenburg: gemeinsamer Plan zweier Studiengänge
                r["programs"] = [{"ACS": "Applied Computer Science"}.get(m[1], m[1])]
                continue
            r["programs"] = [own[0]] if own and own[0] else [x for x in r["programs"] if not re.fullmatch(r"ancode|lps|pl|pvl|st?po|mp|po", x, re.I)]
        names = {title_key(re.sub(r"\(.*?\)", "", x)) for m in rows(con, "SELECT name,aliases FROM modules WHERE university_id=?", (uni["id"],)) for x in [m["name"], *(m["aliases"] or [])]}
        keep = [r for r in plan["listings"] if title_key(r["title"]) in names or MATH.search(r["title"])]
        if not semester and (m := re.search(r"WiSe_?(20\d\d)[-_](?:20)?(\d\d)", s["url"])):
            semester = f"WiSe {m[1]}/{m[2]}"
        if not semester and (m := re.search(r"Prüfungsabschnitt \d\d\.0[1-3]\.\s?-\s?\d\d\.0[1-3]\.(20\d\d)", " ".join(p["text"] for p in load_text(s["text_path"])[:1]))):
            semester = f"WiSe {int(m[1]) - 1}/{m[1][2:]}"  # HTW Dresden
        if semester:  # Seiten mit den Terminen mehrerer Semester (TU Braunschweig)
            keep = [r for r in keep if in_period(r["date"], semester) and not re.search(r"Studienleistung|Klausureinsicht", r["title"])]
        res = {"source": s["id"], "semester": semester, "rows": plan["total"], "math": len(keep), "published": plan["published"]}
        if not plan["total"]:
            res["hint"] = "Keine Tabelle erkannt. Termine mit './research save' (type exam_date) erfassen"
        elif not semester:
            res["hint"] = "Dokument ohne Semester. Zuerst: ./research doc file ID --uni … --semester '…'"
        else:
            for r in keep:
                if not r["programs"] and s["program"] and not s["program"].lower().startswith("fakult"):
                    r["programs"] = [s["program"]]
            res |= ingest(con, uni, s, semester, keep, plan["published"])
            con.execute("UPDATE documents SET published=COALESCE(published,?) WHERE id=?", (plan["published"], s["document_id"]))
        out.append(res)
    return out


def from_record(con, uni: dict, rec, checked: list) -> dict:
    """Einzelner Termin aus './research save' (Webseite oder nicht lesbarer Plan)."""
    url, ev, state, page = checked[0]
    s = dict(con.execute("SELECT s.*,d.text_path,d.published,d.quality FROM sources s LEFT JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,)).fetchone() or {})
    if not s:
        raise UserError("Quelle zuerst abrufen: ./research fetch URL")
    r = {k: getattr(rec, k, None) for k in FACTS} | {"title": rec.title, "programs": rec.programs or [], "examiners": rec.examiners or [], "second_examiners": rec.second_examiners or [], "status": rec.status,
                                                       "page": page or 1, "quote": ev.quote, "agrees": False, "heading": None, "weekday": None, "notes": rec.notes}
    res = ingest(con, uni, s, rec.semester, [r], rec.published or s["published"], complete=False)
    return {"type": "exam_date", "label": f"{r['title']} {rec.semester}", "action": next((k for k, v in res.items() if v), "unverändert")}


# --- Aktualisieren ---------------------------------------------------------

def refresh(con, unis: list[dict], module_id: int | None = None, max_age_h: int = 20, discover: bool = True) -> list[dict]:
    """Ruft bekannte Pläne des laufenden und kommender Semester neu ab. Handbücher und Lehrmaterial bleiben unberührt."""
    from . import archive
    from .extract import extract_links
    from .fetch import FetchError, add_source, fetch
    cur, out = semester_key(current_semester()), []
    fresh = lambda at: at and (datetime.now(ZoneInfo("UTC")) - datetime.fromisoformat(at)) < timedelta(hours=max_age_h)
    for u in unis:
        plans = [s for s in sources(con, [u]) if semester_key(s["semester"]) >= cur]
        if module_id:
            ok = {r[0] for r in con.execute("SELECT x.source_id FROM exam_date_sources x JOIN exam_date_links l ON l.exam_date_id=x.exam_date_id WHERE l.kind='module' AND l.ref_id=?", (module_id,))}
            plans = [s for s in plans if s["id"] in ok] or plans
        res = {"university": u["slug"], "checked": 0, "updated": [], "failed": [], "new_links": []}
        for s in plans:
            if fresh(s["fetched_at"]):
                continue
            try:
                fetch(con, s["url"], u["id"], "pruefungsplan", refresh=True)
            except FetchError as e:
                res["failed"].append({"url": s["url"], "error": str(e)})
                continue
            res["checked"] += 1
            doc = con.execute("SELECT document_id FROM sources WHERE id=?", (s["id"],)).fetchone()[0]
            if doc != s["document_id"]:
                old = con.execute("SELECT * FROM documents WHERE id=?", (s["document_id"],)).fetchone()
                archive.file(con, u, str(s["id"]), type="pruefungsplan", semester=s["semester"], program=s["program"], title=old["title"], quality=s["quality"], rights=old["rights"])
                res["updated"].append({"url": s["url"], **extract(con, [u], str(s["id"]))[0]})
                con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (s["id"],))
            else:
                con.execute("UPDATE exam_dates SET last_checked=? WHERE id IN (SELECT exam_date_id FROM exam_date_sources WHERE source_id=?)", (now(), s["id"]))
        if discover and not module_id:
            known, wanted = {r[0] for r in con.execute("SELECT url FROM sources")}, re.compile(r"pr(ü|ue|u)e?fungs?(plaene|pläne|plan|termin)|klausur(plan|termin)", re.I)
            for p in con.execute("SELECT s.id,s.url,d.path,s.fetched_at FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.university_id=? AND s.type IN ('website','pruefungshinweise') AND d.path LIKE '%.html'", (u["id"],)).fetchall():
                links = lambda path: [x for x in extract_links((config.DOCUMENTS / path).read_bytes(), p["url"]) if wanted.search(x["url"] + " " + x["text"]) and x["url"].lower().split("?")[0].endswith((".pdf", ".html", ".xlsx"))]
                if not links(p["path"]):
                    continue  # nur Seiten, die schon einmal auf Prüfungspläne verlinkt haben
                if not fresh(p["fetched_at"]):
                    try:
                        fetch(con, p["url"], u["id"], refresh=True)
                    except FetchError as e:
                        res["failed"].append({"url": p["url"], "error": str(e)})
                        continue
                path = con.execute("SELECT d.path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.id=?", (p["id"],)).fetchone()[0]
                for x in links(path):
                    x["url"] = re.sub(r"\s", "%20", x["url"].strip())  # Leerzeichen in Links ließen sonst den ganzen Lauf abbrechen
                    if x["url"] not in known:
                        known.add(x["url"])
                        add_source(con, x["url"], u["id"], "pruefungsplan", x["text"] or None)
                        res["new_links"].append(x)
        out.append(res)
    return out


# --- Abfragen --------------------------------------------------------------

def current_semester(today: date | None = None) -> str:
    d = today or date.today()
    if 4 <= d.month <= 9:
        return f"SoSe {d.year}"
    y = d.year if d.month >= 10 else d.year - 1
    return f"WiSe {y}/{(y + 1) % 100:02d}"


def in_period(day: str, semester: str) -> bool:
    """Grobe Plausibilität: Prüfungen eines Semesters liegen zwischen Vorlesungsbeginn und kurz nach Semesterende."""
    y, half = semester_key(semester)[:2]
    if not y:
        return False
    start, end = (f"{y}-10-01", f"{y + 1}-04-30") if semester.startswith("WiSe") else (f"{y}-04-01", f"{y}-10-31")
    return start <= day <= end


def effective_status(e: dict, today: date | None = None) -> str:
    """'Vergangen' ergibt sich aus dem Datum und wird nie gespeichert, damit alte Termine nicht als kommend erscheinen."""
    if e["date"] and e["date"] < (today or date.today()).isoformat():
        return "past" if e["status"] != "cancelled" else "cancelled"
    return e["status"]


def listing(con, where: str = "1=1", args=(), today: date | None = None) -> list[dict]:
    """Termine mit allen Bezügen, für Dashboard, Bericht und Export."""
    t = today or date.today()
    out = rows(con, f"SELECT e.*,u.name AS university,u.short_name,u.slug,u.state FROM exam_dates e JOIN universities u ON u.id=e.university_id WHERE {where} ORDER BY e.date IS NULL,e.date,e.start_time,e.id", args)
    for e in out:
        ls = {}
        for r in con.execute("SELECT kind,label,ref_id,certain,note FROM exam_date_links WHERE exam_date_id=? ORDER BY kind,label,certain DESC,source_id", (e["id"],)):
            x = ls.setdefault((r["kind"], r["label"]), dict(r))  # mehrere Pläne, ein Bezug
            if r["note"] and x["note"] and r["note"] not in x["note"] and not x["certain"]:
                x["note"] += ". " + r["note"]
        ls = list(ls.values())
        e["modules"] = [x | dict(con.execute("SELECT name,code FROM modules WHERE id=?", (x["ref_id"],)).fetchone()) for x in ls if x["kind"] == "module"]
        e["programs"] = [x | {"name": (con.execute("SELECT name||' '||degree FROM programs WHERE id=?", (x["ref_id"],)).fetchone() or [None])[0]} for x in ls if x["kind"] == "program"]
        e["examiners"] = [x for x in ls if x["kind"] == "examiner"]
        e["second_examiners"] = [x for x in ls if x["kind"] == "second_examiner"]
        e["sources"] = rows(con, "SELECT x.*,s.url,s.title,s.fetched_at FROM exam_date_sources x JOIN sources s ON s.id=x.source_id WHERE exam_date_id=? ORDER BY x.published DESC", (e["id"],))
        e["changes"] = [dict(r) for r in con.execute("SELECT at,field,old,new,note FROM exam_date_changes WHERE exam_date_id=? ORDER BY id DESC", (e["id"],))]
        e["weekday"], e["effective_status"] = weekday(e["date"]), effective_status(e, t)
        e["days_left"] = (date.fromisoformat(e["date"]) - t).days if e["date"] else None
        e["week"] = "%d-W%02d" % date.fromisoformat(e["date"]).isocalendar()[:2] if e["date"] else None
        e["starts_at"] = datetime.fromisoformat(f"{e['date']}T{e['start_time']}").replace(tzinfo=ZoneInfo(TZ)).isoformat() if e["date"] and e["start_time"] else e["date"]
        e["overridden"] = [r[0] for r in con.execute("SELECT field FROM overrides WHERE entity_type='exam_date' AND entity_key=?", (f"{e['university_id']}|{e['key']}",))]
    return out
