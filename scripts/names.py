"""Lehrende für Module ohne Namen aus schon geladenen Handbüchern nachtragen, ohne KI und ohne neuen Abruf.

Gesucht wird die erste Beschriftung (verantwortlich, Lehrende …) nach dem Modultitel auf der belegten Seite.
  .venv/bin/python -I scripts/names.py dry|save [Hochschule …]
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect  # noqa: E402
from unires.extract import load_text  # noqa: E402
from unires.store import check_quote, save  # noqa: E402

FILLED = "(coalesce(v.responsible,'[]') NOT IN ('[]','null','') OR coalesce(v.lecturers,'[]') NOT IN ('[]','null',''))"
LABEL = re.compile(r"(?i)(modul-?\s?(?:verantwort\w*|beauftragte\w*|koordinat\w*|promotor\w*)|module director|verantwortlich\w*|verantwortung|studienleiter\w*|zuständig\w*|lehrende\w*|dozent\w*|dozierende\w*|durchführende lehrkraft|lecturer\w*)[^\n:]{0,45}?(?=:|\s{2,}|\s(?:Frau|Herr|Prof|PD|Dr|Dipl|G )|\n)")
TITLE = r"(?:(?:apl\.|Jun\.-?|Prof\.?(?:in)?|Professor(?:in)?|PD|Priv\.-Doz\.|Dr\.?|rer\.|nat\.|habil\.|Ing\.|phil\.|oec\.|pol\.|math\.|techn\.|Dipl\.-?\s?\w+\.?|M\.\s?Sc\.|-Ing\.)[ \t]*)+"
WORD = r"[A-ZÄÖÜ][a-zäöüßéèáóíćčžšłøňž]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?"
NAME = re.compile(rf"({TITLE})((?:(?:{WORD}|[A-Z]\.(?:-?[A-Z]\.)*)[ \t]+){{0,3}}(?:(?:von|van|de|der|zu)[ \t]+)*{WORD})(?![a-zäöüß])")
BACK = re.compile(rf"({WORD}), ({WORD}|[A-Z]\.)(?:, (Prof\. Dr\.)| / (Prof\. Dr\.))?")
NOISE = re.compile(r"\b(Dauer|Sprache|Modulart|Lehrende\w*|Dozent\w*|Dozierende|Qualifikation\w*|Studien\w*|Semester|Institut|Fakult\w*|Fachbereich|Lehrstuhl|Universität|Hochschule|Voraussetz\w*|Zulassung\w*|Empfohlen\w*|Credits|Workload|Turnus|Pflicht\w*|Veranstaltung\w*|Modul\w*|Deutsch|Englisch|Leistung\w*|Digitalisierung|Verantwort\w*|Prüf\w*|Lehr\w*|Inhalt\w*|Mathematik|Statistik|Informatik|Grundlagen|Professur|Zahlentheorie|Computeralgebra|Anwendungen|Algebra|Analysis)\b")


def flat(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xad", "").replace("\u0002", "")).strip()


def people_in(block: str) -> list:
    hits = [(flat(x[1]), flat(x[2]), flat(x[0])) for x in NAME.finditer(block)]
    if not hits and (m := re.match(rf"(?:Modulverantwortliche/r )?(?:Modulbeauftragte / Modulbeauftragter:|.{{0,25}}?Professor(?:\*inn)?en)\s+({WORD}(?:, {WORD})*)[ \t]*(?:\n|$)", block)):  # Frankfurt, Saarland
        hits = [("", n, n) for n in m[1].split(", ")]
    if not hits:  # „Muster, Kim; Beispiel, Ada“, „Muster, Kim / Prof. Dr.“
        first = next((ln for ln in block.split("\n") if BACK.search(ln)), "")
        hits = [(x[3] or x[4] or "", f"{x[2]} {x[1]}", flat(x[0])) for x in BACK.finditer(first)] if ";" in first or re.search(r"Prof|Dr\.", first) else []
    seen = set()
    return [h for h in hits if not NOISE.search(h[1]) and h[1] not in ("Dr", "Prof", "Katar") and not (h[1] in seen or seen.add(h[1]))][:5]


def find(pages, start, title):
    """(Seite, [(Titel, Name, Zitat)], Beschriftung) nach dem Modultitel, höchstens bis zur nächsten Seite."""
    near = [p for p in pages if (start or 1) <= (p["page"] or 1) <= (start or 1) + 1]
    if not near:
        return None
    words = [w for w in re.findall(r"\w{4,}|\bI{1,3}\b|\b\d\b", re.sub(r"\(.*", "", title))][:4]
    head = re.search(r"\W+(?:\w+\W+){0,2}?".join(map(re.escape, words)), near[0]["text"], re.I) if words else None
    if not head:
        return None
    top = near[0]["text"][:head.start()]
    if m := re.search(r"\n[^\n]*\bwortliche\(r\):", near[0]["text"][head.start():]):  # Bayreuth: Beschriftung umbrochen, der Name steht darüber
        if hits := people_in(near[0]["text"][head.start():][:m.start()].rsplit("\n", 1)[-1] or near[0]["text"][head.start():][:m.start()].rsplit("\n", 2)[-2]):
            return near[0]["page"], hits, "verantwortliche(r)", 0
    above = [m for m in LABEL.finditer(near[0]["text"]) if re.match(r"(?i)modulverantw|verantwortliche\(r|modulbeauf", m[0])]
    if len(above) == 1 and above[0].start() < len(top) and top.count("\n") < 50:  # Beschriftung im Kopf, der Titel der Veranstaltung darunter
        if hits := people_in("\n".join(near[0]["text"][above[0].start():above[0].end() + 200].split("\n")[:2])):
            return near[0]["page"], hits, flat(above[0][0]), -top[above[0].start():].count("\n")
    for n, p in enumerate(near):
        body = p["text"][head.start():] if not n else p["text"]
        for m in LABEL.finditer(body):
            block = "\n".join(body[m.start():m.end() + 260].split("\n")[:4])
            hits = people_in(block)
            if hits:
                return p["page"], hits, flat(m[0]), body[:m.start()].count("\n") + 1000 * n
            if re.search(r"(?i)verantwort|beauftragt|koordinat", m[0]):
                return None  # Beschriftung ohne Person: weiter unten stünde schon das nächste Modul
    return None


def main(mode, only):
    con, cache, out = connect(), {}, {}
    q = f"""SELECT m.id,m.name,u.slug FROM modules m JOIN universities u ON u.id=m.university_id WHERE u.slug NOT LIKE '%landshut%'
      AND NOT EXISTS(SELECT 1 FROM module_versions v WHERE v.module_id=m.id AND {FILLED})
      AND NOT EXISTS(SELECT 1 FROM offerings o JOIN offering_lecturers l ON l.offering_id=o.id WHERE o.module_id=m.id) ORDER BY u.slug,m.id"""
    for mid, name, slug in con.execute(q).fetchall():
        if only and slug not in only:
            continue
        v = con.execute("SELECT id,version FROM module_versions WHERE module_id=? ORDER BY id DESC LIMIT 1", (mid,)).fetchone()
        for sid, page, path, url in con.execute("""SELECT e.source_id,min(e.page),d.text_path,s.url FROM evidence e JOIN sources s ON s.id=e.source_id JOIN documents d ON d.id=s.document_id
              WHERE (e.entity_type='module' AND e.entity_id=?) OR (e.entity_type='module_version' AND e.entity_id=?) GROUP BY 1 ORDER BY 1 DESC""", (mid, v and v[0])).fetchall():
            if path not in cache:
                cache[path] = load_text(path)
            hit = find(cache[path], page, name)
            v = v or con.execute("SELECT v.id,v.version FROM module_versions v JOIN evidence e ON e.entity_type='module_version' AND e.entity_id=v.id WHERE e.source_id=? ORDER BY v.id DESC LIMIT 1", (sid,)).fetchone()
            if not hit or not v or re.search(r"Catalogue|Special Tasks|^Lecturer$|^Dozenten$", hit[2]):  # Ansprechpersonen des Studiengangs, nicht des Moduls
                continue
            page, people, label, dist = hit
            people = [x for x in people if check_quote(path, page, x[2])[0] == "passed"]
            if not people:
                continue
            key = "lecturers" if re.match(r"(?i)lehrend|dozent|dozier|durchf|lectur", label) else "responsible"
            print(f"{slug[:34]:34} {mid:5} {name[:45]:45} | {label[:28]:28} {dist:5} | {', '.join(x[1] for x in people)}")
            recs = out.setdefault(slug, [])
            ev = lambda quote, *f: {"fields": list(f), "source": url, "page": page, "quote": quote}
            recs += [{"type": "lecturer", "name": n, **({"academic_title": t} if t else {}), "evidence": [ev(q_, "name", *(["academic_title"] if t else []))]} for t, n, q_ in people if " " in n]
            recs.append({"type": "module_version", "module": name, "version": v[1], key: [x[1] for x in people], "evidence": [ev(people[0][2], key)]})
            break
    print(sum(r["type"] == "module_version" for x in out.values() for r in x), "Module an", len(out), "Hochschulen")
    if mode == "save":
        for slug, recs in out.items():
            r = save(con, json.dumps({"university": slug, "records": recs}, ensure_ascii=False))
            print(slug, json.dumps(r, ensure_ascii=False, default=str)[:200])


main(sys.argv[1], set(sys.argv[2:]))
