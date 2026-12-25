"""Speichern mit Belegprüfung, Aufgabenverwaltung und Wiederaufnahme."""
import json
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import unquote

from pydantic import ValidationError

from . import config
from .db import SCOPE, TABLES, dumps, log, now, rows, tx
from .extract import load_text
from .fetch import add_source
from .models import KINDS, Payload
from .textutil import person_key, quote_in_text, semester_key, slugify, title_key

# Reihenfolge: Aufgaben höheren Rangs starten erst, wenn niedrigere fertig sind.
PHASES = {"fast": 0, "overview": 0, "documents": 1, "professors": 1, "materials": 2, "exams": 2, "review": 3}
MODES = {"fast": ("fast", "exams"), "deep": ("overview", "documents", "professors", "materials", "exams", "review")}
PHASE_AGENT = {"fast": "fast-researcher", "overview": "university-researcher", "documents": "document-analyzer", "professors": "professor-researcher",
               "materials": "material-analyst", "exams": "exam-researcher", "review": "quality-reviewer"}
SOURCE_TYPES = {
    "modulhandbuch": "documents", "spo": "documents", "studienplan": "documents",
    "pruefungsplan": "exams", "hilfsmittel": "exams", "pruefungshinweise": "exams", "altklausur": "exams",
    "probeklausur": "exams", "uebungsklausur": "exams", "gedaechtnisprotokoll": "exams",
    "skript": "materials", "folien": "materials", "uebungsblatt": "materials", "musterloesung": "materials",
    "tutorium": "materials", "lehrseite": "materials", "lernmaterial": "materials", "formelsammlung": "materials",
    "vorlesungsverzeichnis": None, "stundenplan": None, "website": None, "profil": None, "verzeichnis": None, "sonstige": None,
}
MODULE_STATUS = ["pending", "researching", "documents_found", "downloading", "analyzing", "validating", "completed", "partial", "needs_review", "blocked"]
LEASE_MIN = 45
MAX_ATTEMPTS = 3
REQUIRED = {"university": {"name"}, "program": {"name", "degree"}, "regulation": {"title"}, "module": {"name"},
            "module_version": {"version"}, "lecturer": {"name"}, "offering": {"semester"}, "exam": {"title", "exam_type"}, "exam_date": {"title", "semester", "status"}}
NUMERIC = {"ects", "sws", "workload_h", "exam_duration_min", "duration_min", "points", "duration_semesters"}


class UserError(Exception):
    pass


# --- Hochschulen -----------------------------------------------------------

def resolve(con, ref: str) -> dict:
    """Nur eindeutige Treffer: 'Universität München' darf nie zur TU München werden."""
    s = slugify(ref)
    hits = [r for r in con.execute("SELECT * FROM universities")
            if s in {r["slug"], slugify(r["name"]), slugify(r["short_name"] or "")}
            or s in {slugify(a) for a in json.loads(r["aliases"])}]
    if len(hits) == 1:
        return dict(hits[0])
    from rapidfuzz import fuzz, process
    names = {r["slug"]: slugify(r["name"]).replace("-", " ") for r in con.execute("SELECT slug,name FROM universities")}
    near = [k for _, sc, k in process.extract(s.replace("-", " "), names, scorer=fuzz.token_set_ratio, limit=5) if sc >= 60]
    raise UserError(f"Hochschule '{ref}' nicht eindeutig gefunden." + (f" Ähnlich: {', '.join(near)}" if near else " Anlegen mit: uni add"))


def add_university(con, name, **f) -> dict:
    if f.get("state") and f["state"] not in config.STATES:
        raise UserError(f"Unbekanntes Bundesland: {f['state']}")
    aliases = f.pop("aliases", None) or []
    u = None
    for probe in [name, *aliases]:
        try:
            u = resolve(con, probe)
            break
        except UserError:
            pass
    with tx(con):
        if u is None:
            con.execute("INSERT INTO universities(slug,name,created_at,updated_at) VALUES(?,?,?,?)", (slugify(name), name, now(), now()))
            u = dict(con.execute("SELECT * FROM universities WHERE slug=?", (slugify(name),)).fetchone())
        elif slugify(name) != slugify(u["name"]):
            aliases = [*aliases, name]
        merged = sorted(set(json.loads(u["aliases"])) | set(aliases))
        con.execute("UPDATE universities SET aliases=?,updated_at=? WHERE id=?", (dumps(merged), now(), u["id"]))
        for k, v in f.items():
            if v:
                con.execute(f"UPDATE universities SET {k}=COALESCE({k},?) WHERE id=?", (v, u["id"]))
    return dict(con.execute("SELECT * FROM universities WHERE id=?", (u["id"],)).fetchone())


