"""Fehlende Lerninhalte: ein zentraler Eintrag je Thema, hochschulübergreifend, mit nachvollziehbarer Entwicklungspriorität.

Alles hier wird aus Profilen, Klausuren und App-Inhalten berechnet. Bearbeitungsstatus und Notizen liegen getrennt in gap_status
und werden von keinem Lauf angefasst. Die Priorität ist eine Punkteregel zum Sortieren, keine Statistik (docs/METHODIK.md).
"""
import csv
import io
import json

from . import config, coverage, origins
from .db import dumps, log, now, rows, tx
from .profiles import chapter_name, topic_order
from .store import UserError, app_topics, catalog
from .textutil import semester_key

KIND = {"full": "vollständig vorhanden", "missing": "vollständig fehlend", "partial": "teilweise vorhanden", "depth": "Grundlagen vorhanden, Vertiefung fehlt", "video": "fehlendes Erklärvideo",
        "steps": "fehlende Lernschritte", "exercises": "fehlende Übungsaufgaben", "task_types": "fehlende klausurtypische Aufgabentypen", "flashcards": "fehlende Karteikarten", "unclear": "unklare Zuordnung, bitte prüfen"}
CERTAINTY = {"confirmed": "bestätigt", "suspected": "vermutet", "research": "weitere Recherche notwendig"}
PRIORITY = {"very_high": "Sehr hohe Priorität", "high": "Hohe Priorität", "medium": "Mittlere Priorität", "low": "Niedrige Priorität", "research": "Weitere Recherche notwendig"}
STATUS = {"open": "Offen", "planned": "Geplant", "in_progress": "In Entwicklung", "implemented": "Implementiert", "review": "Zur Überprüfung", "deferred": "Bewusst zurückgestellt", "not_relevant": "Nicht relevant"}
EFFORT = {"klein": 1, "mittel": 2, "groß": 3}
EXPLICIT = {"confirmed", "supported"}
CONTENT = ("missing", "partial", "depth")  # Lücken im Erklärteil, alles andere ist Ausbau
_ORDER = list(PRIORITY)


def suggestions() -> dict[str, dict]:
    out, p = {}, config.CATALOG / "content_suggestions.txt"
    for ln in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
        if ln.strip() and not ln.startswith("#"):
            c = [x.strip() for x in ln.split("|")]
            split = lambda s: [x.strip() for x in s.split(";") if x.strip()]
            out[c[0]] = {"effort": c[1], "integrate": c[2], "newChapter": c[3] == "ja", "missing": c[4], "steps": split(c[5]), "exercises": split(c[6]), "videos": split(c[7]) if len(c) > 7 else []}
    return out


def _modules(con) -> list[dict]:
    """Module mit Profil samt Themen. Wörtlich gleiche Beschreibungen teilen sich eine Gruppe und zählen einmal."""
    groups = origins.module_groups(con)
    ms = rows(con, "SELECT m.id,m.name,m.code,u.id AS uid,u.name AS university,u.short_name,u.slug,u.state,p.id AS pid,p.stats FROM profiles p JOIN modules m ON m.id=p.module_id "
                   "JOIN universities u ON u.id=m.university_id WHERE p.profile_type='module_general' ORDER BY u.name,m.id")
    for m in ms:
        m["group"] = groups.get(m["id"], m["id"])
        m["programs"] = [f"{r[0]} {r[1]}" for r in con.execute("SELECT p.name,p.degree FROM module_programs x JOIN programs p ON p.id=x.program_id WHERE x.module_id=? ORDER BY 1", (m["id"],))]
        m["lecturers"] = [r[0] for r in con.execute("SELECT DISTINCT l.name FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id JOIN lecturers l ON l.id=o.lecturer_id WHERE f.module_id=? ORDER BY 1", (m["id"],))]
        latest = max(rows(con, "SELECT version,responsible,lecturers FROM module_versions WHERE module_id=? AND (responsible IS NOT NULL OR lecturers IS NOT NULL)", (m["id"],)), key=lambda v: semester_key(v["version"]), default={})
        m["lecturers"] = sorted({*m["lecturers"], *(latest.get("responsible") or []), *(latest.get("lecturers") or [])})
        m["topics"] = {t["topic_id"]: t for t in rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (m["pid"],))}
        m["exam_topics"] = m["stats"].get("examTopics", {})
        m["label"] = f"{m['short_name'] or m['university']}: {m['name']}"
    return ms


