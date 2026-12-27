import argparse
import json
import re
import signal
import sys
from pathlib import Path

from . import config
from .db import connect, now, tx

U = "https://…/dokument.pdf"
EXAMPLE = {"university": "hochschule-musterstadt", "records": [
    {"type": "module", "name": "Mathematik II", "code": "IB040", "programs": [{"name": "Informatik", "degree": "B.Sc.", "semester": 2, "mandatory": True}],
     "evidence": [{"fields": ["name", "code", "programs"], "source": U, "page": 7, "quote": "wörtlicher Auszug"}]},
    {"type": "module_version", "module": "IB040", "version": "SoSe 2026", "ects": 7, "contents": ["Differentialrechnung"], "responsible": ["Anna Muster"],
     "evidence": [{"fields": ["ects"], "source": U, "page": 7, "quote": "7 ECTS"}]},
    {"type": "lecturer", "name": "Anna Muster", "academic_title": "Prof. Dr.", "evidence": [{"fields": ["name", "academic_title"], "source": U, "quote": "Prof. Dr. Anna Muster"}]},
    {"type": "offering", "module": "IB040", "semester": "WiSe 2026/27", "programs": ["IF"], "lecturers": [{"name": "Anna Muster", "role": "examiner"}],
     "exam_form": "Klausur", "exam_duration_min": 90, "aids": "…", "evidence": [{"fields": ["exam_form", "exam_duration_min"], "source": U, "page": 1, "quote": "Klausur 90 min"}]},
    {"type": "topics", "module": "IB040", "source": U, "kind": "exercise_sheet", "lecturer": "Anna Muster", "semester": "SoSe 2025",
     "items": [{"topic": "partial_integration", "page": 2, "quote": "partielle Integration", "occurrences": 3, "emphasis": 3}]},
    {"type": "exam", "module": "IB040", "title": "Übungsklausur Mathematik II", "exam_type": "official_practice_exam", "lecturer": "Anna Muster", "semester": "SoSe 2021",
     "duration_min": 90, "points": 90, "access": "public", "questions": [{"number": "1a", "description": "Bestimmtes Integral mit partieller Integration berechnen", "points": 5,
     "difficulty": 2, "task_types": ["calculation"], "topics": [{"topic": "partial_integration", "role": "main"}], "page": 1}],
     "evidence": [{"fields": ["title", "duration_min"], "source": U, "page": 1, "quote": "Bearbeitungszeit 90 Minuten"}]},
    {"type": "exam_date", "title": "Mathematik II", "semester": "WiSe 2026/27", "date": "2027-01-28", "start_time": "10:30", "duration_min": 90, "programs": ["IF"], "examiners": ["Muster"], "status": "confirmed",
     "evidence": [{"fields": ["date", "start_time"], "source": U, "page": 1, "quote": "Do 2027-01-28 10:30 Klausur 90 min Mathematik II"}]},
    {"type": "conflict", "module": "IB040", "description": "Handbuch SoSe 2026 nennt 7 ECTS, SPO 2020 nennt 8 ECTS", "status": "open"},
]}


def out(x) -> None:
    print(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1, default=str))


def scope(con, a) -> list[dict]:
    from .store import UserError, resolve
    if getattr(a, "uni", None):
        return [resolve(con, a.uni)]
    if getattr(a, "state", None):
        if a.state not in config.STATES:
            raise UserError(f"Unbekanntes Bundesland: {a.state}")
        return [dict(r) for r in con.execute("SELECT * FROM universities WHERE state=? ORDER BY slug", (a.state,))]
    return [dict(r) for r in con.execute("SELECT * FROM universities ORDER BY slug")]


def cmd_uni(con, a):
    from . import store
    if a.action == "add":
        if not a.name:
            raise store.UserError("--name fehlt")
        u = store.add_university(con, a.name, state=a.state, city=a.city, website=a.website, kind=a.kind,
                                 short_name=a.short, aliases=a.alias)
        out({k: u[k] for k in ("id", "slug", "name", "state", "city")})
    elif a.action == "list":
        for u in scope(con, a):
            ts = store.tasks(con, [u["id"]])
            out(f"{u['slug']:45} {u['state'] or '?':22} Aufgaben fertig: {sum(t['status'] == 'done' for t in ts)}/{len(ts)}")
    else:
        from .db import SCOPE, TABLES, rows
        u = store.resolve(con, a.ref or a.uni or a.name or "")
        hide = ("key", "university_id", "updated_at", "created_at")
        for t, q in SCOPE.items():
            for r in rows(con, f"SELECT * FROM {TABLES[t]} WHERE id IN ({q})", (u["id"],)):
                if not a.type or a.type == t:
                    out(f"{t} " + json.dumps({k: v for k, v in r.items() if v not in (None, [], "") and k not in hide}, ensure_ascii=False))


