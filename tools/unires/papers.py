"""Klausuren automatisch auswerten: Kopfdaten, Aufgaben, Punkte und Themen. Ohne KI, ohne Aufgabentext zu speichern."""

import json
import re
import unicodedata
from functools import lru_cache

from . import config
from .db import tx

MONTHS = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
TASK = re.compile(r"(?m)^[ \t]*Aufgabe[ \t]+(\d{1,2})\b(?![ \t]+\d{1,2}[ \t]+\d)[ \t:.]*(?:\(?[ \t]*(?:ca\. ?)?(\d{1,3}(?:[.,]\d)?(?:[ \t]*\+[ \t]*\d{1,2})*)[ \t]*(?:Punkte?|P\b|Pkt)|[^\n]{0,70}?\(?(?<![\d.,])(\d{1,3}(?:[.,]\d)?)[ \t]*(?:Punkte?|Pkt)\b)")


@lru_cache(maxsize=1)
def terms():
    d = json.loads((config.ROOT / "config" / "exam_terms.json").read_text(encoding="utf-8"))
    norm = lambda s: unicodedata.normalize("NFKC", s)
    return [(re.compile(norm(p), re.I), t, label) for p, t, label in d["terms"]], re.compile(d["proof"], re.I), re.compile(d["choice"], re.I)


def _semester(day: int, month: int, year: int) -> str:
    """Prüfungszeitraum: Januar bis März (und Oktober bis Dezember) gehört zum Winter, sonst Sommer."""
    if month <= 3:
        return f"WiSe {year - 1}/{year % 100:02d}"
    return f"WiSe {year}/{(year + 1) % 100:02d}" if month >= 10 else f"SoSe {year}"


SEVERAL = {"optimization_1d": "multivariable_extrema", "derivative_rules": "partial_derivative", "definite_integral": "double_triple_integrals"}
SPECIAL = {"laplace_transform", "ode_systems", "pde", "fourier_series"}  # wichtiger als die allgemeinen Begriffe zu Differentialgleichungen
SEVERAL_LABEL = {"multivariable_extrema": "Extremstellen mehrerer Veränderlicher", "partial_derivative": "Funktionen mehrerer Veränderlicher ableiten", "double_triple_integrals": "Über ebene Bereiche integrieren"}


def _heading(text: str) -> str:
    """„1. Aufgabe (Komplexe Zahlen)      (3 Punkte)“ in die Form „Aufgabe 1 (Komplexe Zahlen) (3 Punkte)“ bringen."""
    text = re.sub(r"(?m)^[ \t]*(\d{1,2})\.[ \t]*(\(\d{1,2}(?:[.,]\d)? Punkte?\))", r"Aufgabe \1 \2", text)  # „1. (9.5 Punkte)“ (Kassel)
    text = re.sub(r"(?m)^[ \t]*A(\d{1,2})\)[ \t]+\(([^()\n]*(?:\([^()\n]*\))?[^()\n]*)\)[ \t]*$", r"Aufgabe \1", text)  # „A1) (Kurvenintegrale)“, Punkte am Ende (Erlangen)
    return re.sub(r"(?m)^[ \t]*(\d{1,2}) ?\.[ \t]*Aufgabe\b[ \t:]*([^\n]*)", lambda m: f"Aufgabe {m[1]} " + re.sub(r"[ \t]{2,}", " ", m[2]), text)


def _points_below(pages: list[dict]) -> list[dict]:
    """Stehen die Punkte erst am Ende der Aufgabe („(8 Punkte)“ allein in der Zeile), kommen sie in die Überschrift."""
    head = r"(?m)^[ \t]*Aufgabe[ \t]+(\d{1,2})[ \t:.]*$"
    if any(TASK.search(p["text"]) for p in pages) or not any(re.search(head, p["text"]) for p in pages):
        return pages
    whole = "\f\n".join(p["text"] for p in pages)
    marks = list(re.finditer(head, whole))
    for i, m in reversed(list(enumerate(marks))):
        body = whole[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(whole)]
        pts = re.findall(r"(?m)^[ \t]*\((?:[\d+ ]+=[ ]*)?(\d{1,3}) Punkte\)[ \t\f]*$", body)
        if len(pts) != 1:
            return pages  # ohne Punkte zu jeder Aufgabe wäre die Auswertung lückenhaft
        whole = f"{whole[:m.start()]}Aufgabe {m[1]} ({pts[0]} Punkte){whole[m.end():]}"
    return [p | {"text": x} for p, x in zip(pages, whole.split("\f\n"))]


