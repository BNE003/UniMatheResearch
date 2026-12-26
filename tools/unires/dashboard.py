"""Lokales Dashboard, nur auf diesem Rechner erreichbar (127.0.0.1)."""
import json
import secrets
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import config, exam_dates, gaps, hunt, store
from .db import connect, rows
from .profiles import build, learning_plan
from .quality import READY, TRUST, module_quality
from .textutil import semester_key

PAGE = Path(__file__).with_name("dashboard.html").read_bytes()  # beim Start gelesen, damit Seite und Programm zusammenpassen
TOKEN = secrets.token_urlsafe(24)  # verhindert Änderungen durch fremde Webseiten
MAX_BODY = 20_000


def logos(con) -> dict:
    """Hochschulname -> Kennung des Logos. Bilder liegen nur lokal in catalog/logos."""
    f = config.CATALOG / "logos" / "logos.json"
    known = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return {r["name"]: r["slug"] for r in rows(con, "SELECT name,slug FROM universities") if r["slug"] in known}


def overview(con) -> dict:
    n = lambda q: con.execute(q).fetchone()[0]
    unis = rows(con, "SELECT id,slug,name,short_name,state,city FROM universities ORDER BY name")
    mods = rows(con, "SELECT m.id,m.name,m.code,m.status,m.faculty,m.university_id,u.name AS university,u.state FROM modules m JOIN universities u ON u.id=m.university_id ORDER BY u.name,m.name")
    for m in mods:
        m["programs"] = [f"{r[0]} {r[1]}" for r in con.execute("SELECT p.name,p.degree FROM module_programs x JOIN programs p ON p.id=x.program_id WHERE x.module_id=? ORDER BY p.name", (m["id"],))]
        m["lecturers"] = [r[0] for r in con.execute("SELECT DISTINCT o.name FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id WHERE f.module_id=? "
                                                     "UNION SELECT l.name FROM exams e JOIN lecturers l ON l.id=e.lecturer_id WHERE e.module_id=? ORDER BY 1", (m["id"], m["id"]))]
        latest = max(rows(con, "SELECT version,responsible,lecturers FROM module_versions WHERE module_id=? AND (responsible IS NOT NULL OR lecturers IS NOT NULL)", (m["id"],)),
                     key=lambda v: semester_key(v["version"]), default={})
        m["lecturers"] = sorted({*m["lecturers"], *(latest.get("responsible") or []), *(latest.get("lecturers") or [])})
        m["topics"] = n(f"SELECT COUNT(DISTINCT topic_id) FROM topic_evidence WHERE module_id={int(m['id'])} AND review='verified' AND kind<>'other_institution'")
        m["profiles"] = n(f"SELECT COUNT(*) FROM profiles WHERE module_id={int(m['id'])}")
    st = hunt.stats(con)
    k = {"Hochschulen": n("SELECT COUNT(DISTINCT university_id) FROM modules"), "Studiengänge": n("SELECT COUNT(*) FROM programs"), "Module": len(mods),
         "Lehrende": n("SELECT COUNT(*) FROM lecturers"), "Fundstellen Klausuren": sum(x["examFinds"] for x in st), "Übungsblätter und Skripte": sum(x["sheets"] + x["scripts"] for x in st),
         "Tatsächliche Klausuren": n("SELECT COUNT(*) FROM exams WHERE exam_type='past_exam' AND duplicate_of IS NULL"),
         "Übungsklausuren": n("SELECT COUNT(*) FROM exams WHERE exam_type IN ('official_practice_exam','exercise_exam') AND duplicate_of IS NULL"),
         "Offene Belege": n("SELECT (SELECT COUNT(*) FROM evidence WHERE review='open')+(SELECT COUNT(*) FROM topic_evidence WHERE review='open')")}
    return {"token": TOKEN, "stats": st, "kpis": k, "universities": unis, "modules": mods, "tasks": store.tasks(con, [u["id"] for u in unis]),
            "conflicts": rows(con, "SELECT c.description,c.status,c.resolution,u.name AS university FROM conflicts c JOIN universities u ON u.id=c.university_id ORDER BY c.status,c.id"),
            "activity": rows(con, "SELECT at,message FROM activity ORDER BY id DESC LIMIT 25"),
            "failed": rows(con, "SELECT url,error FROM sources WHERE status='failed' ORDER BY id DESC")}