def cmd_state(con, a):
    from .store import UserError
    if a.state not in config.STATES:
        raise UserError(f"Unbekanntes Bundesland. Erlaubt: {', '.join(config.STATES)}")
    if a.source:
        with tx(con):
            con.execute("INSERT INTO state_lists VALUES(?,?,?,?,?) ON CONFLICT(state) DO UPDATE SET source_url=excluded.source_url,"
                        "expected=excluded.expected,notes=excluded.notes,updated_at=excluded.updated_at",
                        (a.state, a.source, a.expected or 0, a.note, now()))
    r = con.execute("SELECT * FROM state_lists WHERE state=?", (a.state,)).fetchone()
    n = con.execute("SELECT COUNT(*) FROM universities WHERE state=?", (a.state,)).fetchone()[0]
    out({"state": a.state, "list": dict(r) if r else None, "registered": n})


def cmd_source(con, a):
    from . import store
    from .fetch import add_source
    if a.action == "add":
        if not (a.url and a.uni):
            raise store.UserError("URL und --uni angeben")
        u = store.resolve(con, a.uni)
        with tx(con):
            out({"id": add_source(con, a.url, u["id"], a.type, a.title), "url": a.url})
    elif a.action in ("done", "skip"):
        with tx(con):
            n = con.execute("UPDATE sources SET status=?,note=? WHERE url=? OR id=?",
                            ("analyzed" if a.action == "done" else "skipped", a.note, a.url, int(a.url) if a.url.isdigit() else -1)).rowcount
        if not n:
            raise store.UserError("Quelle unbekannt")
        out("ok")
    else:
        ids = [u["id"] for u in scope(con, a)]
        for r in con.execute("SELECT s.*,d.pages,d.path FROM sources s LEFT JOIN documents d ON d.id=s.document_id ORDER BY s.id"):
            if r["university_id"] in ids and (not a.status or r["status"] == a.status) and (not a.type or r["type"] == a.type):
                out(f"{r['id']} [{r['status']}] {r['type'] or '-'} | {r['title'] or '-'} | {r['pages'] or '?'} S. | {r['url']}" + (f" | {r['error'] or r['note']}" if r["error"] or r["note"] else ""))


TEACHING = ("skript", "folien", "uebungsblatt", "musterloesung", "tutorium", "lernmaterial", "formelsammlung")


def check_foreign(con, uid: int, a) -> None:
    """Lehrmaterial fremder Herkunft zählt nicht für das Modul: vor dem Laden begründen und auf wenige Beispiele begrenzen."""
    from urllib.parse import urlsplit
    from .store import UserError
    host = lambda u: ".".join(urlsplit(re.sub(r"^https?://web\.archive\.org/web/[^/]+/", "", u or "")).netloc.lower().split(":")[0].split(".")[-2:])
    own = host(con.execute("SELECT website FROM universities WHERE id=?", (uid,)).fetchone()[0])
    planned = con.execute("SELECT 1 FROM tasks WHERE university_id=?", (uid,)).fetchone()
    known = [r[0] for r in con.execute(f"SELECT url FROM sources WHERE document_id IS NOT NULL AND type IN ({','.join('?' * len(TEACHING))})", TEACHING)]
    new = [u for u in a.urls if u not in known and (host(u) != own or not planned)]
    if not new or a.counts or a.module:
        return
    if not a.why:
        raise UserError("Material fremder Herkunft. Zählt es nachweislich zu diesem Modul: --counts. Sonst nicht laden, nur 'source add'. Für einzelne Beispiele --why 'offene Frage'")
    for h in {host(u) for u in new}:
        if sum(host(u) == h for u in known) + sum(host(u) == h for u in new) > 2:
            raise UserError(f"Höchstens 2 Beispiele je fremder Quelle ({h}). Weitere nur als Fundstelle mit 'source add'")