def _points_from_cover(pages: list[dict]) -> list[dict]:
    """Stehen die Punkte nur in der Tabelle auf dem Deckblatt („1   Grenzwerte   12“), kommen sie in die Überschriften der Aufgaben."""
    if any(TASK.search(p["text"]) for p in pages):
        return pages
    cover = {}
    for p in pages:
        if t := re.search(r"(?s)max\. Punktzahl[^\n]*\n(.*?)Punktzahl Gesamt", p["text"]):
            cover |= {m[1]: m[2] for m in re.finditer(r"(?m)^[ \t]*(\d{1,2})[ \t]{2,}\S.*?[ \t]{2,}(\d{1,2})[ \t]*$", t[1])}
    head = r"(?m)^[ \t]*Aufgabe[ \t]+(\d{1,2})\b[ \t]*(?!\(Forts)([^\n]{0,70})$"
    found = {m[1] for p in pages for m in re.finditer(head, p["text"])}
    if not cover and (t := re.search(r"(?m)^[ \t]*Aufgabe((?:[ \t]+\d{1,2}){3,})[ \t]+Σ[ \t]*$\n(?:.*\n){0,4}?[ \t]*Mögliche Punkte((?:[ \t]+\d{1,2}){3,})[ \t]+(\d{2,3}) ?\+ ?(\d{1,2})[ \t]*$", pages[0]["text"])):
        nums, pts = t[1].split(), t[2].split()  # waagerechte Tabelle, Summe mit Zusatzpunkten „70+4“ (HTW Dresden)
        if len(nums) == len(pts) and sum(map(int, pts)) == int(t[3]) + int(t[4]):
            cover = dict(zip(nums, pts))
            head = r"(?m)^[ \t]*Aufgabe[ \t]+(\d{1,2})(?:\.(?=[ \t]+[A-Z])|[ \t]*$)([^\n]*)$"
            found = {m[1] for p in pages for m in re.finditer(head, p["text"])}
    if not cover or set(cover) != found:
        return pages  # Tabelle und Aufgaben müssen genau zusammenpassen
    return [p | {"text": re.sub(head, lambda m: f"Aufgabe {m[1]} ({cover[m[1]]} Punkte) {m[2]}", p["text"])} for p in pages]


def _numbered(pages: list[dict]) -> list[dict]:
    """„Drei Punkte pro Aufgabe“, darunter nur „1. … 2. …“ in fortlaufender Zählung (Hochschule Bielefeld)."""
    words = {"Zwei": 2, "Drei": 3, "Vier": 4, "Fünf": 5}
    m = re.search(rf"({'|'.join(words)}) Punkte (?:pro|je) Aufgabe", pages[0]["text"])
    if not m:
        return pages
    n, out = 1, []
    for p in pages:
        rows = []
        for ln in p["text"].split("\n"):
            if re.match(rf"\s*{n}\.\s", ln):
                ln, n = f"Aufgabe {n} ({words[m[1]]} Punkte)\n{ln.split('.', 1)[1]}", n + 1
            rows.append(ln)
        out.append(p | {"text": "\n".join(rows)})
    return out


def grouped(pages: list[dict]) -> list[dict]:
    """Übungsblätter mit „Seminargruppe A“ und darunter nur „1. … 2. …“ je Gruppe (Hochschule Bielefeld): durchgehend zählen."""
    if not re.search(r"^\s*Seminargruppe [A-Z]\s*$", pages[0]["text"], re.M):
        return pages
    n, total, out = 1, 0, []
    for p in pages:
        rows = []
        for ln in p["text"].split("\n"):
            if re.match(r"\s*Seminargruppe [A-Z]\s*$", ln):
                n = 1
            elif re.match(rf"\s*{n}\.\s", ln):
                n, total = n + 1, total + 1
                ln = f"Aufgabe {total}\n{ln.split('.', 1)[1]}"
            rows.append(ln)
        out.append(p | {"text": "\n".join(rows)})
    return out


