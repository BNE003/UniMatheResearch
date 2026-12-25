"""Kompakte Qualitätsübersicht je Modul: Zählwerte und eine begründete Einstufung, keine Prozentwerte."""
from . import gaps, origins
from .db import rows
from .profiles import prerequisites
from .store import catalog

READY = {"suitable": "geeignet", "limited": "eingeschränkt geeignet", "unsuitable": "noch nicht geeignet"}
TRUST = {"high": "hoch", "medium": "mittel", "low": "niedrig", "none": "nicht belegt"}


def module_quality(con, m: dict) -> dict:
    """m braucht id und university_id."""
    mid, cat = m["id"], catalog()
    p = next(iter(rows(con, "SELECT * FROM profiles WHERE module_id=? AND profile_type='module_general'", (mid,))), None)
    ts = rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (p["id"],)) if p else []
    explicit = [t for t in ts if t["evidence_status"] in gaps.EXPLICIT and t["intensity"]]
    derived = [t for t in ts if t["intensity"] and t not in explicit]
    unknown = [t for t in ts if t["intensity"] is None]
    pre = prerequisites(ts)
    exams = {r[0]: r[1] for r in con.execute("SELECT exam_type,COUNT(*) FROM exams WHERE module_id=? AND duplicate_of IS NULL GROUP BY 1", (mid,))}
    docs = [r[0] for r in con.execute("SELECT DISTINCT d.id FROM documents d JOIN sources s ON s.document_id=d.id JOIN topic_evidence t ON t.source_id=s.id "
                                      "WHERE t.module_id=? AND t.review='verified' AND t.kind='exercise_sheet'", (mid,))]
    groups = origins.document_groups(con, set(docs)) if docs else {}
    handbook = con.execute("SELECT COUNT(*) FROM topic_evidence WHERE module_id=? AND review='verified' AND kind IN ('module_handbook','indirect','excluded','insufficient','prerequisite')", (mid,)).fetchone()[0]
    other = {groups.get(r[0], r[0]) for r in con.execute("SELECT DISTINCT s.document_id FROM topic_evidence t JOIN sources s ON s.id=t.source_id WHERE t.module_id=? AND t.review='verified' "
                                                         "AND t.kind IN ('lecture_material','exercise_sheet','past_exam','practice_exam','memory_protocol','exam_info','student_material')", (mid,))}
    d = {r[0]: r[1] for r in con.execute("SELECT review,COUNT(*) FROM topic_evidence WHERE module_id=? GROUP BY 1", (mid,))}
    conflicts = [r[0] for r in con.execute("SELECT description FROM conflicts WHERE module_id=? AND status='open'", (mid,))]
    covered, total = sum(cat[t["topic_id"]]["unimathe"]["coverage"] == "full" for t in explicit), len(explicit)
    level, why = "suitable", []

    def lower(to, text):
        nonlocal level
        why.append(text)
        level = to if to == "unsuitable" or level == "suitable" else level
    if not p:
        lower("unsuitable", "Noch kein Lernprofil")
    elif not explicit:
        lower("unsuitable", "Kein Thema ausdrücklich belegt")
    if d.get("open"):
        lower("unsuitable", f"{d['open']} Themenbelege noch ungeprüft")
    if explicit and len(derived) > len(explicit):
        lower("limited", f"Mehr abgeleitete ({len(derived)}) als ausdrücklich belegte Themen ({len(explicit)})")
    if conflicts:
        lower("limited", "Offener Widerspruch zwischen Quellen")
    if explicit and covered * 2 < total:
        lower("limited", f"UniMathe erklärt nur {covered} von {total} belegten Themen")
    if p and not other and not exams:
        why.append("Nur Modulbeschreibung bekannt, daher keine Abstufung der Lernintensität")
    if p and level == "suitable" and not conflicts:
        why.insert(0, "Überwiegend ausdrücklich belegt, keine offenen Widersprüche")
    return {"explicit": len(explicit), "derived": len(derived), "unknown": len(unknown), "prerequisites": sum(x["required"] for x in pre.values()), "prerequisitesOptional": sum(not x["required"] for x in pre.values()),
            "independentSources": (1 if handbook else 0) + len(other), "description": p["stats"].get("description") if p else None, "exams": exams.get("past_exam", 0),
            "practiceExams": exams.get("official_practice_exam", 0) + exams.get("exercise_exam", 0), "sheets": len({groups.get(x, x) for x in docs}), "covered": covered, "coveredOf": total,
            "lecturerSpecific": con.execute("SELECT COUNT(*) FROM profiles WHERE module_id=? AND lecturer_id IS NOT NULL", (mid,)).fetchone()[0], "conflicts": conflicts, "export": level, "exportReasons": why}