def dates(con) -> dict:
    return {"token": TOKEN, "status": exam_dates.STATUS, "today": date.today().isoformat(), "exams": exam_dates.listing(con),
            "modules": rows(con, "SELECT m.id,m.name,m.code,u.name AS university,u.state FROM modules m JOIN universities u ON u.id=m.university_id ORDER BY u.name,m.name")}


def content(con) -> dict:
    ls = gaps.listing(con)
    areas = json.loads((config.CATALOG / "mathematics_topics.json").read_text(encoding="utf-8"))["areas"]
    return {"token": TOKEN, "summary": gaps.summary(con, ls), "gaps": ls, "areas": {a["id"]: a["title"]["de"] for a in areas},
            "labels": {"kind": gaps.KIND, "certainty": gaps.CERTAINTY, "priority": gaps.PRIORITY, "status": gaps.STATUS, "trust": TRUST}}


def module(con, mid: int) -> dict:
    m = rows(con, "SELECT m.*,u.name AS university,u.state FROM modules m JOIN universities u ON u.id=m.university_id WHERE m.id=?", (mid,))
    if not m:
        raise store.UserError("Modul nicht gefunden")
    m, cat = m[0], store.catalog()
    m["programs"] = rows(con, "SELECT p.name,p.degree,x.semester FROM module_programs x JOIN programs p ON p.id=x.program_id WHERE x.module_id=? ORDER BY p.name", (mid,))
    m["versions"] = sorted(rows(con, "SELECT * FROM module_versions WHERE module_id=?", (mid,)), key=lambda v: semester_key(v["version"]), reverse=True)
    m["offerings"] = sorted(rows(con, "SELECT * FROM offerings WHERE module_id=?", (mid,)), key=lambda o: semester_key(o["semester"]), reverse=True)
    ev = {}
    for e in rows(con, "SELECT t.*,s.url,s.title AS source_title,s.document_id,l.name AS lecturer FROM topic_evidence t JOIN sources s ON s.id=t.source_id "
                       "LEFT JOIN lecturers l ON l.id=t.lecturer_id WHERE t.module_id=? AND t.review<>'rejected' ORDER BY t.kind", (mid,)):
        ev.setdefault(e["topic_id"], []).append(e)
    m["profiles"] = rows(con, "SELECT p.*,l.name AS lecturer FROM profiles p LEFT JOIN lecturers l ON l.id=p.lecturer_id WHERE module_id=? ORDER BY lecturer_id IS NULL", (mid,))
    for p in m["profiles"]:
        ts = rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (p["id"],))
        p["plan"] = learning_plan(ts)
        p["topics"] = [{**t, "title": cat[t["topic_id"]]["title"]["de"], "area": cat[t["topic_id"]]["areaId"], "app": cat[t["topic_id"]]["unimathe"]} for t in ts]
    m["evidence"] = ev
    m["finds"] = [{**s, "accessLabel": hunt.ACCESS[s["access"]], "typeLabel": {**hunt.EXAMS, **hunt.MATERIAL}[s["type"]]} for s in hunt.finds(con, mid)]
    m["searches"] = rows(con, "SELECT query,at,json_array_length(results) AS n FROM searches WHERE module_id=? OR (university_id=? AND module_id IS NULL) ORDER BY at", (mid, m["university_id"]))
    m["quality"] = module_quality(con, m)
    m["dates"] = [e for e in exam_dates.listing(con, "e.university_id=?", (m["university_id"],)) if any(x["ref_id"] == mid for x in e["modules"])]
    m["exams"] = rows(con, "SELECT x.*,l.name AS lecturer,s.document_id,s.url FROM exams x LEFT JOIN lecturers l ON l.id=x.lecturer_id LEFT JOIN sources s ON s.id=x.source_id WHERE x.module_id=?", (mid,))
    for x in m["exams"]:
        x["questions"] = rows(con, "SELECT * FROM exam_questions WHERE exam_id=? ORDER BY id", (x["id"],))
        for q in x["questions"]:
            q["topics"] = [cat[r[0]]["title"]["de"] for r in con.execute("SELECT topic_id FROM question_topics WHERE question_id=? AND role='main'", (q["id"],)) if r[0] in cat]
    m["documents"] = rows(con, "SELECT d.id,d.title,d.type,d.semester,d.pages,d.quality,d.rights,d.path,l.name AS lecturer,CASE WHEN d.university_id<>? THEN u.name END AS other_university "
                               "FROM documents d LEFT JOIN lecturers l ON l.id=d.lecturer_id LEFT JOIN universities u ON u.id=d.university_id "
                               "WHERE d.module_id=? OR d.id IN (SELECT s.document_id FROM topic_evidence t JOIN sources s ON s.id=t.source_id WHERE t.module_id=?) ORDER BY other_university IS NOT NULL,d.semester DESC", (m["university_id"], mid, mid))
    return m