def tasks(pages: list[dict]) -> list[dict]:
    """Aufgaben mit Punkten und Themen. Themen sind nach Zahl der Treffer geordnet, das erste ist das Hauptthema."""
    vocab, proof, choice = terms()
    marks = [(p["page"], p["text"], m) for p in pages for m in TASK.finditer(p["text"])]
    whole, pos = "", {}
    for p in pages:
        pos[p["page"]] = len(whole)
        whole += p["text"] + "\n"
    out = {}
    for i, (page, _, m) in enumerate(marks):
        a = pos[page] + m.start()  # die Überschrift nennt oft schon das Thema
        b = pos[marks[i + 1][0]] + marks[i + 1][2].start() if i + 1 < len(marks) else len(whole)
        text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", re.sub(r"-\n\s*(?=[a-zäöü])", "", whole[a:b])))
        ask = re.split(r"\b(?:Muster)?[Ll]ösung(?:svorschlag|shinweise?)?\s?:", text)[0]  # bei Musterlösungen zählt die Aufgabe, nicht der Rechenweg
        text = ask if len(ask) > 60 else text
        # Aussagen zum Ankreuzen streifen viele Themen: Sie zählen, bestimmen aber nicht das Hauptthema.
        core = re.sub(r"Bei dieser Ankreuzaufgabe.*?(?=\s[a-h]\)\s|$)", " ", text)
        title = unicodedata.normalize("NFKC", whole[a:].split("\n", 1)[0])  # die Überschrift nennt das Thema, wenn es eine gibt
        hits, special = {}, set()
        for rx, topic, label in vocab:
            if n := sum(1 for _ in rx.finditer(text)):
                if core != text and (c := sum(1 for _ in rx.finditer(core))):
                    n += 3 * c
                n += 2 * bool(rx.search(title))
                if topic in SPECIAL and rx.search(core):
                    special.add(topic)
                h = hits.setdefault(topic, [0, [], rx.search(text)[0].strip()])
                h[0] += n
                h[1].append(label)
                if len(h[2]) < 3:  # als Zitat zu kurz, z. B. „i2“
                    h[2] = next((x[0].strip() for x in rx.finditer(text) if len(x[0].strip()) >= 3), h[2])
        if re.search(r"\bR ?[23n] ?→|∈ ?R ?2\b|\b[fgWz] ?\([a-zA-Z] ?, ?[a-zA-Z](?: ?, ?[a-z])?\)", text):  # Funktionen mehrerer Veränderlicher
            for one, several in SEVERAL.items():
                if one in hits:
                    h = hits.pop(one)
                    old = hits.setdefault(several, [0, [], h[2]])
                    old[0], old[1] = old[0] + h[0], old[1] + [SEVERAL_LABEL[several]]
        n = m[1]
        if n in out:
            continue
        # Werkzeug und Rechengrundlage sind Nebenthemen, wenn die Aufgabe etwas Spezielleres prüft.
        side = {"math_software", "function_properties", "matrix_operations", "ode_basics", "ode_linear_first"} | ({"ode_linear_higher", "continuity"} if special else set())
        order = sorted(hits, key=lambda t: (t in side and len(hits) > 1, -hits[t][0]))
        if hits.keys() & {"least_squares", "linear_regression"}:  # „Fehlerquadrate … minimal“ ist keine Extremwertaufgabe
            hits.pop("optimization_1d", None)
            order = [k for k in order if k != "optimization_1d"]
        words = {t: h[2] for t, h in hits.items()}
        mixed = re.search(r"wahr oder falsch", title, re.I)  # zehn Aussagen zu zehn Themen: keines ist das Hauptthema
        out[n] = {"words": words, "number": n, "points": sum(float(x.replace(",", ".")) for x in (m[2] or m[3]).split("+")), "page": page, "topics": [{"topic": t, "role": "main" if not mixed and (k == 0 or (t not in side and hits[t][0] >= max(2, hits[order[0]][0] * .5))) else "secondary"} for k, t in enumerate(order)][:6],
                  "description": "; ".join(dict.fromkeys(lb for t in order[:6] for lb in hits[t][1]))[:290],
                  "task_types": [k for k, on in (("calculation", True), ("proof", bool(proof.search(text))), ("multiple_choice", bool(mixed or choice.search(text)))) if on]}
    return list(out.values())


