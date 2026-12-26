"""Übungsblätter einer Lehrveranstaltung ohne KI auswerten: Themen je Aufgabe, ein Nachweis je Blatt.

Zeilen: slug|Modul|Lehrperson|Semester|Seite mit den Links|Muster der Blätter (regulärer Ausdruck für den Linktext, mit „url:“ davor für die Adresse)
  .venv/bin/python -I scripts/sheets.py LISTE [save]
Musterlösungen werden nicht geladen, nur gezählt.
"""
import json
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires import config  # noqa: E402
from unires.db import connect, rows, tx  # noqa: E402
from unires.extract import extract_links, load_text  # noqa: E402
from unires.papers import _heading, _plain, ensure_lecturer, grouped, tasks  # noqa: E402
from unires.store import check_quote, save  # noqa: E402

con = connect()
DOC = "SELECT s.id,s.url,s.document_id,d.path,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?"


def load(job):
    """Blätter eines Servers nacheinander laden, der Abruf hält die Wartezeit selbst ein."""
    slug, urls = job
    subprocess.run([str(ROOT / "research"), "fetch", *urls, "--uni", slug, "--type", "uebungsblatt", "--counts"], capture_output=True, text=True, cwd=ROOT)


def topics(pages):
    """Themen des Blatts: in wie vielen Aufgaben sie vorkommen, mit Fundstelle."""
    head = r"(?m)^\s*(Platz|Präsenz)?(?:Haus|Übungs|Zusatz|Vortrags)?(?:[Aa]ufgabe|Problem|Exercise|Übung)\s+(?:[A-Z]?\d+\.)?[A-Z]?(\d{1,2})\b[ .:]*(.*)$"
    # Präsenzaufgaben zählen ab 51, damit sie die Hausaufgaben mit derselben Nummer nicht verdecken
    text = [{"page": p["page"], "text": re.sub(head, lambda m: f"Aufgabe {int(m[2]) + 50 * bool(m[1] == 'Präsenz' and int(m[2]) < 49)} (1 Punkte) {m[3]}", _heading(p["text"]))} for p in grouped(pages)]
    count, first, found = Counter(), {}, max(tasks(text), tasks(_plain(pages, sheet=True)), key=len)  # sonst nur „1. … 2. …“
    for t in found:
        for x in t["topics"]:
            count[x["topic"]] += 1
            first.setdefault(x["topic"], (t["page"], t["words"][x["topic"]]))
    return len(found), [{"topic": k, "page": first[k][0], "quote": first[k][1], "occurrences": n} for k, n in count.most_common()]


jobs = []
for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if ln.strip():
        slug, module, who, sem, page, pattern = ln.strip().split("|", 5)
        links = extract_links((config.DOCUMENTS / rows(con, DOC, (page,))[0]["path"]).read_bytes(), page)
        hit = {x["url"]: x["text"] for x in links if re.search(pattern.removeprefix("url:"), x["url" if pattern.startswith("url:") else "text"])}
        solved = [u for u, t in hit.items() if re.search(r"l(ö|oe|ö)sung|beurteilung|solution|_lsg|-lsg|\\bml\\b", t + " " + u.rsplit("/", 1)[-1], re.I)]
        jobs.append((slug, module, who, sem, [u for u in hit if u not in solved], len(solved)))
with ThreadPoolExecutor(4) as ex:
    list(ex.map(load, [(j[0], j[4]) for j in jobs if j[4]]))
for slug, module, who, sem, urls, solved in jobs:
    total, seen, records, docs = 0, Counter(), [], []
    for u in urls:
        d = rows(con, DOC, (u,))
        if not d:
            print("FEHLT", u)
            continue
        n, items = topics(load_text(d[0]["text_path"]))
        items = [dict(i, page=p) for i in items for p in [next((q for q in (i["page"], i["page"] + 1) if check_quote(d[0]["text_path"], q, i["quote"])[0] == "passed"), None)] if p and len(i["quote"]) >= 3]
        total += n
        seen.update(i["topic"] for i in items)
        docs.append(d[0])
        if items:
            records.append({"type": "topics", "module": module, "source": u, "kind": "exercise_sheet", **({"semester": sem} if sem[:2] in ("Wi", "So") else {}), "items": items})
    print(f"## {module} | {who} | {sem} | {len(docs)} Blätter, {total} Aufgaben, {solved} Lösungen vorhanden\n  " + " ".join(f"{k}:{v}" for k, v in seen.most_common()))
    if len(sys.argv) > 2 and records:
        uni = rows(con, "SELECT * FROM universities WHERE slug=?", (slug,))[0]
        if known := next((x for d in docs[:3] if (x := ensure_lecturer(con, uni, d, who))), None):
            records = [r | {"lecturer": known} for r in records]
        r = save(con, json.dumps({"university": slug, "records": records}, ensure_ascii=False))
        with tx(con):
            for d in docs:
                con.execute("UPDATE documents SET semester=COALESCE(?,semester),quality='official_lecturer' WHERE id=?", (sem if sem[:2] in ("Wi", "So") else None, d["document_id"]))
                con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (d["id"],))
        print("  gespeichert", r["warnings"][:3])
