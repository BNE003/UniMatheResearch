"""Skripte ohne KI auswerten: Themen aus dem Inhaltsverzeichnis, mit Beleg je Fachbegriff.

Zeilen: slug|Modul|Lehrperson|Semester|URL[|auszulassende Themen-IDs, Komma]
  .venv/bin/python -I scripts/toc.py LISTE [save]
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from unires.db import connect, rows, tx  # noqa: E402
from unires.extract import load_text  # noqa: E402
from unires.harvest import topics_in  # noqa: E402
from unires.store import check_quote, save  # noqa: E402

con = connect()
for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not ln.strip():
        continue
    slug, module, who, sem, url, *drop = ln.strip().split("|")
    drop = set(drop[0].split(",")) if drop else set()
    src = rows(con, "SELECT s.id,s.url,s.document_id,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,))
    if not src:
        print("nicht geladen:", url)
        continue
    src, toc = src[0], []
    pages = load_text(src["text_path"])
    if len(pages) <= 2:  # Gliederung der Vorlesung auf einem Blatt: alles zählt
        toc = [(p["page"], x) for p in pages for x in p["text"].splitlines() if x.strip()]
    for p in pages[:14]:
        got = [ln for ln in p["text"].splitlines() if re.match(r"\s*(\d+|[A-Z]|[IVX]+)?(\.\d+)*\.?\s+\S", ln) and re.search(r"(\. ?\.|\s{3,})\s*\d+\s*$", ln) and re.search(r"[a-zäöü]{4}", ln)]
        if len(got) >= 6:
            toc += [(p["page"], re.sub(r"[ .]{3,}\d*\s*$", "", x)) for x in got]
    if not toc:  # Skript ohne Verzeichnis: die Kapitelüberschriften im Text, ohne Kopfzeilen
        seen = {}
        for p in pages:
            for x in p["text"].splitlines():
                if re.match(r"\s*\d{1,2}(\.\d{1,2}(\.\d{1,2})?\.?|\.?)\s{2,}[A-ZÄÖÜ][^.=]{3,70}$", x):
                    seen.setdefault(re.sub(r"\s+", " ", x).strip(), (p["page"], x))
        toc = list(seen.values()) if sum(bool(re.match(r"\d+\.\d", k)) for k in seen) >= 3 else []
    items = [{"topic": x["topic"], "page": x["page"], "quote": x["word"].strip()} for x in topics_in(toc) if x["kind"] == "module_handbook" and x["topic"] not in drop]
    items = [i for i in items if len(i["quote"]) >= 4 and check_quote(src["text_path"], i["page"], i["quote"])[0] == "passed"]
    print(f"{module} | {who} | {sem} | {len(toc)} Kapitel, {len(items)} Themen:", " ".join(i["topic"] for i in items))
    if len(sys.argv) > 2 and items:
        r = save(con, json.dumps({"university": slug, "records": [{"type": "topics", "module": module, "source": url, "kind": "lecture_material", "lecturer": who, "semester": sem, "items": items}]}, ensure_ascii=False))
        with tx(con):
            con.execute("UPDATE documents SET semester=?,quality='official_lecturer' WHERE id=?", (sem, src["document_id"]))
            con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (src["id"],))
        print("  gespeichert", r["warnings"][:3])
