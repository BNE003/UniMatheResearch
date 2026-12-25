"""Schreibt progress/*.json und NEXT_TASK.md aus der Datenbank. Die Datenbank bleibt die einzige Wahrheit."""
import json

from . import config
from .db import now, rows
from .store import PHASE_AGENT, ready, tasks


def write(con) -> dict:
    unis = rows(con, "SELECT * FROM universities ORDER BY slug")
    ids = [u["id"] for u in unis]
    ts = tasks(con, ids)
    nxt = ready(con, ids)
    failed = [dict(r) for r in con.execute("SELECT url,type,error FROM sources WHERE status='failed'")]
    mods = [dict(r) for r in con.execute("SELECT u.slug AS university,m.code,m.name,m.status FROM modules m JOIN universities u ON u.id=m.university_id ORDER BY u.slug,m.id")]
    data = {
        "queue.json": {"generatedAt": now(), "ready": nxt, "running": [t for t in ts if t["status"] == "running"], "modules": [m for m in mods if m["status"] != "completed"],
                       "sources": [dict(r) for r in con.execute("SELECT url,type,title,status FROM sources WHERE status IN ('queued','fetched') AND type IS NOT NULL AND type NOT IN ('website','profil','verzeichnis','sonstige')")]},
        "completed.json": {"generatedAt": now(), "phases": [{k: t[k] for k in ("slug", "phase", "note", "updated_at")} for t in ts if t["status"] == "done"],
                           "modules": [m for m in mods if m["status"] == "completed"]},
        "errors.json": {"generatedAt": now(), "phases": [t for t in ts if t["status"] == "failed"], "sources": failed,
                        "conflicts": [dict(r) for r in con.execute("SELECT description FROM conflicts WHERE status='open'")]},
    }
    for name, d in data.items():
        (config.PROGRESS / name).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    hand = config.PROGRESS / "PLAN.md"
    lines = ["# Nächste Aufgabe", "", f"Automatisch erzeugt am {now()} (`./research progress`). Fortsetzen in einer neuen Sitzung: `/resume-research`", ""]
    run = [t for t in ts if t["status"] == "running"]
    if run:
        lines += ["## Unterbrochen oder noch in Arbeit", *[f"- {t['slug']}: {t['phase']} ({t['claimed_by']}, bis {t['lease_until']})" for t in run], ""]
    lines += ["## Als Nächstes", *([f"{i}. {t['university']}: `{t['phase']}` mit Agent `{t['agent']}`" + (f". {t['scope']}" if t["scope"] else "") for i, t in enumerate(nxt[:8], 1)] or ["Keine offenen Phasen. Nächste Hochschule laut Plan beginnen."]), ""]
    part = [m for m in mods if m["status"] not in ("completed", "pending")]
    if part:
        lines += ["## Module mit offenem Stand", *[f"- {m['university']}: {m['code'] or ''} {m['name']} ({m['status']})" for m in part[:30]], ""]
    if hand.exists():
        lines += [hand.read_text(encoding="utf-8").strip(), ""]
    (config.PROGRESS / "NEXT_TASK.md").write_text("\n".join(lines), encoding="utf-8")
    return {"ready": len(nxt), "running": len(run), "errors": len(failed), "agents": sorted({PHASE_AGENT[t["phase"]] for t in nxt})}
