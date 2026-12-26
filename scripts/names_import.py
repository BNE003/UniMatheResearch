"""Von Agenten gesammelte Namen speichern. Jedes Zitat wird vorher im abgerufenen Dokument geprüft.

Zeilen mit Tabulator: L, slug, Modul-ID oder E-Nummer, Rolle, Semester, Titel, Name, URL, Seite, Zitat
oder V, slug, Nachname, Titel, voller Name, URL, Seite, Zitat für Personen, von denen nur der Nachname bekannt ist
  .venv/bin/python -I scripts/names_import.py dry|save DATEI …
"""
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect, tx  # noqa: E402
from unires.store import check_quote, find_lecturer, save  # noqa: E402

mode, con, out, exams, bad = sys.argv[1], connect(), collections.defaultdict(list), [], collections.Counter()
for file in sys.argv[2:]:
    for ln in Path(file).read_text(encoding="utf-8").splitlines():
        f = [x.strip() for x in ln.split("\t")]
        if f[0] == "V" and len(f) == 8:  # voller Name zu einem bekannten Nachnamen
            _, slug, last, title, name, url, page, quote = f
            src = con.execute("SELECT s.url,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,)).fetchone()
            page = int(page) if page.isdigit() else 1
            if not src or not name.endswith(last) or not all(w.lower() in quote.lower() for w in name.split()) or check_quote(src["text_path"], page, quote)[0] != "passed":
                bad["voller Name"] += 1
                print("VERWORFEN voller Name |", slug, name, "|", quote[:90])
                continue
            known = title and title in quote
            out[slug].append({"type": "lecturer", "name": name, **({"academic_title": title} if known else {}),
                              "evidence": [{"fields": ["name", *(["academic_title"] if known else [])], "source": url, "page": page, "quote": quote[:290]}]})
            print(f"{slug[:28]:28} VOLL  {last} -> {title} {name} | {quote[:100]}")
            continue
        if f[0] != "L":
            continue
        if len(f) != 10:
            bad["Spaltenzahl"] += 1
            print("SPALTEN", ln[:150])
            continue
        _, slug, ref, role, sem, title, name, url, page, quote = f
        page = int(page) if page.isdigit() else 1
        src = con.execute("SELECT s.url,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,)).fetchone()
        uid = con.execute("SELECT id FROM universities WHERE slug=?", (slug,)).fetchone()
        owner = con.execute("SELECT m.university_id,m.name,m.id FROM modules m WHERE m.id=?" if ref[0] != "E" else "SELECT m.university_id,m.name,m.id FROM exams e JOIN modules m ON m.id=e.module_id WHERE e.id=?", (ref.lstrip("E"),)).fetchone()
        why = ("Hochschule" if not uid or not owner or owner[0] != uid[0] else "Quelle fehlt" if not src else "Rolle" if role not in ("lecturer", "examiner", "responsible")
               else "Semester" if role != "responsible" and not re.fullmatch(r"SoSe 20\d\d|WiSe 20\d\d/\d\d", sem) else "Name" if name.split()[-1].lower() not in re.sub("[\xad\u200b]", "", quote).lower()
               else "Zitat" if check_quote(src["text_path"], page, quote)[0] != "passed" else None)
        if why:
            bad[why] += 1
            print("VERWORFEN", why, "|", slug, ref, name, "|", quote[:90])
            continue
        ev = lambda *k: {"fields": list(k), "source": url, "page": page, "quote": quote[:290]}
        if " " in name and all(w.lower() in quote.lower() for w in name.split()) or " " in name and not find_lecturer(con, uid[0], name):
            out[slug].append({"type": "lecturer", "name": name, **({"academic_title": title} if title and title in quote else {}), "evidence": [ev("name", *(["academic_title"] if title and title in quote else []))]})
        if ref[0] == "E":
            exams.append((uid[0], int(ref[1:]), name))
            out[slug].append({"type": "offering", "module": owner[1], "semester": sem, "lecturers": [{"name": name, "role": role}], "evidence": [ev("lecturers")]})
        elif role == "responsible":
            v = con.execute("SELECT version FROM module_versions WHERE module_id=? ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
            out[slug].append({"type": "module_version", "module": owner[1], "version": v[0] if v else sem or "WiSe 2026/27", "responsible": [name], "evidence": [ev("responsible")]})
        else:
            out[slug].append({"type": "offering", "module": owner[1], "semester": sem, "lecturers": [{"name": name, "role": role}], "evidence": [ev("lecturers")]})
        print(f"{slug[:28]:28} {ref:5} {owner[1][:42]:42} {role[:8]:8} {sem:12} {name:28} | {quote[:120]}")
for slug, recs in out.items():  # mehrere Personen je Durchführung zusammenfassen
    merged = {}
    for r in recs:
        k = (r["type"], r.get("module"), r.get("semester") or r.get("version")) if r["type"] != "lecturer" else (r["name"],)
        if k in merged and r["type"] == "offering":
            merged[k]["lecturers"] += [x for x in r["lecturers"] if x not in merged[k]["lecturers"]]
        elif k in merged and r["type"] == "module_version":
            merged[k]["responsible"] += [x for x in r["responsible"] if x not in merged[k]["responsible"]]
        elif k not in merged:
            merged[k] = r
            continue
        else:
            continue
        merged[k]["evidence"] += [e for e in r["evidence"] if e not in merged[k]["evidence"]]
    out[slug] = sorted(merged.values(), key=lambda r: r["type"] != "lecturer")
print("verworfen", dict(bad), "| Module", sum(r["type"] != "lecturer" for x in out.values() for r in x), "| Klausuren", len(exams))
if mode == "save":
    for slug, recs in out.items():
        res = save(con, json.dumps({"university": slug, "records": recs}, ensure_ascii=False))
        if res.get("warnings"):
            print(slug, res["warnings"][:3])
    with tx(con):
        for uid, eid, name in exams:
            if who := find_lecturer(con, uid, name):
                con.execute("UPDATE exams SET lecturer_id=? WHERE id=? AND lecturer_id IS NULL", (who["id"], eid))