# --- Auflösen von Modulen und Personen --------------------------------------

def find_module(con, uni_id: int, ref: str) -> dict:
    k = title_key(ref)
    ms = rows(con, "SELECT * FROM modules WHERE university_id=?", (uni_id,))
    hits = [m for m in ms if title_key(m["code"]) == k and m["code"]] \
        or [m for m in ms if k == title_key(m["name"]) or k in {title_key(a) for a in m["aliases"] or []}]
    if len(hits) == 1:
        return hits[0]
    known = ", ".join(f"{m['code'] or '-'} {m['name']}" for m in (hits or ms)[:25])
    raise UserError(f"Modul '{ref}' {'mehrdeutig, bitte Code angeben' if hits else 'nicht angelegt'}. Vorhanden: {known or 'keine'}")


def find_lecturer(con, uni_id: int, name: str) -> dict | None:
    """Voller Name, oder Nachname, wenn er an der Hochschule eindeutig ist."""
    k = person_key(name)
    ls = rows(con, "SELECT * FROM lecturers WHERE university_id=?", (uni_id,))
    alone = k and " " not in re.sub(r"\b(Prof|Dr|PD|apl)\b\.?", "", name).strip()  # auch Doppelnamen wie Müller-Gronbach
    hits = [x for x in ls if x["key"] == k] or ([x for x in ls if x["key"].endswith("-" + k) and slugify(x["name"].split(" ")[-1]) == k] if alone else [])
    if (not hits or len(hits[0]["key"].split("-")[0]) == 1) and "-" in k:  # "B. Vexler" und "Boris Vexler", sofern eindeutig
        first, last = k.split("-")[0], k.split("-")[-1]
        hits = [x for x in ls if x["key"].split("-")[-1] == last and 1 in (len(first), len(x["key"].split("-")[0])) and x["key"][0] == first[0]]
        hits = [x for x in hits if len(x["key"].split("-")[0]) > 1] or hits
    return hits[0] if len(hits) == 1 else None


def topic_ids() -> set[str]:
    return set(catalog())


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    p = config.CATALOG / "mathematics_topics.json"
    if not p.exists():
        raise UserError("catalog/mathematics_topics.json fehlt. Erzeugen mit scripts/build_math_catalog.py")
    return {t["id"]: t for t in json.loads(p.read_text(encoding="utf-8"))["subtopics"]}


