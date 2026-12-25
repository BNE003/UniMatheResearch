"""Berechnet Lernprofile aus geprüften Themennachweisen. Vollständig deterministisch und wiederholbar.

Methode "intensity-1" (Beschreibung für Menschen: docs/METHODIK.md)
"""
import json
from collections import defaultdict
from datetime import date

from .db import now, rows, tx
from .store import catalog
from .textutil import semester_key

METHOD = "intensity-1"
WEIGHTS = {"handbook": 0.25, "lecture": 0.25, "sheets": 0.20, "past_exams": 0.30, "practice_exams": 0.15}
CONTENT_KINDS = {"lecture_material", "exercise_sheet", "practice_exam", "past_exam", "memory_protocol", "exam_info"}
EXPLICIT = CONTENT_KINDS | {"module_handbook"}
QUALITY = {"official_university": .6, "official_lecturer": .6, "verified_teaching": .5, "verified_exam": .6,
           "third_party": .25, "student_protocol": .25, "unverified": .15, None: .3}
KIND_FACTOR = {"indirect": .5, "prerequisite": .4, "insufficient": .2, "student_material": .8}
OFFICIAL = {"official_university", "official_lecturer", "verified_teaching", "verified_exam"}
ACTUAL = {"past_exam"}
PRACTICE = {"official_practice_exam", "exercise_exam"}
MIN_RELIABLE_EXAMS = 3


def _recency(semester: str) -> float:
    y = semester_key(semester)[0]
    if not y:
        return .7
    age = date.today().year - y
    return 1.0 if age <= 2 else .8 if age <= 5 else .6


def exam_stats(con, module_id: int, lecturer_id: int | None) -> dict:
    """Zählt jede Prüfung einmal; Dubletten und verschiedene Prüfungsarten bleiben getrennt."""
    sql = "SELECT * FROM exams WHERE module_id=? AND duplicate_of IS NULL" + (" AND lecturer_id=?" if lecturer_id else "")
    exams = rows(con, sql, (module_id, lecturer_id) if lecturer_id else (module_id,))
    out = {"counts": defaultdict(int), "topics": {}, "exams": []}
    for x in exams:
        out["counts"][x["exam_type"]] += 1
        qs = rows(con, "SELECT * FROM exam_questions WHERE exam_id=?", (x["id"],))
        total = sum(q["points"] or 0 for q in qs)
        share = defaultdict(float)
        for q in qs:
            ts = [r[0] for r in con.execute("SELECT topic_id FROM question_topics WHERE question_id=? AND role='main'", (q["id"],))]
            for t in ts:  # Punkte gleichmäßig auf die Hauptthemen der Teilaufgabe
                share[t] += (q["points"] / total if total and q["points"] else 0) / len(ts)
        out["exams"].append({"id": x["id"], "type": x["exam_type"], "semester": x["semester"], "duration": x["duration_min"],
                             "hasPoints": bool(total), "share": {k: round(v, 4) for k, v in share.items()}})
    for group, types in (("past", ACTUAL), ("practice", PRACTICE)):
        sel = [e for e in out["exams"] if e["type"] in types and e["share"]]
        for t in {t for e in sel for t in e["share"]}:
            hit = [e for e in sel if t in e["share"]]
            pts = [e["share"].get(t, 0) for e in sel if e["hasPoints"]]
            out["topics"].setdefault(t, {})[group] = {"sampleSize": len(sel), "occurredIn": len(hit),
                                                      "avgPointShare": round(sum(pts) / len(pts), 4) if pts else None}
    out["counts"] = dict(out["counts"])
    return out


HANDBOOK = {"module_handbook", "indirect", "prerequisite", "insufficient", "excluded"}


def _origin(e: dict) -> str:
    """Unabhängige Herkunft. Mehrere Ausgaben desselben Handbuchs sind nur eine Quelle."""
    if e["kind"] in HANDBOOK and e["source_type"] in ("modulhandbuch", "spo", "studienplan"):
        return "handbook"
    return str(e["document_id"] or f"s{e['source_id']}")


def _confidence(evs: list[dict]) -> float:
    best = {}
    for e in evs:  # je unabhängiger Herkunft zählt nur der stärkste Nachweis
        q = QUALITY[e["quality"]] * KIND_FACTOR.get(e["kind"], 1) * _recency(e["semester"])
        best[_origin(e)] = max(q, best.get(_origin(e), 0))
    miss = 1.0
    for q in best.values():
        miss *= 1 - q
    return round(min(.98, 1 - miss), 2)


