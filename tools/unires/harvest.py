"""Wertet ein Modulhandbuch ohne KI aus: findet Mathematikmodule, liest Eckdaten und ordnet Inhalte dem Themenkatalog zu.
Jede Angabe trägt ein wörtliches Zitat. Was die Regeln nicht sicher erkennen, bleibt leer."""
import json
import re
import unicodedata
from functools import lru_cache

from . import config
from .db import now, rows, tx
from .textutil import person_key, title_key

NUMBERING = re.compile(r"^(?:modul(?:name|bezeichnung|titel)?\s*:?\s+)?(?:[A-Z]{0,3}\s?\d+(?:\.\d+)*\.?[:)]?\s+)?(?:\w{1,6}[-.]\w[\w.-]*\d[\w.-]*:?\s+)?", re.I)
TITLE = re.compile(
    r"^((wirtschafts|ingenieur|informatik|höhere|angewandte|applied|engineering|business)?[ -]?(mathemati(k|cs|sche (grundlagen|methoden)))|(wirtschafts|ingenieur|wirtschaftsinformatik-)mathematik|höhere mathematik|angewandte mathematik|applied mathematics|"
    r"(logik und )?diskrete (mathematik|strukturen)|discrete (mathematics|structures)|(grundlagen der |einführung in die )?(analysis|lineare algebra|stochastik|statistik|numerik|numerische mathematik)|"
    r"(einführung in die |introduction to )?(calculus|linear algebra|statistics|probability|stochastics|numerical (analysis|mathematics|methods))|numerische (methoden|verfahren|mathematik)|"
    r"wahrscheinlichkeits(rechnung|theorie)|(gewöhnliche |einführung in partielle )?differentialgleichungen|funktionentheorie|funktionalanalysis|kommutative algebra|algebra$|geometrie|differentialgeometrie|(topologie|maßtheorie) und [\w ]*|optimierung|(induktive|deskriptive|angewandte|mathematische) statistik|statistische methoden)\b", re.I)
NOT_TITLE = re.compile(r"seminar|praktikum|project|projekt|thesis|\bmaster|vorkurs|brückenkurs|tutori|didakt|schwerpunkt|\.{4}|(\. ){4}|unterricht|kenntnisse|geschichte|wahlpflicht|modulgruppe|vertiefung|gymnasial|vermittel|eingeübt|empfohlen|\b(wird|werden|sind|ist|sollte\w*|o\. ä\.|und|sowie|der|die|in|für|mit|of|and|or|oder|bis|sowie)$|\b(wird|werden|sind|ist)\b|[;•,/]|[a-zäöü]{3}[.:]$", re.I)
LABELS = re.compile(r"\b(inhalte?|contents?|ects|leistungspunkte|credits?|cps?|literatur\w*|modulverantwortliche\S*|verantwortliche\S*|dozent\w*|lehrende\S*|lernziele|lernergebnisse?|qualif\w*ziele?|ziele|"
                    r"prüfung\w*|voraussetzung\w*|sws|lehrform\w*|lehrsprache|workload|arbeitsaufwand|turnus|learning outcomes?)\b", re.I)
CONTENT = re.compile(r"^\s*((?:lehr|modul|lern)?inhalte?(?: des (?:teil)?moduls)?|(?:module |course )?contents?|inhalte? */ *contents?)\b(?: \([^)]*\))?\s*:?\s*(.*)$", re.I)
STOP = re.compile(r"^\s*(literatur|empfohlene|lernziel|lernergebnis|lernform|qualif|ziele?\b|kompetenz|angestrebte|medien|voraussetz|vorkenntn|lehr(form|methode|- ?und|veranst|spra)|prüfung|studien|zuordn|angebot|workload|arbeitsauf|verwend|"
                  r"modulverant|modulhandb|modulkat|dozent|sprache|turnus|form (der|und)|art der|benotung|bemerk|sonstig|hinweis|unterrichtsspr|learning|objective|literature|recommended|examin|assessment|prerequisite|teaching|media|leistungsn|"
                  r"zugeordnete|stand:|ects|bezug zur|bonus|teilnahme|name des)", re.I)
