"""Vergleicht die Themen der analysierten Module mit den UniMathe-Inhalten.

Ergebnis: reports/content_gap_analysis.json und .md. Zählt nur Module mit berechnetem Profil.
Aufruf: .venv/bin/python scripts/content_gap.py
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect, now, rows  # noqa: E402
from unires.store import catalog  # noqa: E402

COVER = {"full": "vorhanden", "partial": "teilweise vorhanden", "exam_only": "nur in Probeklausuren", "none": "fehlt"}


def analyse(con) -> dict:
    cat, topics = catalog(), {}
    mods = rows(con, "SELECT p.id AS pid,m.id,m.name,m.code,u.short_name,u.name AS uni FROM profiles p JOIN modules m ON m.id=p.module_id "
                     "JOIN universities u ON u.id=m.university_id WHERE p.profile_type='module_general' ORDER BY u.name,m.id")
    for m in mods:
        label = f"{m['short_name'] or m['uni']}: {m['name']}"
        for t in rows(con, "SELECT * FROM profile_topics WHERE profile_id=?", (m["pid"],)):
            c = cat[t["topic_id"]]
            x = topics.setdefault(t["topic_id"], {"topicId": t["topic_id"], "title": c["title"]["de"], "coverage": c["unimathe"]["coverage"],
                                                  "appContentIds": [r["topicId"] + (f"#{r['chapter']}" if r["chapter"] else "") for r in c["unimathe"]["refs"]],
                                                  "modules": [], "explicitIn": 0, "maxIntensity": None})
            x["modules"].append({"module": label, "intensity": t["intensity"], "status": t["evidence_status"]})
            x["explicitIn"] += t["evidence_status"] in ("confirmed", "supported")
            if t["intensity"] is not None:
                x["maxIntensity"] = max(x["maxIntensity"] or 0, t["intensity"])
    unis = len({m["uni"] for m in mods})
    out = {"generatedAt": now(), "sample": {"universities": unis, "modules": len(mods), "representative": unis >= 10}, "summary": defaultdict(int),
           "topics": sorted(topics.values(), key=lambda t: (-len(t["modules"]), -(t["maxIntensity"] or 0), t["topicId"]))}
    for t in topics.values():
        out["summary"][t["coverage"]] += 1
    out["summary"] = dict(out["summary"])
    return out


def markdown(d: dict) -> str:
    s = d["sample"]
    lines = ["# Lückenanalyse: UniMathe gegen Hochschulinhalte", "",
             f"Stand {d['generatedAt'][:10]}. Stichprobe: **{s['modules']} Module an {s['universities']} Hochschule(n)**."
             + ("" if s["representative"] else " Das ist zu klein für allgemeine Aussagen. Die Liste zeigt, was diesen Modulen fehlt, nicht was deutschlandweit gebraucht wird."), "",
             "| Abdeckung in UniMathe | Themen |", "|---|---|", *[f"| {COVER[k]} | {d['summary'].get(k, 0)} |" for k in COVER], ""]
    for k, head in (("none", "Fehlt in UniMathe"), ("exam_only", "Nur in Probeklausuren, ohne eigenes Kapitel"), ("partial", "Teilweise vorhanden")):
        ts = [t for t in d["topics"] if t["coverage"] == k]
        lines += [f"## {head}", ""]
        lines += (["| Thema | Module | davon ausdrücklich belegt | höchste Intensität | App-Inhalt |", "|---|---|---|---|---|",
                   *[f"| {t['title']} | {len(t['modules'])} ({'; '.join(m['module'] for m in t['modules'][:4])}) | {t['explicitIn']} | {'nicht belegt' if t['maxIntensity'] is None else t['maxIntensity']} | {', '.join(t['appContentIds']) or '–'} |" for t in ts], ""]
                  if ts else ["Keine.", ""])
    return "\n".join(lines)


if __name__ == "__main__":
    con = connect()
    data = analyse(con)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "content_gap_analysis.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "reports" / "content_gap_analysis.md").write_text(markdown(data), encoding="utf-8")
    print(data["sample"], data["summary"])
