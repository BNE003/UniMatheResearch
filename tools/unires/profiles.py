"""Berechnet Lernprofile aus geprüften Themennachweisen. Vollständig deterministisch und wiederholbar.

Methode "intensity-2" (Beschreibung für Menschen: docs/METHODIK.md)
"""
import json
import re
from collections import defaultdict
from datetime import date

from . import origins
from .db import now, rows, tx
from .store import app_topics, catalog
from .textutil import semester_key

METHOD = "intensity-2"
WEIGHTS = {"handbook": 0.25, "lecture": 0.25, "sheets": 0.20, "past_exams": 0.30, "practice_exams": 0.15}
CONTENT_KINDS = {"lecture_material", "exercise_sheet", "practice_exam", "past_exam", "memory_protocol", "exam_info"}
EXPLICIT = CONTENT_KINDS | {"module_handbook"}
OFFICIAL = {"official_university", "official_lecturer", "verified_teaching", "verified_exam"}
ACTUAL = {"past_exam"}
PRACTICE = {"official_practice_exam", "exercise_exam"}
MIN_RELIABLE_EXAMS = 3
CURRENT_YEARS = 3  # ältere Belege gelten nicht mehr als aktuell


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


def _origin(e: dict, same: dict) -> str:
    """Unabhängige Herkunft. Mehrere Ausgaben derselben Modulbeschreibung sind nur eine Quelle (siehe origins.py)."""
    if e["kind"] in HANDBOOK and e["source_type"] in origins.DESCRIPTION_TYPES:
        return "handbook"
    return str(same.get(e["document_id"], e["document_id"]) or f"s{e['source_id']}")


def _trust(evs: list[dict], status: str, same: dict) -> tuple[str, list[str]]:
    """Kategorie mit Begründung statt Prozentwert: Für echte Wahrscheinlichkeiten fehlt jede Eichung."""
    explicit = [e for e in evs if e["kind"] in EXPLICIT]
    official = {_origin(e, same) for e in explicit if e["quality"] in OFFICIAL}
    use = explicit or evs
    newest = max(use, key=lambda e: semester_key(e["semester"]))["semester"]
    year = semester_key(newest)[0]
    current = bool(year) and date.today().year - year <= CURRENT_YEARS
    why = []
    editions = len({e["document_id"] for e in explicit if _origin(e, same) == "handbook"})
    if status == "unknown":
        return "none", ["In den Quellen nicht ausreichend belegt"]
    if explicit:
        n = len({_origin(e, same) for e in explicit})
        why.append(f"{n} unabhängige {'Quelle nennt' if n == 1 else 'Quellen nennen'} das Thema ausdrücklich")
        if editions > 1:
            why.append(f"{editions} Ausgaben der Modulbeschreibung zählen als eine Quelle")
        if not official:
            why.append("keine davon offiziell")
    elif status == "supported":
        why.append("ausdrücklich ausgeschlossen")
    else:
        why.append("nur über einen Oberbegriff erschlossen, nicht ausdrücklich genannt")
    why.append((f"neuester Beleg {newest}" + ("" if current else ", möglicherweise veraltet")) if year else "Stand des Belegs unbekannt")
    if status == "conflicting":
        return "low", ["Quellen widersprechen sich", *why]
    if explicit and not any(e["kind"] in CONTENT_KINDS for e in explicit):
        why.append("kein Lehrmaterial und keine Klausur als Gegenprobe")
    if len(official) >= 2 and current:
        return "high", why
    return ("medium" if (official or status == "supported") and current else "low"), why


def _status(evs: list[dict], same: dict) -> str:
    kinds = {e["kind"] for e in evs}
    explicit = [e for e in evs if e["kind"] in EXPLICIT and e["quality"] in OFFICIAL]
    if "excluded" in kinds and kinds & EXPLICIT:
        return "conflicting"
    if len({_origin(e, same) for e in explicit}) >= 2:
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


