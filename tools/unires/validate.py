import re
from collections import defaultdict
from datetime import date

from rapidfuzz import fuzz

from . import config
from .db import TABLES, rows, tx
from .store import NUMERIC, SCOPE, SOURCE_TYPES, catalog, check_quote, evidence, number_in, topic_evidence
from .textutil import person_key, semester_key

COMPARABLE = NUMERIC | {"state", "kind", "sponsorship", "active"}
# Felder, die ohne Beleg ein Fehler sind.
MUST = {"university": ["state", "city", "kind", "sponsorship"], "program": ["duration_semesters"],
        "module": ["code"], "lecturer": ["academic_title", "role", "faculty", "teaching_areas"],
        "module_version": ["ects", "sws", "workload_h", "contents", "exam_form", "exam_duration_min", "aids", "responsible", "lecturers"],
        "offering": ["exam_form", "exam_duration_min", "aids", "lecturers"], "exam": ["duration_min", "points", "aids"], "regulation": ["issued"],
        "exam_date": []}  # Termine tragen ihre Belege in exam_date_sources


def validate(con, uni: dict) -> dict:
    errors, warnings, uid = [], [], uni["id"]
    evs, tevs = evidence(con, uid), topic_evidence(con, uid)
    with tx(con):
        for table, group in (("evidence", evs), ("topic_evidence", tevs)):
            for e in group:
                state, _ = check_quote(e["text_path"], e["page"], e["quote"])
                if state != e["quote_check"] and not (state == "unchecked" and e["quote_check"] == "passed"):
                    con.execute(f"UPDATE {table} SET quote_check=? WHERE id=?", (state, e["id"]))
                    e["quote_check"] = state
    by = defaultdict(list)
    for e in evs:
        if e["review"] == "rejected":
            continue
        by[(e["entity_type"], e["entity_id"], e["field"])].append(e)
        ref = f"Beleg {e['id']} ({e['entity_type']}#{e['entity_id']}.{e['field']})"
        if e["quote_check"] == "failed":
            errors.append(f"{ref}: Zitat steht nicht in {e['url']}")
        elif e["quote_check"] == "unchecked" and e["review"] == "open":
            warnings.append(f"{ref}: Zitat ungeprüft, Quelle nicht lokal: {e['url']}")
        if e["field"] in NUMERIC and not number_in(float(e["value"]), e["quote"], e["field"]):
            warnings.append(f"{ref}: Wert {e['value']} steht nicht im Zitat {e['quote'][:60]!r}")
    for (typ, eid, field), group in by.items():
        vals = {e["value"] for e in group}
        if field in COMPARABLE and len(vals) > 1:
            errors.append(f"Widerspruch {typ}#{eid}.{field}: {' / '.join(sorted(vals))}")
    for t in tevs:
        if t["review"] == "rejected":
            continue
        if t["quote_check"] == "failed":
            errors.append(f"Themenbeleg t{t['id']} ({t['topic_id']}): Zitat steht nicht in {t['url']}")
        if t["topic_id"] not in catalog():
            errors.append(f"Themenbeleg t{t['id']}: Thema '{t['topic_id']}' fehlt im Katalog")
        if t["kind"] in ("lecture_material", "exercise_sheet", "past_exam", "practice_exam") and not t["lecturer_id"]:
            warnings.append(f"Themenbeleg t{t['id']}: Lehrmaterial ohne Lehrperson")
    counts, ent = {}, {}
    for typ, q in SCOPE.items():
        ent[typ] = rows(con, f"SELECT * FROM {TABLES[typ]} WHERE id IN ({q})", (uid,))
        counts[TABLES[typ]] = len(ent[typ])
        for r in ent[typ]:
            for f in MUST[typ]:
                locked = con.execute("SELECT 1 FROM overrides WHERE entity_type=? AND field=? LIMIT 1", (typ, f)).fetchone()
                if r.get(f) not in (None, "", []) and not by.get((typ, r["id"], f)) and not locked:
                    # Inhalte sind über Themenbelege abgesichert, Punktsummen über die Aufgaben, Ort und Land über die Anlage der Hochschule.
                    soft = (typ == "module_version" and f == "contents" and any(t["module_id"] == r["module_id"] and t["review"] == "verified" for t in tevs)
                            or typ == "exam" and f == "points" and con.execute("SELECT SUM(points) FROM exam_questions WHERE exam_id=?", (r["id"],)).fetchone()[0] == r["points"]
                            or typ == "university" and (f in ("state", "city") or f == "kind" and "hochschule" in r["name"].lower() or f == "kind" and re.search("universität|university|school|institut für technologie", r["name"], re.I)))  # die Art steckt im Namen
                    if soft:
                        continue
                    errors.append(f"{typ}#{r['id']} {r.get('name') or r.get('title') or r.get('version') or r.get('semester')}: '{f}' ohne Beleg")
    mods = {m["id"]: m for m in ent["module"]}
    versions = defaultdict(list)
    for v in ent["module_version"]:
        versions[v["module_id"]].append(v)
        if not semester_key(v["version"])[0]:
            (warnings if v["version"] == "unbekannt" else errors).append(f"Modulstand '{v['version']}' von {mods[v['module_id']]['name']} ist kein Semester")
    for m in ent["module"]:
        newest = max((semester_key(v["version"]) for v in versions[m["id"]]), default=None)
        if newest is None:
            warnings.append(f"Modul {m['name']}: kein Stand erfasst")
        elif newest[0] < date.today().year - 2:
            warnings.append(f"Modul {m['name']}: neuester Stand {newest[0]} ist veraltet")
        same = [x for x in ent["module"] if x["id"] > m["id"] and m["code"] and x["code"] == m["code"]]
        errors += [f"Modul doppelt: {m['code']} {m['name']} / {x['name']}" for x in same]
    ls = ent["lecturer"]
    for i, a in enumerate(ls):
        for b in ls[i + 1:]:
            if fuzz.token_sort_ratio(a["key"].replace("-", " "), b["key"].replace("-", " ")) >= 90:
                warnings.append(f"Mögliche Dublette: {a['name']} / {b['name']}")
    for r in con.execute("SELECT o.name,f.semester,m.name AS module FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id "
                         "JOIN modules m ON m.id=f.module_id WHERE m.university_id=? AND o.lecturer_id IS NULL", (uid,)):
        near = [x["name"] for x in ls if person_key(r["name"]).split("-")[-1] == x["key"].split("-")[-1]]
        warnings.append(f"Lehrperson '{r['name']}' ({r['module']}, {r['semester']}) nicht zugeordnet" + (f", mehrdeutig: {near}" if near else ""))
    for x in ent["exam"]:
        qs = rows(con, "SELECT * FROM exam_questions WHERE exam_id=?", (x["id"],))
        total = sum(q["points"] or 0 for q in qs)
        partial = re.search(r"ohne erkanntes Thema: \d", x["notes"] or "")  # Punktsumme hat papers schon mit allen Aufgaben geprüft
        if x["points"] and qs and not partial and all(q["points"] is not None for q in qs) and abs(total - x["points"]) > max(.5, .04 * x["points"]):  # Deckblätter weichen selbst manchmal um 1 bis 2 Punkte ab
            errors.append(f"Klausur {x['title']}: Aufgabenpunkte {total:g} statt {x['points']:g}")
        if not qs and x["access"] == "public":
            warnings.append(f"Klausur {x['title']}: Aufgaben nicht erfasst")
        if x["exam_type"] == "past_exam" and not semester_key(x["semester"])[0]:
            warnings.append(f"Klausur {x['title']}: tatsächliche Prüfung ohne Semester")
    for p in rows(con, "SELECT t.*,p.module_id FROM profile_topics t JOIN profiles p ON p.id=t.profile_id JOIN modules m ON m.id=p.module_id WHERE m.university_id=?", (uid,)):
        if p["intensity"] is not None and not p["source_ids"] and not p["overridden"]:
            errors.append(f"Profil {p['profile_id']}: Lernintensität für {p['topic_id']} ohne Quelle")
    for d in con.execute("SELECT * FROM documents WHERE university_id=?", (uid,)):
        if not (config.DOCUMENTS / d["path"]).exists():
            errors.append(f"Dokument {d['id']} fehlt auf der Platte: {d['path']}")
        if d["path"].endswith(".pdf") and not d["quality"]:
            warnings.append(f"Dokument {d['id']} ohne Metadaten: {d['title'] or d['path']} (./research doc file)")
    for s in con.execute("SELECT * FROM sources WHERE university_id=?", (uid,)):
        if s["status"] == "failed":
            warnings.append(f"Quelle nicht abrufbar ({s['error']}): {s['url']}")
        elif SOURCE_TYPES.get(s["type"]) and s["status"] in ("queued", "fetched"):
            warnings.append(f"Dokument nicht ausgewertet: {s['url']}")
    for c in con.execute("SELECT description FROM conflicts WHERE university_id=? AND status='open'", (uid,)):
        warnings.append(f"Offener Konflikt: {c[0]}")
    from .exam_dates import in_period, listing
    dates = [e for e in listing(con, "e.university_id=?", (uid,)) if e["review"] != "rejected"]
    for e in dates:
        ref = f"Termin d{e['id']} {e['title']} {e['date'] or 'ohne Datum'}"
        for s in e["sources"]:
            state, _ = check_quote(next(iter(con.execute("SELECT text_path FROM documents WHERE id=?", (s["document_id"],))), [None])[0], s["page"], s["quote"])
            if state == "failed":
                errors.append(f"{ref}: Zitat steht nicht in {s['url']}")
        if not e["sources"]:
            errors.append(f"{ref}: ohne Quelle")
        if e["date"] and not in_period(e["date"], e["semester"]):
            errors.append(f"{ref}: liegt nicht im Prüfungszeitraum von {e['semester']}")
        if e["review"] == "open" and e["effective_status"] != "past":
            warnings.append(f"{ref}: ungeprüft. {e['review_note'] or ''}")
        if e["status"] == "conflicting":
            warnings.append(f"{ref}: widersprüchliche Angaben")
    if not uni.get("state"):
        errors.append("Bundesland fehlt")
    allv = evs + tevs
    counts["evidence"] = {k: sum(e["review"] == k for e in allv) for k in ("open", "verified", "rejected")}
    counts["quotes"] = {k: sum(e["quote_check"] == k for e in allv) for k in ("passed", "failed", "unchecked")}
    counts["topic_evidence"] = len(tevs)
    return {"university": uni["slug"], "ok": not errors, "counts": counts, "errors": errors, "warnings": warnings}
