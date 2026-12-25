import argparse
import json
import re
import signal
import sys
from pathlib import Path

from . import config
from .db import connect, now, tx

EXAMPLE = {
    "university": "hochschule-musterstadt",
    "records": [
        {"type": "module", "name": "Ingenieurmathematik I", "program": "Maschinenbau", "degree": "B.Eng.", "code": "M104",
         "version": "WiSe 2026/27", "ects": 5, "exam_form": "schriftliche Prüfung", "exam_duration_min": 90,
         "topics": ["Differentialrechnung"], "app_topics": ["2.3"],
         "evidence": [{"fields": ["name", "program", "ects"], "source": "https://…/mhb.pdf", "page": 12, "quote": "wörtlicher Auszug"},
                      {"fields": ["exam_form", "exam_duration_min"], "source": "https://…/mhb.pdf", "page": 12, "quote": "schriftliche Prüfung, 90 Minuten"}]},
        {"type": "professor", "name": "Anna Muster", "academic_title": "Prof. Dr.", "faculty": "Maschinenbau",
         "teaching_areas": ["Ingenieurmathematik"], "profile_url": "https://…",
         "evidence": [{"fields": ["name", "academic_title"], "source": "https://…", "quote": "Prof. Dr. Anna Muster"}]},
        {"type": "exam", "kind": "hilfsmittelplan", "title": "Ingenieurmathematik I", "version": "SoSe 2026", "examiner": "Anna Muster",
         "aids": "…", "evidence": [{"fields": ["title", "aids"], "source": "https://…", "page": 1, "quote": "…"}]},
    ],
}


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
        from .db import loads
        u = store.resolve(con, a.ref or a.uni or a.name or "")
        d = loads(u)
        for t in ("professors", "modules", "exams"):
            d[t] = [{k: v for k, v in loads(r).items() if v is not None and k not in ("key", "university_id", "updated_at")}
                    for r in con.execute(f"SELECT * FROM {t} WHERE university_id=? ORDER BY id", (u["id"],))]
        out(d)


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
            n = con.execute("UPDATE sources SET status=?,error=? WHERE url=?",
                            ("analyzed" if a.action == "done" else "skipped", a.note, a.url)).rowcount
        if not n:
            raise store.UserError("Quelle unbekannt")
        out("ok")
    else:
        ids = [u["id"] for u in scope(con, a)]
        for r in con.execute("SELECT * FROM sources ORDER BY id"):
            if r["university_id"] in ids and (not a.status or r["status"] == a.status) and (not a.type or r["type"] == a.type):
                out(f"[{r['status']}] {r['type'] or '-'} | {r['title'] or '-'} | {r['pages'] or '?'} S. | {r['url']}" + (f" | {r['error']}" if r["error"] else ""))


def cmd_fetch(con, a):
    from . import store
    from .fetch import FetchError, fetch
    uid = store.resolve(con, a.uni)["id"] if a.uni else None
    bad = 0
    for url in a.urls:
        try:
            r = fetch(con, url, uid, a.type, a.render, a.refresh, a.ocr)
            out({k: r[k] for k in ("id", "url", "title", "status", "method", "pages", "ocr_pages", "cached")})
        except FetchError as e:
            bad += 1
            out({"url": url, "status": "failed", "error": str(e)})
    if bad == len(a.urls):
        sys.exit(1)


def _source(con, ref):
    from .store import UserError
    r = con.execute("SELECT * FROM sources WHERE url=? OR id=?", (ref, int(ref) if ref.isdigit() else -1)).fetchone()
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
        if not src["local_path"].endswith(".pdf"):
            raise UserError("--tables geht nur bei PDFs")
        todo = [p for p in sorted(_pageset(a.pages or "1-")) if p <= src["pages"]]
        for p in todo[:10]:
            out(f"=== Tabellen Seite {p} von {src['pages']} ===")
            out(tables(config.DOWNLOADS / src["local_path"], p))
        if len(todo) > 10:
            out(f"[weiter mit --pages {todo[10]}-]")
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
    p = config.DOWNLOADS / src["local_path"]
    if p.suffix != ".html":
        raise SystemExit("Nur für HTML-Seiten")
    for ln in extract_links(p.read_bytes(), src["url"]):
        if not a.grep or re.search(a.grep, ln["url"] + " " + ln["text"], re.I):
            out(f"{ln['text'] or '-'} | {ln['url']}")