@lru_cache(maxsize=1)
def app_topics() -> dict[str, dict]:
    return {t["id"]: t for t in json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8"))["topics"]}


# --- Belege ----------------------------------------------------------------

@lru_cache(maxsize=64)
def _pages(text_path: str):
    return load_text(text_path)


def check_quote(text_path: str | None, page: int | None, quote: str) -> tuple[str, int | None]:
    """('passed', Seite) | ('failed', None) | ('unchecked', page)"""
    if not text_path or not (config.TEXTS / text_path).exists():
        return "unchecked", page
    pages = _pages(text_path)
    for p in sorted(pages, key=lambda p: abs(p["page"] - (page or 1))):
        if quote_in_text(quote, p["text"]):
            return "passed", p["page"]
    for a, b in zip(pages, pages[1:]):  # Zitat über einen Seitenumbruch
        if quote_in_text(quote, a["text"] + "\n" + b["text"]):
            return "passed", a["page"]
    return "failed", None


def _source(con, url) -> dict | None:
    q = "SELECT s.*,d.text_path FROM sources s LEFT JOIN documents d ON d.id=s.document_id WHERE s.url=?"
    # Pydantic kodiert Umlaute („%C3%9C“), Links auf Webseiten stehen oft unkodiert da: beide Schreibweisen meinen dieselbe Quelle.
    r = next((x for u in (str(url), str(url).rstrip("/"), unquote(str(url))) if (x := con.execute(q, (u,)).fetchone())), None)
    return dict(r) if r else None


_ORDINALS = {1: "erste", 2: "zweite", 3: "dritte", 4: "vierte", 5: "fünfte", 6: "sechste", 7: "siebte", 8: "achte"}


SUMS = {"sws", "workload_h"}  # Handbücher nennen oft nur die Anteile, z. B. "5 SWS … 2 SWS Übungen"


def number_in(v, quote: str, field: str = "") -> bool:
    if field in SUMS and abs(sum(int(n) for n in re.findall(r"(?<![\d,.])\d{1,4}(?![\d,.])", quote)) - v) < .01:
        return True
    if v in _ORDINALS and re.search(rf"\b{_ORDINALS[v]}[nrms]?\b", quote, re.I):  # "im ersten Studiensemester"
        return True
    forms = {f"{v:g}", f"{v:g}".replace(".", ",")}
    if v % 30 == 0:  # "1,5 Stunden" für 90 Minuten
        forms |= {f"{v / 60:g}", f"{v / 60:g}".replace(".", ",")}
    return any(re.search(rf"(?<![\d,.]){re.escape(f)}(?!\d)", quote) for f in forms)


# --- Speichern -------------------------------------------------------------

def save(con, raw: str) -> dict:
    """Alles oder nichts: ein falsches Zitat verwirft die ganze Lieferung mit Begründung."""
    try:
        payload = Payload.model_validate_json(raw)
    except ValidationError as e:
        raise UserError(_fmt(e, "payload")) from e
    uni = resolve(con, payload.university)
    recs, errors, warnings = [], [], []
    for i, r in enumerate(payload.records):
        where = f"records[{i}]"
        cls = KINDS.get(r.get("type"))
        if not cls:
            errors.append(f"{where}: type muss eines sein von {', '.join(KINDS)}")
            continue
        try:
            rec = cls.model_validate(r)
        except ValidationError as e:
            errors.append(_fmt(e, where))
            continue
        checked = []
        if rec.type == "topics":
            evs = [(j, str(rec.source), it.page, it.quote, it) for j, it in enumerate(rec.items)]
            bad = {it.topic for it in rec.items} - topic_ids()
        else:
            evs = [(j, str(e.source), e.page, e.quote, e) for j, e in enumerate(getattr(rec, "evidence", []))]
            bad = {t.topic for q in (getattr(rec, "questions", None) or []) for t in q.topics} - topic_ids()
        if bad:
            errors.append(f"{where}: unbekannte Themen-IDs {sorted(bad)}. Suchen mit: ./research topics BEGRIFF")
        for j, url, page, quote, obj in evs:
            src = _source(con, url)
            state, found = check_quote(src["text_path"] if src else None, page, quote)
            at = f"{where}.{'items' if rec.type == 'topics' else 'evidence'}[{j}]"
            if state == "failed":
                errors.append(f"{at}: Zitat steht nicht im Dokument: {quote[:90]!r}")
            elif state == "unchecked":
                warnings.append(f"{at}: Quelle nicht lokal abgerufen, Zitat ungeprüft. Besser: ./research fetch URL")
            elif page and found != page:
                warnings.append(f"{at}: Seite korrigiert {page} -> {found}")
            if rec.type != "topics":
                for f in set(obj.fields) & NUMERIC:
                    if not number_in(getattr(rec, f), quote, f):
                        warnings.append(f"{at}: Wert {f}={getattr(rec, f):g} steht nicht im Zitat")
            checked.append((src["url"] if src else url, obj, state, found))
        recs.append((rec, checked))
    if errors:
        raise UserError("Nichts gespeichert.\n- " + "\n- ".join(errors))
    with tx(con):
        result = [_store(con, uni, rec, checked, warnings) for rec, checked in recs]
        log(con, "Gespeichert: " + ", ".join(f"{r['type']} {r['label']}" for r in result)[:400], uni["id"])
    return {"saved": result, "warnings": warnings}


def _fmt(e: ValidationError, where: str) -> str:
    return "; ".join(f"{where}.{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())


def _overridden(con, typ: str, key: str) -> set[str]:
    return {r["field"] for r in con.execute("SELECT field FROM overrides WHERE entity_type=? AND entity_key=?", (typ, key))}


def entity_key(typ: str, row: dict) -> str:
    """Stabiler Schlüssel für manuelle Korrekturen, unabhängig von internen IDs."""
    if typ == "module_version":
        return f"{row['module_id']}|{row['version']}"
    return row.get("slug") or f"{row.get('university_id') or row.get('module_id')}|{row['key']}"


def _put(con, typ: str, unique: dict, data: dict, warnings: list) -> tuple[int, str]:
    """Einfügen oder ergänzen. Manuell korrigierte Felder bleiben unangetastet."""
    table = TABLES[typ]
    data = {k: dumps(v) for k, v in data.items() if v not in (None, [], "")}
    row = con.execute(f"SELECT * FROM {table} WHERE " + " AND ".join(f"{k}=?" for k in unique), tuple(unique.values())).fetchone()
    if row is None:
        cols = {**unique, **data, "updated_at": now()}
        cur = con.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values()))
        return cur.lastrowid, "neu"
    locked = _overridden(con, typ, entity_key(typ, dict(row))) & data.keys()
    if locked:
        warnings.append(f"{typ} {row['id']}: manuell korrigierte Felder nicht überschrieben: {', '.join(sorted(locked))}")
        data = {k: v for k, v in data.items() if k not in locked}
    if data:
        con.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in data)},updated_at=? WHERE id=?", (*data.values(), now(), row["id"]))
    return row["id"], "aktualisiert"


