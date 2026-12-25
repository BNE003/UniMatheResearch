"""Baut aus catalog/topics.txt die Dateien mathematics_topics.json und synonyms.json und prüft alle Bezüge."""
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAT = ROOT / "catalog"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).casefold()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", s)).strip()


def main():
    app = {t["id"]: t for t in json.loads((CAT / "unimathe_topics.json").read_text(encoding="utf-8"))["topics"]}
    areas, groups, subs, errors = [], [], [], []
    for n, line in enumerate((CAT / "topics.txt").read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or (line.startswith("# ") and line.count("|") < 2):
            continue
        if n <= 4:
            continue
        head = re.match(r"(#+) ", line)
        p = [x.strip() for x in line.lstrip("# ").split("|")]
        if head and len(head[1]) == 1:
            areas.append({"id": p[0], "title": {"de": p[1], "en": p[2]}})
        elif head:
            groups.append({"id": p[0], "areaId": areas[-1]["id"], "title": {"de": p[1], "en": p[2]}})
        else:
            if len(p) != 6:
                errors.append(f"Zeile {n}: {len(p)} statt 6 Spalten")
                continue
            refs, coverage = [], "none"
            for r in ([] if p[3] in ("-", "x") else p[3].split(",")):
                partial = r.endswith("~")
                tid, _, ch = r.rstrip("~").partition(":")
                if tid not in app or (ch and not 1 <= int(ch) <= len(app[tid]["chapters"])):
                    errors.append(f"Zeile {n}: App-Bezug {r} existiert nicht")
                    continue
                refs.append({"topicId": tid, "chapter": int(ch) if ch else None, "partial": partial,
                             "chapterTitle": app[tid]["chapters"][int(ch) - 1]["title"] if ch else None})
            if p[3] == "x":
                coverage = "exam_only"
            elif refs:
                coverage = "full" if any(not r["partial"] for r in refs) else "partial"
            subs.append({"id": p[0], "groupId": groups[-1]["id"], "areaId": areas[-1]["id"], "title": {"de": p[1], "en": p[2]},
                         "prerequisites": [] if p[4] == "-" else p[4].split(","), "synonyms": [s.strip() for s in p[5].split(";") if s.strip()],
                         "unimathe": {"coverage": coverage, "refs": refs}})
    ids = [s["id"] for s in subs]
    all_ids = ids + [g["id"] for g in groups] + [a["id"] for a in areas]
    errors += [f"ID doppelt: {i}" for i in {i for i in all_ids if all_ids.count(i) > 1}]
    for s in subs:
        errors += [f"{s['id']}: unbekannte Voraussetzung {q}" for q in s["prerequisites"] if q not in ids]
    deps, state = {s["id"]: s["prerequisites"] for s in subs}, {}

    def visit(i, path):
        if state.get(i) == 1:
            errors.append("Zyklus: " + " -> ".join([*path, i]))
        elif not state.get(i):
            state[i] = 1
            for q in deps.get(i, []):
                visit(q, [*path, i])
            state[i] = 2
    for i in ids:
        visit(i, [])
    syn = {}
    for s in subs:
        for t in [s["title"]["de"], s["title"]["en"], *s["synonyms"]]:
            syn.setdefault(norm(t), []).append(s["id"])
    ambiguous = {k: sorted(set(v)) for k, v in syn.items() if len(set(v)) > 1}
    if errors:
        print("\n".join(errors))
        sys.exit(1)
    (CAT / "mathematics_topics.json").write_text(json.dumps({"schemaVersion": 1, "areas": areas, "topics": groups, "subtopics": subs}, ensure_ascii=False, indent=1), encoding="utf-8")
    (CAT / "synonyms.json").write_text(json.dumps({"schemaVersion": 1, "synonyms": {k: sorted(set(v)) for k, v in sorted(syn.items())}, "ambiguous": ambiguous}, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(len(areas), "Bereiche,", len(groups), "Themen,", len(subs), "Unterthemen,", len(syn), "Bezeichnungen;", dict(Counter(s["unimathe"]["coverage"] for s in subs)))
    print("Mehrdeutig:", ambiguous)


main()
