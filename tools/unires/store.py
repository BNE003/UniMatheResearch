"""Speichern mit Belegprüfung, Aufgabenverwaltung und Wiederaufnahme."""
import json
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from pydantic import ValidationError

from . import config
from .db import TABLES, dumps, now, tx
from .extract import load_text
from .fetch import add_source
from .models import KINDS, Payload
from .textutil import person_key, quote_in_text, semester_key, slugify

# Reihenfolge: Aufgaben höheren Rangs starten erst, wenn niedrigere fertig sind.
PHASES = {"overview": 0, "documents": 1, "professors": 1, "exams": 1, "review": 2}
PHASE_AGENT = {"overview": "university-researcher", "documents": "document-analyzer",
               "professors": "professor-researcher", "exams": "exam-researcher", "review": "quality-reviewer"}
SOURCE_TYPES = {
    "modulhandbuch": "documents", "spo": "documents",
    "pruefungsplan": "exams", "hilfsmittel": "exams", "altklausur": "exams", "probeklausur": "exams",
    "formelsammlung": "exams",
    "website": None, "profil": None, "verzeichnis": None, "sonstige": None,
}
LEASE_MIN = 45
MAX_ATTEMPTS = 3
REQUIRED = {"professors": {"name"}, "modules": {"name", "program"}, "exams": {"title", "kind"}, "universities": {"name"}}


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
    for probe in [name, *aliases]:
        try:
            u = resolve(con, probe)
            break
        except UserError:
            u = None
    with tx(con):
        if u is None:
            con.execute("INSERT INTO universities(slug,name,created_at,updated_at) VALUES(?,?,?,?)",
                        (slugify(name), name, now(), now()))
            u = dict(con.execute("SELECT * FROM universities WHERE slug=?", (slugify(name),)).fetchone())
        elif slugify(name) != slugify(u["name"]):
            aliases = [*aliases, name]
        merged = sorted(set(json.loads(u["aliases"])) | set(aliases))
        con.execute("UPDATE universities SET aliases=?,updated_at=? WHERE id=?", (dumps(merged), now(), u["id"]))
        for k, v in f.items():
            if v:
                con.execute(f"UPDATE universities SET {k}=COALESCE({k},?) WHERE id=?", (v, u["id"]))
    return dict(con.execute("SELECT * FROM universities WHERE id=?", (u["id"],)).fetchone())


# --- Speichern -------------------------------------------------------------

_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}


def _title_key(s: str | None) -> str:
    return "-".join(_ROMAN.get(p, p) for p in slugify(s or "").split("-"))


def _key(rec) -> str:
    if rec.type == "professor":
        return person_key(rec.name)
    if rec.type == "module":
        return f"{_title_key(rec.name)}|{_title_key(rec.program)}"
    return "|".join([rec.kind, _title_key(rec.title), _title_key(rec.program), slugify(rec.version or "")])


@lru_cache(maxsize=64)
def _pages(text_path: str):
    return load_text(text_path)


def check_quote(text_path: str | None, page: int | None, quote: str) -> tuple[str, int | None]:
    """('passed', Seite) | ('failed', None) | ('unchecked', page)"""
    if not text_path or not (config.TEXTS / text_path).exists():
        return "unchecked", page
    pages = _pages(text_path)
    order = sorted(pages, key=lambda p: abs(p["page"] - (page or 1)))
    for p in order:
        if quote_in_text(quote, p["text"]):
            return "passed", p["page"]
    for a, b in zip(pages, pages[1:]):  # Zitat über einen Seitenumbruch
        if quote_in_text(quote, a["text"] + "\n" + b["text"]):
            return "passed", a["page"]
    return "failed", None


def _topic_ids() -> set[str]:
    return {t["id"] for t in json.loads(config.APP_TOPICS.read_text(encoding="utf-8"))["topics"]}