def _program(con, uid: int, name: str, degree: str, warnings: list) -> int:
    return _put(con, "program", {"university_id": uid, "key": f"{title_key(name)}|{slugify(degree)}"}, {"name": name, "degree": degree}, warnings)[0]


def _store(con, uni: dict, rec, checked, warnings) -> dict:
    uid, typ = uni["id"], rec.type
    d = rec.model_dump(exclude={"type", "evidence"}, exclude_none=True)
    if typ == "conflict":
        mid = find_module(con, uid, rec.module)["id"] if rec.module else None
        con.execute("INSERT INTO conflicts(university_id,module_id,description,status,resolution,created_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT DO UPDATE SET status=excluded.status,resolution=excluded.resolution",
                    (uid, mid, rec.description, rec.status, rec.resolution, now()))
        return {"type": typ, "label": rec.description[:60], "action": rec.status}
    if typ == "topics":
        return _store_topics(con, uid, rec, checked)
    if typ == "exam_date":
        from .exam_dates import from_record
        return from_record(con, uni, rec, checked)
    if typ == "university":
        label, unique = uni["slug"], {"slug": uni["slug"]}
        if "aliases" in d:
            d["aliases"] = sorted(set(json.loads(uni["aliases"])) | set(d["aliases"]))
    elif typ == "program":
        label, unique = rec.name, {"university_id": uid, "key": f"{title_key(rec.name)}|{slugify(rec.degree)}"}
    elif typ == "regulation":
        label, unique = rec.title, {"university_id": uid, "key": f"{title_key(rec.title)}|{title_key(rec.program)}"}
    elif typ == "lecturer":
        same = find_lecturer(con, uid, d["name"])
        if same and len(same["name"]) > len(d["name"]):
            d["name"] = same["name"]
        label, unique = d["name"], {"university_id": uid, "key": person_key(d["name"])}
    elif typ == "module":
        label = f"{rec.code or ''} {rec.name}".strip()
        try:
            unique = {"id": find_module(con, uid, rec.code or rec.name)["id"]}
        except UserError as e:
            if "mehrdeutig" in str(e):
                raise
            unique = {"university_id": uid, "key": f"{title_key(rec.code)}|{title_key(rec.name)}"}
        programs = d.pop("programs", [])
    else:
        module = find_module(con, uid, rec.module)
        d.pop("module")
        label = module["name"]
        if typ == "module_version":
            unique = {"module_id": module["id"], "version": rec.version}
        elif typ == "offering":
            # Parallelveranstaltungen eines Semesters unterscheiden sich durch Studiengänge oder Prüfende.
            who = sorted(person_key(x.name) for x in rec.lecturers or [] if x.role != "responsible")
            key = "|".join([slugify(rec.semester), "+".join(sorted(slugify(p) for p in rec.programs or [])) or "+".join(who)])
            unique, label = {"module_id": module["id"], "key": key}, f"{label} {rec.semester}"
        else:
            unique = {"module_id": module["id"], "key": "|".join([rec.exam_type, title_key(rec.title), slugify(rec.semester or "")])}
            label = rec.title
            questions = d.pop("questions", [])
            person = find_lecturer(con, uid, d.pop("lecturer")) if "lecturer" in d else None
            if rec.lecturer and not person:
                raise UserError(f"Lehrperson '{rec.lecturer}' nicht angelegt. Zuerst als lecturer speichern.")
            d["lecturer_id"] = person["id"] if person else None
            first = _source(con, checked[0][0])
            d["source_id"] = first["id"] if first else None
    if typ in ("module_version", "offering"):
        d.pop(next(iter(k for k in unique if k != "module_id")), None)
    eid, action = _put(con, typ, unique, d, warnings)
    if typ == "module":
        for p in programs:
            pid = _program(con, uid, p["name"], p["degree"], warnings)
            con.execute("INSERT INTO module_programs(module_id,program_id,semester,mandatory) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET "
                        "semester=COALESCE(excluded.semester,semester),mandatory=COALESCE(excluded.mandatory,mandatory)",
                        (eid, pid, p.get("semester"), p.get("mandatory")))
    if typ == "offering":
        for x in rec.lecturers or []:
            person = find_lecturer(con, uid, x.name)
            con.execute("INSERT INTO offering_lecturers(offering_id,name,role,lecturer_id) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET lecturer_id=excluded.lecturer_id",
                        (eid, person["name"] if person else x.name, x.role, person["id"] if person else None))
    if typ == "lecturer":  # Früher nur namentlich erfasste Einsätze nachträglich verknüpfen
        for r in con.execute("SELECT o.offering_id,o.name,o.role FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id "
                             "JOIN modules m ON m.id=f.module_id WHERE m.university_id=? AND o.lecturer_id IS NULL", (uid,)).fetchall():
            p = find_lecturer(con, uid, r["name"])
            if p:
                con.execute("DELETE FROM offering_lecturers WHERE offering_id=? AND name=? AND role=?", tuple(r))
                con.execute("INSERT OR IGNORE INTO offering_lecturers VALUES(?,?,?,?)", (r["offering_id"], p["name"], r["role"], p["id"]))
    if typ == "exam" and questions:
        con.execute("DELETE FROM exam_questions WHERE exam_id=?", (eid,))
        for q in questions:
            qid = con.execute("INSERT INTO exam_questions(exam_id,number,description,points,difficulty,minutes,task_types,methods,page) VALUES(?,?,?,?,?,?,?,?,?)",
                              (eid, q["number"], q["description"], q.get("points"), q.get("difficulty"), q.get("minutes"),
                               dumps(q.get("task_types", [])), dumps(q.get("methods", [])), q.get("page"))).lastrowid
            con.executemany("INSERT OR IGNORE INTO question_topics VALUES(?,?,?)", [(qid, t["topic"], t["role"]) for t in q["topics"]])
    full = rec.model_dump(exclude_none=True)
    for url, ev, state, page in checked:
        sid = add_source(con, url, uid)
        for f in ev.fields:
            val = str(dumps(full[f]))
            con.execute("DELETE FROM evidence WHERE entity_type=? AND entity_id=? AND field=? AND source_id=? AND value<>? AND review<>'rejected'",
                        (typ, eid, f, sid, val))
            con.execute("INSERT INTO evidence(entity_type,entity_id,field,value,source_id,page,quote,quote_check,created_at) VALUES(?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT DO UPDATE SET quote_check=excluded.quote_check,page=excluded.page,"
                        "review=CASE WHEN value=excluded.value THEN review ELSE 'open' END,value=excluded.value",
                        (typ, eid, f, val, sid, page, ev.quote, state, now()))
    return {"type": typ, "id": eid, "label": label, "action": action}


