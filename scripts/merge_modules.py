"""Doppelt angelegte Module zusammenführen, z. B. aus Prüfungsplan und Handbuch unter leicht verschiedenen Namen.

Alle Belege, Studiengänge, Termine und Lehrenden wandern zum Zielmodul, der alte Name wird dort als Alias behalten.
  .venv/bin/python -I scripts/merge_modules.py dry|save ALT:ZIEL …
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from unires.db import connect, now, tx  # noqa: E402

TABLES = ("module_versions", "module_programs", "offerings", "documents", "sources", "topic_evidence", "exams", "conflicts", "description_versions", "searches")


def merge(con, old: int, new: int) -> dict:
    """Gibt zurück, wie viele Zeilen umgezogen sind. Doppelte Zeilen behält das Zielmodul."""
    a, b = (con.execute("SELECT * FROM modules WHERE id=?", (x,)).fetchone() for x in (old, new))
    if not a or not b or old == new or a["university_id"] != b["university_id"]:
        raise SystemExit(f"{old}:{new} gehört nicht zusammen oder fehlt")
    moved = {}
    # Durchführungen und Stände mit gleichem Schlüssel: Inhalte ins Ziel übernehmen, erst danach umhängen
    for o in con.execute("SELECT o.id,n.id AS target FROM offerings o JOIN offerings n ON n.key=o.key AND n.module_id=? WHERE o.module_id=?", (new, old)).fetchall():
        con.execute("UPDATE OR IGNORE offering_lecturers SET offering_id=? WHERE offering_id=?", (o["target"], o["id"]))
        con.execute("DELETE FROM offering_lecturers WHERE offering_id=?", (o["id"],))
        con.execute("UPDATE OR IGNORE evidence SET entity_id=? WHERE entity_type='offering' AND entity_id=?", (o["target"], o["id"]))
    fields = [r[1] for r in con.execute("PRAGMA table_info(module_versions)") if r[1] not in ("id", "module_id", "version", "updated_at")]
    for v in con.execute("SELECT o.id,n.id AS target FROM module_versions o JOIN module_versions n ON n.version=o.version AND n.module_id=? WHERE o.module_id=?", (new, old)).fetchall():
        con.execute(f"UPDATE module_versions SET {','.join(f'{f}=COALESCE({f},(SELECT {f} FROM module_versions WHERE id=?))' for f in fields)} WHERE id=?", (*[v["id"]] * len(fields), v["target"]))
        con.execute("UPDATE OR IGNORE evidence SET entity_id=? WHERE entity_type='module_version' AND entity_id=?", (v["target"], v["id"]))
    for t in TABLES:
        moved[t] = con.execute(f"UPDATE OR IGNORE {t} SET module_id=? WHERE module_id=?", (new, old)).rowcount
        if t not in ("documents", "sources"):
            con.execute(f"DELETE FROM {t} WHERE module_id=?", (old,))
    con.execute("DELETE FROM profile_topics WHERE profile_id IN (SELECT id FROM profiles WHERE module_id=?)", (old,))
    con.execute("DELETE FROM profiles WHERE module_id=?", (old,))  # werden ohnehin neu berechnet
    moved["termine"] = con.execute("UPDATE exam_date_links SET ref_id=? WHERE kind='module' AND ref_id=?", (new, old)).rowcount
    con.execute("UPDATE OR IGNORE evidence SET entity_id=? WHERE entity_type='module' AND entity_id=?", (new, old))
    con.execute("DELETE FROM evidence WHERE entity_type='module' AND entity_id=?", (old,))
    alias = list(dict.fromkeys(json.loads(b["aliases"] or "[]") + json.loads(a["aliases"] or "[]") + ([a["name"]] if a["name"] != b["name"] else [])))
    con.execute("UPDATE modules SET aliases=?,code=COALESCE(code,?),updated_at=? WHERE id=?", (json.dumps(alias, ensure_ascii=False), a["code"], now(), new))
    con.execute("DELETE FROM modules WHERE id=?", (old,))
    return {k: n for k, n in moved.items() if n}


if __name__ == "__main__":
    con = connect()
    for old, new in (map(int, x.split(":")) for x in sys.argv[2:]):
        names = [con.execute("SELECT name FROM modules WHERE id=?", (x,)).fetchone() for x in (old, new)]
        print(f"{old} {names[0][0] if names[0] else '?'} -> {new} {names[1][0] if names[1] else '?'}", end=" | ")
        if sys.argv[1] == "save":
            with tx(con):
                print(merge(con, old, new))
        else:
            print("Probelauf")