def save(con, raw: str) -> dict:
    """Alles oder nichts: ein falsches Zitat verwirft die ganze Lieferung mit Begründung."""
    try:
        payload = Payload.model_validate_json(raw)
    except ValidationError as e:
        raise UserError(_fmt(e, "payload")) from e
    uni = resolve(con, payload.university)
    recs, errors, warnings, topic_ids = [], [], [], _topic_ids()
    for i, r in enumerate(payload.records):
        cls = KINDS.get(r.get("type"))
        if not cls:
            errors.append(f"records[{i}]: type muss eines sein von {', '.join(KINDS)}")
            continue
        try:
            rec = cls.model_validate(r)
        except ValidationError as e:
            errors.append(_fmt(e, f"records[{i}]"))
            continue
        bad = set(getattr(rec, "app_topics", None) or []) - topic_ids
        if bad:
            errors.append(f"records[{i}]: unbekannte app_topics {sorted(bad)}")
        checked = []
        for j, ev in enumerate(rec.evidence):
            src = con.execute("SELECT * FROM sources WHERE url=?", (str(ev.source),)).fetchone() \
                or con.execute("SELECT * FROM sources WHERE url=?", (str(ev.source).rstrip("/"),)).fetchone()
            state, page = check_quote(src["text_path"] if src else None, ev.page, ev.quote)
            where = f"records[{i}].evidence[{j}]"
            if state == "failed":
                errors.append(f"{where}: Zitat steht nicht im Dokument: {ev.quote[:90]!r}")
            elif state == "unchecked":
                warnings.append(f"{where}: Quelle nicht lokal abgerufen, Zitat ungeprüft. Besser: ./research fetch URL")
            elif ev.page and page != ev.page:
                warnings.append(f"{where}: Seite korrigiert {ev.page} -> {page}")
            for f in ev.fields:
                v = getattr(rec, f)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and not _number_in(v, ev.quote):
                    warnings.append(f"{where}: Wert {f}={v} steht nicht im Zitat")
            checked.append((src["url"] if src else str(ev.source), ev, state, page))
        recs.append((rec, checked))
    if errors:
        raise UserError("Nichts gespeichert.\n- " + "\n- ".join(errors))
    result = []
    with tx(con):
        for rec, checked in recs:
            result.append(_upsert(con, uni["id"], rec, checked))
    return {"saved": result, "warnings": warnings}


def _fmt(e: ValidationError, where: str) -> str:
    return "; ".join(f"{where}.{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())


_ORDINALS = {1: "erste", 2: "zweite", 3: "dritte", 4: "vierte", 5: "fünfte", 6: "sechste", 7: "siebte", 8: "achte"}


def _number_in(v, quote: str) -> bool:
    if v in _ORDINALS and re.search(rf"\b{_ORDINALS[v]}[nrms]?\b", quote, re.I):  # "im ersten Studiensemester"
        return True
    forms = {f"{v:g}", f"{v:g}".replace(".", ",")}
    if v % 30 == 0:  # "1,5 Stunden" für 90 Minuten
        forms |= {f"{v / 60:g}", f"{v / 60:g}".replace(".", ",")}
    return any(re.search(rf"(?<![\d,.]){re.escape(f)}(?!\d)", quote) for f in forms)


def _upsert(con, uni_id, rec, checked) -> dict:
    table = TABLES[rec.type]
    data = {k: dumps(v) for k, v in rec.model_dump(exclude={"type", "evidence"}).items() if v not in (None, [], "")}
    if rec.type == "university":
        data.pop("version", None)
        eid, action = uni_id, "aktualisiert"
    else:
        key = _key(rec)
        row = con.execute(f"SELECT * FROM {table} WHERE university_id=? AND key=?", (uni_id, key)).fetchone()
        if row is None:
            cols = ["university_id", "key", "updated_at", *data]
            cur = con.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                              (uni_id, key, now(), *data.values()))
            eid, action, data = cur.lastrowid, "neu", {}
        else:
            eid, action = row["id"], "aktualisiert"
            old, new = semester_key(row["version"]), semester_key(rec.version)
            if old > new:  # Älterer oder undatierter Stand überschreibt keinen neueren.
                action, data = "nur Belege (neuerer Stand vorhanden)", {}
    if data:
        con.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in data)},updated_at=? WHERE id=?",
                    (*data.values(), now(), eid))
    version = rec.version or ""
    for url, ev, state, page in checked:
        sid = add_source(con, url, uni_id)
        for f in ev.fields:
            val = str(dumps(getattr(rec, f)))
            con.execute("DELETE FROM evidence WHERE entity_type=? AND entity_id=? AND field=? AND source_id=? "
                        "AND version=? AND value<>?", (rec.type, eid, f, sid, version, val))
            con.execute(
                "INSERT INTO evidence(entity_type,entity_id,field,value,source_id,page,quote,version,quote_check,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET quote_check=excluded.quote_check,page=excluded.page",
                (rec.type, eid, f, val, sid, page, ev.quote, version, state, now()))
    return {"type": rec.type, "id": eid, "action": action}


# --- Prüfung durch den quality-reviewer -------------------------------------