def _store_topics(con, uid, rec, checked) -> dict:
    module = find_module(con, uid, rec.module)
    person = find_lecturer(con, uid, rec.lecturer) if rec.lecturer else None
    if rec.lecturer and not person:
        raise UserError(f"Lehrperson '{rec.lecturer}' nicht angelegt. Zuerst als lecturer speichern.")
    for url, it, state, page in checked:
        sid = add_source(con, url, uid)
        con.execute(
            "INSERT INTO topic_evidence(module_id,lecturer_id,topic_id,kind,semester,emphasis,occurrences,source_id,page,quote,quote_check,note,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(module_id,topic_id,kind,source_id) DO UPDATE SET "
            "review=CASE WHEN quote=excluded.quote AND lecturer_id IS excluded.lecturer_id AND emphasis IS excluded.emphasis THEN review ELSE 'open' END,"
            "lecturer_id=excluded.lecturer_id,semester=excluded.semester,emphasis=excluded.emphasis,occurrences=excluded.occurrences,"
            "page=excluded.page,quote=excluded.quote,quote_check=excluded.quote_check,note=excluded.note",
            (module["id"], person["id"] if person else None, it.topic, rec.kind, rec.semester or "", it.emphasis, it.occurrences, sid, page, it.quote, state, it.note, now()))
    return {"type": "topics", "label": f"{module['name']}: {len(checked)} Themen ({rec.kind})", "action": "gespeichert"}


# --- Prüfung durch den quality-reviewer -------------------------------------