PERSON = re.compile(r"((?:(?:apl\. |Hon\.-|Jun\.-)?Prof\.|PD|Dr\.|Dipl\.-\S+)(?:[ -]*(?:Dr|rer|nat|habil|Ing|phil|h|c|sc|math|pol|oec|techn)\.(?:-Ing\.)?|\s*\(?[A-Z]{2,4}\)?(?=\s+[A-Z]))*)\s+((?:[A-ZÄÖÜ][\w'-]+|[A-Z]\.|von|van|der|de|zu)(?:[ ](?:[A-ZÄÖÜ][\w'-]+|[A-Z]\.|von|van|der|de|zu))+)")


FIRST_NAMES = set("Alexander Andrea Andreas Angelika Anna Armin Barbara Benjamin Bernd Bernhard Birgit Brigitte Christian Christina Christoph Claudia Clemens Daniel David Dieter Dirk Elisabeth Eva Fabian Felix Florian Frank "
                  "Franz Fritz Gabriele Georg Gerhard Gerold Günter Hans Harald Heike Helmut Holger Ingo Jan Joachim Jochen Johannes Jonas Jörg Josef Julia Jürgen Kai Karl Karsten Katharina Klaus Lars Lukas Manfred Marco Marcus Maria Markus "
                  "Martin Matthias Max Maximilian Michael Moritz Nicole Niklas Nils Norbert Oliver Otto Patrick Paul Peter Petra Philipp Rainer Ralf Reinhard Robert Roland Rolf Rudolf Sabine Sandra Sebastian Simon Stefan Stefanie Steffen "
                  "Stephan Susanne Sven Thomas Thorsten Tim Tobias Tomas Ulrich Ulrike Ursula Uwe Volker Walter Werner Wolfgang Yvonne".split())
SEVERAL = re.compile(r"mehrdimensional|skalarfeld|vektorfeld|mehrerer (reeller )?(variable|veränderlich)|several variables", re.I)
SINGLE = re.compile(r"eindimensional|einer (reellen )?(variable|veränderlich)|kurvendiskussion|folgen", re.I)
LIFT = {"optimization_1d": "multivariable_extrema", "taylor_polynomials": "multivariable_taylor", "definite_integral": "double_triple_integrals", "derivative_rules": "partial_derivative",
        "derivative_definition": None, "antiderivatives": None, "fundamental_theorem_calculus": None, "curve_sketching": None, "taylor_series": None, "mean_value_theorem": None}