PLAIN = (r"[ \t]*(?:Name:[ \t]+)?(?:Aufgabe|Problem|Exercise)[ \t]+(?:[IVX]+\.\d{1,2})\b",  # „Aufgabe II.3“, durchgehend gezählt (Aachen)
         r"[ \t]*(?:Name:[ \t]+)?(?:Aufgabe|Problem|Exercise)[ \t]+[A-H]?(\d{1,2})(?![\d/]| ?[-–] ?\d)",
         r"[ \t]*\((\d{1,2})\)[ \t]+(?=\S)", r"[ \t]*\d{1,2}\.(\d{1,2})\.[ \t]+(?=[A-ZÄÖÜ])", r"[ \t]*(\d{1,2})[.)](?![\d)])[ \t]*")


SHEET = (r"[ \t]*[ÜHVAZ][ ]?(\d{1,3})[*.]?[ \t]+(?=\S)", r"(\d{1,2})(?=[ \t]*$|[ \t]{2})")  # „Ü13  (a) …“ (Dresden), Nummer allein am linken Rand (Bonn)


def _plain(pages: list[dict], sheet: bool = False) -> list[dict]:
    """Überschriften ohne lesbare Punkte, nur wenn sonst keine Aufgabe erkannt ist. Gezählt wird lückenlos ab 1, Punkte bleiben 0 (unbekannt).

    Übungsblätter (sheet) zählen oft über das Semester weiter, dort gilt die erste Nummer als Anfang.
    Beginnt die Zählung nach der letzten Aufgabe neu (angehängte Lösungen), endet der Text dort."""
    if any(TASK.search(p["text"]) for p in pages):
        return pages
    for k, form in enumerate(PLAIN + SHEET * sheet):
        n, out, ended, base = 0, [], False, 0
        for p in pages:
            rows = []
            for ln in p["text"].split("\n"):
                m = None if ended else re.match(form, ln)
                if m and re.match(r"[ \t]*(?:\d{1,2}[ \t]+){2,}\d{1,2}[ \t]*$", ln[m.end():]):
                    m = None  # Kopfzeile der Punktetabelle
                if m and re.match(rf"[. ]*(?:(?:U[̈¨]|Ü)[ ]*bung|Uebung|Blatt|Aufgabenblatt|Serie|Tutorium|Vorlesung|{'|'.join(MONTHS)})", ln[m.end():]):
                    m = None  # „3. Übungsblatt“, „7. November“
                if m and sheet and k and not n:
                    base = int(m[1]) - 1
                if m and (k == 0 or int(m[1]) == base + n + 1):
                    n += 1
                    rest = ln[m.end():].lstrip(" .:")
                    pts = re.match(r"\((\d{1,2}(?:[ ]?[+,][ ]?\d{1,2})*)(?:[ ]?=[ ]?\d+)?[ ]*(?:Punkte|Punkt|points|PUNKTE|Pkt\.?|P\.?)?\)", rest)
                    total = sum(map(int, re.findall(r"\d+", pts[1]))) if pts else 0
                    ln = f"Aufgabe {n} ({total} Punkte) {rest}"
                elif m and k and int(m[1]) == 1 and n >= 4 and (p["page"], len(rows)) > (last[0] + 1, 0):
                    ended = True
                if ended:
                    break
                if ln.startswith(f"Aufgabe {n} ("):
                    last = (p["page"], len(rows))
                rows.append(ln)
            out.append(p | {"text": "\n".join(rows)})
        if n >= (2 if k < 2 else 3 if sheet else 4):
            return out
    return pages


