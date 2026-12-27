"""Kompakter Offline-Export für die App: export/unimathe/index.json und je Hochschule eine Datei."""
import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

from . import config
from .db import now, rows
from .exam_dates import CURRENT, listing
from .profiles import app_plan, learning_plan, prerequisites
from .quality import module_quality
from .store import catalog, find_lecturer, title_key
from .textutil import semester_key, slugify

SCHEMA_VERSION = 3
DATES_SCHEMA = 1


def _sources(con, ids: set[int]) -> list[dict]:
    if not ids:
        return []
    return [{"id": f"s{r['id']}", "url": None if r["url"].startswith("local:") else r["url"], "title": r["title"]} for r in con.execute(
        f"SELECT id,url,title FROM sources WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", tuple(ids))]


def module_id(m: dict) -> str:
    return slugify(m["code"] or title_key(m["name"])).replace("-", "_")


def profile_doc(con, p: dict, latest: dict | None) -> tuple[dict, set[int]]:
    cat = catalog()
    ts = rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (p["id"],))
    st, used = p["stats"], set()
    topics = []
    for t in sorted(ts, key=lambda t: (-(t["intensity"] if t["intensity"] is not None else -1), t["topic_id"])):
        used |= set(t["source_ids"])
        topics.append({"topicId": t["topic_id"], "intensity": t["intensity"], "evidenceStatus": t["evidence_status"], "trust": t["trust"], "independentSources": t["independent_sources"],
                       "manual": bool(t["overridden"]), "appCoverage": cat[t["topic_id"]]["unimathe"]["coverage"],
                       "appContentIds": [r["topicId"] + (f"#{r['chapter']}" if r["chapter"] else "") for r in cat[t["topic_id"]]["unimathe"]["refs"]],
                       "sourceIds": [f"s{i}" for i in t["source_ids"]]})
    ex = st["exams"]
    dist = [{"topicId": k, **{g: v for g, v in d.items()}} for k, d in sorted(st["examTopics"].items())]
    return {"profileType": p["profile_type"], "lecturerId": p["lecturer_key"], "method": p["method"], "recommendation": True,
            "materials": st["materials"], "topics": topics, "appPlan": app_plan(ts), "learningPlan": learning_plan(ts),
            "prerequisites": [{"topicId": q, "required": n["required"], "neededFor": n["for"]} for q, n in prerequisites(ts).items()],
            "examProfile": {**(latest or {}), "historicalExamCount": ex.get("past_exam", 0),
                            "practiceExamCount": ex.get("official_practice_exam", 0) + ex.get("exercise_exam", 0),
                            "memoryProtocolCount": ex.get("memory_protocol", 0), "reliable": st["examTopicsReliable"], "topicDistribution": dist}}, used


def exam_facts(con, mid: int, programs: set[str] | None = None) -> dict:
    """Neueste belegte Prüfungsangaben. Unterschiede zwischen Studiengängen bleiben als Varianten sichtbar."""
    offers = [o for o in rows(con, "SELECT * FROM offerings WHERE module_id=? AND exam_duration_min IS NOT NULL", (mid,))]
    if not offers:
        return {"durationMinutes": None, "aids": None, "asOf": None}
    top = max(semester_key(o["semester"]) for o in offers)
    cur = [o for o in offers if semester_key(o["semester"]) == top]
    one = lambda k: cur[0][k] if len({str(o[k]) for o in cur}) == 1 else None
    out = {"durationMinutes": one("exam_duration_min"), "aids": one("aids"), "asOf": cur[0]["semester"]}
    if len(cur) > 1 and (out["durationMinutes"] is None or out["aids"] is None):
        out["variants"] = [{"programs": o["programs"], "durationMinutes": o["exam_duration_min"], "aids": o["aids"]} for o in cur]
    return out