def task_types(con) -> dict[str, set[str]]:
    """In echten Klausuren verlangte Aufgabentypen je Thema."""
    out = {}
    for r in rows(con, "SELECT q.task_types,t.topic_id FROM exam_questions q JOIN question_topics t ON t.question_id=q.id JOIN exams x ON x.id=q.exam_id WHERE t.role='main' AND x.exam_type IN ('past_exam','official_practice_exam') AND x.duplicate_of IS NULL"):
        out.setdefault(r["topic_id"], set()).update(r["task_types"] or [])
    return out


def classify(topic: dict, c: dict, needed: set[str]) -> list[tuple[str, str, bool]]:
    """Lückenarten mit Begründung und ob sie sicher feststeht. Verglichen werden Inhalte der App, nicht nur Namen."""
    cov, full, out = topic["unimathe"]["coverage"], catalog(), []
    if cov == "none":
        return [("missing", "Kein Kapitel, keine Übung und keine Probeklausur" + (f"; nur erwähnt in {', '.join(c['mentionedIn'][:4])}" if c["mentionedIn"] else ""), True)]
    if cov == "exam_only":
        return [("partial", "Nur Aufgaben in Probeklausuren, keine Erklärung", True), ("steps", "Keine Lernschritte", True), ("exercises", "Keine Übungsaufgaben im Lernbereich", True), ("video", "Kein Erklärvideo", True), ("flashcards", "Keine Karteikarten", True)]
    if cov == "partial":
        base = all(full[q]["unimathe"]["coverage"] == "full" for q in topic["prerequisites"])
        out.append(("depth" if base else "partial", "Nur in Übungen berührt, kein erklärendes Kapitel" + (". Die Grundlagen dazu sind vorhanden" if base else ""), True))
        out += [("steps", "Keine eigenen Lernschritte", True), ("video", "Kein Erklärvideo", True)]
    else:
        if c["steps"] <= 2:
            out.append(("steps", f"Nur {c['steps']} Lernschritt{'e' if c['steps'] != 1 else ''}, Tiefe prüfen", False))
        if not c["videos"]:
            out.append(("video", "Kein Erklärvideo in den zugehörigen Kapiteln", True))
    e = c["exercises"]
    if not e["inTopics"]:
        out.append(("exercises", "Keine Übungsaufgaben", True))
    elif not e["recognised"]:
        out.append(("unclear", "Übungen im App-Thema vorhanden, aber keine eindeutig diesem Unterthema zuzuordnen", False))
    elif not e.get("hard"):
        out.append(("exercises", f"{e['recognised']} Übungen erkannt, darunter keine schwere", False))
    if "proof" in needed and e["recognised"] and not e["proofs"]:
        out.append(("task_types", "Klausuren verlangen Beweise, in den erkannten Übungen kommt keiner vor", False))
    if "multiple_choice" in needed:
        out.append(("task_types", "Klausuren enthalten Multiple Choice, die Übungen der App nicht", True))
    if c["flashcards"]["inTopics"] and not c["flashcards"]["recognised"]:
        out.append(("flashcards", "Keine passende Karteikarte erkannt", False))
    return out


