"""Viele Prüfungspläne auf einmal: laden, dem Studiengang zuordnen, Termine auswerten.

Zeilen: slug|Studiengang (leer = ganze Fakultät)|URL
  .venv/bin/python -I scripts/plans.py LISTE
"""
import json
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    r = subprocess.run([str(ROOT / "research"), *args], capture_output=True, text=True, cwd=ROOT)
    try:
        d = json.loads(r.stdout)
        return d[0] if isinstance(d, list) else d
    except (ValueError, IndexError):
        return {"error": (r.stderr or r.stdout).strip()[:200]}


def load(jobs):
    out = []
    for slug, program, url in jobs:
        d = cli("fetch", url, "--uni", slug, "--type", "pruefungsplan")
        if d.get("error") or not d.get("id"):
            print("FEHLT", slug, url, "|", d.get("error"), flush=True)
            continue
        if program:
            cli("doc", "file", str(d["id"]), "--uni", slug, "--type", "pruefungsplan", "--program", program)
        out.append((slug, program, d["id"]))
    return out


lines = [ln.strip().split("|") for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if ln.strip()]
hosts = defaultdict(list)
for x in lines:
    hosts[urlsplit(x[2]).netloc].append(x)
with ThreadPoolExecutor(8) as ex:
    done = [y for z in ex.map(load, hosts.values()) for y in z]
for slug, program, sid in done:
    d = cli("dates", "extract", str(sid), "--uni", slug)
    if d.get("rows") and not d.get("hint") and not d.get("error"):
        cli("source", "done", str(sid), "--uni", slug)
    print(sid, slug[:40], program, "|", d.get("semester"), "Zeilen", d.get("rows"), "Mathe", d.get("math"), "neu", d.get("new"), d.get("hint") or d.get("error") or "")