def _status(evs: list[dict]) -> str:
    kinds = {e["kind"] for e in evs}
    explicit = [e for e in evs if e["kind"] in EXPLICIT and e["quality"] in OFFICIAL]
    if "excluded" in kinds and kinds & EXPLICIT:
        return "conflicting"
    if len({_origin(e) for e in explicit}) >= 2:
        return "confirmed"
    if explicit or "excluded" in kinds:
        return "supported"
    if kinds & {"indirect", "prerequisite"}:
        return "inferred"
    return "uncertain" if kinds - {"insufficient"} else "unknown"


def _score(topic, evs, avail, stats, newest) -> tuple[int | None, dict, str]:
    kinds = {e["kind"] for e in evs}
    if "excluded" in kinds and not kinds & EXPLICIT:
        return 0, {}, "ausdrücklich ausgeschlossen"
    if kinds <= {"insufficient"}:
        return None, {}, "nicht ausreichend belegt"
    if kinds <= {"prerequisite", "insufficient"}:
        return 1, {}, "wird vorausgesetzt"
    comp = {}
    if "handbook" in avail:
        cur = {e["kind"] for e in evs if semester_key(e["semester"]) == newest}
        comp["handbook"] = 1.0 if "module_handbook" in cur else .5 if "indirect" in cur else 0.0  # .5: nur vom Oberbegriff umfasst
    if "lecture" in avail:
        e = [(x["emphasis"] or 2) / 3 for x in evs if x["kind"] == "lecture_material"]
        comp["lecture"] = max(e, default=0.0)
    if "sheets" in avail:
        docs = {x["document_id"] or x["source_id"] for x in evs if x["kind"] == "exercise_sheet"}
        n = avail["sheets"]
        # Anteil der Blätter ist erst ab drei Blättern aussagekräftig, sonst zählt nur das Vorkommen.
        comp["sheets"] = min(1.0, len(docs) / n / .25) if n >= 3 else (.6 if docs else 0.0)
    for key, group in (("past_exams", "past"), ("practice_exams", "practice")):
        if key in avail:
            s = stats["topics"].get(topic, {}).get(group)
            comp[key] = 0.0 if not s else min(1.0, s["avgPointShare"] / .12) if s["avgPointShare"] is not None else s["occurredIn"] / s["sampleSize"] * .8
    deeper = {k: v for k, v in comp.items() if k != "handbook"}
    if not deeper:
        if comp.get("handbook") or "indirect" in kinds:
            return 2, comp, "nur aus dem Modulhandbuch bekannt, daher Standard"
        return 1, comp, "nur in älterem Stand oder schwächerer Quelle belegt"
    total = sum(WEIGHTS[k] for k in comp)
    score = sum(WEIGHTS[k] * v for k, v in comp.items()) / total
    comp["score"] = round(score, 3)
    strong = sum(v >= .6 for v in deeper.values())
    exam_strong = max(comp.get("past_exams", 0), comp.get("practice_exams", 0)) >= .5
    if score >= .6 and (strong >= 2 or (exam_strong and strong >= 1)):
        return 3, comp, "Schwerpunkt in Lehrmaterial oder Prüfungen"
    if not any(deeper.values()):
        # Fehlen im Material ist kein Beweis, dass das Thema wegfällt.
        return (2 if comp.get("handbook") else 1), comp, "im Handbuch genannt, im vorliegenden Material nicht gefunden" if comp.get("handbook") else "nur schwach belegt"
    return (2 if score >= .25 else 1), comp, "im Material regulär behandelt" if score >= .25 else "im Material nur am Rand"


def _insert(con, module, lecturer_id, ptype, evs, stats, overrides):
    newest = max((semester_key(e["semester"]) for e in evs if e["kind"] == "module_handbook"), default=(0, 0))
    avail = {}
    if any(e["kind"] == "module_handbook" for e in evs):
        avail["handbook"] = 1
    if any(e["kind"] == "lecture_material" for e in evs):
        avail["lecture"] = 1
    sheets = {e["document_id"] or e["source_id"] for e in evs if e["kind"] == "exercise_sheet"}
    if sheets:
        avail["sheets"] = len(sheets)
    if any(e["type"] in ACTUAL and e["share"] for e in stats["exams"]):
        avail["past_exams"] = 1
    if any(e["type"] in PRACTICE and e["share"] for e in stats["exams"]):
        avail["practice_exams"] = 1
    by = defaultdict(list)
    for e in evs:
        by[e["topic_id"]].append(e)
    info = {"exams": stats["counts"], "examTopics": stats["topics"], "materials": avail, "documents": len({e["document_id"] or e["source_id"] for e in evs}),
            "examTopicsReliable": stats["counts"].get("past_exam", 0) >= MIN_RELIABLE_EXAMS}
    pid = con.execute("INSERT INTO profiles(module_id,lecturer_id,profile_type,method,stats,generated_at) VALUES(?,?,?,?,?,?)",
                      (module["id"], lecturer_id, ptype, METHOD, json.dumps(info, ensure_ascii=False), now())).lastrowid
    for topic, group in by.items():
        intensity, comp, why = _score(topic, group, avail, stats, newest)
        status, conf, manual = _status(group), _confidence(group), 0
        o = overrides.get(f"{module['id']}|{lecturer_id or ''}|{topic}")
        if o:
            intensity, why, manual = (None if o["value"] is None else int(o["value"])), f"manuell: {o['reason']}", 1
        con.execute("INSERT INTO profile_topics VALUES(?,?,?,?,?,?,?,?,?)",
                    (pid, topic, intensity, status, conf, json.dumps(comp), why, json.dumps(sorted({e["source_id"] for e in group})), manual))