def cmd_search(con, a):
    from . import hunt, store
    if a.action == "hook":  # von .claude/settings.json aufgerufen
        r = hunt.hook(con, json.load(sys.stdin))
        return out(r) if r else None
    u = store.resolve(con, a.uni or "")
    m = store.find_module(con, u["id"], a.module) if a.module else None
    if a.action == "plan":
        out(hunt.plan(con, u, m, a.mode))
    elif a.action == "github":
        for x in hunt.github(con, u, a.query):
            out(f"{x['title']} | {x['url']}")
    elif a.action == "log":
        out({"id": hunt.log_search(con, a.query, [], a.domains or [], u["id"], m and m["id"])})
    else:
        for r in con.execute("SELECT * FROM searches WHERE university_id=? AND (? IS NULL OR module_id=?) ORDER BY at", (u["id"], m and m["id"], m and m["id"])):
            res = json.loads(r["results"])
            out(f"{r['at'][:10]} {r['query']} {r['domains'] if r['domains'] != '[]' else ''} -> {len(res)} Treffer")
            for x in res if a.full else []:
                out(f"    {x['title']} | {x['url']}")


def cmd_find(con, a):
    from . import hunt, store
    u = store.resolve(con, a.uni)
    out(hunt.find(con, u, a.url, module=a.module, type=a.type, title=a.title, lecturer=a.lecturer, semester=a.semester, access=a.access, note=a.note))


def cmd_prune(con, a):
    from . import hunt
    for u in scope(con, a):
        out({"university": u["slug"], "excluded": hunt.prune(con, u["id"])})


def cmd_stats(con, a):
    from . import hunt
    out(hunt.stats(con))


def cmd_fetch(con, a):
    from . import hunt, store
    from .fetch import FetchError, add_source, fetch
    uid = store.resolve(con, a.uni)["id"] if a.uni else None
    bad = 0
    if uid and a.type in TEACHING:
        check_foreign(con, uid, a)
    for url in a.urls:
        why = None if a.why or a.refresh else hunt.skip_reason(url, None, a.type)
        if why:
            with tx(con):
                sid = add_source(con, url, uid, a.type)
                con.execute("UPDATE sources SET status=CASE WHEN document_id IS NULL THEN 'skipped' ELSE status END,excluded=? WHERE id=?", (why, sid))
            out({"url": url, "status": "skipped", "reason": why + ". Nur bei klarem Nutzen: --why 'Grund'"})
            continue
        try:
            r = fetch(con, url, uid, a.type, a.render, a.refresh, a.ocr)
            out({k: r.get(k) for k in ("id", "url", "title", "status", "method", "pages", "ocr_pages", "cached", "duplicate")})
        except FetchError as e:
            bad += 1
            out({"url": url, "status": "failed", "error": str(e)})
    if a.module and uid:
        for url in a.urls:
            if con.execute("SELECT 1 FROM sources WHERE url=? AND document_id IS NOT NULL", (url,)).fetchone():
                hunt.find(con, store.resolve(con, a.uni), url, module=a.module, type=a.type, lecturer=a.lecturer, semester=a.semester, access=None, note="")
    if bad == len(a.urls):
        sys.exit(1)


def _source(con, ref):
    from .store import UserError
    r = con.execute("SELECT s.*,d.text_path,d.path,d.pages FROM sources s LEFT JOIN documents d ON d.id=s.document_id WHERE s.url=? OR s.id=?",
                    (ref, int(ref) if ref.isdigit() else -1)).fetchone()
    if ref.startswith("http") and not (r and r["text_path"]):
        from .fetch import FetchError, fetch
        try:
            return fetch(con, ref)
        except FetchError as e:
            raise UserError(f"Abruf fehlgeschlagen: {e}") from e
    if not r or not r["text_path"]:
        raise UserError("Quelle noch nicht abgerufen. Zuerst: ./research fetch URL")
    return r


def _pageset(spec):
    """'3', '3-5', '3,7' oder '3-' (ab Seite 3)"""
    s = set()
    for part in spec.split(","):
        a, _, b = part.partition("-")
        s |= set(range(int(a), (int(b) if b else int(a) + 500 if part.endswith("-") else int(a)) + 1))
    return s


