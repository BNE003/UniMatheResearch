"""Universität Bielefeld ohne KI auswerten: Mathematikmodule der öffentlichen Studieninformation (eKVV), eine Webseite je Modul.

  .venv/bin/python -I scripts/bielefeld.py "WiSe 2026/27" "Informatik=453998098" "Physik=307846952" [save]
Die Zahl ist die Nummer der Studiengangsvariante aus der Adresse „…/sinfo/publ/variante/NUMMER“.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires import config  # noqa: E402
from unires.db import connect, rows  # noqa: E402
from unires.extract import extract_links, load_text  # noqa: E402
from unires.harvest import topics_in  # noqa: E402
from unires.store import check_quote, save  # noqa: E402

SLUG, BASE = "universitaet-bielefeld", "https://ekvv.uni-bielefeld.de/sinfo/publ/"
MATH = re.compile(r"(?i)mathemati|statisti|stochasti|analysis\b|algebra|numeri|wahrscheinlichkeit|differentialgleich|optimierung|zahlentheorie|funktionentheorie")
SKIP = re.compile(r"(?i)didakti|sequenz|seminar|praktikum|bachelorarbeit|ergänzung|vertiefungsmodul|quantenmechanik|profil(modul|ierung)|\(5 ?LP\)")
con = connect()


def page(urls, kind):
    subprocess.run([str(ROOT / "research"), "fetch", *urls, "--uni", SLUG, "--type", kind], capture_output=True, text=True, cwd=ROOT)
    return {r["url"]: r for r in rows(con, f"SELECT s.id,s.url,d.path,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url IN ({','.join('?' * len(urls))})", tuple(urls))}


def between(lines, a, b):
    i = next((i for i, x in enumerate(lines) if x == a), None)
    return [] if i is None else lines[i + 1:next((k for k in range(i + 1, len(lines)) if re.match(b, lines[k])), len(lines))]


semester, args = sys.argv[1], [a.split("=") for a in sys.argv[2:] if "=" in a]
variants = page([f"{BASE}variante/{n}?m=" for _, n in args], "website")
modules = {}
for prog, n in args:
    if src := variants.get(f"{BASE}variante/{n}?m="):
        for x in extract_links((config.DOCUMENTS / src["path"]).read_bytes(), src["url"]):
            label, url = x["text"], x["url"]
            if (m := re.search(r"/publ/modul/(\d+)", url)) and MATH.search(label) and not SKIP.search(label):
                modules.setdefault(f"{BASE}modul/{m[1]}", set()).add(prog)
pages = page(list(modules), "modulhandbuch")
records, people = [], {}
for url, progs in modules.items():
    if not (src := pages.get(url)):
        print("FEHLT", url)
        continue
    lines = [x.strip() for x in "\n".join(p["text"] for p in load_text(src["text_path"])).splitlines() if x.strip()]
    if "Modul" not in lines:
        continue
    code, name = lines[(i := lines.index("Modul")) + 1:i + 3]
    ev = lambda q, *f: {"fields": list(f), "source": url, "page": 1, "quote": q[:290]}
    staff = [x for x in between(lines, "Modulverantwortliche*r", "Turnus") if re.match(r"(apl\. |Jun\.-)?(Prof|Dr|PD)", x)]
    names = [re.sub(r"^(?:(?:apl\.|Jun\.-Prof\.|Prof\.|PD|Dr\.|rer\.|nat\.|habil\.|Dr\.-Ing\.)\s*)+", "", x) for x in staff]
    content = between(lines, "Lehrinhalte", r"Empfohlene|Notwendige|Erläuterung|Modulstruktur")
    credits = next((x for x in between(lines, "Leistungspunkte und Dauer", "Kompetenzen") if re.fullmatch(r"\d{1,2}(,\d)?", x)), None)
    exam = next(((int(m[1]), x) for x in lines if "lausur" in x and (m := re.search(r"(\d{2,3}) ?[Mm]in", x)) and int(m[1]) >= 45), None)
    topics = [t | {"quote": q} for t in topics_in([(1, x) for x in content], name) if (q := next((q for q in (t["quote"], t["word"]) if len(q) >= 4 and check_quote(src["text_path"], 1, q)[0] == "passed"), None))]
    print(f"{code} {name} | {', '.join(sorted(progs))} | {credits} LP | {', '.join(names) or '–'} | {exam[0] if exam else '–'} min | {' '.join(t['topic'] for t in topics)}"[:300])
    if not topics or code.endswith("_ver1"):
        continue
    for raw, n in zip(staff, names):
        people.setdefault(n, {"type": "lecturer", "name": n, "evidence": [ev(raw, "name")]})
    records.append({"type": "module", "name": name, "code": code, "programs": [{"name": p, "degree": "B.Sc."} for p in sorted(progs)], "evidence": [ev(name, "name"), ev(code, "code")]})
    v = {"type": "module_version", "module": code, "version": semester, "contents": [x[:200] for x in content if len(x) > 3][:40], "evidence": [ev(max(content, key=len)[:250], "contents")]}
    if credits:
        v["ects"] = float(credits.replace(",", "."))
        v["evidence"].append(ev(f"{credits} Leistungspunkte", "ects"))
    if exam:
        m = re.search(r".{0,80}?\b" + str(exam[0]) + r" ?[Mm]in", exam[1])
        v["exam_duration_min"] = exam[0]
        v["evidence"].append(ev(m[0].strip(), "exam_duration_min"))
    if names:
        v["responsible"] = names
        v["evidence"].append(ev(staff[0], "responsible"))
    records.append(v)
    for kind in ("module_handbook", "indirect"):
        if items := [{k: x for k, x in t.items() if k not in ("kind", "word")} for t in topics if t["kind"] == kind]:
            records.append({"type": "topics", "module": code, "source": url, "kind": kind, "semester": semester, "items": items})
if sys.argv[-1] == "save" and records:
    print("gespeichert", save(con, json.dumps({"university": SLUG, "records": list(people.values()) + records}, ensure_ascii=False))["warnings"][:8])