def _priority(kind: str, certainty: str, mods: list[dict], tid: str, exams: dict, deps: list[str]) -> tuple[str, int, list[str]]:
    """Punkteregel. Nur ausdrücklich belegte Module zählen; Unbekanntes und Vermutetes erhöht nie die Stufe."""
    if certainty == "research":
        return "research", 0, ["In keinem Modul ausdrücklich belegt. Erst Übungsblätter oder Klausuren auswerten"]
    groups, unis = {m["group"] for m in mods}, {m["uid"] for m in mods}
    pts, why = 0, []

    def add(n, text):
        nonlocal pts
        pts += n
        why.append(f"{text} (+{n})" if n else text)
    add({"missing": 3, "partial": 2, "depth": 2}.get(kind, 0), f"Umfang der Lücke: {KIND[kind]}")
    n = len(groups)
    add(3 if n >= 4 else 2 if n >= 2 else 1, f"{n} {'Modul' if n == 1 else 'Module'} mit eigener Beschreibung")
    if len(unis) >= 2:
        add(2 if len(unis) >= 4 else 1, f"{len(unis)} Hochschulen")
    if exams["exams"]:
        share = exams["share"]
        add((2 if share is not None and share >= .1 else 1) if exams["hits"] else 0, f"in {exams['hits']} von {exams['exams']} ausgewerteten Klausuren" + (f", im Mittel {share:.0%} der Punkte".replace("%", " %") if share is not None and exams["hits"] else ""))
    else:
        add(0, "Klausurrelevanz unbekannt, keine Klausur ausgewertet")
    if any(m["topics"][tid]["intensity"] == 3 for m in mods):
        add(1, "in mindestens einem Modul Schwerpunkt")
    if deps:
        add(1, "Voraussetzung für " + ", ".join(deps[:3]) + (f" und {len(deps) - 3} weitere" if len(deps) > 3 else ""))
    level = "very_high" if pts >= 7 else "high" if pts >= 5 else "medium" if pts >= 3 else "low"
    if kind not in CONTENT and _ORDER.index(level) < 2:
        level = "medium"
        why.append("Erklärung ist vorhanden, daher höchstens mittlere Priorität")
    return level, pts, why


def _covered(t: str) -> bool:
    return catalog()[t]["unimathe"]["coverage"] == "full"


def _explicit(m: dict) -> list[str]:
    return [t for t, x in m["topics"].items() if x["evidence_status"] in EXPLICIT and x["intensity"]]


def module_coverage(m: dict, closed: set[str] = frozenset()) -> tuple[int, int]:
    """(erklärte, ausdrücklich belegte) Themen eines Moduls. closed: gedanklich ergänzte Themen."""
    ts = _explicit(m)
    return sum(_covered(t) or t in closed for t in ts), len(ts)


def _rank(found: dict[str, dict], order: dict[str, int]) -> list[dict]:
    """Sortiert nach Priorität. Fehlt eine Vorstufe selbst noch, kommt sie vor dem Thema, das sie braucht."""
    key = lambda g: (_ORDER.index(g["priority"]), -g["_pts"], EFFORT[g["effort"]], order[g["topic_id"]])
    build_first = lambda g: [found[q] for q in sorted(catalog()[g["topic_id"]]["prerequisites"], key=order.get) if q in found and found[q]["kind"] in CONTENT and found[q]["certainty"] != "research"]
    todo = sorted((g for g in found.values() if g["kind"] in CONTENT and g["certainty"] != "research"), key=key)
    for g in todo:
        for q in build_first(g):
            if key(q)[:2] > key(g)[:2]:
                q["priority"], q["_pts"] = g["priority"], g["_pts"]
                q["priority_reasons"].append(f"Vorstufe für „{g['title']}“ und daher vorher nötig")
                todo.append(q)  # ihre eigenen Vorstufen ebenfalls anheben
    out, done = [], set()

    def place(g):
        if g["topic_id"] not in done:
            done.add(g["topic_id"])
            for q in build_first(g) if g["kind"] in CONTENT and g["certainty"] != "research" else []:
                place(q)
            out.append(g)
    for g in sorted(found.values(), key=key):
        place(g)
    return out