def cmd_text(con, a):
    from .extract import REST_MARK, load_text, tables
    from .store import UserError
    src = _source(con, a.ref)
    if a.tables:
        if not src["path"].endswith(".pdf"):
            raise UserError("--tables geht nur bei PDFs")
        todo = [p for p in sorted(_pageset(a.pages or "1-")) if p <= src["pages"]]
        for p in todo[:10]:
            out(f"=== Tabellen Seite {p} von {src['pages']} ===")
            out(tables(config.DOCUMENTS / src["path"], p))
        if len(todo) > 10:
            out(f"[weiter mit --pages {todo[10]}-]")
        return
    if a.math:
        from .hunt import math_pages
        for page, head, ids in math_pages(src["text_path"]):
            out(f"S. {page}: {head} | {', '.join(ids)}")
        return
    want, used = _pageset(a.pages) if a.pages else None, 0
    for p in load_text(src["text_path"]):
        if want and p["page"] not in want:
            continue
        text = p["text"] if a.full else p["text"].split(REST_MARK)[0]
        if a.grep:
            lines = text.splitlines()
            hits = [i for i, ln in enumerate(lines) if re.search(a.grep, ln, re.I)]
            if not hits:
                continue
            show = sorted({j for i in hits for j in range(max(0, i - a.context), min(len(lines), i + a.context + 1))})
            text = "\n".join(lines[j] for j in show)
        head = f"=== Seite {p['page']} ({p['method']}) ===\n"
        if used + len(text) > a.max_chars:
            out(head + text[:a.max_chars - used])
            out(f"[gekürzt auf Seite {p['page']}; weiter mit --pages {p['page']}- und größerem --max-chars]")
            return
        used += len(text)
        out(head + text)
    if not used:
        out("Keine Treffer.")


def cmd_links(con, a):
    from .extract import extract_links
    src = _source(con, a.ref)
    p = config.DOCUMENTS / src["path"]
    if p.suffix != ".html":
        raise SystemExit("Nur für HTML-Seiten")
    for ln in extract_links(p.read_bytes(), src["url"]):
        if not a.grep or re.search(a.grep, ln["url"] + " " + ln["text"], re.I):
            out(f"{ln['text'] or '-'} | {ln['url']}")


