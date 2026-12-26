"""Gezielte Suche: Suchcache, Budgets, Suchvarianten, Fundstellen, Downloadfilter und Kennzahlen."""
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlsplit

from . import config
from .db import log, now, rows, tx
from .textutil import semester_key

ADMIN = {"spo", "studienplan", "stundenplan", "vorlesungsverzeichnis", "modulhandbuch", "pruefungsplan", "hilfsmittel", "sonstige", "website", None}
EXAMS = {"altklausur": "Klausur", "probeklausur": "Probeklausur", "uebungsklausur": "Übungsklausur", "gedaechtnisprotokoll": "Gedächtnisprotokoll", "pruefungshinweise": "Prüfungshinweise"}
MATERIAL = {"uebungsblatt": "Übungsblatt", "musterloesung": "Musterlösung", "tutorium": "Tutorium", "skript": "Skript", "folien": "Folien",
            "lernmaterial": "Lernmaterial", "formelsammlung": "Formelsammlung", "lehrseite": "Lehrseite"}
ACCESS = {"downloaded": "heruntergeladen", "publicly_readable": "öffentlich lesbar", "preview_available": "nur Vorschau", "login_required": "Anmeldung nötig",
          "paywall": "Bezahlschranke", "unavailable": "nicht abrufbar", "metadata_only": "nur Metadaten"}
READ = ("downloaded", "publicly_readable")
ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4"}


@lru_cache(maxsize=1)
def settings() -> dict:
    return json.loads((config.ROOT / "config" / "research.json").read_text(encoding="utf-8"))


def budget(mode: str | None = None) -> dict:
    return settings()["modes"][mode or settings()["mode"]]


# --- Downloadfilter --------------------------------------------------------

def skip_reason(url: str, title: str | None, type_: str | None, today: date | None = None) -> str | None:
    """Verwaltungsdokumente ohne Lernbezug. Klausuren und Lehrmaterial sind immer ausgenommen, egal wie alt."""
    if type_ not in ADMIN:
        return None
    text = f"{re.sub(r'^https?://web.archive.org/web/[^/]+/', '', url)} {title or ''}"
    for p in settings()["skipDocuments"]:
        if re.search(p, text, re.I):
            return f"Verwaltungsdokument ohne Lernbezug ({p.split('(')[0]})"
    if type_ in ("website", "sonstige", None):
        return None
    name = f"{urlsplit(url).path.rsplit('/', 1)[-1]} {title or ''}"
    years = [int(y) for y in re.findall(r"(?<!\d)(20[0-3]\d)(?!\d)", name)] + [2000 + int(y) for y in re.findall(r"(?:SS|WS|SoSe|WiSe)[ _-]?(\d\d)(?!\d)", name, re.I)]
    limit = (today or date.today()).year - settings()["adminMaxAgeYears"]
    return f"veraltete Ausgabe ({max(years)})" if years and max(years) < limit else None


def prune(con, uni_id: int) -> dict:
    """Kennzeichnet vorhandene Verwaltungsdokumente ohne Mehrwert. Gelöscht wird nichts, belegte Angaben bleiben."""
    got = rows(con, "SELECT s.id,s.url,s.type,COALESCE(d.title,s.title) AS title,d.semester,d.program FROM sources s LEFT JOIN documents d ON d.id=s.document_id WHERE s.university_id=? AND s.excluded IS NULL", (uni_id,))
    newest = {}
    for s in got:
        if s["type"] in ("spo", "studienplan", "stundenplan", "modulhandbuch") and s["semester"]:
            k = (s["type"], s["title"] if s["type"] == "modulhandbuch" else s["program"])
            newest[k] = max(newest.get(k, (0, 0)), semester_key(s["semester"]))
    done = Counter()
    with tx(con):
        for s in got:
            k = (s["type"], s["title"] if s["type"] == "modulhandbuch" else s["program"])
            why = skip_reason(s["url"], s["title"], s["type"])
            if not why and k in newest and s["semester"] and semester_key(s["semester"]) < newest[k]:
                why = "ältere Ausgabe, neuere vorhanden"
            if why:
                con.execute("UPDATE sources SET excluded=? WHERE id=?", (why, s["id"]))
                done[s["type"] or "sonstige"] += 1
    return dict(done)