def build(con) -> dict:
    cat, cov, sug, order = catalog(), coverage.load(), suggestions(), topic_order()
    mods, types = _modules(con), task_types(con)
    seen, found = now(), {}
    for tid in {t for m in mods for t in m["topics"]}:
        t = cat[tid]
        with_topic = [m for m in mods if tid in m["topics"] and m["topics"][tid]["intensity"] != 0]
        explicit = [m for m in with_topic if tid in _explicit(m)]
        kinds = classify(t, cov["topics"][tid], types.get(tid, set()))
        if not kinds or not with_topic:
            continue
        kind, _, sure = kinds[0]
        certainty = "research" if not explicit else "confirmed" if sure else "suspected"
        ex = {"exams": 0, "hits": 0, "practice": 0, "shares": []}
        done = set()
        for m in with_topic:
            if m["group"] in done:
                continue
            done.add(m["group"])
            ex["exams"] += m["stats"]["exams"].get("past_exam", 0)
            for g, k in (("past", "hits"), ("practice", "practice")):
                if s := m["exam_topics"].get(tid, {}).get(g):
                    ex[k] += s["occurredIn"]
                    if g == "past" and s["avgPointShare"] is not None:
                        ex["shares"].append((s["avgPointShare"], s["sampleSize"]))
        n = sum(k for _, k in ex["shares"])
        ex["share"] = sum(a * k for a, k in ex["shares"]) / n if n else None
        deps = [cat[x]["title"]["de"] for x in cat if tid in cat[x]["prerequisites"] and any(x in _explicit(m) for m in mods)]
        prio, pts, why = _priority(kind, certainty, explicit, tid, ex, deps)
        s = sug.get(tid)
        c, refs = cov["topics"][tid], t["unimathe"]["refs"]
        recommended = {"integrate": s["integrate"], "newChapter": s["newChapter"], "steps": s["steps"], "exercises": s["exercises"], "videos": s["videos"], "source": "fachliche Empfehlung"} if s else {
            "integrate": "; ".join(sorted({f"{r['topicId']} {app_topics()[r['topicId']]['title']['de']}" for r in refs})) or None, "newChapter": kind in CONTENT, "steps": [], "exercises": [],
            "videos": [f"{x['topicId']} Kapitel {x['chapter']}: {x['title']}" for x in c["chapters"] if not x["videos"]], "source": "automatisch aus den App-Inhalten"}
        recommended["prerequisites"] = [{"id": q, "title": cat[q]["title"]["de"], "coverage": cat[q]["unimathe"]["coverage"]} for q in t["prerequisites"]]
        gain = []
        for m in explicit:
            a, b = module_coverage(m)
            gain.append({"module": m["label"], "moduleId": m["id"], "before": a, "after": a + (kind in CONTENT), "total": b})
        latest = [m["topics"][tid] for m in explicit]
        found[tid] = {
            "topic_id": tid, "title": t["title"]["de"], "area": t["areaId"], "kind": kind, "kinds": [{"kind": k, "reason": r, "certain": z} for k, r, z in kinds], "certainty": certainty,
            "missing": s["missing"] if s and kind in CONTENT else kinds[0][1],
            "subtopics": s["steps"] if s and kind in CONTENT else [], "existing": {"chapters": c["chapters"], "exercises": c["exercises"], "flashcards": c["flashcards"], "examTasks": c["examTasks"], "touchedIn": sorted({r["topicId"] for r in refs if r["partial"]}), "mentionedIn": c["mentionedIn"]},
            "recommended": recommended, "effort": s["effort"] if s and kind in CONTENT else "groß" if kind == "missing" else "mittel" if kind in CONTENT else "klein",
            "affected": {"universities": sorted({m["university"] for m in with_topic}), "states": sorted({m["state"] for m in with_topic if m["state"]}), "programs": sorted({p for m in with_topic for p in m["programs"]}), "lecturers": sorted({x for m in with_topic for x in m["lecturers"]}),
                         "modules": [{"id": m["id"], "name": m["name"], "code": m["code"], "university": m["university"], "state": m["state"], "programs": m["programs"], "lecturers": m["lecturers"], "evidence": m["topics"][tid]["evidence_status"],
                                      "intensity": m["topics"][tid]["intensity"], "sameDescriptionAs": m["group"] if m["group"] != m["id"] else None} for m in with_topic]},
            "independent_sources": sum(m["topics"][tid]["independent_sources"] for m in {m["group"]: m for m in explicit}.values()), "exam_evidence": ex["hits"] if ex["exams"] else None, "practice_evidence": ex["practice"] or None,
            "intensity": max((m["topics"][tid]["intensity"] or 0 for m in explicit), default=None),
            "relevance": "in Klausuren belegt" if ex["hits"] else "ausdrücklich Lehrstoff" if explicit else "nur aus Oberbegriff abgeleitet" if any(m["topics"][tid]["intensity"] for m in with_topic) else "nicht belegt",
            "data_quality": min((x["trust"] for x in latest), key=["high", "medium", "low", "none"].index, default="none"), "priority": prio, "priority_reasons": why, "gain": gain, "_pts": pts}
    ranked = _rank(found, order)
    old = {r["topic_id"]: r for r in rows(con, "SELECT * FROM content_gaps")}
    res = {"gaps": len(ranked), "new": 0, "changed": 0, "closed": 0}
    with tx(con):
        for i, g in enumerate(ranked, 1):
            g.pop("_pts")
            g |= {"rank": i, "app_commit": cov["appCommit"], "closed_at": None}
            o = old.pop(g["topic_id"], None)
            same = o and all(o[k] == v for k, v in g.items() if k not in ("rank", "app_commit"))
            res["new"] += o is None
            res["changed"] += bool(o and not same)
            g |= {"first_seen": o["first_seen"] if o else seen, "updated_at": o["updated_at"] if same else seen}
            con.execute(f"INSERT OR REPLACE INTO content_gaps({','.join(g)}) VALUES({','.join('?' * len(g))})", tuple(dumps(v) for v in g.values()))
        for tid, o in old.items():  # geschlossen, aber mit Verlauf und Notizen erhalten
            if not o["closed_at"]:
                full = tid in cat and _covered(tid)
                con.execute("UPDATE content_gaps SET closed_at=?,updated_at=?,kind=?,rank=NULL WHERE topic_id=?", (seen, seen, "full" if full else o["kind"], tid))
                res["closed"] += 1
        log(con, "Inhaltslücken neu berechnet: " + ", ".join(f"{k} {v}" for k, v in res.items()))
    return res