def read(text_path: str) -> dict:
    from .extract import load_text
    pages = _plain(_points_from_cover(_points_below(_numbered([p | {"text": _heading(p["text"])} for p in load_text(text_path)]))))
    head = unicodedata.normalize("NFKC", pages[0]["text"])
    line = lambda r: (lambda m: (re.sub(r"\s+", " ", m[1]).strip(), re.sub(r"\s+", " ", m[0]).strip()) if m else None)(re.search(r, head))
    d = re.search(rf"(\d{{1,2}})\. ({'|'.join(MONTHS)}|Feburuar) (20\d\d)", head)  # der Tippfehler steht so auf einer Klausur der HTW Dresden
    n = None if d else re.search(r"(?m)(?:^|\s)(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d)[ \t]*(?::.*)?$", head)  # „30.08.2019“
    term = _semester(int(d[1]), [m[:3] for m in MONTHS].index(d[2][:3]) + 1, int(d[3])) if d else _semester(*map(int, n.groups())) if n and int(n[2]) <= 12 else None
    d = d or (n and [n[0].strip()])
    if not term and (s := re.search(r"(Winter|Sommer)semester\s+(20\d\d)(?:\s?/\s?(?:20)?(\d\d))?", head)) and (s[1] == "Sommer" or s[3]):
        term = f"WiSe {s[2]}/{s[3]}" if s[1] == "Winter" else f"SoSe {s[2]}"
    if not term and (s := re.search(r"\b(WiSe|WS|SoSe|SS) ?(?:20)?(\d\d)(?: ?/ ?(?:20)?(\d\d))?(?!\d)", head)) and (s[1][0] == "S" or s[3]):  # „WS 2011/2012“, „SoSe 2024“
        term = f"WiSe 20{s[2]}/{s[3]}" if s[1][0] == "W" else f"SoSe 20{s[2]}"
    return {"semester": term, "date": d and d[0],
            "examiners": line(r"Prüfer(?:in|innen)?:?[ \t]+(\S.*)"), "programs": line(r"Studiengang:?[ \t]+(\S.*)"), "duration": line(r"Bearbeitungszeit:?[ \t]+(\d+) ?Min") or line(r"Bearbeitungszeit für die Klausur beträgt (\d+) Min") or line(r"Klausurdauer:[ \t]+(?:2 x )?(\d+) min") or line(r"(?:Sie haben (?:zwei Stunden \(= )?|Dauer:?[ \t]+)(\d+) ?Min"),
            "points": line(r"(?:Gesamtpunktzahl|Punktzahl Gesamt):[ \t]+(\d+)") or line(r"(?m)Punkte:[ \t]+(\d+)[ \t]*$") or line(r"(?:im Total|insgesamt|maximal|Klausur sind)\s+(\d{2,3})\s+Punkte") or line(r"mindestens\s+\d+\s+von\s+(\d{2,3})\s+Punkten") or line(r"\d+\s+von\s+(\d{2,3})\s+Punkten\s+bestanden") or line(r"sind\s+\d+/(\d{2,3})\s+Punkte\s+hinreichend"), "aids": line(r"Zugelassene Hilfsmittel:?[ \t]*(\S.*)"), "tasks": tasks(pages)}


def cover_lecturer(text_path: str) -> str | None:
    """Lehrperson vom Kopf der Klausur: „Doz.: A. Muster-Beispiel, …“, sonst die erste Zeile, die mit einem Titel beginnt. Assistenz zählt nicht."""
    from .extract import load_text
    lines = [x for x in unicodedata.normalize("NFKC", load_text(text_path)[0]["text"]).split("\n") if x.strip()][:14]
    name = r"((?:[A-ZÄÖÜ](?:\.|[a-zäöüß]+)[- ]?){1,3}[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)"
    title = r"(?:(?:apl\. ?)?Prof\.|PD|Priv\.-Doz\.|Dr\.)[ ]*(?:(?:Dr\.|rer\.|nat\.|habil\.|h\. ?c\.)[ ]*)*"
    for form in (rf"\s*(?:Doz|Dozent|Dozentin|Dozierende)\.?:[ ]*(?:{title})?{name}(?![\w-])", rf"\s*{title}{name}(?![\w-])",
                 rf".*\b(?:Universität|Institut|TU)\b.*?[ ]{title}{name}[ ]*$", rf"\s*(?=[A-ZÄÖÜ]\.){name}(?:, [^\d]*)?[ ]+\d{{1,2}}\.[ ]?(?:\d{{1,2}}\.|{'|'.join(MONTHS)})"):  # „G. Muster   17. Juli 2019“
        for x in lines:
            if m := re.match(form, x):
                return re.sub(r"\s+", " ", m[1]).strip()
    return None