# --- Suchen ----------------------------------------------------------------

def norm(query: str, domains=()) -> str:
    q = " ".join(sorted(set(re.findall(r"\w+", query.lower()))))
    return q + (" @" + ",".join(sorted(domains)) if domains else "")


def _fresh(r) -> bool:
    days = settings()["retryDays"]["found" if json.loads(r["results"]) else "empty"]
    return datetime.fromisoformat(r["at"]) > datetime.now(timezone.utc) - timedelta(days=days)


def cached(con, query: str, domains=()) -> dict | None:
    r = con.execute("SELECT * FROM searches WHERE norm=?", (norm(query, domains),)).fetchone()
    return dict(r) if r and _fresh(r) else None


def _hosts(website: str | None) -> str:
    return ".".join(urlsplit(website or "").netloc.split(".")[-2:])


def assign(con, query: str) -> tuple[int | None, int | None]:
    """Ordnet eine Suche der Hochschule zu: zuerst nach Name im Text, sonst nach der einzigen laufenden Aufgabe."""
    q, best = query.lower(), []
    for u in con.execute("SELECT * FROM universities"):
        names = [u["name"], u["short_name"], *json.loads(u["aliases"] or "[]"), _hosts(u["website"]).split(".")[0]]
        names += [r[0].split()[-1] for r in con.execute("SELECT name FROM lecturers WHERE university_id=?", (u["id"],))]
        if u["kind"] != "Universität" and u["city"]:
            names.append(u["city"])
        hit = max((len(n) for n in names if n and re.search(rf"\b{re.escape(n.lower())}\b", q)), default=0)
        if hit:
            best.append((hit, u["id"]))
    if not best:
        run = {r[0] for r in con.execute("SELECT university_id FROM tasks WHERE status='running'")}
        return (run.pop() if len(run) == 1 else None), None
    uid = max(best)[1]
    ms = con.execute("SELECT id,name,code FROM modules WHERE university_id=?", (uid,)).fetchall()
    hit = [m["id"] for m in ms if m["code"] and m["code"].lower() in q] or [m["id"] for m in ms if any(re.search(rf"\b{re.escape(v.lower())}\b", q) for v in variants(m["name"]))]
    return uid, hit[0] if len(hit) == 1 else None  # mehrdeutig: gilt für die ganze Hochschule


def log_search(con, query: str, results: list[dict], domains=(), uni_id=None, module_id=None, at=None) -> int:
    if uni_id is None:
        uni_id, module_id = assign(con, query)
    with tx(con):
        con.execute("INSERT INTO searches(norm,query,domains,university_id,module_id,results,at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(norm) DO UPDATE SET results=CASE WHEN excluded.results='[]' THEN results ELSE excluded.results END,module_id=excluded.module_id,at=excluded.at",
                    (norm(query, domains), query, json.dumps(list(domains)), uni_id, module_id, json.dumps(results, ensure_ascii=False), at or now()))
    return con.execute("SELECT id FROM searches WHERE norm=?", (norm(query, domains),)).fetchone()[0]


def parse_results(response) -> list[dict]:
    """Titel und Adressen aus der Antwort der Websuche, unabhängig von ihrer genauen Verpackung."""
    text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
    text = text.replace('\\"', '"')
    seen, out = set(), []
    for t, u in re.findall(r'"title":\s*"([^"]{0,300})",\s*"url":\s*"(https?://[^"\s]+)"', text):
        if u not in seen:
            seen.add(u)
            out.append({"title": t[:160], "url": u})
    return out


def hook(con, event: dict) -> dict | None:
    """Claude-Code-Hook für WebSearch: vor der Suche den Cache nutzen, danach das Ergebnis merken."""
    i = event.get("tool_input") or {}
    q, dom = i.get("query") or "", i.get("allowed_domains") or []
    if event.get("tool_name") != "WebSearch" or not q:
        return None
    if event.get("hook_event_name") == "PreToolUse":
        r = cached(con, q, dom)
        if not r:
            return None
        con.execute("UPDATE searches SET hits=hits+1 WHERE id=?", (r["id"],))
        found = json.loads(r["results"])
        why = f"Diese Suche lief schon am {r['at'][:10]}. " + ("Gespeicherte Treffer:\n" + "\n".join(f"- {x['title']} | {x['url']}" for x in found) if found else "Sie brachte keine Treffer. Andere Suche wählen.")
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}
    log_search(con, q, parse_results(event.get("tool_response")), dom)
    return None


