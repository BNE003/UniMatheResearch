"""Inhalt einzelner Module aus Handbüchern, deren Aufbau `harvest` nicht erkennt, den schon erfassten Modulen zuordnen.

Aufruf: .venv/bin/python -I scripts/segment.py LISTE [save]
Zeile:  QUELLE|MODUL-ID|SEITEN (168 oder 27-28)|SEMESTER|ANFANG|ENDE      ANFANG und ENDE sind Muster für die Zeilen um den Inhalt,
        danach wahlweise ||thema_id,thema_id für Fehltreffer, die weggelassen werden.
Ohne `save` wird nur angezeigt, welche Themen erkannt werden.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from unires import db, harvest  # noqa: E402
from unires.store import check_quote, save  # noqa: E402


def cut(lines, first, last, start, end):
    """Zeilen zwischen ANFANG (einschließlich) und ENDE (ausschließlich) auf den angegebenen Seiten."""
    part = [(p, t) for p, t in lines if first <= p <= last]
    a = next((i for i, (_, t) in enumerate(part) if re.search(start, t, re.I)), None)
    if a is None:
        return []
    b = next((i for i in range(a + 1, len(part)) if re.search(end, part[i][1], re.I)), len(part))
    return part[a:b]


def main():
    con, write = db.connect(), "save" in sys.argv[2:]
    for row in Path(sys.argv[1]).read_text().splitlines():
        if not row.strip() or row.startswith("#"):
            continue
        sid, mid, pages, semester, start, end = row.split("|", 5)
        end, _, drop = end.partition("||")
        src = con.execute("SELECT s.url,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.id=?", (sid,)).fetchone()
        mod = con.execute("SELECT m.name,u.slug FROM modules m JOIN universities u ON u.id=m.university_id WHERE m.id=?", (mid,)).fetchone()
        first, last = (int(x) for x in (pages.split("-") * 2)[:2])
        seg = cut(harvest._lines(src["text_path"]), first, last, start, end)
        found = [t for t in harvest.topics_in(seg, mod["name"]) if t["topic"] not in drop.split(",")]
        for t in found:
            line = next((harvest._squash(x) for _, x in seg if t["word"].lower() in x.lower()), "")[:290]
            t["quote"] = next((q for q in (t["quote"], line, t["word"]) if len(q) >= 4 and check_quote(src["text_path"], t["page"], q)[0] == "passed"), None)
            t.pop("word")
        found = [t for t in found if t["quote"]]
        print(f"{mid} {mod['name']}: {len(seg)} Zeilen | " + " ".join(t["topic"] + "*" * (t["kind"] == "indirect") for t in found))
        if write and found:
            records = [{"type": "topics", "module": mod["name"], "source": src["url"], "kind": k, "semester": semester, "items": items}
                       for k in ("module_handbook", "indirect") if (items := [{a: b for a, b in t.items() if a != "kind"} for t in found if t["kind"] == k])]
            last_id = con.execute("SELECT COALESCE(MAX(id),0) FROM topic_evidence").fetchone()[0]
            res = save(con, json.dumps({"university": mod["slug"], "records": records}, ensure_ascii=False))
            with db.tx(con):
                con.execute("UPDATE topic_evidence SET review='verified',review_note='automatisch: Begriff steht im Zitat aus dem offiziellen Handbuch' WHERE id>? AND source_id=? AND quote_check='passed'", (last_id, sid))
            print("   gespeichert", *res["warnings"][:3])


if __name__ == "__main__":
    main()