def review(con, ids: list[int], verdict: str, note: str | None) -> dict:
    cleared = []
    with tx(con):
        for i in ids:
            ev = con.execute("SELECT * FROM evidence WHERE id=?", (i,)).fetchone()
            if ev is None:
                raise UserError(f"Beleg {i} existiert nicht")
            if verdict == "verified" and ev["quote_check"] == "failed":
                raise UserError(f"Beleg {i}: Zitat steht nicht im Dokument, kann nicht bestätigt werden")
            con.execute("UPDATE evidence SET review=?,review_note=? WHERE id=?", (verdict, note, i))
            if verdict == "rejected":
                cleared += _recompute(con, ev)
    return {"reviewed": len(ids), "verdict": verdict, "changed_fields": cleared}


def _recompute(con, ev) -> list[str]:
    """Nach Ablehnung zählt der neueste verbleibende Beleg, sonst wird das Feld geleert."""
    table, f = TABLES[ev["entity_type"]], ev["field"]
    if f in REQUIRED[table] or f == "version":
        return []
    rest = con.execute("SELECT value,version FROM evidence WHERE entity_type=? AND entity_id=? AND field=? "
                       "AND review<>'rejected' ORDER BY review='verified' DESC, id DESC",
                       (ev["entity_type"], ev["entity_id"], f)).fetchall()
    best = max(rest, key=lambda r: semester_key(r["version"]), default=None)
    con.execute(f"UPDATE {table} SET {f}=?,updated_at=? WHERE id=?", (best["value"] if best else None, now(), ev["entity_id"]))
    return [f"{ev['entity_type']}#{ev['entity_id']}.{f}"]


# --- Aufgaben --------------------------------------------------------------

def plan(con, uni_ids: list[int]) -> None:
    with tx(con):
        for u in uni_ids:
            for ph in PHASES:
                con.execute("INSERT INTO tasks(university_id,phase,updated_at) VALUES(?,?,?) ON CONFLICT DO NOTHING", (u, ph, now()))


def tasks(con, uni_ids: list[int]) -> list[dict]:
    if not uni_ids:
        return []
    q = ",".join("?" * len(uni_ids))
    return [dict(r) for r in con.execute(
        f"SELECT u.slug,t.* FROM tasks t JOIN universities u ON u.id=t.university_id WHERE t.university_id IN ({q}) ORDER BY t.id", uni_ids)]


def ready(con, uni_ids: list[int]) -> list[dict]:
    ts, out = tasks(con, uni_ids), []
    for t in ts:
        blockers = [x for x in ts if x["university_id"] == t["university_id"]
                    and PHASES[x["phase"]] < PHASES[t["phase"]] and x["status"] not in ("done", "failed")]
        if t["status"] == "pending" and not blockers:
            out.append({"university": t["slug"], "phase": t["phase"], "agent": PHASE_AGENT[t["phase"]],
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
        con.execute("UPDATE tasks SET status='running',attempts=attempts+1,claimed_by=?,lease_until=?,updated_at=? WHERE id=?",
                    (by, until, now(), t["id"]))
    return {"phase": phase, "lease_until": until, "attempt": t["attempts"] + 1, "previous_note": t["note"]}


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
        con.execute("UPDATE tasks SET status=?,note=?,claimed_by=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                    (status, note, now(), t["id"]))
    return {"phase": phase, "status": status}


def _open_work(con, uni_id, phase) -> list[str]:
    if phase == "review":
        n = len(open_evidence(con, uni_id))
        return [f"{n} ungeprüfte Belege (review list)"] if n else []
    types = [t for t, p in SOURCE_TYPES.items() if p == phase]
    if not types:
        return []
    return [f"[{r['status']}] {r['url']}" for r in con.execute(
        f"SELECT url,status FROM sources WHERE university_id=? AND status IN ('queued','fetched') AND type IN ({','.join('?' * len(types))})",
        (uni_id, *types))]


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

def entity_filter(uni_id: int) -> tuple[str, list]:
    parts, args = ["(e.entity_type='university' AND e.entity_id=?)"], [uni_id]
    for typ in ("professor", "module", "exam"):
        parts.append(f"(e.entity_type='{typ}' AND e.entity_id IN (SELECT id FROM {TABLES[typ]} WHERE university_id=?))")
        args.append(uni_id)
    return "(" + " OR ".join(parts) + ")", args


def evidence(con, uni_id: int) -> list[dict]:
    w, a = entity_filter(uni_id)
    return [dict(r) for r in con.execute(
        f"SELECT e.*,s.url,s.title AS source_title,s.text_path FROM evidence e JOIN sources s ON s.id=e.source_id WHERE {w} ORDER BY e.entity_type,e.entity_id,e.field", a)]


def open_evidence(con, uni_id: int) -> list[dict]:
    return [e for e in evidence(con, uni_id) if e["review"] == "open"]
