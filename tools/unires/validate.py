from collections import defaultdict
from datetime import date

from rapidfuzz import fuzz

from .db import TABLES, loads, tx
from .store import SOURCE_TYPES, _number_in, check_quote, evidence
from .textutil import semester_key

COMPARABLE = {"ects", "exam_duration_min", "duration_min", "points", "recommended_semester", "state", "kind",
              "sponsorship", "active", "access"}
MUST_HAVE_EVIDENCE = {
    "university": ["state", "city", "kind", "sponsorship"],
    "professor": ["name", "academic_title", "role", "faculty", "teaching_areas"],
    "module": ["name", "program", "ects", "recommended_semester", "topics", "exam_form", "exam_duration_min", "aids", "lecturers", "responsible"],
    "exam": ["title", "module", "examiner", "duration_min", "points", "aids", "topics"],
}


def validate(con, uni: dict) -> dict:
    errors, warnings = [], []
    evs = evidence(con, uni["id"])
    with tx(con):
        for e in evs:
            state, _ = check_quote(e["text_path"], e["page"], e["quote"])
            if state != e["quote_check"] and not (state == "unchecked" and e["quote_check"] == "passed"):
                con.execute("UPDATE evidence SET quote_check=? WHERE id=?", (state, e["id"]))
                e["quote_check"] = state
    live = [e for e in evs if e["review"] != "rejected"]
    by = defaultdict(list)
    for e in live:
        by[(e["entity_type"], e["entity_id"], e["field"])].append(e)
        ref = f"Beleg {e['id']} ({e['entity_type']}#{e['entity_id']}.{e['field']})"
        if e["quote_check"] == "failed":
            errors.append(f"{ref}: Zitat steht nicht in {e['url']}")
        elif e["quote_check"] == "unchecked" and e["review"] == "open":
            warnings.append(f"{ref}: Zitat ungeprüft, Quelle nicht lokal vorhanden: {e['url']}")
        if e["field"] in ("ects", "exam_duration_min", "duration_min", "points", "recommended_semester") \
                and not _number_in(float(e["value"]), e["quote"]):
            warnings.append(f"{ref}: Wert {e['value']} steht nicht im Zitat {e['quote'][:60]!r}")
    for (typ, eid, field), group in by.items():
        if field in COMPARABLE:
            newest = max(semester_key(e["version"]) for e in group)
            vals = {e["value"] for e in group if semester_key(e["version"]) == newest}
            if len(vals) > 1:
                errors.append(f"Widerspruch {typ}#{eid}.{field}: {' / '.join(sorted(vals))}")
    counts, year = {}, date.today().year
    for typ, table in TABLES.items():
        where = "id=?" if typ == "university" else "university_id=?"
        rows = [loads(r) for r in con.execute(f"SELECT * FROM {table} WHERE {where}", (uni["id"],))]
        counts[table] = len(rows)
        for r in rows:
            label = f"{typ}#{r['id']} {r.get('name') or r.get('title')}"
            for f in MUST_HAVE_EVIDENCE[typ]:
                if r.get(f) not in (None, "") and not by.get((typ, r["id"], f)):
                    errors.append(f"{label}: '{f}' ohne Beleg")
            y = semester_key(r.get("version"))[0]
            if typ == "module" and not y:
                warnings.append(f"{label}: Stand (version) fehlt")
            elif typ == "module" and y < year - 2:
                warnings.append(f"{label}: Stand {r['version']} ist veraltet")
            if typ == "module" and not r["exam_form"]:
                warnings.append(f"{label}: Prüfungsform fehlt")
        if typ in ("professor", "module"):
            for i, a in enumerate(rows):
                for b in rows[i + 1:]:
                    # Module: gleiche Nummerierung gehört zum Schlüssel, nur Schreibvarianten melden.
                    if (typ == "professor" and fuzz.token_sort_ratio(a["key"].replace("-", " "), b["key"].replace("-", " ")) >= 90) or \
                       (typ == "module" and a["code"] and a["code"] == b["code"] and a["program"] == b["program"]):
                        warnings.append(f"Mögliche Dublette: {typ}#{a['id']} {a['name']} / #{b['id']} {b['name']}")
    if not uni.get("state"):
        errors.append("Bundesland fehlt")
    for s in con.execute("SELECT * FROM sources WHERE university_id=?", (uni["id"],)):
        if s["status"] == "failed":
            warnings.append(f"Quelle nicht abrufbar ({s['error']}): {s['url']}")
        elif SOURCE_TYPES.get(s["type"]) and s["status"] in ("queued", "fetched"):
            warnings.append(f"Dokument nicht ausgewertet: {s['url']}")
    counts["evidence"] = {k: sum(e["review"] == k for e in evs) for k in ("open", "verified", "rejected")}
    counts["quotes"] = {k: sum(e["quote_check"] == k for e in evs) for k in ("passed", "failed", "unchecked")}
    return {"university": uni["slug"], "ok": not errors, "counts": counts, "errors": errors, "warnings": warnings}