def _insert(con, module, lecturer_id, ptype, evs, stats, overrides, same, history):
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
            "independentSources": len({_origin(e, same) for e in evs if e["kind"] in EXPLICIT}), "description": history,
            "examTopicsReliable": stats["counts"].get("past_exam", 0) >= MIN_RELIABLE_EXAMS}
    pid = con.execute("INSERT INTO profiles(module_id,lecturer_id,profile_type,method,stats,generated_at) VALUES(?,?,?,?,?,?)",
                      (module["id"], lecturer_id, ptype, METHOD, json.dumps(info, ensure_ascii=False), now())).lastrowid
    for topic, group in by.items():
        intensity, comp, why = _score(topic, group, avail, stats, newest)
        status, manual = _status(group, same), 0
        trust, reasons = _trust(group, status, same)
        o = overrides.get(f"{module['id']}|{lecturer_id or ''}|{topic}")
        if o:
            intensity, why, manual = (None if o["value"] is None else int(o["value"])), f"manuell: {o['reason']}", 1
        con.execute("INSERT INTO profile_topics(profile_id,topic_id,intensity,evidence_status,trust,trust_reasons,components,rationale,source_ids,overridden,independent_sources) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, topic, intensity, status, trust, json.dumps(reasons, ensure_ascii=False), json.dumps(comp), why, json.dumps(sorted({e["source_id"] for e in group})), manual,
                     len({_origin(e, same) for e in group if e["kind"] in EXPLICIT})))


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
            ds = origins.store_descriptions(con, m)
            history = {"editions": len(ds), "unchangedSince": origins.unchanged_since(ds), "changes": [{"semester": d["semester"], "change": d["change"], "added": d["added"], "removed": d["removed"]} for d in ds]}
            same = origins.document_groups(con, {e["document_id"] for e in evs if e["document_id"] and e["kind"] not in HANDBOOK} or {0})
            _insert(con, m, None, "module_general", evs, exam_stats(con, m["id"], None), overrides, same, history)
            made["module_general"] += 1
            # Eigenes Profil nur mit inhaltlichem Material dieser Person, ein Name im Handbuch reicht nicht.
            for lid in {e["lecturer_id"] for e in evs if e["lecturer_id"] and e["kind"] in CONTENT_KINDS}:
                own = [e for e in evs if e["lecturer_id"] == lid or (e["lecturer_id"] is None and e["kind"] not in CONTENT_KINDS)]
                _insert(con, m, lid, "lecturer_specific", own, exam_stats(con, m["id"], lid), overrides, same, history)
                made["lecturer_specific"] += 1
    return dict(made)


def topic_order() -> dict[str, int]:
    """Lernreihenfolge: Voraussetzungen vor dem Thema, sonst Katalogreihenfolge."""
    cat, order = catalog(), {}

    def visit(t):
        if t not in order:
            for q in cat[t]["prerequisites"] + cat[t]["optionalPrerequisites"]:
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


def prerequisites(topics: list[dict]) -> dict[str, dict]:
    """Fehlende Grundlagen der Themen ab Standard, auch über mehrere Stufen. Rein mathematische Folgerung, nie ein Nachweis für den Lehrstoff.

    required: zwingend für mindestens ein Thema. direct: unmittelbare Voraussetzung, sonst Grundlage einer Grundlage.
    """
    cat, order = catalog(), topic_order()
    have = {t["topic_id"] for t in topics if t["intensity"]}
    roots = [t["topic_id"] for t in topics if (t["intensity"] or 0) >= 2]
    need: dict[str, dict] = {}
    for root in roots:
        seen, todo = set(), [(q, True) for q in cat[root]["prerequisites"]]
        while todo:
            q, direct = todo.pop()
            if q in seen or q in have:
                continue  # Vorhandenes prüft seine eigenen Voraussetzungen selbst
            seen.add(q)
            n = need.setdefault(q, {"required": True, "direct": False, "for": set()})
            n["direct"] |= direct
            n["for"].add(root)
            todo += [(x, False) for x in cat[q]["prerequisites"]]
    for root in roots:
        for q in cat[root]["optionalPrerequisites"]:
            if q not in have and (q not in need or not need[q]["required"]):
                need.setdefault(q, {"required": False, "direct": True, "for": set()})["for"].add(root)
    return {q: {**need[q], "for": sorted(need[q]["for"], key=order.get)} for q in sorted(need, key=order.get)}


def chapter_name(title: str | None) -> str | None:
    return re.sub(r"^Kapitel \d+ · ", "", title) if title else None


