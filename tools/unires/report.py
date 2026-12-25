"""Bericht je Hochschule: Tabellen aus der Datenbank, Bewertung aus reports/notes/<name>.md."""
import json
from pathlib import Path

from . import config
from .db import now, rows
from .export import exam_facts
from .exam_dates import STATUS as DATE_STATUS, listing
from .profiles import learning_plan
from .quality import READY, TRUST, module_quality
from .store import catalog, find_module
from .textutil import semester_key

KIND = {"module_handbook": "Modulhandbuch", "indirect": "indirekt", "lecture_material": "Vorlesung", "exercise_sheet": "Übungsblatt", "past_exam": "Klausur",
        "practice_exam": "Übungsklausur", "memory_protocol": "Gedächtnisprotokoll", "exam_info": "Klausurhinweis", "student_material": "studentisch",
        "prerequisite": "Voraussetzung", "insufficient": "nicht belegt", "excluded": "ausgeschlossen"}
STATUS = {"confirmed": "bestätigt", "supported": "gestützt", "inferred": "abgeleitet", "uncertain": "unsicher", "conflicting": "widersprüchlich", "unknown": "unbekannt"}
LEVEL = {0: "0 ausgeschlossen", 1: "1 Grundlagen", 2: "2 Standard", 3: "3 Intensiv", None: "unbekannt"}
COVER = {"full": "vorhanden", "partial": "teilweise", "exam_only": "nur Probeklausur", "none": "fehlt"}
ROLE = {"responsible": "verantwortlich", "lecturer": "Vorlesung", "examiner": "prüft", "second_examiner": "Zweitprüfung", "tutor": "Praktikum"}


def table(head: list[str], body: list[list]) -> list[str]:
    cell = lambda v: str("–" if v in (None, "", []) else v).replace("|", "/").replace("\n", " ")
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(cell(c) for c in r) + " |" for r in body], ""]


