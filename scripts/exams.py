"""Viele Klausuren ohne KI auf einmal laden und auswerten.

Zeilen: E|slug|Modul|Lehrperson|Semester|past_exam|URL[|Modulname in der Datenbank]
  .venv/bin/python -I scripts/exams.py LISTE fetch|dry|save
fetch lädt je Server nacheinander, dry und save rufen „research papers“ auf. Andere Zeilen werden übergangen.
"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
KIND = {"past_exam": "altklausur", "official_practice_exam": "probeklausur", "exercise_exam": "uebungsklausur"}


SEM = re.compile(r"WiSe \d{4}/\d\d|SoSe \d{4}")


def run(*args: str) -> str:
    r = subprocess.run([str(ROOT / "research"), *args], capture_output=True, text=True)
    return r.stdout + ("\n" + r.stderr[-300:] if r.returncode else "")


def main(path: str, mode: str) -> None:
    lines = [x.strip().split("|") for x in Path(path).read_text(encoding="utf-8").splitlines() if x.startswith("E|")]
    if mode == "fetch":
        def one(group):
            out = []
            for _, slug, _, who, sem, kind, url, *_ in group:
                sem = sem if SEM.fullmatch(sem) else ""
                r = run("fetch", url, "--uni", slug, "--type", KIND[kind], *(["--semester", sem] if sem else []))
                out.append(("ok      " if '"id"' in r and "fehl" not in r.lower() and '"skipped"' not in r else "PRÜFEN  ") + url + ("" if '"id"' in r else "  " + re.sub(r"\s+", " ", r)[-160:]))
            return out
        hosts = {}
        for x in lines:
            hosts.setdefault(urlsplit(x[6]).netloc, []).append(x)
        with ThreadPoolExecutor(6) as ex:
            for out in ex.map(one, hosts.values()):
                print("\n".join(out))
        return
    def rate(x):
        _, slug, module, who, sem, kind, url, *rest = x
        args = ["papers", url, "--uni", slug, "--module", rest[0] if rest and rest[0] else module, "--type", kind, *(["--lecturer", who] if who else []), *(["--semester", sem] if SEM.fullmatch(sem) else []), *(["--dry"] if mode == "dry" else [])]
        return f"## {slug} | {module} | {url}\n" + run(*args)
    with ThreadPoolExecutor(4 if mode == "dry" else 1) as ex:
        for out in ex.map(rate, lines):
            print(out, flush=True)


main(*sys.argv[1:3])
