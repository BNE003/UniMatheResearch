"""Studienpläne auf Studiengangsseiten ohne KI durchsehen, für Hochschulen ohne öffentliches Modulhandbuch.

  .venv/bin/python -I scripts/curricula.py slug|Startseite|Muster der Studiengangsseiten [...]
Lädt höchstens 25 Seiten je Hochschule und zeigt Zeilen mit Mathematik oder Statistik samt Folgezeilen. Speichert keine Module.
"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires import config  # noqa: E402
from unires.db import connect, rows  # noqa: E402
from unires.extract import extract_links, load_text  # noqa: E402

DOC = "SELECT s.id,d.path,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?"
MATH = re.compile(r"(?i)mathe?mati|(?<!\w)maths\b|statisti[kc]|stochast|quantitative|calculus|algebra|probability")
NOISE = re.compile(r"(?i)cookie|tracking|webseite|website|analytics|besucher|marketing.?cookies|datenschutz")


def fetch(slug, urls):
    r = subprocess.run([str(ROOT / "research"), "fetch", *urls, "--uni", slug, "--type", "modulhandbuch"], capture_output=True, text=True, cwd=ROOT)
    return sorted(set(re.findall(r'"error": "([^"]*)"', r.stdout + r.stderr)))


def run(line):
    slug, start, pattern = line.split("|", 2)
    con = connect()
    out = [f"## {slug}"]
    err = fetch(slug, [start])
    d = rows(con, DOC, (start,))
    if not d:
        return "\n".join(out + [f"  Startseite nicht geladen: {err}"])
    links = extract_links((config.DOCUMENTS / d[0]["path"]).read_bytes(), start)
    urls = list(dict.fromkeys(x["url"].split("#")[0] for x in links if re.search(pattern, x["url"])))[:25]
    err = fetch(slug, urls) if urls else ["keine passenden Links"]
    for u in [start, *urls]:
        for d in rows(con, DOC, (u,)):
            text = [x.replace("\u00ad", "").strip() for p in load_text(d["text_path"]) for x in p["text"].splitlines() if x.strip()]
            hits = [" / ".join(text[i:i + 3])[:130] for i, x in enumerate(text) if MATH.search(x) and len(x) < 110 and not NOISE.search(x)]
            if hits:
                out.append(f"  [{d['id']}] {u}\n     " + "\n     ".join(dict.fromkeys(hits)))
    return "\n".join(out + [f"  {len(urls)} Seiten, Fehler: {err}"])


with ThreadPoolExecutor(5) as ex:
    for text in ex.map(run, sys.argv[1:]):
        print(text)