def cmd_save(con, a):
    from .store import save
    out(save(con, sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")))


def cmd_schema(con, a):
    from .models import KINDS
    out({"beispiel": EXAMPLE, "felder": {k: {n: (f.description or str(f.annotation)).replace("typing.", "")
         for n, f in m.model_fields.items()} for k, m in KINDS.items()}} if not a.type else KINDS[a.type].model_json_schema())


def cmd_task(con, a):
    from . import store
    unis = scope(con, a)
    ids = [u["id"] for u in unis]
    single = ("claim", "done", "fail", "reopen")
    if a.action in single and not (a.uni and a.phase):
        raise store.UserError("--uni und --phase angeben")
    if a.action == "plan":
        store.plan(con, ids)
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
    elif a.action == "reopen":
        with tx(con):
            con.execute("UPDATE tasks SET status='pending',attempts=0,claimed_by=NULL,lease_until=NULL,updated_at=? "
                        "WHERE university_id=? AND phase=?", (now(), ids[0], a.phase))
        out("ok")
    else:
        out(store.resume(con, ids, a.force, a.phase))


def cmd_validate(con, a):
    from .validate import validate
    res = [validate(con, u) for u in scope(con, a)]
    out(res[0] if len(res) == 1 else res)
    if not all(r["ok"] for r in res):
        sys.exit(2)


def cmd_review(con, a):
    from . import store
    if a.action == "list":
        for u in scope(con, a):
            todo = store.open_evidence(con, u["id"])
            if len(todo) > a.limit:
                out(f"{u['slug']}: {a.limit} von {len(todo)} offenen Belegen (mehr mit --limit)")
            for e in todo[:a.limit]:
                out(f"#{e['id']} {e['entity_type']}#{e['entity_id']}.{e['field']} = {e['value']}\n"
                    f"    [{e['quote_check']}] S.{e['page'] or '-'} {e['version'] or 'ohne Stand'} | {e['url']}\n    „{e['quote']}“")
    else:
        if not a.ids:
            raise store.UserError("--ids fehlt")
        if a.action == "rejected" and not a.note:
            raise store.UserError("--note mit Begründung fehlt")
        if re.search(r"-(,|$)", a.ids):
            raise store.UserError("--ids braucht geschlossene Bereiche, z. B. 3,7-9")
        out(store.review(con, sorted(_pageset(a.ids)), a.action, a.note))


def cmd_export(con, a):
    from .export import export
    out(export(con, scope(con, a), Path(a.out).resolve(), a.include_open, not a.no_xlsx))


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
    from .store import PHASES, SOURCE_TYPES, UserError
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
    add("schema", cmd_schema, o("--type", choices=["university", "professor", "module", "exam"]), scoped=False)
    add("uni", cmd_uni, o("action", choices=["add", "list", "show"]), o("ref", nargs="?"), o("--name"), o("--short"), o("--alias", action="append"),
        o("--city"), o("--website"), o("--kind"))
    add("state", cmd_state, o("state"), o("--source"), o("--expected", type=int), o("--note"), scoped=False)
    add("source", cmd_source, o("action", choices=["add", "list", "done", "skip"]), o("url", nargs="?"),
        o("--type", choices=list(SOURCE_TYPES)), o("--title"), o("--status"), o("--note"))
    add("fetch", cmd_fetch, o("urls", nargs="+"), o("--uni"), o("--type", choices=list(SOURCE_TYPES)),
        o("--render", action="store_true"), o("--refresh", action="store_true"), o("--ocr", action="store_true"), scoped=False)
    add("text", cmd_text, o("ref"), o("--pages"), o("--grep"), o("--context", type=int, default=2),
        o("--tables", action="store_true"), o("--full", action="store_true", help="auch Navigation und Fußzeile"), o("--max-chars", type=int, default=20000), scoped=False)
    add("links", cmd_links, o("ref"), o("--grep"), scoped=False)
    add("save", cmd_save, o("file"), scoped=False)
    add("task", cmd_task, o("action", choices=["plan", "status", "next", "claim", "done", "fail", "reopen", "resume"]),
        o("--phase", choices=list(PHASES)), o("--by", default="agent"), o("--note"), o("--limit", type=int, default=5), o("--force", action="store_true"))
    add("validate", cmd_validate)
    add("review", cmd_review, o("action", choices=["list", "verified", "rejected"]), o("--ids"), o("--note"), o("--limit", type=int, default=60))
    add("export", cmd_export, o("--out", default=str(config.EXPORTS / "app")), o("--include-open", action="store_true"), o("--no-xlsx", action="store_true"))
    a = p.parse_args()
    con = connect()
    try:
        a.fn(con, a)
    except (UserError, FetchError) as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        con.close()