def cmd_save(con, a):
    from .store import save
    out(save(con, sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")))


def cmd_harvest(con, a):
    from .harvest import harvest
    uni = scope(con, a)[0]
    for ref in a.refs:
        out("\n".join(harvest(con, uni, _source(con, ref), a.program, a.semester, a.degree, a.dry, a.skip)))


def cmd_papers(con, a):
    from .papers import analyse
    uni = scope(con, a)[0]
    for ref in a.refs:
        out(analyse(con, uni, _source(con, ref), a.module, a.program, a.lecturer, a.type, a.title, a.dry, a.tasks, a.semester))


def cmd_schema(con, a):
    from .models import KINDS
    out({"beispiel": EXAMPLE, "felder": {k: {n: (f.description or str(f.annotation)).replace("typing.", "")
         for n, f in m.model_fields.items()} for k, m in KINDS.items()}} if not a.type else KINDS[a.type].model_json_schema())


def cmd_task(con, a):
    from . import store
    unis = scope(con, a)
    ids = [u["id"] for u in unis]
    single = ("claim", "done", "fail", "reopen", "usage")
    if a.action in single and not (a.uni and a.phase):
        raise store.UserError("--uni und --phase angeben")
    if a.action == "plan":
        from .hunt import settings
        store.plan(con, ids, a.mode or settings()["mode"])
        out(store.ready(con, ids))
    elif a.action == "status":
        for t in store.tasks(con, ids):
            out(f"{t['slug']:40} {t['phase']:11} {t['status']:8} Versuche {t['attempts']} {t['note'] or ''}")
    elif a.action == "next":
        out(store.ready(con, ids)[:a.limit])
    elif a.action == "claim":
        out(store.claim(con, ids[0], a.phase, a.by))
    elif a.action in ("done", "fail"):
        if not a.note:
            raise store.UserError("--note fehlt: kurz festhalten, was gefunden wurde und was fehlt")
        out(store.finish(con, ids[0], a.phase, "done" if a.action == "done" else "failed", a.note))
    elif a.action == "usage":
        with tx(con):
            con.execute("UPDATE tasks SET tokens=COALESCE(tokens,0)+? WHERE university_id=? AND phase=?", (a.tokens or 0, ids[0], a.phase))
        out("ok")
    elif a.action == "reopen":
        store.reopen(con, ids[0], a.phase, a.scope)
        out("ok")
    else:
        out(store.resume(con, ids, a.force, a.phase))
    if a.action in ("done", "fail", "reopen", "resume", "plan"):
        from . import progress
        progress.write(con)


def cmd_validate(con, a):
    from .validate import validate
    res = [validate(con, u) for u in scope(con, a)]
    out(res[0] if len(res) == 1 else res)
    if not all(r["ok"] for r in res):
        sys.exit(2)


def cmd_review(con, a):
    from . import store
    if a.action == "auto":
        from .hunt import auto_review
        for u in scope(con, a):
            out(auto_review(con, u))
    elif a.action == "list":
        for u in scope(con, a):
            todo = [e for e in store.open_evidence(con, u["id"]) if not a.grep or re.search(a.grep, e["label"] + " " + e["url"], re.I)]
            if len(todo) > a.limit:
                out(f"{u['slug']}: {a.limit} von {len(todo)} offenen Belegen (mehr mit --limit oder --grep)")
            for e in todo[:a.limit]:
                out(f"#{e['ref']} {e['label']}\n    [{e['quote_check']}] Quelle {e['source_id']} S.{e['page'] or '-'} {e.get('semester') or ''} | {e['url']}\n    „{e['quote']}“")
    else:
        if not a.ids or not re.fullmatch(r"[td]?\d+(-[td]?\d+)?(,[td]?\d+(-[td]?\d+)?)*", a.ids):
            raise store.UserError("--ids angeben, z. B. 3,7-9 für Feldbelege oder t4,t6-t12 für Themenbelege, d3 für Termine")
        if a.action == "rejected" and not a.note:
            raise store.UserError("--note mit Begründung fehlt")
        ids = []
        for part in a.ids.split(","):
            x, _, y = part.partition("-")
            pre = x[0] if x[0] in "td" else ""
            ids += [f"{pre}{i}" for i in range(int(x.lstrip("td")), int((y or x).lstrip("td")) + 1)]
        # Bereiche dürfen Lücken und bereits geprüfte Belege enthalten, aber nur diese Hochschule betreffen.
        ok = {e["ref"] for u in scope(con, a) for e in [*({"ref": str(e["id"])} for e in store.evidence(con, u["id"])), *({"ref": f"t{t['id']}"} for t in store.topic_evidence(con, u["id"])),
                                                  *({"ref": f"d{r[0]}"} for r in con.execute("SELECT id FROM exam_dates WHERE university_id=?", (u["id"],)))]}
        out(store.review(con, [i for i in ids if i in ok], a.action, a.note))


def cmd_topics(con, a):
    from rapidfuzz import fuzz
    from .store import catalog
    from .textutil import fold
    q = fold(a.query or "")
    hits = []
    for t in catalog().values():
        names = [t["id"], t["title"]["de"], t["title"]["en"], *t["synonyms"]]
        sc = max(100 if q in fold(n) else fuzz.ratio(q, fold(n)) for n in names) if q else 100
        if sc >= 72:
            hits.append((sc, t))
    for _, t in sorted(hits, key=lambda x: -x[0]) if q else hits:
        out(f"{t['id']} | {t['title']['de']}" + (f" | {'; '.join(t['synonyms'])}" if q else ""))
    if not hits:
        out("Kein Thema gefunden. Fehlt es wirklich, in der Antwort an die Koordination melden, nicht erfinden.")


def cmd_doc(con, a):
    from . import archive, store
    if a.action == "file":
        out(archive.file(con, store.resolve(con, a.uni), a.ref, module=a.module, lecturer=a.lecturer, program=a.program, type=a.type, semester=a.semester,
                         title=a.title, published=a.published, quality=a.quality, license=a.license, rights=a.rights, notes=a.note))
    elif a.action == "import":
        from .fetch import import_local
        if not a.type:
            raise store.UserError("--type fehlt, z. B. probeklausur, altklausur, uebungsblatt, skript")
        r = import_local(con, Path(a.ref).expanduser(), store.resolve(con, a.uni)["id"], a.type, a.title)
        out({k: r.get(k) for k in ("id", "url", "title", "pages", "ocr_pages", "duplicate")})
    else:
        ids = [u["id"] for u in scope(con, a)]
        for r in con.execute("SELECT d.*,(SELECT GROUP_CONCAT(id) FROM sources WHERE document_id=d.id) AS src FROM documents d ORDER BY path"):
            if r["university_id"] in ids and (a.all or not r["path"].startswith("_cache") or r["path"].endswith(".pdf")):
                out(f"{r['id']} (Quelle {r['src']}) | {r['type']} | {r['semester'] or '-'} | {r['pages']} S. | {r['quality'] or 'OHNE METADATEN'} | {r['rights']} | {r['path']}")


def cmd_module(con, a):
    from . import store
    u = store.resolve(con, a.uni)
    m = store.find_module(con, u["id"], a.ref)
    with tx(con):
        con.execute("UPDATE modules SET status=?,updated_at=? WHERE id=?", (a.status, now(), m["id"]))
    out("ok")


def cmd_profiles(con, a):
    from .archive import autofile
    from .profiles import build
    for u in scope(con, a):
        autofile(con, u)
        out({"university": u["slug"], "profiles": build(con, u["id"])})
    from .gaps import refresh
    from .hunt import write_sources
    out({"gaps": refresh(con), "examSources": sum(write_sources(con, u) for u in scope(con, a))})


def cmd_report(con, a):
    from . import store
    from .report import report
    out(report(con, store.resolve(con, a.uni), a.modules, a.title or "Recherchebericht", config.BASE / "reports" / f"{a.name}.md"))


def cmd_dates(con, a):
    from . import exam_dates as X
    from . import store
    unis = scope(con, a)
    mid = store.find_module(con, unis[0]["id"], a.module)["id"] if a.module and a.uni else None
    if a.module and not a.uni:
        raise store.UserError("--module nur zusammen mit --uni")
    if a.action == "extract":
        out(X.extract(con, unis, a.ref))
    elif a.action == "refresh":
        out(X.refresh(con, unis, mid, a.max_age, not a.known_only))
    elif a.action == "set":
        if not (a.ref and a.ref.isdigit() and a.field and a.reason):
            raise store.UserError("Aufruf: dates set ID --field status --value cancelled --reason 'Begründung'")
        X.correct(con, int(a.ref), a.field, a.value, a.reason)
        out("ok")
    else:
        ids = {u["id"] for u in unis}
        for e in X.listing(con):
            if e["university_id"] in ids and (not mid or any(m["ref_id"] == mid for m in e["modules"])) and (a.all or e["effective_status"] != "past"):
                who = ", ".join(x["label"] for x in e["examiners"])
                out(f"{e['id']} | {e['weekday'] or '--'} {e['date'] or 'ohne Datum'} {e['start_time'] or ''} | {e['title']} | {', '.join(p['label'] for p in e['programs']) or '-'} | {who or '-'} | {e['duration_min'] or '?'} min | "
                    f"{X.STATUS[e['effective_status']]} | {e['short_name'] or e['university']} | " + (", ".join(m["label"] + ("" if m["certain"] else " (unsicher)") for m in e["modules"]) or "Modul nicht erfasst") + (" | UNGEPRÜFT" if e["review"] == "open" else ""))


def cmd_gaps(con, a):
    from . import gaps
    if a.action == "build":
        out(gaps.refresh(con))
    elif a.action == "set":
        if not (a.topic and a.status):
            raise gaps.UserError("Aufruf: gaps set THEMA --status planned [--note '…']")
        old = con.execute("SELECT note FROM gap_status WHERE topic_id=?", (a.topic,)).fetchone()
        gaps.set_status(con, a.topic, a.status, a.note if a.note is not None else old and old["note"])
        gaps.report(con)
        out("ok")
    elif a.action == "show":
        g = next((g for g in gaps.listing(con) if g["topic_id"] == a.topic), None)
        if not g:
            raise gaps.UserError("Kein Eintrag zu diesem Thema")
        out(g)
    else:
        out(gaps.summary(con))
        for g in gaps.listing(con)[:a.limit]:
            out(f"{g['rank'] or '-'} | {g['topic_id']} | {g['title']} | {gaps.KIND[g['kind']]} | {gaps.PRIORITY[g['priority']]} | Aufwand {g['effort']} | {gaps.STATUS[g['status']]}" + (f" | {g['hint']}" if g["hint"] else ""))


def cmd_app(con, a):
    """App-Inhalte neu einlesen (nur lesend) und Lücken neu berechnen."""
    import subprocess
    from .store import UserError
    old = json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8"))
    title = lambda d: {(t["id"], c["index"]): c["title"].split(" · ")[-1] for t in d["topics"] for c in t["chapters"]}
    for script, args in (("build_app_catalog.py", ["--app", a.app] if a.app else []), ("build_math_catalog.py", [])):
        r = subprocess.run([sys.executable, "-I", str(config.ROOT / "scripts" / script), *args], capture_output=True, text=True)
        if r.returncode:
            raise UserError(f"{script}: {(r.stderr or r.stdout).strip()[-600:]}")
        out(r.stdout.strip().splitlines()[0])
    from . import coverage, gaps
    data = coverage.build(Path(a.app)) if a.app else coverage.build()
    before, after = title(old), title(json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8")))
    out({"appCommit": data["appCommit"], "neue Kapitel": [f"{k[0]}:{k[1]} {v}" for k, v in after.items() if k not in before],
         "umbenannt oder verschoben, Zuordnung in catalog/topics.txt prüfen": [f"{k[0]}:{k[1]} {before[k]} -> {after.get(k, 'entfallen')}" for k in before if after.get(k) != before[k]],
         "könnten Lücken schließen, in catalog/topics.txt eintragen": [x for x in data["unmappedChapters"] if x["maybe"]], "gaps": gaps.refresh(con)})


def cmd_progress(con, a):
    from . import progress
    out(progress.write(con))


def cmd_export(con, a):
    from .export import compact, export
    if a.compact:
        return out(compact(Path(a.out).resolve(), Path(a.out).resolve().parent / "unimathe_kompakt.json"))
    if a.only_dates:
        from .export import export_dates
        return out(export_dates(con, Path(a.out).resolve()))
    out(export(con, scope(con, a), Path(a.out).resolve()))


def cmd_dashboard(con, a):
    import signal
    from .dashboard import serve
    con.close()
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)  # sonst beendet eine im Browser abgebrochene Anfrage den ganzen Server
    serve(a.port)


def cmd_doctor(con, a):
    import importlib
    import shutil
    import subprocess
    res = {"python": sys.version.split()[0], "sqlite": con.execute("SELECT sqlite_version()").fetchone()[0],
           "integrity": con.execute("PRAGMA integrity_check").fetchone()[0]}
    for m in ("requests", "httpx", "bs4", "lxml", "pymupdf", "pdfplumber", "pypdf", "playwright", "pandas", "openpyxl", "rapidfuzz", "pydantic", "pytesseract"):
        try:
            importlib.import_module(m)
            res[m] = "ok"
        except Exception as e:
            res[m] = f"FEHLT: {e}"
    if shutil.which("tesseract"):
        langs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split()
        res["tesseract"] = "ok" if {"deu", "eng"} <= set(langs) else "Sprachdaten fehlen"
    else:
        res["tesseract"] = "FEHLT: brew install tesseract"
    from .fetch import FetchError, _render
    try:
        # Eine Seite wirklich laden: Der bloße Start gelingt auch bei defektem Browser.
        res["chromium"] = "ok" if b"Test-ok" in _render("data:text/html,<p>Test-ok</p>") else "FEHLT: Seite leer"
    except FetchError as e:
        res["chromium"] = f"FEHLT: {e}"
    out(res)
    if any(str(v).startswith(("FEHLT", "Sprach")) for v in res.values()) or res["integrity"] != "ok":
        sys.exit(1)


def main() -> None:
    from .fetch import FetchError
    from .store import MODULE_STATUS, PHASES, SOURCE_TYPES, UserError
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # "| head" ohne Fehlermeldung
    p = argparse.ArgumentParser(prog="./research")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args, scoped=True):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        if scoped:
            s.add_argument("--uni")
            s.add_argument("--state")
        for names, kw in args:
            s.add_argument(*names, **kw)

    o = lambda *n, **kw: (n, kw)
    add("doctor", cmd_doctor, scoped=False)
    add("schema", cmd_schema, o("--type", choices=["university", "program", "regulation", "module", "module_version", "lecturer", "offering", "exam", "exam_date", "topics", "conflict"]), scoped=False)
    add("uni", cmd_uni, o("action", choices=["add", "list", "show"]), o("ref", nargs="?"), o("--name"), o("--short"), o("--alias", action="append"),
        o("--city"), o("--website"), o("--kind"), o("--type"))
    add("state", cmd_state, o("state"), o("--source"), o("--expected", type=int), o("--note"), scoped=False)
    add("source", cmd_source, o("action", choices=["add", "list", "done", "skip"]), o("url", nargs="?"),
        o("--type", choices=list(SOURCE_TYPES)), o("--title"), o("--status"), o("--note"))
    add("fetch", cmd_fetch, o("urls", nargs="+"), o("--uni"), o("--type", choices=list(SOURCE_TYPES)),
        o("--render", action="store_true"), o("--refresh", action="store_true"), o("--ocr", action="store_true"),
        o("--counts", action="store_true", help="Lehrmaterial auf fremder Domain gehört nachweislich zu diesem Modul"), o("--why", help="Grund für ein einzelnes fremdes Beispiel oder eine sonst gefilterte Quelle"),
        o("--module"), o("--lecturer"), o("--semester"), scoped=False)
    add("text", cmd_text, o("ref"), o("--pages"), o("--grep"), o("--context", type=int, default=2),
        o("--tables", action="store_true"), o("--math", action="store_true", help="nur Seiten mit Mathematikmodulen und erkannte Themen-IDs"), o("--full", action="store_true", help="auch Navigation und Fußzeile"), o("--max-chars", type=int, default=20000), scoped=False)
    from .hunt import ACCESS
    add("harvest", cmd_harvest, o("refs", nargs="+", help="URL oder ID des Modulhandbuchs"), o("--program", required=True), o("--degree", default="B.Sc."), o("--semester", required=True),
        o("--skip", help="Module überspringen (Muster)"), o("--dry", action="store_true", help="nur anzeigen"))
    add("papers", cmd_papers, o("refs", nargs="+", help="URLs oder IDs abgerufener Klausuren"), o("--module", required=True), o("--program", action="append"), o("--lecturer"),
        o("--type", default="past_exam", choices=["past_exam", "official_practice_exam", "exercise_exam"]), o("--title"), o("--tasks", help="nur diese Aufgaben, z. B. 1-4, wenn eine Datei zwei Module prüft"), o("--semester", help="nur falls es nicht in der Klausur steht"), o("--dry", action="store_true"))
    add("search", cmd_search, o("action", choices=["plan", "list", "github", "log", "hook"]), o("query", nargs="?"), o("--module"), o("--mode", choices=["fast", "deep"]), o("--domains", nargs="*"), o("--full", action="store_true"))
    add("find", cmd_find, o("url"), o("--module"), o("--type", choices=list(SOURCE_TYPES), required=True), o("--title"), o("--lecturer"), o("--semester"),
        o("--access", choices=list(ACCESS), default="metadata_only"), o("--note", help="Grund oder ohne Anmeldung sichtbare Angaben"))
    add("prune", cmd_prune)
    add("stats", cmd_stats, scoped=False)
    add("links", cmd_links, o("ref"), o("--grep"), scoped=False)
    add("save", cmd_save, o("file"), scoped=False)
    add("task", cmd_task, o("action", choices=["plan", "status", "next", "claim", "done", "fail", "reopen", "resume", "usage"]), o("--mode", choices=["fast", "deep"]), o("--tokens", type=int),
        o("--phase", choices=list(PHASES)), o("--by", default="agent"), o("--note"), o("--scope", help="konkreter Auftrag für die Phase"), o("--limit", type=int, default=5), o("--force", action="store_true"))
    add("validate", cmd_validate)
    add("review", cmd_review, o("action", choices=["auto", "list", "verified", "rejected"]), o("--ids"), o("--note"), o("--grep"), o("--limit", type=int, default=60))
    add("topics", cmd_topics, o("query", nargs="?"), scoped=False)
    add("doc", cmd_doc, o("action", choices=["file", "import", "list"]), o("ref", nargs="?"), o("--type", choices=list(SOURCE_TYPES)), o("--module"), o("--lecturer"),
        o("--program"), o("--semester"), o("--title"), o("--published"), o("--license"), o("--note"), o("--all", action="store_true"),
        o("--quality", choices=["official_university", "official_lecturer", "verified_teaching", "verified_exam", "third_party", "student_protocol", "unverified"]),
        o("--rights", choices=["free_license", "public_official", "public_unlicensed", "unclear", "restricted"]))
    add("module", cmd_module, o("ref"), o("status", choices=MODULE_STATUS))
    add("profiles", cmd_profiles)
    add("report", cmd_report, o("name", help="Dateiname ohne .md"), o("modules", nargs="+", help="Modulcodes"), o("--title"))
    add("dates", cmd_dates, o("action", choices=["list", "extract", "refresh", "set"], help="extract liest lokale Pläne, refresh ruft bekannte Pläne neu ab"), o("ref", nargs="?"), o("--module"), o("--field"), o("--value"), o("--reason"),
        o("--max-age", type=int, default=20, help="Stunden, in denen ein Abruf als aktuell gilt"), o("--known-only", action="store_true", help="keine neuen Pläne auf Übersichtsseiten suchen"), o("--all", action="store_true", help="auch vergangene"))
    add("gaps", cmd_gaps, o("action", choices=["list", "build", "show", "set"]), o("topic", nargs="?"), o("--status", choices=["open", "planned", "in_progress", "implemented", "review", "deferred", "not_relevant"]), o("--note"), o("--limit", type=int, default=25), scoped=False)
    add("app", cmd_app, o("action", choices=["sync"]), o("--app", help="Pfad zu den App-Inhalten"), scoped=False)
    add("progress", cmd_progress, scoped=False)
    add("export", cmd_export, o("--out", default=str(config.EXPORTS / "unimathe")), o("--only-dates", action="store_true", help="nur exam_dates.json"),
        o("--compact", action="store_true", help="aus dem fertigen Export export/unimathe_kompakt.json bauen"))
    add("dashboard", cmd_dashboard, o("--port", type=int, default=8765), scoped=False)
    a = p.parse_args()
    con = connect()
    try:
        a.fn(con, a)
    except (UserError, FetchError) as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        con.close()
