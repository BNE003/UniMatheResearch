"""Volle Namen zu Nachnamen aus dem Handbuch: offizielle Seite laden, Person suchen, mit Beleg speichern.

Zeilen: slug|URL|Nachname,Nachname (danach das Handbuch erneut mit batch.py save einlesen)
  .venv/bin/python -I scripts/staff.py LISTE
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect, rows  # noqa: E402
from unires.extract import load_text  # noqa: E402
from unires.store import save  # noqa: E402

FIRST = r"[A-ZÄÖÜ][a-zäöüßéèáó]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?(?: [A-Z]\.)?"
con = connect()
for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not ln.strip():
        continue
    slug, url, names = ln.strip().split("|")
    kind = "modulhandbuch" if url.lower().endswith(".pdf") else "verzeichnis"
    r = subprocess.run([str(ROOT / "research"), "fetch", url, "--uni", slug, "--type", kind], capture_output=True, text=True, cwd=ROOT)
    src = rows(con, "SELECT s.url,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,))
    if not src:
        print("FEHLT", slug, url, re.sub(r"\s+", " ", r.stdout + r.stderr)[:200])
        continue
    pages, recs = load_text(src[0]["text_path"]), []
    for last in names.split(","):
        hit = None
        for p in pages:
            t = re.sub(r"\s+", " ", p["text"].replace("\xad", ""))
            if m := re.search(rf"(?m)^[ \t]*({last}, (?:(?:Prof|Dr|PD|apl)\S* )*({FIRST}))\b", p["text"]):  # alphabetische Liste: sonst würde der Vorname der Zeile davor genommen
                hit = re.fullmatch(rf"()(?:{last}, (?:\S+\. )*)({FIRST})", m[1])
            hit = hit or re.search(rf"((?:Prof\.|Dr\.)(?: ?(?:Prof|Dr|rer|nat|habil|Ing|phil|techn|oec|math)\.(?:-Ing\.)?|-Ing\.)* )({FIRST}(?: {FIRST})?) {last}\b", t) or re.search(rf"()\b({FIRST}) {last}\b", t) or re.search(rf"()\b{last}, (?:Prof\. |Dr\. )*({FIRST})\b", t)
            if hit and hit[2] not in ("Prof", "Dr", "Herr", "Frau", "Professor", "Professorin"):
                break
            hit = None
        if not hit:
            print("nicht gefunden:", slug, last)
            continue
        recs.append({"type": "lecturer", "name": f"{hit[2]} {last}", **({"academic_title": hit[1].strip()} if hit[1] else {}), "evidence": [{"fields": ["name", *(["academic_title"] if hit[1] else [])], "source": url, "page": p["page"], "quote": hit[0]}]})
    if recs:
        out = save(con, json.dumps({"university": slug, "records": recs}, ensure_ascii=False))
        print(slug, [x["name"] for x in recs], out["warnings"][:3])