def refresh(con) -> dict:
    """Neu berechnen und Berichte schreiben. Läuft nach jedem Profil- oder App-Abgleich von selbst."""
    return {**build(con), **report(con)}


def set_status(con, topic: str, status: str, note: str | None) -> None:
    if status not in STATUS or not con.execute("SELECT 1 FROM content_gaps WHERE topic_id=?", (topic,)).fetchone():
        raise UserError("Thema oder Status unbekannt")
    with tx(con):
        con.execute("INSERT INTO gap_status(topic_id,status,note,updated_at) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET status=excluded.status,note=excluded.note,updated_at=excluded.updated_at", (topic, status, (note or "").strip()[:2000] or None, now()))
        log(con, f"Inhaltslücke {topic}: {STATUS[status]}")


def listing(con) -> list[dict]:
    out = rows(con, "SELECT g.*,COALESCE(s.status,'open') AS status,s.note,s.updated_at AS status_at FROM content_gaps g LEFT JOIN gap_status s ON s.topic_id=g.topic_id ORDER BY g.closed_at IS NOT NULL,g.rank")
    for g in out:
        # Selbst gesetzter Status und Wirklichkeit können auseinanderlaufen: sichtbar machen, nicht überschreiben.
        g["hint"] = "Als implementiert markiert, in den eingelesenen App-Inhalten aber noch nicht gefunden" if g["status"] == "implemented" and not g["closed_at"] else \
            "In der App jetzt vorhanden, Status bitte prüfen" if g["closed_at"] and g["status"] in ("open", "planned", "in_progress") else None
    return out