def variants(name: str) -> list[str]:
    """Mathematik II -> Mathe 2, Mathematik 2, Mathe2, Mathematik II"""
    m = re.search(r"\b(IV|III|II|I|[1-4])\b", name)
    if not m:
        return [name]
    n = ROMAN.get(m[1], m[1])
    r = {v: k for k, v in ROMAN.items()}[n]
    base = name[:m.start()].strip()
    out = [f"{base} {r}", f"{base} {n}"]
    if base.lower() == "mathematik":
        out = [f"Mathe {n}", f"Mathematik {n}", f"Mathematik {r}", f"Mathe{n}"]
    elif base.lower().startswith("höhere mathematik"):
        out += [f"HM {n}", f"HM{n}"]
    return out + [name]


def plan(con, uni: dict, module: dict | None, mode: str | None = None) -> dict:
    """Fertige Suchanfragen in sinnvoller Reihenfolge, ohne bereits erledigte."""
    b, P = budget(mode), settings()["platforms"]
    short = next((a for a in [uni["short_name"], *json.loads(uni["aliases"] or "[]")] if a), uni["name"])
    host = _hosts(uni["website"])
    place = short if uni["kind"] == "Universität" or len(short) > 5 else f"{short} {uni['city'] or ''}".strip()
    if module is None:
        qs = [(f"{place} Modulhandbuch Bachelor Informatik Mathematik", [host]), (f"{place} Prüfungsplan Klausurtermine Mathematik", [host]),
              (f"{place} Fachschaft Altklausuren Mathematik", []), (f"{place} Mathematik Übungsblätter Skript Vorlesung", [host]), (f"{place} Mathematik Klausur", P)]
        limit = b["uni"]
    else:
        vs = variants(module["name"])
        who = Counter(r[0].split()[-1] for r in con.execute("SELECT o.name FROM offering_lecturers o JOIN offerings f ON f.id=o.offering_id WHERE f.module_id=?", (module["id"],)))
        for r in con.execute("SELECT responsible,lecturers FROM module_versions WHERE module_id=? AND (responsible IS NOT NULL OR lecturers IS NOT NULL) ORDER BY id DESC LIMIT 3", (module["id"],)):
            who.update(n.split()[-1] for col in r for n in json.loads(col or "[]"))
        names = [n for n, _ in who.most_common(4)]
        n0 = names[0] if names else ""
        qs = [(f"{n0} {vs[0]} Klausur Übungsklausur".strip(), P), (f'"{n0}" "{vs[0]}" Klausur' if n0 else f'{place} "{vs[0]}" Klausur', []),
              (f"{place} {vs[-1]} Probeklausur Altklausur Lösung", []), (f"{n0} {vs[-1]} Übungsblatt Probeklausur Skript".strip(), [host]),
              (f"{place} {vs[min(1, len(vs) - 1)]} Übungsblatt Klausur", P)]
        for n in names:
            qs += [(f'"{n}" "{v}" {w}', d) for v, w, d in ((vs[0], "Übungsblatt", []), (vs[-1], "Altklausur", []), (vs[0], "Gedächtnisprotokoll", []), (vs[min(1, len(vs) - 1)], "Klausur", P), ("Mathe", "Skript", P))]
        if module["code"]:
            qs.append((f'"{module["code"]}" {place} Klausur', []))
        limit = b["exam"]
    new, old = [], []
    for q, d in dict.fromkeys((q, tuple(d)) for q, d in qs):
        r = cached(con, q, d)
        (old if r else new).append({"query": q, **({"allowed_domains": list(d)} if d else {}), **({"hits": len(json.loads(r["results"]))} if r else {})})
    used = con.execute("SELECT COUNT(*) FROM searches WHERE university_id=? AND module_id IS ?", (uni["id"], module["id"] if module else None)).fetchone()[0]
    return {"module": module and module["name"], "budget": limit, "alreadySearched": used, "todo": new[:max(0, limit - len(old))], "done": old,
            "stop": f"nach {b['stopAfterEmpty']} Suchen ohne neuen Fund, Folgesuchen höchstens {b['followup']}"}