def review(con, ids: list[str], verdict: str, note: str | None) -> dict:
    """IDs mit Präfix t (t12) sind Themennachweise, sonst Feldbelege."""
    cleared = []
    with tx(con):
        for i in ids:
            if i.startswith("d"):
                if not con.execute("UPDATE exam_dates SET review=?,review_note=?,updated_at=? WHERE id=?", (verdict, note, now(), int(i[1:]))).rowcount:
                    raise UserError(f"Termin {i} existiert nicht")
                continue
            table = "topic_evidence" if i.startswith("t") else "evidence"
            ev = con.execute(f"SELECT * FROM {table} WHERE id=?", (int(i.lstrip("t")),)).fetchone()
            if ev is None:
                raise UserError(f"Beleg {i} existiert nicht")
            if verdict == "verified" and ev["quote_check"] == "failed":
                raise UserError(f"Beleg {i}: Zitat steht nicht im Dokument, kann nicht bestätigt werden")
            con.execute(f"UPDATE {table} SET review=?,review_note=? WHERE id=?", (verdict, note, ev["id"]))
            if verdict == "rejected" and table == "evidence":
                cleared += _recompute(con, ev)
        log(con, f"{len(ids)} Belege {'bestätigt' if verdict == 'verified' else 'verworfen'}")
    return {"reviewed": len(ids), "verdict": verdict, "changed_fields": cleared}


def _recompute(con, ev) -> list[str]:
    """Nach Ablehnung zählt ein verbleibender Beleg, sonst wird das Feld geleert."""
    typ, f, table = ev["entity_type"], ev["field"], TABLES[ev["entity_type"]]
    cols = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    if f in REQUIRED[typ] or f not in cols:
        return []
    row = dict(con.execute(f"SELECT * FROM {table} WHERE id=?", (ev["entity_id"],)).fetchone())
    if f in _overridden(con, typ, entity_key(typ, row)):
        return []
    rest = con.execute("SELECT value FROM evidence WHERE entity_type=? AND entity_id=? AND field=? AND review<>'rejected' "
                       "ORDER BY review='verified' DESC, id DESC LIMIT 1", (typ, ev["entity_id"], f)).fetchone()
    con.execute(f"UPDATE {table} SET {f}=?,updated_at=? WHERE id=?", (rest["value"] if rest else None, now(), ev["entity_id"]))
    return [f"{typ}#{ev['entity_id']}.{f}"]


def override(con, typ: str, eid: int, field: str, value, reason: str) -> None:
    """Manuelle Korrektur. Bleibt bei späteren automatischen Läufen bestehen."""
    if typ not in TABLES or not reason.strip():
        raise UserError("Unbekannter Typ oder Begründung fehlt")
    table = TABLES[typ]
    cols = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")} - {"id", "key", "slug", "university_id", "module_id", "updated_at", "created_at"}
    row = con.execute(f"SELECT * FROM {table} WHERE id=?", (eid,)).fetchone()
    if row is None or field not in cols:
        raise UserError(f"{typ} {eid} oder Feld '{field}' existiert nicht")
    if value in (None, "") and field in REQUIRED[typ]:
        raise UserError(f"'{field}' darf nicht leer sein")
    with tx(con):
        con.execute(f"UPDATE {table} SET {field}=?,updated_at=? WHERE id=?", (dumps(value), now(), eid))
        _save_override(con, typ, entity_key(typ, dict(row)), field, dumps(value), reason)


def _save_override(con, typ, key, field, value, reason):
    con.execute("INSERT INTO overrides(entity_type,entity_key,field,value,reason,created_at) VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET "
                "value=excluded.value,reason=excluded.reason,created_at=excluded.created_at", (typ, key, field, value, reason, now()))
    log(con, f"Manuelle Korrektur: {typ} {key} {field} = {value} ({reason})")


def override_intensity(con, module_id: int, lecturer_id: int | None, topic: str, value: int | None, reason: str) -> None:
    if topic not in topic_ids() or value not in (None, 0, 1, 2, 3) or not reason.strip():
        raise UserError("Thema, Wert (0-3 oder leer) oder Begründung ungültig")
    with tx(con):
        _save_override(con, "profile_topic", f"{module_id}|{lecturer_id or ''}|{topic}", "intensity", value, reason)


# --- Aufgaben --------------------------------------------------------------