def build(con, uni_id: int) -> dict:
    """Ersetzt alle Profile der Hochschule. Nur bestätigte Nachweise zählen.
    Material von anderen Hochschulen (other_institution) bleibt als Hinweis gespeichert, zählt hier aber nie."""
    made = defaultdict(int)
    with tx(con):
        con.execute("DELETE FROM profiles WHERE module_id IN (SELECT id FROM modules WHERE university_id=?)", (uni_id,))
        overrides = {r["entity_key"]: dict(r) for r in con.execute("SELECT * FROM overrides WHERE entity_type='profile_topic'")}
        for m in rows(con, "SELECT * FROM modules WHERE university_id=?", (uni_id,)):
            evs = [dict(r) for r in con.execute(
                "SELECT t.*,d.quality,s.document_id,s.type AS source_type FROM topic_evidence t JOIN sources s ON s.id=t.source_id LEFT JOIN documents d ON d.id=s.document_id "
                "WHERE t.module_id=? AND t.review='verified' AND t.kind<>'other_institution'", (m["id"],)) if r["topic_id"] in catalog()]
            if not evs:
                continue
            _insert(con, m, None, "module_general", evs, exam_stats(con, m["id"], None), overrides)
            made["module_general"] += 1
            # Eigenes Profil nur mit inhaltlichem Material dieser Person, ein Name im Handbuch reicht nicht.
            for lid in {e["lecturer_id"] for e in evs if e["lecturer_id"] and e["kind"] in CONTENT_KINDS}:
                own = [e for e in evs if e["lecturer_id"] == lid or (e["lecturer_id"] is None and e["kind"] not in CONTENT_KINDS)]
                _insert(con, m, lid, "lecturer_specific", own, exam_stats(con, m["id"], lid), overrides)
                made["lecturer_specific"] += 1
    return dict(made)


def topic_order() -> dict[str, int]:
    """Lernreihenfolge: Voraussetzungen vor dem Thema, sonst Katalogreihenfolge."""
    cat, order = catalog(), {}

    def visit(t):
        if t not in order:
            for q in cat[t]["prerequisites"]:
                visit(q)
            order[t] = len(order)
    for t in cat:
        visit(t)
    return order


def app_plan(topics: list[dict]) -> list[dict]:
    """Übersetzt ein Profil in App-Themen (Einheit des bestehenden Lernplans) mit empfohlenen Kapiteln."""
    cat, order = catalog(), topic_order()
    plan = {}
    for t in topics:
        if not t["intensity"]:
            continue
        refs = cat[t["topic_id"]]["unimathe"]["refs"]
        # Randberührungen (nur in Übungen) blähen den Plan auf: höchstens die erste, und nur ohne eigenes Kapitel.
        refs = [r for r in refs if not r["partial"]] or refs[:1]
        for r in refs:
            p = plan.setdefault(r["topicId"], {"topicId": r["topicId"], "intensity": 0, "chapters": {}, "order": 10 ** 6, "for": []})
            weight = 1 if r["partial"] else t["intensity"]
            p["intensity"] = max(p["intensity"], weight)
            p["order"] = min(p["order"], order[t["topic_id"]])
            p["for"].append(t["topic_id"])
            if r["chapter"]:
                p["chapters"][r["chapter"]] = max(p["chapters"].get(r["chapter"], 0), weight)
    out = sorted(plan.values(), key=lambda p: p["order"])
    for p in out:
        p.pop("order")
        p["chapters"] = [{"chapter": c, "intensity": i} for c, i in sorted(p["chapters"].items())]
        p["for"] = sorted(set(p["for"]))
    return out


def prerequisites(topics: list[dict]) -> list[str]:
    """Katalog-Voraussetzungen, die das Profil selbst nicht enthält. Kein Nachweis für den Lehrstoff."""
    cat, have = catalog(), {t["topic_id"] for t in topics}
    need = {q for t in topics if (t["intensity"] or 0) >= 2 for q in cat[t["topic_id"]]["prerequisites"]} - have
    order = topic_order()
    return sorted(need, key=order.get)