def github(con, uni: dict, term: str) -> list[dict]:
    """Öffentliche Repositories über die offizielle GitHub-Schnittstelle, ohne Anmeldung."""
    import httpx
    from .fetch import HostGate
    with HostGate("api.github.com"):
        r = httpx.get("https://api.github.com/search/repositories", params={"q": term, "per_page": 20}, headers={"User-Agent": config.USER_AGENT}, timeout=20)
    r.raise_for_status()
    found = [{"title": f"{x['full_name']}: {x['description'] or ''}"[:160], "url": x["html_url"]} for x in r.json()["items"]]
    log_search(con, term, found, ["api.github.com"], uni["id"])
    return found


# --- Fundstellen -----------------------------------------------------------

def find(con, uni: dict, url: str, **f) -> dict:
    """Merkt eine Fundstelle mit Zugriffsstatus, auch wenn nichts heruntergeladen werden kann."""
    from .fetch import add_source
    from .store import UserError, find_module
    have = con.execute("SELECT 1 FROM sources WHERE url=? AND document_id IS NOT NULL", (url,)).fetchone()
    if not have and f.get("access") not in READ and not f.get("note"):
        raise UserError("--note fehlt: Grund für fehlenden Download oder was ohne Anmeldung sichtbar ist")
    mid = find_module(con, uni["id"], f["module"])["id"] if f.get("module") else None
    with tx(con):
        sid = add_source(con, url, uni["id"], f.get("type"), f.get("title"))
        con.execute("UPDATE sources SET module_id=COALESCE(?,module_id),lecturer=COALESCE(?,lecturer),semester=COALESCE(?,semester),access=COALESCE(?,access),note=COALESCE(?,note),"
                    "title=COALESCE(?,title),status=CASE WHEN document_id IS NULL THEN 'noted' ELSE status END WHERE id=?",
                    (mid, f.get("lecturer"), f.get("semester"), f.get("access"), f.get("note") or None, f.get("title"), sid))
    return dict(con.execute("SELECT id,url,type,access,status FROM sources WHERE id=?", (sid,)).fetchone())


def finds(con, module_id: int, types=tuple(EXAMS) + tuple(MATERIAL)) -> list[dict]:
    # Drei einzelne Abfragen über Indizes statt eines Verbunds über alle Quellen, sonst lädt das Dashboard bei über 1.000 Modulen sekundenlang
    got = rows(con, f"SELECT s.id,s.url,s.title,s.type,s.lecturer,s.semester,s.access,s.note,s.status,s.document_id FROM sources s WHERE s.id IN "
                    f"(SELECT id FROM sources WHERE module_id=? UNION SELECT source_id FROM exams WHERE module_id=? UNION SELECT source_id FROM topic_evidence WHERE module_id=? AND kind<>'other_institution') AND s.type IN ({','.join('?' * len(types))}) ORDER BY s.id",
               (module_id, module_id, module_id, *types))
    for s in got:
        s["access"] = s["access"] or "metadata_only"
        s["platform"] = urlsplit(s["url"]).netloc.removeprefix("www.") or "eigene Datei"
    order = list(EXAMS) + list(MATERIAL)
    return sorted(got, key=lambda s: (order.index(s["type"]), s["semester"] is None, s["semester"] or ""))