def plan(con, uni_ids: list[int], mode: str = "deep") -> None:
    """fast: ein Durchlauf plus Klausursuche. deep: alle Phasen, nur auf ausdrücklichen Wunsch."""
    with tx(con):
        for u in uni_ids:
            if mode == "fast":  # noch nicht begonnene Phasen einer früheren Planung entfallen
                con.execute("DELETE FROM tasks WHERE university_id=? AND status='pending' AND attempts=0 AND phase NOT IN ('fast','exams')", (u,))
            for ph in MODES[mode]:
                con.execute("INSERT INTO tasks(university_id,phase,updated_at) VALUES(?,?,?) ON CONFLICT DO NOTHING", (u, ph, now()))


def tasks(con, uni_ids: list[int]) -> list[dict]:
    if not uni_ids:
        return []
    return [dict(r) for r in con.execute(
        f"SELECT u.slug,t.* FROM tasks t JOIN universities u ON u.id=t.university_id WHERE t.university_id IN ({','.join('?' * len(uni_ids))}) ORDER BY t.university_id,t.id", uni_ids)]


def ready(con, uni_ids: list[int]) -> list[dict]:
    ts, out = tasks(con, uni_ids), []
    for t in ts:
        blockers = [x for x in ts if x["university_id"] == t["university_id"]
                    and PHASES[x["phase"]] < PHASES[t["phase"]] and x["status"] not in ("done", "failed")]
        if t["status"] == "pending" and not blockers:
            out.append({"university": t["slug"], "phase": t["phase"], "agent": PHASE_AGENT[t["phase"]], "scope": t["scope"],
                        "attempts": t["attempts"], "last_note": t["note"]})
    return sorted(out, key=lambda t: (-PHASES[t["phase"]], t["university"]))  # Begonnenes zuerst abschließen


def claim(con, uni_id: int, phase: str, by: str) -> dict:
    with tx(con):
        t = con.execute("SELECT * FROM tasks WHERE university_id=? AND phase=?", (uni_id, phase)).fetchone()
        if t is None:
            raise UserError("Aufgabe nicht geplant. Zuerst: task plan")
        if t["status"] == "running" and t["lease_until"] > now():
            raise UserError(f"Aufgabe läuft bereits bei '{t['claimed_by']}' bis {t['lease_until']}")
        if t["status"] in ("done", "failed"):
            raise UserError(f"Aufgabe ist '{t['status']}'. Erneut öffnen mit: task reopen")
        if t["status"] == "pending" and not any(r["phase"] == phase for r in ready(con, [uni_id])):
            raise UserError("Vorherige Phasen sind noch nicht abgeschlossen")
        until = (datetime.now(timezone.utc) + timedelta(minutes=LEASE_MIN)).isoformat(timespec="seconds")
        con.execute("UPDATE tasks SET status='running',attempts=attempts+1,claimed_by=?,lease_until=?,updated_at=?,started_at=? WHERE id=?",
                    (by, until, now(), now(), t["id"]))
        log(con, f"Phase {phase} begonnen ({by})", uni_id)
    return {"phase": phase, "scope": t["scope"], "lease_until": until, "attempt": t["attempts"] + 1, "previous_note": t["note"]}


def finish(con, uni_id: int, phase: str, status: str, note: str) -> dict:
    with tx(con):
        t = con.execute("SELECT * FROM tasks WHERE university_id=? AND phase=?", (uni_id, phase)).fetchone()
        if t is None or t["status"] != "running":
            raise UserError("Aufgabe ist nicht in Arbeit. Zuerst: task claim")
        if status == "done":
            open_ = _open_work(con, uni_id, phase)
            if open_:
                raise UserError("Noch offen:\n- " + "\n- ".join(open_))
        elif t["attempts"] < MAX_ATTEMPTS:
            status = "pending"  # erneuter Versuch, Notiz bleibt erhalten
        spent = int((datetime.now(timezone.utc) - datetime.fromisoformat(t["started_at"])).total_seconds()) if t["started_at"] else 0
        con.execute("UPDATE tasks SET status=?,note=?,claimed_by=NULL,lease_until=NULL,updated_at=?,seconds=COALESCE(seconds,0)+? WHERE id=?", (status, note, now(), spent, t["id"]))
        log(con, f"Phase {phase}: {status}. {note}"[:400], uni_id)
    return {"phase": phase, "status": status}


