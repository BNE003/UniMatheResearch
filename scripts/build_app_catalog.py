"""Liest das UniMathe-Projekt (nur lesend) und schreibt catalog/unimathe_topics.json.

Aufruf: .venv/bin/python -I scripts/build_app_catalog.py [--app PFAD] [--print]

Die Themen-IDs (z. B. 2.4) sind die stabilen IDs der App; sie stehen in den lerninhalt-Dateien
und werden auch von Lernplan, Karteikarten und Expo-Version benutzt.
"""
import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_APP = Path.home() / "Desktop/app/UniMatheApp/UniMathe/UniMathe"

# Abweichende Dateinamen für Übungen und Lektionen (ContentView.swift: loadExercises/loadExample).
EXERCISE_STEM = {"eigenwerte_und_eigenvektoren": "eigenwerte"}


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def chapters(lesson: dict) -> list[dict]:
    out = []
    for s in lesson["steps"]:
        sec = (s.get("section") or "").strip()
        if not out or (sec and sec != out[-1]["title"]):
            out.append({"title": sec, "steps": 0, "videos": [], "checks": 0})
        c = out[-1]
        c["steps"] += 1
        if s.get("video"):
            c["videos"].append({k: s["video"].get(k) for k in ("id", "title", "durationSeconds")})
        c["checks"] += bool(s.get("check"))
    for i, c in enumerate(out, 1):
        c["index"] = i
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", type=Path, default=DEFAULT_APP)
    ap.add_argument("--print", action="store_true", dest="show")
    a = ap.parse_args()
    app = a.app
    decks = {d["topicID"]: len(d["cards"]) for d in load(app / "karteikarten/karteikarten.json")["decks"]}
    cat = load(app / "katalog.json") or {"courses": [], "tiles": []}
    tiles = {t["id"]: t for t in cat["tiles"]}
    contents = {f.name.removesuffix("_content.json"): load(f) for f in (app / "lerninhalt/de").glob("*_content.json")}
    by_id = {}
    for stem, c in contents.items():
        by_id.setdefault(c["id"], []).append((stem, c))
    topics, courses, notes = [], [], []
    for tid, items in by_id.items():
        # Kursdateien haben ganzzahlige IDs, Themen "Kurs.Nummer".
        if tid not in tiles and "." not in tid:
            stem, c = max(items, key=lambda x: len(x[1].get("subTopics") or []))
            courses.append({"id": tid, "title": c["title"], "description": c["description"], "topicIds": [s["id"] for s in c.get("subTopics") or []]})
            continue
        if len(items) > 1:
            # Altdateien ohne Lektion werden in der App nicht mehr angezeigt.
            items.sort(key=lambda x: not (app / f"beispiele/de/{x[0]}_beispiel.json").exists())
            notes.append(f"ID {tid}: nutze {items[0][0]}, ignoriere Altdatei {[s for s, _ in items[1:]]}")
        stem, c = items[0]
        lesson = load(app / f"beispiele/de/{stem}_beispiel.json")
        ex = load(app / f"aufgaben/de/{EXERCISE_STEM.get(stem, stem)}.json")
        if not lesson or not ex:
            notes.append(f"{tid} {stem}: Lektion {bool(lesson)}, Übungen {bool(ex)}")
        en = next((f for f in (app / "lerninhalt/en").glob("*_content.json") if load(f)["id"] == tid), None)
        ch = chapters(lesson) if lesson else []
        tile = tiles.get(tid, {})
        if tile and len(tile["chapters"]) != len(ch):
            notes.append(f"{tid}: {len(ch)} Kapitel in der Lektion, {len(tile['chapters'])} in katalog.json")
        else:
            for x, y in zip(ch, tile.get("chapters", [])):
                x |= {"id": y["id"], "topicIds": y["topicIds"]}
        exs = (ex or {}).get("exercises", [])
        summary = c.get("markdownContent") or ""
        topics.append({
            "id": tid, "courseId": tile.get("course") or tid.split(".")[0], "stem": stem, "draft": bool(tile.get("draft")),
            "title": {"de": c["title"], "en": load(en)["title"] if en else None}, "description": c["description"],
            "chapters": ch,
            "summaryHeadings": [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", summary, re.S)],
            "exercises": [{"id": f"{tid}/{e['id']}", "title": e["title"], "difficulty": e["difficulty"], "points": e.get("points")} for e in exs],
            "counts": {"steps": sum(x["steps"] for x in ch), "chapters": len(ch), "videos": sum(len(x["videos"]) for x in ch),
                       "exercises": len(exs), "byDifficulty": dict(Counter(e["difficulty"] for e in exs)), "flashcards": decks.get(tid, 0)}})
    # Reihenfolge der App. Kacheln ohne Nummer (z. B. ana-fourier) stehen nur im Verzeichnis.
    order, corder = list(tiles), [c["id"] for c in cat["courses"]]
    key = lambda t: (order.index(t["id"]) if t["id"] in tiles else len(order), t["id"])
    topics.sort(key=key)
    exams = []
    for f in sorted((app / "klausuren/de").glob("*.json")):
        d = load(f)
        exams.append({"id": f.stem, "title": d["exam"]["title"], "duration": d["exam"]["duration"], "points": d["exam"]["totalPoints"],
                      "exercises": [{"topic": e["topic"], "title": e["title"], "points": e.get("points")} for e in d["exercises"]]})
    commit = subprocess.run(["git", "-C", str(app), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    out = {"schemaVersion": 1, "source": {"app": "UniMathe iOS", "commit": commit},
           "learningPlan": {"templates": {"mathe1": ["1", "3"], "mathe2": ["2"]}, "unit": "topic",
                            "itemTypes": ["steps", "exercises", "exams", "content"],
                            "note": "Der Lernplan kennt nur ganze Themen in Kursreihenfolge, keine Kapitel oder Intensitäten."},
           "courses": sorted(courses, key=lambda c: (corder.index(c["id"]) if c["id"] in corder else len(corder), c["id"])), "topics": topics, "exams": exams, "notes": notes}
    p = ROOT / "catalog/unimathe_topics.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(courses)} Kurse, {len(topics)} Themen (davon {sum(t['draft'] for t in topics)} Entwürfe), {sum(t['counts']['exercises'] for t in topics)} Übungen, "
          f"{sum(t['counts']['videos'] for t in topics)} Videos, {len(exams)} Klausuren -> {p.relative_to(ROOT)}")
    print("Hinweise:", notes)
    if a.show:
        for t in topics:
            n = t["counts"]
            print(f"\n{t['id']} {t['title']['de']} [{n['steps']}S {n['videos']}V {n['exercises']}Ü {n['flashcards']}K]")
            print("  " + " | ".join(f"{c['index']}:{re.sub(r'^Kapitel \d+ · ', '', c['title'])}" for c in t["chapters"]))
            if t["courseId"] in "123":
                print("  Ü: " + "; ".join(e["title"] for e in t["exercises"]))


main()