@lru_cache(maxsize=1)
def vocabulary():
    """Muster -> (ausdrücklich, Bestandteile, Quelle). Erst eigene Handbuchbegriffe, dann die Synonyme des Katalogs."""
    own = [(re.compile(p, re.I), tuple(a), tuple(b)) for p, a, b in json.loads((config.ROOT / "config" / "handbook_terms.json").read_text(encoding="utf-8"))["terms"]]
    syn = json.loads((config.CATALOG / "synonyms.json").read_text(encoding="utf-8"))["synonyms"]
    return own + [(re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", re.I), tuple(v), ()) for k, v in syn.items() if len(k) >= 8 and len(v) == 1]


@lru_cache(maxsize=1)
def _ignore():
    return re.compile("|".join(json.loads((config.ROOT / "config" / "handbook_terms.json").read_text(encoding="utf-8"))["ignore"]), re.I)


def _lines(text_path):
    from .extract import load_text
    return [(p["page"], ln.rstrip()) for p in load_text(text_path) for ln in p["text"].splitlines() if ln.strip()]


def _title(line: str) -> str | None:
    if re.search(r"(\. ?){4}|\s{3,}\d{1,3}$", line.rstrip()):
        return None  # Inhaltsverzeichnis
    if len(line) - len(line.lstrip()) > 14:
        return None  # rechte Spalte oder Fließtext
    line = re.sub(r"^\s*\d+(\.\d+)*\.?\s+", "", line)
    s = re.sub(r"\s*\(\d[^)]*(SWS|ECTS|CP|LP)[^)]*\)", "", re.split(r"\s{3,}|\s+/\s+", line.strip())[0])
    s = unicodedata.normalize("NFKC", NUMBERING.sub("", s, count=1)).strip(" :*")
    if s.count("(") > s.count(")"):
        s = s[:s.rindex("(")].strip()  # abgeschnittener Klammerzusatz
    return s if 5 <= len(s) <= 130 and TITLE.search(s) and not NOT_TITLE.search(s) else None


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _snippet(text: str, a: int, b: int, room: int = 45) -> str:
    """Kurzes Zitat um den Treffer, an Wortgrenzen."""
    i, j = max(0, a - room), min(len(text), b + room)
    while i > 0 and not text[i - 1].isspace():
        i -= 1
    while j < len(text) and not text[j].isspace():
        j += 1
    return _squash(text[i:j])[:290]


def _content(seg):
    """Zeilen des Inhaltsabschnitts als [(Seite, Text)]."""
    for i, (page, ln) in enumerate(seg):
        m = CONTENT.match(ln)
        if not m or re.search(r"\.{4}", ln):
            continue
        out = [(page, m[2])] if m[2] else []
        for pg, nxt in seg[i + 1:i + 60]:
            if STOP.match(nxt) and not nxt.lstrip().startswith(("•", "-", "–")):
                if re.match(r"^\s*(stand:|modulhandb|modulkat|name des)", nxt, re.I):
                    continue  # Kopf- oder Fußzeile mitten im Abschnitt
                break
            if not re.fullmatch(r"\s*\d{1,3}\s*", nxt):
                out.append((pg, re.sub(r"^\s{0,4}(course content|contents?)\s{2,}", "", nxt, flags=re.I).strip()))
        if sum(len(t) for _, t in out) >= 15:
            return out
    return []


def _ects(seg):
    for i, (page, ln) in enumerate(seg[:60]):
        for rx in (r"(?:ects|leistungspunkte|credits?|\bcps?)\S*\s*:?\s*(\d{1,2}(?:[.,]5)?)(?![\d.])", r"(\d{1,2}(?:[.,]5)?)\s*(?:ects|leistungspunkte|cp\b|lp\b)"):
            if (m := re.search(rx, ln, re.I)) and 2 <= float(m[1].replace(",", ".")) <= 20:
                return float(m[1].replace(",", ".")), page, _squash(ln)[:200]
        if m := re.search(r"\bects|leistungspunkte", ln, re.I):  # Tabellenkopf: Zahl in derselben Spalte darunter
            for pg, below in seg[i + 1:i + 4]:
                near = [(abs(x.start() - m.start()), x) for x in re.finditer(r"(?<![\w.+(-])\d{1,2}(?:,5)?(?![\w.+)-])", below)]
                if near and min(near, key=lambda z: z[0])[0] <= 14:
                    x = min(near, key=lambda z: z[0])[1]
                    if 2 <= float(x[0].replace(",", ".")) <= 20:
                        return float(x[0].replace(",", ".")), pg, _squash(below)[:200]
    return None


def _people(seg, label):
    for i, (page, ln) in enumerate(seg):
        if not (m := re.search(label, ln, re.I)):
            continue
        found, tail = [], [ln[m.end():]] + [t for _, t in seg[i + 1:i + 12]]
        for k, t in enumerate(tail):
            hits = [(_squash(x[1]), _squash(x[2]), _squash(x[0])) for x in PERSON.finditer(t)]
            plain = re.match(r"^\s*((?:[A-ZÄÖÜ][\w-]+ )(?:[A-Z]\. )?[A-ZÄÖÜ][\w-]+)\s*(?:\(|$)", t)
            if not hits and not found and plain and k <= 1 and not LABELS.search(t):
                hits = [("", plain[1], plain[1])]
            elif not hits and not found and k <= (0 if tail[0].strip(" :()/*-") else 1):
                hits = _surnames(t)
            if not hits and (k > 1 or (k == 1 and found)):
                break
            found += hits
        if found:
            return page, list({x[1]: x for x in found}.values())
    return None


def _surnames(t: str) -> list[tuple[str, str, str]]:
    """„Prof. Dr. Hainzl“ oder „Kaiser, Kreuzer, Harks“: nur Nachnamen. Den vollen Namen ergänzt harvest() aus dem Personalverzeichnis."""
    cell = _squash(re.split(r"\s{3,}", re.sub(r"^\s*(\([a-z/]+\)|[:*/])*\s*", "", t))[0])
    one = r"(?:(?:Prof|PD|Dr|apl)\.? )*[A-ZÄÖÜ][a-zäöüß]{2,}(?:-[A-ZÄÖÜ][a-zäöüß]+)?"
    if not re.fullmatch(rf"{one}(?:(?:, | und |/| / ){one})*", cell) or LABELS.search(cell):
        return []
    out = []
    for part in re.split(r", | und | ?/ ?", cell):
        m = re.fullmatch(r"((?:(?:Prof|PD|Dr|apl)\.? )*)(.+)", part)
        out.append((m[1].strip(), m[2], part))
    return out


def _full_names(con, uni_id: int, people):
    """Nachnamen auflösen, wenn sie an der Hochschule eindeutig sind. „Müller-Gronbach, Rudolf“ können zwei Personen sein:
    Ist „Rudolf“ selbst als Nachname bekannt, bleiben es zwei, sonst ist es der Vorname."""
    from .store import find_lecturer
    if not people:
        return people
    page, ps = people
    if len(ps) == 2 and " " not in ps[0][1] + ps[1][1] and ps[1][1] in FIRST_NAMES and not find_lecturer(con, uni_id, ps[1][1]):
        return page, [(ps[0][0], f"{ps[1][1]} {ps[0][1]}", f"{ps[0][2]}, {ps[1][2]}")]
    return page, [(p[0], (find_lecturer(con, uni_id, p[1]) or {"name": p[1]})["name"] if " " not in p[1] else p[1], p[2]) for p in ps]


def _duration(seg):
    hits = [(int(m[1]), page, _squash(ln)[:200]) for page, ln in seg if re.search(r"klausur|schriftl|schrp|prüfung|exam", ln, re.I) for m in re.finditer(r"\b(\d{2,3})[ -]*min", ln, re.I)]
    return hits[0] if len({h[0] for h in hits}) == 1 and 30 <= hits[0][0] <= 240 else None


def topics_in(content, name="") -> list[dict]:
    """Themen im Inhaltsabschnitt. Ausdrücklich Genanntes geht vor Bestandteilen eines Oberbegriffs."""
    named, parts = {}, {}
    text, at = "", []
    for page, t in content:
        at.append((len(text), page))
        if text.endswith("-\n") and t[:1].islower():
            text = text[:-2]
        text += t + "\n"
    # Feste Wendungen mit anderer Bedeutung („Kernel Methods“, „Decision trees“) ausblenden, Positionen bleiben gleich.
    plain = _ignore().sub(lambda m: "\0" * len(m[0]), text.replace("\n", " "))
    for rx, a, b in vocabulary():
        if m := rx.search(plain):
            page = [p for pos, p in at if pos <= m.start()][-1]
            q = _snippet(text, m.start(), m.end())
            for t in a:
                named.setdefault(t, (page, q, m[0]))
            for t in b:
                parts.setdefault(t, (page, q, m[0]))
    if re.search("mehrerer Var", name) or (SEVERAL.search(text) and not SINGLE.search(text)):  # reine mehrdimensionale Analysis
        for d in (named, parts):
            for t in [t for t in d if t in LIFT]:
                x = d.pop(t)
                if LIFT[t]:
                    d.setdefault(LIFT[t], x)
    return [{"topic": t, "kind": "module_handbook", "page": p, "quote": q, "word": w} for t, (p, q, w) in named.items()] + \
           [{"topic": t, "kind": "indirect", "page": p, "quote": q, "word": w, "note": f"Kernbestandteil von „{_squash(w)}“"} for t, (p, q, w) in parts.items() if t not in named]


def read(text_path: str) -> list[dict]:
    lines, found = _lines(text_path), {}
    for i, (page, ln) in enumerate(lines[:-1]):  # ausdrücklich beschriftete Titel über zwei Zeilen
        nxt = lines[i + 1][1]
        if re.match(r"\s*modul(name|bezeichnung|titel)?\s*:\s*\S", ln, re.I) and len(ln) > 40 and len(nxt.strip()) < 75 and not LABELS.match(nxt.strip()) and not re.search(r"\s{3,}|^\s*(zuordn|name|studien)", nxt.strip(), re.I):
            lines[i] = (page, f"{ln} {nxt.strip()}")
        elif re.match(r"\s*W?P ?\d+ \S", ln) and re.match(r"\s*[a-zäöü]", nxt) and len(nxt.strip()) < 60:
            lines[i] = (page, f"{ln} {nxt.strip()}")
    starts = [i for i, (_, ln) in enumerate(lines) if _title(ln)]
    for i in starts:
        name = _title(lines[i][1])
        seg = lines[i:i + 130]
        if len({m[1].lower() for _, ln in seg[:50] for m in LABELS.finditer(ln)}) < 4 or not any(LABELS.search(ln) for _, ln in seg[1:9]):
            continue
        # Ein anderes Modul beginnt: dort aufhören, sofern dazwischen schon ein Inhaltsabschnitt lag.
        cut = next((k - i for k in starts if k > i + 8 and title_key(_title(lines[k][1])) != title_key(name)), len(seg))
        seg = seg[:cut]
        content = _content(seg)
        m = found.setdefault(title_key(name), {"name": name, "code": (re.search(r"\bPN (\d{4,7})\b|\b([A-Z]{2,4}\d{4,8})\b", lines[i][1]) or [None])[0], "page": lines[i][0], "head": _squash(lines[i][1])[:200], "topics": [], "contents": []})
        if content and not m["topics"]:
            m |= {"topics": topics_in(content, name), "contents": content}
        for key, value in (("ects", _ects(seg)), ("responsible", _people(seg, r"(modul)?verantwortliche?\S*|modulkoordinat\S*|module coordinator|\bresponsible\b")),
                           ("lecturers", _people(seg, r"dozent\S*|lehrende\S*|lecturers?\b|teaching staff")), ("duration", _duration(seg))):
            m[key] = m.get(key) or value
    out = []
    for m in (m for m in found.values() if m["topics"]):
        twin = next((x for x in out if x["contents"] == m["contents"]), None)
        if not twin:
            out.append(m)
        elif len(m["name"]) > len(twin["name"]):  # Modulgruppe und Veranstaltung auf derselben Seite
            twin |= {"name": m["name"], "head": m["head"], "page": m["page"]}
    return out


def harvest(con, uni: dict, src: dict, program: str, semester: str, degree: str = "B.Sc.", dry: bool = False, skip: str | None = None) -> list[str]:
    from .store import check_quote, find_lecturer, save
    url, seen, out, records = src["url"], {}, [], []
    base = lambda s: title_key(re.sub(r"\s*\(.*", "", s))
    known = [m | {"ids": {r[0] for r in con.execute("SELECT topic_id FROM topic_evidence WHERE module_id=? AND kind IN ('module_handbook','indirect')", (m["id"],))}}
             for m in rows(con, "SELECT * FROM modules WHERE university_id=?", (uni["id"],))]
    mine = {r[0] for r in con.execute("SELECT module_id FROM topic_evidence WHERE source_id=?", (src["id"],))}  # erneutes Einlesen ersetzt die eigenen Belege
    ev = lambda page, quote, *fields: {"fields": list(fields), "source": url, "page": page, "quote": quote}
    for m in read(src["text_path"]):
        for x in m["topics"]:  # im Dokument stehen Zeilen manchmal verschränkt: dann kürzer zitieren, notfalls weglassen
            line = next((_squash(ln) for _, ln in m["contents"] if x["word"].lower() in ln.lower()), "")[:290]
            x["quote"] = next((q for q in (x["quote"], line, x.pop("word")) if len(q) >= 4 and check_quote(src["text_path"], x["page"], q)[0] == "passed"), None)
        m["topics"] = [x for x in m["topics"] if x["quote"]]
        if skip and re.search(skip, m["name"], re.I):
            continue
        for k in ("responsible", "lecturers"):
            m[k] = _full_names(con, uni["id"], m.get(k))
        ids, name, same = {t["topic"] for t in m["topics"]}, m["name"], False
        code = (m["code"] or "").removeprefix("PN ") or None
        like = [x for x in known if (code and x["code"] == code) or base(x["name"]) == base(name)]
        old = max(like, key=lambda x: len(ids & x["ids"]) / max(1, len(ids | x["ids"])), default=None)
        staff = lambda names: {person_key(n) for n in names}
        shared = old and m.get("responsible") and staff(x[1] for x in m["responsible"][1]) & staff(n for r, in con.execute("SELECT responsible FROM module_versions WHERE module_id=? AND responsible IS NOT NULL", (old["id"],)) for n in json.loads(r))
        if own := [x for x in like if x["id"] in mine]:
            name = own[0]["name"]
        elif old and ((code and old["code"] == code) or len(ids & old["ids"]) / max(1, len(ids | old["ids"])) >= (.5 if shared else .7)):
            same, name = True, old["name"]
        elif any(title_key(x["name"]) == title_key(name) for x in like):  # gleicher Name, anderer Inhalt: eigenes Modul des Studiengangs
            name = f"{name} ({program})"
        resp, lect = m.get("responsible"), m.get("lecturers")
        out.append(f"S. {m['page']:>3} {name} | ECTS {m['ects'][0]:g}" .replace("ECTS 0", "ECTS –") if m.get("ects") else f"S. {m['page']:>3} {name} | ECTS –")
        out[-1] += f" | {', '.join(x[1] for x in resp[1]) if resp else '–'} | {m['duration'][0] if m.get('duration') else '–'} min | " + ("wie vorhandenes Modul" if same else " ".join(t["topic"] + ("*" if t["kind"] == "indirect" else "") for t in m["topics"]))
        records.append({"type": "module", "name": name, **({"code": code} if code and not same else {}), "programs": [{"name": program, "degree": degree}], "evidence": [ev(m["page"], m["head"], *(["name", "code"] if code and not same else ["name"]))]})
        if same:
            continue
        v = {"type": "module_version", "module": name, "version": semester, "contents": [_squash(t).lstrip("•- ")[:200] for _, t in m["contents"] if len(t.strip()) > 3][:40],
             "evidence": [ev(m["contents"][0][0], _squash(next(t for _, t in m["contents"] if len(t.strip()) > 8))[:290], "contents")]}
        if m.get("ects"):
            v["ects"] = m["ects"][0]
            v["evidence"].append(ev(m["ects"][1], m["ects"][2], "ects"))
        if m.get("duration"):
            v["exam_duration_min"] = m["duration"][0]
            v["evidence"].append(ev(m["duration"][1], m["duration"][2], "exam_duration_min"))
        for key, who in (("responsible", resp), ("lecturers", lect)):
            if who:
                v[key] = [x[1] for x in who[1]]
                v["evidence"].append(ev(who[0], who[1][0][2], key))
                for title, n, raw in who[1]:
                    if " " not in n or find_lecturer(con, uni["id"], n):
                        continue  # nur Nachname: keine Person anlegen; bekannte Personen nicht doppelt belegen
                    seen.setdefault(person_key(n), {"type": "lecturer", "name": n, "evidence": [ev(who[0], raw, "name", *(["academic_title"] if title else []))]} | ({"academic_title": title} if title else {}))
        records.append(v)
        for kind in ("module_handbook", "indirect"):
            if items := [{k: x for k, x in t.items() if k != "kind"} for t in m["topics"] if t["kind"] == kind]:
                records.append({"type": "topics", "module": name, "source": url, "kind": kind, "semester": semester, "items": items})
    if dry or not records:
        return out or ["Kein Mathematikmodul erkannt"]
    records = list(seen.values()) + records
    with tx(con):
        con.execute("DELETE FROM topic_evidence WHERE source_id=? AND review_note LIKE 'automatisch:%'", (src["id"],))
    last = [con.execute(f"SELECT COALESCE(MAX(id),0) FROM {t}").fetchone()[0] for t in ("evidence", "topic_evidence")]
    res = save(con, json.dumps({"university": uni["slug"], "records": records}, ensure_ascii=False))
    note = "automatisch: Begriff und Wert stehen im Zitat aus dem offiziellen Handbuch"
    with tx(con):
        for table, start in zip(("evidence", "topic_evidence"), last):
            con.execute(f"UPDATE {table} SET review='verified',review_note=? WHERE id>? AND source_id=? AND quote_check='passed'", (note, start, src["id"]))
        con.execute("UPDATE sources SET status='analyzed',analyzed_at=COALESCE(analyzed_at,?) WHERE id=?", (now(), src["id"])) if "analyzed_at" in src else \
            con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (src["id"],))
        con.execute("UPDATE documents SET semester=COALESCE(semester,?),quality=CASE WHEN COALESCE(quality,'') IN ('','unverified') THEN 'official_university' ELSE quality END WHERE id=(SELECT document_id FROM sources WHERE id=?)", (semester, src["id"]))
    return out + [f"Gespeichert: {len(records)} Einträge, {len(res['warnings'])} Hinweise"] + [f"  {w}" for w in res["warnings"][:5]]