def _open_work(con, uni_id, phase) -> list[str]:
    if phase == "review":
        n = len(open_evidence(con, uni_id))
        return [f"{n} ungeprüfte Belege (review list)"] if n else []
    types = [t for t, p in SOURCE_TYPES.items() if p == phase]
    plans = ["pruefungsplan", "hilfsmittel"]
    if phase == "fast":
        types = [t for t, p in SOURCE_TYPES.items() if p == "documents"] + plans
    elif phase == "exams" and con.execute("SELECT 1 FROM tasks WHERE university_id=? AND phase='fast'", (uni_id,)).fetchone():
        types = [t for t in SOURCE_TYPES if SOURCE_TYPES[t] in ("exams", "materials") and t not in plans]
    if not types:
        return []
    return [f"[{r['status']}] {r['url']}" for r in con.execute(
        f"SELECT url,status FROM sources WHERE university_id=? AND status IN ('queued','fetched') AND type IN ({','.join('?' * len(types))})",
        (uni_id, *types))]


def reopen(con, uni_id: int, phase: str, scope: str | None) -> None:
    with tx(con):
        n = con.execute("UPDATE tasks SET status='pending',attempts=0,claimed_by=NULL,lease_until=NULL,scope=?,updated_at=? "
                        "WHERE university_id=? AND phase=?", (scope, now(), uni_id, phase)).rowcount
        if not n:
            raise UserError("Aufgabe nicht geplant")


def resume(con, uni_ids: list[int], force: bool, phase: str | None = None) -> dict:
    reset = []
    with tx(con):
        for t in tasks(con, uni_ids):
            if t["status"] == "running" and phase in (None, t["phase"]) and (force or t["lease_until"] <= now()):
                # Unterbrechungen zählen nicht als Fehlversuch.
                con.execute("UPDATE tasks SET status='pending',attempts=MAX(0,attempts-1),claimed_by=NULL,lease_until=NULL,"
                            "note=COALESCE(note,'unterbrochen'),updated_at=? WHERE id=?", (now(), t["id"]))
                reset.append(f"{t['slug']}/{t['phase']}")
    ts = tasks(con, uni_ids)
    return {"reset": reset, "still_running": [f"{t['slug']}/{t['phase']}" for t in ts if t["status"] == "running"],
            "failed": [f"{t['slug']}/{t['phase']}: {t['note']}" for t in ts if t["status"] == "failed"], "ready": ready(con, uni_ids)}


# --- Abfragen --------------------------------------------------------------

def evidence(con, uni_id: int) -> list[dict]:
    where = " OR ".join(f"(e.entity_type='{t}' AND e.entity_id IN ({q}))" for t, q in SCOPE.items())
    return [dict(r) for r in con.execute(
        f"SELECT e.*,s.url,s.title AS source_title,d.text_path FROM evidence e JOIN sources s ON s.id=e.source_id "
        f"LEFT JOIN documents d ON d.id=s.document_id WHERE {where} ORDER BY e.entity_type,e.entity_id,e.field", [uni_id] * len(SCOPE))]


def topic_evidence(con, uni_id: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT t.*,m.name AS module,m.code,l.name AS lecturer,s.url,s.type AS source_type,s.title AS source_title,d.text_path,d.quality FROM topic_evidence t "
        "JOIN modules m ON m.id=t.module_id JOIN sources s ON s.id=t.source_id LEFT JOIN documents d ON d.id=s.document_id "
        "LEFT JOIN lecturers l ON l.id=t.lecturer_id WHERE m.university_id=? ORDER BY m.id,t.kind,t.source_id,t.page", (uni_id,))]


def open_evidence(con, uni_id: int) -> list[dict]:
    a = [{**e, "ref": str(e["id"]), "label": f"{e['entity_type']}#{e['entity_id']}.{e['field']} = {e['value']}"} for e in evidence(con, uni_id) if e["review"] == "open"]
    b = [{**t, "ref": f"t{t['id']}", "label": f"THEMA {t['topic_id']} | {t['module']} | {t['kind']}"
          + (f" | {t['lecturer']}" if t["lecturer"] else "") + (f" | Umfang {t['emphasis']}" if t["emphasis"] else "")}
         for t in topic_evidence(con, uni_id) if t["review"] == "open"]
    d = [{**dict(r), "ref": f"d{r['id']}", "label": f"TERMIN {r['title']} {r['date'] or 'ohne Datum'} {r['start_time'] or ''} | {r['review_note'] or ''}"} for r in con.execute(
        "SELECT e.id,e.title,e.date,e.start_time,e.review_note,e.semester,x.source_id,x.page,x.quote,x.quote_check,s.url FROM exam_dates e JOIN exam_date_sources x ON x.exam_date_id=e.id JOIN sources s ON s.id=x.source_id "
        "WHERE e.university_id=? AND e.review='open' GROUP BY e.id", (uni_id,))]
    return a + b + d