def write_sources(con, uni: dict) -> int:
    """Je Modul eine exam_sources.md mit Originaladressen und Suchprotokoll."""
    from .textutil import slugify
    cell = lambda v: str(v or "–").replace("|", "/").replace("\n", " ")
    ms = rows(con, "SELECT * FROM modules WHERE university_id=? ORDER BY id", (uni["id"],))
    for m in ms:
        fs, L = finds(con, m["id"]), [f"# Klausuren und Lehrmaterial: {m['name']} ({m['code'] or 'ohne Nummer'})", "", f"{uni['name']}. Stand {date.today().isoformat()}.", ""]
        n = Counter("Klausuren und Übungsklausuren" if s["type"] in EXAMS else "Lehrmaterial" for s in fs)
        L += [", ".join(f"{v} {k}" for k, v in n.items()) + "." if fs else "**Keine Klausuren und kein Lehrmaterial gefunden.** Prüfungsschwerpunkte sind daher unbekannt.", ""]
        for head, types in (("Klausuren, Probeklausuren, Protokolle", EXAMS), ("Lehrmaterial", MATERIAL)):
            part = [s for s in fs if s["type"] in types]
            if part:
                L += [f"## {head}", "", "| Titel | Art | Lehrperson | Semester | Zugriff | Hinweis |", "|---|---|---|---|---|---|"]
                L += [f"| [{cell(s['title'] or s['url'])}]({s['url']}) | {types[s['type']]} | {cell(s['lecturer'])} | {cell(s['semester'])} | {ACCESS[s['access']]} ({s['platform']}) | {cell(s['note'])} |" for s in part] + [""]
        qs = rows(con, "SELECT query,domains,results,at FROM searches WHERE module_id=? OR (university_id=? AND module_id IS NULL) ORDER BY at", (m["id"], uni["id"]))
        L += ["## Durchgeführte Suchen", "", *([f"- {q['at'][:10]}: {q['query']}" + (f" (auf {', '.join(json.loads(q['domains']))})" if json.loads(q["domains"]) else "") + f", {len(json.loads(q['results']))} Treffer" for q in qs] or ["Noch keine."])]
        p = config.BASE / "reports" / "modules" / uni["slug"] / slugify(m["code"] or m["name"]) / "exam_sources.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return len(ms)


# --- Handbücher vorfiltern --------------------------------------------------

MODULE_HEAD = re.compile(r"mathemat|statisti|analysis|algebra|numeri|stochasti|wahrscheinlich|diskrete|differential|optimierung|calculus", re.I)


@lru_cache(maxsize=1)
def _terms() -> list[tuple[re.Pattern, list[str]]]:
    syn = json.loads((config.CATALOG / "synonyms.json").read_text(encoding="utf-8"))["synonyms"]
    return [(re.compile(rf"\b{re.escape(k)}", re.I), ids) for k, ids in syn.items() if len(k) >= 6]


def math_pages(text_path: str) -> list[tuple[int, str, list[str]]]:
    """Seiten, deren Kopf ein Mathematikmodul nennt oder die mindestens drei Fachthemen enthalten, mit vorgeschlagenen Themen-IDs."""
    from .extract import load_text
    out = []
    for p in load_text(text_path):
        head = next((ln.strip()[:110] for ln in p["text"].splitlines()[:14] if MODULE_HEAD.search(ln)), None)
        ids = sorted({i for rx, found in _terms() if rx.search(p["text"]) for i in found}) if head or MODULE_HEAD.search(p["text"]) else []
        if head or len(ids) >= 3:
            out.append((p["page"], head or "ohne Modultitel", ids))
    return out


# --- Schlanke Prüfung ------------------------------------------------------