def _sequence(items: list[dict]) -> list[dict]:
    """Baustein vor allen Bausteinen, die ihn voraussetzen. Gegenseitige Abhängigkeiten löst die Katalogreihenfolge auf."""
    cat = catalog()
    left = sorted(items, key=lambda x: x["order"])
    needs = {id(x): {q for t in x["topicIds"] for q in cat[t]["prerequisites"]} - set(x["topicIds"]) for x in left}
    out = []
    while left:
        # Der erste Baustein, dessen Voraussetzungen kein anderer noch offener Baustein liefert; sonst der mit den wenigsten offenen.
        blocked = lambda x: sum(bool(needs[id(x)] & set(y["topicIds"])) for y in left if y is not x)
        x = min(left, key=lambda x: (blocked(x), x["order"]))
        left.remove(x)
        out.append(x)
    return out


def learning_plan(topics: list[dict]) -> list[dict]:
    """Lernplan mit deutschen Namen: belegte Modulthemen und, getrennt gekennzeichnet, kompakte Wiederholungen fehlender Grundlagen."""
    cat, order, app = catalog(), topic_order(), app_topics()
    title = lambda t: cat[t]["title"]["de"]
    status = {t["topic_id"]: t.get("evidence_status") for t in topics}
    explicit = {"confirmed", "supported"}
    plan, taught = [], set()
    for p in app_plan(topics):
        ch = {c["chapter"]: c["intensity"] for c in p["chapters"]}
        taught |= {(p["topicId"], c) for c in ch} | (set() if ch else {(p["topicId"], None)})
        plan.append({"type": "module_topic", "topicId": p["topicId"], "title": app[p["topicId"]]["title"]["de"], "intensity": p["intensity"],
                     "evidence": "explicit" if any(status.get(t) in explicit for t in p["for"]) else "derived",
                     "chapters": [{"chapter": c, "title": chapter_name(app[p["topicId"]]["chapters"][c - 1]["title"]), "intensity": i} for c, i in ch.items()],
                     "topicIds": p["for"], "topics": [title(t) for t in p["for"]], "order": min(order[t] for t in p["for"])})
    # Belegte Modulthemen ohne Erklärung in der App: ehrlich nennen statt still weglassen.
    missing = [{"topicId": t["topic_id"], "title": title(t["topic_id"]), "role": "module_topic", "evidence": "explicit" if t.get("evidence_status") in explicit else "derived"}
               for t in topics if t["intensity"] and not cat[t["topic_id"]]["unimathe"]["refs"]]
    blocks = {}
    for q, n in prerequisites(topics).items():
        refs = [r for r in cat[q]["unimathe"]["refs"] if not r["partial"]] or cat[q]["unimathe"]["refs"][:1]
        if not refs:
            missing.append({"topicId": q, "title": title(q), "role": "prerequisite", "required": n["required"], "neededFor": [title(t) for t in n["for"]]})
            continue
        if any((r["topicId"], r["chapter"]) in taught for r in refs):
            continue  # Das Kapitel steht schon als Modulthema im Plan
        r = refs[0]  # kompakt: das erste erklärende Kapitel genügt zum Auffrischen
        b = blocks.setdefault((r["topicId"], n["required"]), {"type": "prerequisite", "topicId": r["topicId"], "title": app[r["topicId"]]["title"]["de"], "required": n["required"],
                              "chapters": {}, "topicIds": [], "topics": [], "neededFor": [], "order": order[q]})
        if r["chapter"]:
            b["chapters"][r["chapter"]] = chapter_name(r["chapterTitle"])
        b["topicIds"].append(q)
        b["topics"].append(title(q))
        b["neededFor"] += [t for t in n["for"] if t not in b["neededFor"]]
    must_have = {tid: set(b["chapters"]) for (tid, required), b in blocks.items() if required}
    for (tid, required), b in blocks.items():
        if not required:  # was schon zwingend im Plan steht, nicht noch einmal empfehlen
            must = must_have.get(tid)
            b["chapters"] = {c: x for c, x in b["chapters"].items() if c not in (must or ())}
            if must and not b["chapters"]:
                continue
        b["neededFor"] = [title(t) for t in b["neededFor"]]
        b["chapters"] = [{"chapter": c, "title": x} for c, x in sorted(b["chapters"].items())]
        plan.append(b)
    plan = _sequence(plan)
    for x in plan:
        x.pop("order")
    return plan + [{"type": "missing_in_app", **m} for m in missing]