def summary(con, gaps: list[dict] | None = None) -> dict:
    """Kennzahlen als Zählwerte. Grundlage sind nur ausdrücklich belegte Themen der erfassten Module."""
    gaps, mods = [g for g in (gaps or listing(con)) if not g["closed_at"]], list({m["group"]: m for m in _modules(con)}.values())
    sure = [g for g in gaps if g["certainty"] != "research"]
    has = lambda k, certain=None: sum(any(x["kind"] == k and (certain is None or x["certain"] == certain) for x in g["kinds"]) for g in sure)
    active = [g for g in sure if g["kind"] in CONTENT and g["status"] not in ("deferred", "not_relevant")]
    top = {g["topic_id"] for g in active[:10]}
    now_, later = [module_coverage(m) for m in mods], [module_coverage(m, top) for m in mods]
    total = sum(b for _, b in now_)
    return {"modules": len(mods), "universities": len({m["uid"] for m in mods}), "missing": sum(g["kind"] == "missing" for g in sure), "partial": sum(g["kind"] in ("partial", "depth") for g in sure),
            "research": len(gaps) - len(sure), "taskTypes": has("task_types") if task_types(con) else None, "videos": has("video", True), "exercises": has("exercises"),
            "modulesComplete": sum(a == b and b > 0 for a, b in now_), "covered": sum(a for a, _ in now_), "total": total, "coveredAfterTop10": sum(a for a, _ in later), "modulesCompleteAfterTop10": sum(a == b and b > 0 for a, b in later),
            "top10": [g["title"] for g in active[:10]],
            "byModule": [{"id": m["id"], "label": m["label"], "code": m["code"], "covered": a, "total": b, "after": c} for m, (a, b), (c, _) in zip(mods, now_, later)]}