def auto_review(con, uni: dict, mode: str | None = None) -> dict:
    """Nimmt eindeutige Belege aus offiziellen Quellen an: Zitat steht im Dokument, Zahl oder Thema steht im Zitat.
    Der Rest und eine Stichprobe bleiben für die Koordination."""
    from .store import NUMERIC, catalog, number_in, open_evidence
    syn = defaultdict(set)
    for k, ids in json.loads((config.CATALOG / "synonyms.json").read_text(encoding="utf-8"))["synonyms"].items():
        for i in ids:
            syn[i].add(k)
    host, done, left = _hosts(uni["website"]), [], []
    for e in open_evidence(con, uni["id"]):
        if e["ref"].startswith("d"):
            left.append(e)
            continue
        official = _hosts(re.sub(r"^https?://web\.archive\.org/web/[^/]+/", "", e["url"])) == host
        ok = official and e["quote_check"] == "passed"
        if ok and e["ref"].startswith("t"):
            words = set(re.findall(r"\w{5,}", " ".join([catalog()[e["topic_id"]]["title"]["de"].lower(), *syn[e["topic_id"]]])))
            quote = e["quote"].lower()
            ok = e["kind"] in ("indirect", "insufficient") or (e["kind"] == "module_handbook" and any(w[:7] in quote for w in words))
        elif ok and e["field"] in NUMERIC:
            ok = number_in(float(e["value"]), e["quote"], e["field"])
        elif ok:
            ok = e["entity_type"] not in ("exam",)
        (done if ok else left).append(e)
    with tx(con):
        for e in done:
            t = "topic_evidence" if e["ref"].startswith("t") else "evidence"
            con.execute(f"UPDATE {t} SET review='verified',review_note='automatisch: Zitat und Wert im offiziellen Dokument' WHERE id=?", (e["id"],))
        log(con, f"Automatisch geprüft: {len(done)}, offen {len(left)}", uni["id"])
    import random
    k = max(3, round(len(done) * budget(mode)["samplePercent"] / 100)) if done else 0
    pick = random.Random(uni["slug"]).sample(done, min(k, len(done), 25))
    show = lambda e: f"#{e['ref']} {e['label']} | Quelle {e['source_id']} S.{e['page'] or '-'} | „{e['quote'][:140]}“"
    return {"accepted": len(done), "open": [show(e) for e in left], "sample": [show(e) for e in pick]}


# --- Kennzahlen ------------------------------------------------------------

def stats(con) -> list[dict]:
    out, n = [], lambda q, *a: con.execute(q, a).fetchone()[0] or 0
    for u in rows(con, "SELECT * FROM universities WHERE id IN (SELECT university_id FROM tasks) ORDER BY name"):
        i = u["id"]
        mods = n("SELECT COUNT(*) FROM modules WHERE university_id=?", i)
        ids = [r[0] for r in con.execute("SELECT id FROM modules WHERE university_id=?", (i,))]
        f = {s["id"]: s for m in ids for s in finds(con, m)}.values()
        ex = Counter(r[0] for r in con.execute("SELECT exam_type FROM exams WHERE duplicate_of IS NULL AND module_id IN (SELECT id FROM modules WHERE university_id=?)", (i,)))
        ts = rows(con, "SELECT status,seconds,tokens FROM tasks WHERE university_id=?", (i,))
        sec = sum(t["seconds"] or 0 for t in ts)
        out.append({"university": u["name"], "slug": u["slug"], "modules": mods, "lecturers": n("SELECT COUNT(*) FROM lecturers WHERE university_id=?", i),
                    "exams": ex["past_exam"], "practiceExams": ex["official_practice_exam"] + ex["exercise_exam"], "protocols": ex["memory_protocol"],
                    "examFinds": sum(s["type"] in EXAMS for s in f), "sheets": sum(s["type"] in ("uebungsblatt", "musterloesung", "tutorium") for s in f), "scripts": sum(s["type"] in ("skript", "folien") for s in f),
                    "topics": n("SELECT COUNT(DISTINCT topic_id) FROM topic_evidence WHERE review='verified' AND kind NOT IN ('indirect','insufficient','excluded','other_institution') AND module_id IN (SELECT id FROM modules WHERE university_id=?)", i),
                    "lecturerProfiles": n("SELECT COUNT(*) FROM profiles WHERE lecturer_id IS NOT NULL AND module_id IN (SELECT id FROM modules WHERE university_id=?)", i),
                    "searches": n("SELECT COUNT(*) FROM searches WHERE university_id=?", i), "reused": n("SELECT SUM(hits) FROM searches WHERE university_id=?", i) + n("SELECT SUM(hits) FROM sources WHERE university_id=?", i),
                    "relevantDocuments": n("SELECT COUNT(DISTINCT document_id) FROM sources WHERE university_id=? AND excluded IS NULL AND status='analyzed' AND COALESCE(type,'website') NOT IN ('website','profil','verzeichnis','sonstige')", i),
                    "skipped": n("SELECT COUNT(*) FROM sources WHERE university_id=? AND excluded IS NOT NULL", i),
                    "minutes": round(sec / 60) if sec else None, "minutesPerModule": round(sec / 60 / mods, 1) if sec and mods else None,
                    "tokens": sum(t["tokens"] or 0 for t in ts) or None, "done": all(t["status"] == "done" for t in ts)})
    return out