def ensure_lecturer(con, uni: dict, src: dict, name: str | None) -> str | None:
    """Lehrperson der Klausur oder des Blatts. Unbekannte werden angelegt, wenn das Dokument sie mit Vornamen oder Initialen nennt, sonst None."""
    from .extract import load_text
    from .store import check_quote, find_lecturer, save
    if not name or find_lecturer(con, uni["id"], name):
        return name or None
    last = name.split()[-1]
    head = unicodedata.normalize("NFKC", "\n".join(p["text"] for p in load_text(src["text_path"])[:1]))
    title = r"(?:(?:apl\.|Prof\.|PD|Priv\.-Doz\.|Dr\.|rer\.|nat\.|habil\.|h\.|c\.|Professor)[ ]*)+"
    m = re.search(rf"({title})?((?:[A-ZÄÖÜ](?:\.|[a-zäöüß]+)[- ]*){{1,3}}{re.escape(last)})\b", head)
    if not m or name[0] != m[2][0] and len(name.split()) > 1:
        return None
    full = name if len(name.split()) > 1 and len(name.split()[0].rstrip(".")) > 1 else re.sub(r"\s+", " ", m[2]).strip()
    quote = re.sub(r"\s+", " ", m[0]).strip()
    if check_quote(src["text_path"], 1, quote)[0] != "passed":
        return None
    if not find_lecturer(con, uni["id"], full):
        save(con, json.dumps({"university": uni["slug"], "records": [{"type": "lecturer", "name": full, "evidence": [{"fields": ["name"], "source": src["url"], "page": 1, "quote": quote}]}]}, ensure_ascii=False))
    return full