def report(con) -> dict:
    """reports/content_roadmap.md, .json und content_gaps.csv: Arbeitsgrundlage für die App-Entwicklung."""
    gaps, cat = listing(con), catalog()
    s, out = summary(con, gaps), config.BASE / "reports"
    out.mkdir(parents=True, exist_ok=True)
    areas = {a["id"]: a["title"]["de"] for a in json.loads((config.CATALOG / "mathematics_topics.json").read_text(encoding="utf-8"))["areas"]}
    live = [g for g in gaps if not g["closed_at"]]
    (out / "content_roadmap.json").write_text(json.dumps({"schemaVersion": 1, "generatedAt": now(), "labels": {"kind": KIND, "certainty": CERTAINTY, "priority": PRIORITY, "status": STATUS}, "summary": s, "gaps": gaps}, ensure_ascii=False, indent=1), encoding="utf-8")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Rang", "Thema", "ID", "Fachgebiet", "Abdeckung", "Sicherheit", "Priorität", "Aufwand", "Status", "Notiz", "Hochschulen", "Studiengänge", "Module", "Unabhängige Quellen", "Klausurnachweise", "Was fehlt", "Einbau", "Erste Erkennung", "Letzte Änderung"])
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v  # Tabellenprogramme sollen Text nie als Formel ausführen
    for g in gaps:
        a = g["affected"]
        w.writerow([safe(x) for x in (g["rank"], g["title"], g["topic_id"], areas[g["area"]], KIND[g["kind"]], CERTAINTY[g["certainty"]], PRIORITY[g["priority"]], g["effort"], STATUS[g["status"]], g["note"], len(a["universities"]), len(a["programs"]), len(a["modules"]), g["independent_sources"],
                    "keine Klausuren ausgewertet" if g["exam_evidence"] is None else g["exam_evidence"], g["missing"], g["recommended"]["integrate"], g["first_seen"][:10], g["updated_at"][:10])])
    (out / "content_gaps.csv").write_text("\ufeff" + buf.getvalue(), encoding="utf-8")
    L = ["# Fehlende Lerninhalte in UniMathe", "", f"Stand {now()[:10]}. Grundlage: {s['modules']} Module an {s['universities']} Hochschule(n), App-Stand `{coverage.load()['appCommit']}`. " +
         ("Das ist keine repräsentative Stichprobe. Die Rangfolge gilt für diese Module. " if s["universities"] < 10 else "") + "Die Priorität ist eine Punkteregel zum Sortieren (`docs/METHODIK.md`), keine Statistik.", "",
         "| Kennzahl | Wert |", "|---|---|", f"| Belegte Themen, die UniMathe erklärt | {s['covered']} von {s['total']} |", f"| nach den ersten 10 Inhaltslücken | {s['coveredAfterTop10']} von {s['total']} |",
         f"| Vollständig abgedeckte Module | {s['modulesComplete']} von {s['modules']} |", f"| Vollständig fehlende Themen | {s['missing']} |", f"| Teilweise vorhandene Themen | {s['partial']} |", f"| Noch zu recherchieren | {s['research']} |", ""]
    for p in ("very_high", "high", "medium"):
        sel = [g for g in live if g["priority"] == p and g["kind"] in CONTENT]
        if not sel:
            continue
        L += [f"## {PRIORITY[p]}", ""]
        for g in sel:
            r = g["recommended"]
            L += [f"### {g['rank']}. {g['title']}", "", f"`{g['topic_id']}` · {areas[g['area']]} · {KIND[g['kind']]} · Aufwand {g['effort']} · Status {STATUS[g['status']]}", "", g["missing"] + ".", "",
                  "- Module: " + "; ".join(f"{m['name']} ({m['code']}, {m['university']})" for m in g["affected"]["modules"] if m["evidence"] in EXPLICIT), f"- Einbau: {r['integrate']}" + (" (neues Kapitel)" if r["newChapter"] else ""),
                  "- Voraussetzungen: " + (", ".join(x["title"] + ("" if x["coverage"] == "full" else " (fehlt selbst noch)") for x in r["prerequisites"]) or "keine"),
                  *([f"- Lernschritte: {'; '.join(r['steps'])}"] if r["steps"] else []), *([f"- Aufgabentypen: {'; '.join(r['exercises'])}"] if r["exercises"] else []), *([f"- Videos: {'; '.join(r['videos'])}"] if r["videos"] else []),
                  "- Begründung: " + "; ".join(g["priority_reasons"]), "- Wirkung: " + "; ".join(f"{x['module']} {x['before']} → {x['after']} von {x['total']}" for x in g["gain"]), *([f"- Notiz: {g['note']}"] if g["note"] else []), ""]
    extra = [g for g in live if g["kind"] not in CONTENT and g["certainty"] != "research"]
    L += [f"## Ausbau vorhandener Themen ({len(extra)})", "", "Erklärung ist da, es fehlt Ergänzendes. „Erkannt“ beruht auf Fachbegriffen im Aufgabentext und ist vor dem Umsetzen zu prüfen.", "", "| Thema | Was fehlt | Module |", "|---|---|---|",
          *[f"| {g['title']} | {'; '.join(x['reason'] for x in g['kinds'])} | {len(g['affected']['modules'])} |" for g in extra], ""]
    todo = [g for g in live if g["certainty"] == "research"]
    L += [f"## Weitere Recherche notwendig ({len(todo)})", "", "In keinem Modul ausdrücklich belegt. Nicht umsetzen, bevor Lehrmaterial oder Klausuren das Thema bestätigen.", "", ", ".join(f"{g['title']} ({KIND[g['kind']]})" for g in todo) + ".", ""]
    (out / "content_roadmap.md").write_text("\n".join(L), encoding="utf-8")
    return {"files": [str(out / f) for f in ("content_roadmap.md", "content_roadmap.json", "content_gaps.csv")], "gaps": len(live)}