def report(con, uni: dict, codes: list[str], title: str, out: Path) -> dict:
    cat, L = catalog(), []
    app = {t["id"]: t["title"] for t in json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8"))["topics"]}
    name = lambda i: app[i]["de"] if isinstance(app.get(i), dict) else app.get(i, i)
    mods = [find_module(con, uni["id"], c) for c in codes]
    note = config.BASE / "reports" / "notes" / (out.stem + ".md")
    L += [f"# {title}", "", f"{uni['name']}. Stand {now()[:10]}. Tabellen automatisch aus der Datenbank, Bewertung von der Koordination.", ""]
    if note.exists():
        L += [note.read_text(encoding="utf-8").strip(), ""]
    for m in mods:
        mid = m["id"]
        progs = con.execute("SELECT p.name,p.degree,x.semester FROM module_programs x JOIN programs p ON p.id=x.program_id WHERE x.module_id=? ORDER BY 1", (mid,)).fetchall()
        L += [f"## {m['name']} ({m['code']})", "", "Studiengänge: " + ", ".join(f"{p[0]} {p[1]}" + (f" ({p[2]}. Semester)" if p[2] else "") for p in progs) + ".", ""]
        if m["notes"]:
            L += [m["notes"], ""]
        q = module_quality(con, m)
        L += ["### Datenqualität", "", *table(["Angabe", "Wert"], [["Themen ausdrücklich belegt", q["explicit"]], ["indirekt abgeleitet", q["derived"]], ["unbekannt", q["unknown"]], ["mathematische Voraussetzungen (zwingend)", q["prerequisites"]],
              ["unabhängige Quellen", q["independentSources"]], ["tatsächliche Klausuren", q["exams"]], ["Probeklausuren", q["practiceExams"]], ["Übungsblätter", q["sheets"]], ["von UniMathe erklärt", f"{q['covered']} von {q['coveredOf']} belegten Themen"],
              ["Daten zu einer Lehrperson", "ja" if q["lecturerSpecific"] else "nein"], ["App-Export", READY[q["export"]] + ". " + "; ".join(q["exportReasons"])]])]
        if q["description"] and q["description"]["unchangedSince"] and q["description"]["editions"] > 1:
            L += [f"{q['description']['editions']} Ausgaben der Modulbeschreibung ausgewertet, inhaltlich unverändert seit {q['description']['unchangedSince']}. Sie zählen als eine Quelle.", ""]
        ds = [e for e in listing(con, "e.university_id=?", (uni["id"],)) if any(x["ref_id"] == mid for x in e["modules"])]
        if ds:
            L += ["### Prüfungstermine", "", *table(["Datum", "Beginn", "Dauer", "Studiengänge", "Prüfende", "Hilfsmittel", "Status", "Bezug", "Geprüft am"], [
                [f"{e['weekday']} {e['date']}" if e["date"] else None, e["start_time"], e["duration_min"] and f"{e['duration_min']} min", ", ".join(x["label"] for x in e["programs"]), ", ".join(x["label"] for x in e["examiners"]), e["aids"] or e["aids_note"],
                 DATE_STATUS[e["effective_status"]], "sicher" if any(x["ref_id"] == mid and x["certain"] for x in e["modules"]) else "unsicher", (e["last_checked"] or "")[:10]] for e in ds])]
        vs = sorted(rows(con, "SELECT * FROM module_versions WHERE module_id=?", (mid,)), key=lambda v: semester_key(v["version"]))
        L += ["### Stände", "", *table(["Stand", "ECTS", "SWS", "Prüfung", "Verantwortlich", "Als Lehrende genannt"], [
            [v["version"], v["ects"] and f"{v['ects']:g}", v["sws"] and f"{v['sws']:g}", v["exam_duration_min"] and f"{v['exam_form'] or 'Prüfung'} {v['exam_duration_min']} min",
             ", ".join(v["responsible"] or []), ", ".join(v["lecturers"] or [])] for v in vs])]
        of = sorted(rows(con, "SELECT * FROM offerings WHERE module_id=?", (mid,)), key=lambda o: semester_key(o["semester"]))
        L += ["### Belegte Durchführung", "", *(table(["Semester", "Studiengänge", "Person und Rolle", "Dauer", "Hilfsmittel"], [
            [o["semester"], ", ".join(o["programs"] or []), "; ".join(f"{x['name']} ({ROLE[x['role']]})" for x in o["lecturers"] or []), o["exam_duration_min"] and f"{o['exam_duration_min']} min", o["aids"]] for o in of]) if of else ["Keine.", ""])]
        for p in rows(con, "SELECT p.*,l.name AS lecturer FROM profiles p LEFT JOIN lecturers l ON l.id=p.lecturer_id WHERE module_id=? ORDER BY lecturer_id IS NOT NULL", (mid,)):
            ts = rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (p["id"],))
            L += [f"### Lernprofil: {p['lecturer'] or 'allgemeines Modulprofil'}", "", "Lernintensität ist eine Empfehlung, Vertrauen eine Einstufung nach `docs/METHODIK.md`.", ""]
            kinds = {}
            for r in con.execute("SELECT topic_id,kind FROM topic_evidence WHERE module_id=? AND review='verified' AND kind<>'other_institution'" + (" AND (lecturer_id=? OR lecturer_id IS NULL)" if p["lecturer_id"] else ""), (mid, p["lecturer_id"]) if p["lecturer_id"] else (mid,)):
                kinds.setdefault(r[0], set()).add(KIND[r[1]])
            known = [t for t in ts if t["intensity"] is not None]
            order = list(cat)
            key = lambda t: order.index(t["topic_id"])
            L += table(["Thema", "Intensität", "Belegstatus", "Vertrauen", "Nachweis", "UniMathe"], [
                [cat[t["topic_id"]]["title"]["de"], LEVEL[t["intensity"]] + (" (manuell)" if t["overridden"] else ""), STATUS[t["evidence_status"]], TRUST[t["trust"]], ", ".join(sorted(kinds.get(t["topic_id"], []))),
                 COVER[cat[t["topic_id"]]["unimathe"]["coverage"]] + (" (" + ", ".join(sorted({r["topicId"] for r in cat[t["topic_id"]]["unimathe"]["refs"]})) + ")" if cat[t["topic_id"]]["unimathe"]["refs"] else "")] for t in sorted(known, key=key)])
            open_ = [cat[t["topic_id"]]["title"]["de"] for t in sorted(ts, key=key) if t["intensity"] is None]
            if open_:
                L += ["**Nicht belegt, bitte klären:** " + ", ".join(open_) + ".", ""]
            plan = learning_plan(ts)
            unit = lambda x: ", ".join(f"{c['chapter']} {c['title']}" for c in x["chapters"]) or "ganzes Thema"
            L += ["#### Beispiel-Lernplan in UniMathe", "", "„Voraussetzung“ ist eine fachliche Folgerung und kein belegter Prüfungsstoff.", "", *table(["Nr.", "Art", "UniMathe-Thema", "Intensität", "Kapitel", "wegen"], [
                [i, "Modulstoff" + ("" if x["evidence"] == "explicit" else " (abgeleitet)") if x["type"] == "module_topic" else "Voraussetzung" + ("" if x["required"] else " (hilfreich)"), f"{x['topicId']} {x['title']}",
                 LEVEL[x["intensity"]] if x["type"] == "module_topic" else "Wiederholung", unit(x), ", ".join(x["topics"] if x["type"] == "module_topic" else x["neededFor"])] for i, x in enumerate((x for x in plan if x["type"] != "missing_in_app"), 1)])]
            miss = [x["title"] + (" (Voraussetzung)" if x["role"] == "prerequisite" else "") for x in plan if x["type"] == "missing_in_app"]
            if miss:
                L += ["In UniMathe noch nicht vorhanden: " + ", ".join(miss) + ".", ""]
            f, st = exam_facts(con, mid), p["stats"]["exams"]
            L += ["#### Prüfungsprofil", "", *table(["Angabe", "Wert"], [["Dauer", f["durationMinutes"] and f"{f['durationMinutes']} min"], ["Hilfsmittel", f["aids"]], ["Stand", f["asOf"]],
                  ["Tatsächliche Klausuren (Stichprobe)", st.get("past_exam", 0)], ["Übungsklausuren (Stichprobe)", st.get("official_practice_exam", 0) + st.get("exercise_exam", 0)],
                  ["Themenverteilung", "nicht angebbar, keine Klausuren gefunden" if not p["stats"]["examTopics"] else "siehe Klausuranalyse"]])]
        for x in rows(con, "SELECT * FROM exams WHERE module_id=? ORDER BY semester", (mid,)):
            L += [f"### Klausuranalyse: {x['title']}", "", *table(["Aufgabe", "Aufgabentyp", "Punkte"], [[q["number"], q["description"], q["points"]] for q in rows(con, "SELECT * FROM exam_questions WHERE exam_id=? ORDER BY id", (x["id"],))])]
    ids = tuple(m["id"] for m in mods)
    marks = ",".join("?" * len(ids))
    L += ["## Lehrende", "", *table(["Name", "Titel", "Lehrgebiete laut Profil", "Anmerkung"], [[r["name"], r["academic_title"], ", ".join(r["teaching_areas"] or []), r["notes"]] for r in rows(con, "SELECT * FROM lecturers WHERE university_id=? AND faculty IS ? OR (university_id=? AND faculty IS NULL)", (uni["id"], mods[0]["faculty"], uni["id"]))])]
    ev = {k: con.execute(f"SELECT COUNT(*) FROM topic_evidence WHERE module_id IN ({marks}) AND review=?", (*ids, k)).fetchone()[0] for k in ("verified", "rejected", "open")}
    L += ["## Datenqualität", "", *table(["Themenbelege", "Anzahl"], [["bestätigt", ev["verified"]], ["verworfen", ev["rejected"]], ["offen", ev["open"]]])]
    con_ = rows(con, "SELECT * FROM conflicts WHERE university_id=?", (uni["id"],))
    if con_:
        L += ["### Konflikte", "", *[f"- **{'geklärt' if c['status'] == 'resolved' else 'offen'}:** {c['description']}" + (f" → {c['resolution']}" if c["resolution"] else "") for c in con_], ""]
    docs = rows(con, "SELECT * FROM documents WHERE university_id=? AND path NOT LIKE '\\_%' ESCAPE '\\' ORDER BY type,semester", (uni["id"],))
    L += [f"## Archivierte Dokumente ({len(docs)})", "", *table(["Titel", "Art", "Semester", "Seiten", "Ordner"], [[d["title"], d["type"], d["semester"], d["pages"], str(Path(d["path"]).parent)] for d in docs])]
    src = rows(con, "SELECT s.*,d.title AS dt FROM sources s LEFT JOIN documents d ON d.id=s.document_id WHERE s.university_id=? ORDER BY s.status,s.type,s.id", (uni["id"],))
    good, bad = [s for s in src if s["document_id"]], [s for s in src if not s["document_id"]]
    link = lambda s: f"[{(s['dt'] or s['title'] or s['url'])[:90]}]({s['url']})".replace("|", "/")
    L += [f"## Gelesene Quellen ({len(good)})", "", *[f"- {link(s)}" for s in good], "", f"## Nicht zugängliche Fundstellen ({len(bad)})", "", *[f"- {link(s)}: {s['error'] or s['note'] or s['status']}" for s in bad], ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    return {"out": str(out), "lines": len(L), "notes": note.exists()}