def analyse(con, uni: dict, src: dict, module: str, programs: list[str] | None = None, lecturer: str | None = None, exam_type: str = "past_exam", title: str | None = None, dry: bool = False, only: str | None = None, semester: str | None = None) -> str:
    """Eine Klausur auswerten und speichern. Verworfen wird, was sich nicht selbst bestätigt (Punktsumme, Themen)."""
    from .extract import load_text
    from .store import check_quote, save
    e = read(src["text_path"])
    e["semester"] = e["semester"] or semester  # sonst laut Seite, auf der die Klausur verlinkt ist
    if only:  # eine Datei enthält die Klausuren zweier Module, z. B. Aufgaben 1-4 und 5-8
        whole, lo, hi = sum(t["points"] for t in e["tasks"]), *map(int, only.split("-"))
        e["tasks"] = [t for t in e["tasks"] if lo <= int(t["number"]) <= hi]
        part = sum(t["points"] for t in e["tasks"])
        if e["points"] and float(e["points"][0]) in (whole, part, whole - part):
            e["points"] = (f"{part:g}", e["points"][1])
    total, pts = sum(t["points"] or 0 for t in e["tasks"]), e["points"] and float(e["points"][0])
    if pts and (z := re.search(r"insgesamt\s+\d+\s+Punkte\D{0,5}(\d{1,2}) davon sind Zusatzpunkte", load_text(src["text_path"])[0]["text"])) and total == pts - int(z[1]):
        pts = total  # Zusatzpunkte sind keiner Aufgabe zugeordnet
    for t in e["tasks"]:
        t["points"] = t["points"] or None
    qs = [t for t in e["tasks"] if t["topics"]]
    lost = [t["number"] for t in e["tasks"] if not t["topics"]]
    line = f"{src['id']} {src['url'].rsplit('/', 1)[-1]} | {e['semester']} | {len(qs)}/{len(e['tasks'])} Aufgaben | {total:g}/{pts or 0:g} P. | " + " · ".join(f"{t['number']}:" + ",".join(x["topic"] for x in t["topics"] if x["role"] == "main") for t in qs)
    if not qs:
        return line + " | NICHT GESPEICHERT: keine Aufgabe erkannt"
    if pts and total and abs(total - pts) > 2:
        return line + " | NICHT GESPEICHERT: Punktsumme passt nicht"
    if dry:
        return line
    lecturer = ensure_lecturer(con, uni, src, lecturer) or ensure_lecturer(con, uni, src, cover_lecturer(src["text_path"]))
    name = title or f"Klausur {module}" + (f", {e['date']}" if e["date"] else "")
    same = con.execute("SELECT e.id FROM exams e JOIN modules m ON m.id=e.module_id WHERE m.university_id=? AND (m.name=? OR m.code=?) AND e.title=? AND e.exam_type=? AND e.semester IS ? AND e.source_id<>?",
                       (uni["id"], module, module, name, exam_type, e["semester"], src["id"])).fetchone()
    if same:  # zweite Klausur ohne eigenes Datum im selben Semester, etwa die Nachklausur
        name += f" ({src['url'].rsplit('/', 1)[-1][:60]})"
    ok = lambda q: q and check_quote(src["text_path"], 1, q)[0] == "passed"
    ev = [{"fields": [f], "source": src["url"], "page": 1, "quote": q} for f, q in (("semester", e["date"]), ("duration_min", e["duration"] and e["duration"][1]), ("points", e["points"] and e["points"][1]), ("aids", e["aids"] and e["aids"][1][:290]), ("lecturer", e["examiners"] and e["examiners"][1] if lecturer else None)) if ok(q)]
    if not ev and (h := re.search(r"Aufgabe\s+\d{1,2}[^\n]{0,40}?\d+\s*Punkte?\)?", "\n".join(p["text"] for p in load_text(src["text_path"])))):  # kein Deckblatt
        ev = [{"fields": ["title"], "source": src["url"], "page": qs[0]["page"], "quote": re.sub(r"\s+", " ", h[0])}]
    if not ev:  # Überschrift ohne Punkte: die Zeile, die das Dokument als Klausur ausweist, sonst die erste
        first = [re.sub(r"\s+", " ", x).strip()[:200] for x in load_text(src["text_path"])[0]["text"].split("\n")]
        first = sorted((x for x in first if len(x) > 8), key=lambda x: not re.search("klausur|exam|test", x, re.I))
        ev = [{"fields": ["title"], "source": src["url"], "page": 1, "quote": q} for q in first if ok(q)][:1]
    seen = {}  # Themenbeleg: nur der Fachbegriff als Zitat, nie der Aufgabentext
    for t in qs:
        words = t.pop("words")
        for x in t["topics"]:
            if x["role"] == "main" and len(words[x["topic"]]) >= 3 and (hit := check_quote(src["text_path"], t["page"], words[x["topic"]]))[0] == "passed":
                seen.setdefault(x["topic"], {"topic": x["topic"], "quote": words[x["topic"]][:120], "page": hit[1], "occurrences": 0})["occurrences"] += 1
    rec = {"type": "exam", "module": module, "title": name, "exam_type": exam_type, "access": "public", "questions": qs, "evidence": ev, "notes": "Automatisch ausgewertet, Aufgaben ohne erkanntes Thema: " + (", ".join(lost) or "keine"),
           **{k: v for k, v in (("semester", e["semester"]), ("lecturer", lecturer), ("programs", programs), ("duration_min", e["duration"] and int(e["duration"][0])), ("points", pts), ("aids", e["aids"] and e["aids"][0][:200])) if v}}
    last = con.execute("SELECT COALESCE(MAX(id),0) FROM evidence").fetchone()[0]
    kind = "past_exam" if exam_type == "past_exam" else "practice_exam"
    recs = [rec] + ([{"type": "topics", "module": module, "source": src["url"], "kind": kind, "items": list(seen.values()), **({"lecturer": lecturer} if lecturer else {}), **({"semester": e["semester"]} if e["semester"] else {})}] if seen else [])
    with tx(con):
        con.execute("DELETE FROM topic_evidence WHERE source_id=? AND review_note LIKE 'automatisch:%' AND module_id=(SELECT id FROM modules WHERE university_id=? AND (name=? OR code=?))", (src["id"], uni["id"], module, module))
    save(con, json.dumps({"university": uni["slug"], "records": recs}, ensure_ascii=False))
    with tx(con):
        con.execute("UPDATE evidence SET review='verified',review_note='automatisch: Wert steht im Zitat aus dem Deckblatt' WHERE id>? AND source_id=? AND quote_check='passed'", (last, src["id"]))
        con.execute("UPDATE topic_evidence SET review='verified',review_note='automatisch: Fachbegriff steht in der Klausuraufgabe' WHERE source_id=? AND quote_check='passed' AND review='open'", (src["id"],))
        con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (src["id"],))
    return line