def exam_dates(con, today: date | None = None) -> list[dict]:
    """Nur geprüfte, kommende Termine mit sicherem Modulbezug. Abgesagte bleiben enthalten, damit die App einen übernommenen Vorschlag zurückziehen kann."""
    out = []
    for e in listing(con, "e.review='verified'", today=today):
        mods = [m for m in e["modules"] if m["certain"]]
        if e["effective_status"] not in CURRENT + ("cancelled",) or e["trust"] == "low" or not e["date"] or e["days_left"] < 0 or not mods:
            continue
        src = e["sources"][0]
        out.append({"id": f"{e['slug']}:{e['key']}", "universityId": e["slug"], "title": e["title"], "moduleIds": [module_id(m) for m in mods], "semester": e["semester"],
                    "programs": [{"label": p["label"], "id": slugify(p["name"]).replace("-", "_") if p["name"] else None} for p in e["programs"]],
                    "examinerIds": [r[0] for x in e["examiners"] if x["ref_id"] for r in con.execute("SELECT key FROM lecturers WHERE id=?", (x["ref_id"],))], "date": e["date"], "startsAt": e["starts_at"] if e["start_time"] else None,
                    "timeZone": e["timezone"], "durationMinutes": e["duration_min"], "examForm": e["exam_form"], "attempt": e["attempt"], "aids": e["aids"], "aidsNote": e["aids_note"], "registrationDeadline": e["registration_deadline"],
                    "status": e["effective_status"], "trust": e["trust"], "sourceUrl": src["url"], "published": e["published"], "lastChecked": e["last_checked"], "changedAt": e["changed_at"]})
    return out


