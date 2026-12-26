"""Viele Handbücher auf einmal: laden (je Server nacheinander, Server parallel), auswerten, kompakt anzeigen.

Zeilen: slug|Studiengang|Abschluss|Stand|URL[|Muster zum Überspringen]
  .venv/bin/python -I scripts/batch.py LISTE fetch   nur laden
  .venv/bin/python -I scripts/batch.py LISTE dry     auswerten ohne Speichern
  .venv/bin/python -I scripts/batch.py LISTE save    auswerten und speichern
"""
import re
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def fetch(jobs):
    for slug, *_, url in jobs:
        r = subprocess.run([str(ROOT / "research"), "fetch", url, "--uni", slug, "--type", "modulhandbuch", "--why", "aktuelle verlinkte Fassung"], capture_output=True, text=True, cwd=ROOT)
        bad = re.search(r'"error": "([^"]*)"|FEHLER: (.*)', r.stdout + r.stderr)
        if bad:
            print("FEHLT", slug, url, "|", bad[1] or bad[2], flush=True)


def main(path, mode):
    lines = [ln.strip().split("|") for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    if mode == "fetch":
        hosts = defaultdict(list)
        for x in lines:
            hosts[urlsplit(x[4]).netloc].append((x[0], x[4]))
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(fetch, hosts.values()))
        return
    from unires.db import connect, rows
    from unires.harvest import harvest
    if mode == "dry" and len(lines) > 1:  # nur lesen: mehrere Handbücher gleichzeitig, Ausgabe in Listenreihenfolge
        def one(x):
            with NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as f:
                f.write("|".join(x))
                f.flush()
                return subprocess.run([sys.executable, "-I", __file__, f.name, "dry"], capture_output=True, text=True).stdout
        with ThreadPoolExecutor(5) as ex:
            for out in ex.map(one, lines):
                print(out, end="")
        return
    con = connect()
    for x in lines:
        uni = rows(con, "SELECT * FROM universities WHERE slug=?", (x[0],))[0]
        src = rows(con, "SELECT s.*,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=? AND s.university_id=?", (x[4], uni["id"]))
        if not src:
            print(f"## {uni['short_name']} {x[1]}: nicht geladen")
            continue
        print(f"## {uni['short_name']} {x[1]} {x[3]} [{src[0]['id']}]")
        try:
            for ln in harvest(con, uni, src[0], x[1], x[3], x[2], mode != "save", "|".join(x[5:]) if len(x) > 5 else None):
                print("  " + re.sub(r"\s+", " ", ln)[:210])
        except Exception as e:  # eine kaputte Datei darf das Paket nicht stoppen
            print("  FEHLER", type(e).__name__, str(e)[:200])


main(*sys.argv[1:3])