class Handler(BaseHTTPRequestHandler):
    server_version = "UniResearch"

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", csp="default-src 'none'; frame-ancestors 'none'"):
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Content-Security-Policy": csp, "Referrer-Policy": "no-referrer"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False).encode())

    def _run(self, fn):
        # Nur echte lokale Aufrufe (Schutz vor DNS-Rebinding).
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return self._json({"error": "nur lokal"}, 403)
        con = connect()
        try:
            fn(con)
        except (BrokenPipeError, ConnectionResetError):  # Seite vor dem Ende geschlossen oder neu geladen
            pass
        except (store.UserError, ValueError, KeyError) as e:
            self._json({"error": str(e)}, 400)
        finally:
            con.close()

    def do_GET(self):
        u = urlsplit(self.path)
        q = parse_qs(u.query)

        def go(con):
            if u.path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8",
                           "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            elif u.path == "/api/overview":
                self._json(overview(con))
            elif u.path == "/api/module":
                self._json(module(con, int(q["id"][0])) | {"labels": {"trust": TRUST, "export": READY, "status": exam_dates.STATUS}, "token": TOKEN})
            elif u.path == "/api/gaps":
                self._json(content(con))
            elif u.path == "/api/dates":
                self._json(dates(con))
            elif u.path == "/api/logos":
                self._json(logos(con))
            elif u.path == "/logo":
                p = config.CATALOG / "logos" / f"{q['u'][0]}.png"
                if q["u"][0] in logos(con).values() and p.exists():
                    self._send(200, p.read_bytes(), "image/png")
                else:
                    self._json({"error": "kein Logo"}, 404)
            elif u.path == "/doc":
                self._document(con, int(q["id"][0]))
            else:
                self._json({"error": "nicht gefunden"}, 404)
        self._run(go)

    def _document(self, con, did):
        d = con.execute("SELECT path,text_path FROM documents WHERE id=?", (did,)).fetchone()
        p = (config.DOCUMENTS / d["path"]).resolve() if d else None
        if not p or not p.is_relative_to(config.DOCUMENTS.resolve()) or not p.exists():
            return self._json({"error": "Dokument nicht gefunden"}, 404)
        if p.suffix == ".pdf":
            return self._send(200, p.read_bytes(), "application/pdf")
        # Fremde Webseiten nie ausführen, nur ihren Text zeigen.
        pages = json.loads((config.TEXTS / d["text_path"]).read_text(encoding="utf-8"))
        self._send(200, "\n\n".join(x["text"] for x in pages).encode(), "text/plain; charset=utf-8")

    def do_POST(self):
        def go(con):
            if not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
                return self._json({"error": "ungültige Anfrage, Seite neu laden"}, 403)
            size = int(self.headers.get("Content-Length", 0))
            if size > MAX_BODY:
                return self._json({"error": "zu groß"}, 413)
            b = json.loads(self.rfile.read(size))
            if self.path == "/api/intensity":
                mid = int(b["module"])
                store.override_intensity(con, mid, b.get("lecturer"), b["topic"], b["value"], b["reason"])
                build(con, con.execute("SELECT university_id FROM modules WHERE id=?", (mid,)).fetchone()[0])
                gaps.refresh(con)
            elif self.path == "/api/gap":
                gaps.set_status(con, b["topic"], b["status"], b.get("note"))
                gaps.report(con)
            elif self.path == "/api/date":
                exam_dates.correct(con, int(b["id"]), b["field"], b["value"], b["reason"])
            elif self.path == "/api/field":
                store.override(con, b["type"], int(b["id"]), b["field"], b["value"], b["reason"])
            else:
                return self._json({"error": "nicht gefunden"}, 404)
            self._json({"ok": True})
        self._run(go)

    def log_message(self, *a):
        pass


def serve(port: int) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Dashboard: http://127.0.0.1:{port}  (Beenden mit Strg+C)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