def export_dates(con, out: Path, today: date | None = None) -> dict:
    """Eigene Datei mit eigener Version: Termine lassen sich aktualisieren, ohne die App oder die Profile neu auszuliefern."""
    out.mkdir(parents=True, exist_ok=True)
    f, items = out / "exam_dates.json", exam_dates(con, today)
    old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    digest = hashlib.sha256(json.dumps([DATES_SCHEMA, items], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if old.get("contentHash") != digest:
        _write(f, {"schemaVersion": DATES_SCHEMA, "dataVersion": old.get("dataVersion", 0) + 1, "contentHash": digest, "generatedAt": now(),
                   "usage": {"suggestionOnly": True, "note": "Termin nur als Vorschlag zeigen, der Nutzer bestätigt oder ändert ihn. Einträge mit date vor dem heutigen Tag nie als kommend anzeigen. Verbindlich ist der Aushang der Hochschule."},
                   "exams": items})
        old = json.loads(f.read_text(encoding="utf-8"))
    return {"file": f.name, "schemaVersion": DATES_SCHEMA, "dataVersion": old["dataVersion"], "exams": len(items)}


def export_logos(out: Path) -> dict:
    """Logos samt Lizenzangabe in den Export kopieren. Bei CC-Lizenzen muss die App Urheber und Lizenz nennen, Markenrechte gelten immer."""
    src = config.CATALOG / "logos"
    known = json.loads((src / "logos.json").read_text(encoding="utf-8")) if (src / "logos.json").exists() else {}
    docs = {}
    for slug, x in sorted(known.items()):
        files = {k: f"logos/{x[k]}" for k in ("png", "svg") if x.get(k) and (src / x[k]).exists()}
        if not files:
            continue
        (out / "logos").mkdir(parents=True, exist_ok=True)
        for f in files.values():
            shutil.copyfile(src / Path(f).name, out / f)
        docs[slug] = {**files, "license": x["license"], "licenseUrl": x["licenseUrl"], "author": x["author"], "attributionRequired": x["attributionRequired"], "source": x["source"]}
    return docs


def export(con, unis: list[dict], out: Path) -> dict:
    (out / "universities").mkdir(parents=True, exist_ok=True)
    logos = export_logos(out)
    index, skipped = [], []
    for u in unis:
        used, modules, doc_l, partial = set(), [], [], {}
        for m in rows(con, "SELECT * FROM modules WHERE university_id=? ORDER BY id", (u["id"],)):
            ps = rows(con, "SELECT p.*,l.key AS lecturer_key FROM profiles p LEFT JOIN lecturers l ON l.id=p.lecturer_id WHERE p.module_id=? ORDER BY p.lecturer_id IS NULL", (m["id"],))
            if not ps:
                continue
            facts, docs = exam_facts(con, m["id"]), []
            for p in ps:
                d, s = profile_doc(con, p, facts)
                docs.append(d)
                used |= s
            v = max(rows(con, "SELECT * FROM module_versions WHERE module_id=?", (m["id"],)), key=lambda v: semester_key(v["version"]), default={})
            teach = {}

            def person(name, uid=u["id"], partial=partial):
                """Steht im Dokument nur der Nachname: bekannte Person der Hochschule, sofern eindeutig, sonst Eintrag mit dem Nachnamen allein."""
                if who := find_lecturer(con, uid, name):
                    return who["key"]
                if not re.fullmatch(r"(?:(?:von|van|de|der|zu) )*[A-ZÄÖÜ][\w'’.-]+(?: [A-ZÄÖÜ][\w'’.-]+){0,3}", name) or re.search(r"N\. ?N\.|^[A-ZÄÖÜ]{2,4}$|Professur|Studien|Dozent|Lehr", name):
                    return None
                partial[slugify(name)] = name
                return slugify(name)

            def seen(key, role, semester, teach=teach):
                r = teach.setdefault(key, {})
                r[role] = max(r.get(role, semester), semester, key=semester_key)

            for r in con.execute("SELECT DISTINCT l.key,l.name,o.role,f.semester FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id "
                                 "JOIN lecturers l ON l.id=o.lecturer_id WHERE f.module_id=?", (m["id"],)):
                seen(r["key"], r["role"], r["semester"])
            for r in con.execute("SELECT DISTINCT o.name,o.role,f.semester FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id WHERE f.module_id=? AND o.lecturer_id IS NULL", (m["id"],)):
                if key := person(r["name"]):
                    seen(key, r["role"], r["semester"])
            for r in con.execute("SELECT DISTINCT l.key,e.semester FROM exams e JOIN lecturers l ON l.id=e.lecturer_id WHERE e.module_id=? AND e.semester IS NOT NULL", (m["id"],)):
                seen(r["key"], "examiner", r["semester"])
            keys = {r["name"]: r["key"] for r in con.execute("SELECT name,key FROM lecturers WHERE university_id=?", (u["id"],))}
            for mv in rows(con, "SELECT version,responsible,lecturers FROM module_versions WHERE module_id=?", (m["id"],)):
                # Im Handbuch genannt heißt nicht, dass die Person in diesem Semester gelesen hat: eigene Rolle.
                for role, names in (("responsible", mv["responsible"]), ("handbook_lecturer", mv["lecturers"])):
                    for name in names or []:
                        if key := keys.get(name) or person(name):
                            seen(key, role, mv["version"])
            modules.append({"id": module_id(m), "code": m["code"], "name": m["name"], "aliases": m["aliases"] or [], "asOf": v.get("version"), "ects": v.get("ects"),
                            "programs": [{"id": slugify(f"{r['name']} {r['degree']}").replace("-", "_"), "semester": r["semester"]} for r in con.execute(
                                "SELECT p.name,p.degree,x.semester FROM module_programs x JOIN programs p ON p.id=x.program_id WHERE x.module_id=?", (m["id"],))],
                            "lecturers": [{"id": k, "roles": [{"role": r, "lastSemester": x} for r, x in sorted(t.items())]} for k, t in teach.items()], "profiles": docs,
                            "quality": {k: v for k, v in module_quality(con, m).items() if k not in ("description", "conflicts")}})
        if not modules:
            skipped.append(u["slug"])
            continue
        need = {t["id"] for m in modules for t in m["lecturers"]} | {p["lecturerId"] for m in modules for p in m["profiles"] if p["lecturerId"]}
        doc_l = [{"id": r["key"], "name": r["name"], "title": r["academic_title"]} for r in con.execute(
            "SELECT * FROM lecturers WHERE university_id=? ORDER BY name", (u["id"],)) if r["key"] in need]
        doc_l += [{"id": k, "name": n, "title": None, **({} if " " in n else {"surnameOnly": True})} for k, n in sorted(partial.items()) if k in need and k not in {x["id"] for x in doc_l}]
        progs = {p["id"] for m in modules for p in m["programs"]}
        doc = {"schemaVersion": SCHEMA_VERSION, "id": u["slug"], "name": u["name"], "shortName": u["short_name"], "state": u["state"], "city": u["city"],
               "programs": [{"id": i, "name": r["name"], "degree": r["degree"]} for r in con.execute("SELECT * FROM programs WHERE university_id=? ORDER BY name", (u["id"],))
                            if (i := slugify(f"{r['name']} {r['degree']}").replace("-", "_")) in progs],
               "lecturers": doc_l, "modules": modules, "sources": _sources(con, used)}
        _write(out / "universities" / f"{u['slug']}.json", doc)
        index.append({"id": u["slug"], "name": u["name"], "shortName": u["short_name"], "aliases": json.loads(u["aliases"]), "state": u["state"], "city": u["city"],
                      "file": f"universities/{u['slug']}.json", "logo": logos.get(u["slug"]), "modules": len(modules)})
    app = json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8"))
    _write(out / "index.json", {
        "schemaVersion": SCHEMA_VERSION, "generatedAt": now(), "appContentCommit": app["source"]["commit"],
        "intensityScale": {"0": "ausgeschlossen", "1": "Grundlagen", "2": "Standard", "3": "Intensiv", "null": "unbekannt"},
        "fallbackOrder": ["lecturer_specific", "module_general", "program_general", "app_template", "manual_selection"],
        "trustScale": {"high": "mehrere unabhängige Quellen oder amtlicher Plan", "medium": "eine offizielle Quelle", "low": "nur abgeleitet oder schwache Quelle", "none": "nicht belegt"},
        "planItemTypes": {"module_topic": "belegter Modulinhalt", "prerequisite": "mathematische Voraussetzung, kein belegter Prüfungsstoff", "missing_in_app": "in UniMathe noch nicht vorhanden"},
        "examDates": (dates := export_dates(con, out)), "appTemplates": app["learningPlan"]["templates"], "universities": index})
    _write(out / "topics.json", {"schemaVersion": SCHEMA_VERSION, "topics": [{"id": t["id"], "title": t["title"], "prerequisites": t["prerequisites"], "optionalPrerequisites": t["optionalPrerequisites"]} for t in catalog().values()]})
    return {"out": str(out), "universities": index, "without_profiles": skipped, "examDates": dates}


def compact(src: Path, target: Path) -> dict:
    """Eine einzige kleine Datei zum Einbauen in die App: alles, was die App selbst berechnen kann, und alle Quellen fehlen."""
    pick = lambda d, *ks: {k: d[k] for k in ks}
    unis = []
    for e in json.loads((src / "index.json").read_text(encoding="utf-8"))["universities"]:
        u = json.loads((src / e["file"]).read_text(encoding="utf-8"))
        unis.append({**pick(u, "id", "name", "shortName", "city", "programs"),
                     "lecturers": [{**pick(x, "id", "name", "title"), "surnameOnly": x.get("surnameOnly", False)} for x in u["lecturers"]],
                     "modules": [{**pick(m, "id", "code", "name", "aliases", "asOf", "ects", "programs", "lecturers"),
                                  "profiles": [{**pick(q, "profileType", "lecturerId"), "topics": [pick(t, "topicId", "intensity", "trust") for t in q["topics"]],
                                                "examProfile": q["examProfile"]} for q in m["profiles"]]} for m in u["modules"]]})
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schemaVersion": 1, "generatedAt": now(), "universities": unis}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(target)
    return {"file": str(target), "universities": len(unis), "modules": sum(len(u["modules"]) for u in unis), "bytes": target.stat().st_size}


def _write(p: Path, data) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
