import json
from pathlib import Path

from .db import TABLES, loads, now
from .store import REQUIRED, evidence
from .textutil import semester_key

SCHEMA_VERSION = 1
SKIP = {"id", "university_id", "key", "updated_at", "created_at", "notes", "slug", "aliases"}


def _entity(row: dict, typ: str, evs: list[dict], include_open: bool) -> dict | None:
    ok = [e for e in evs if e["entity_type"] == typ and e["entity_id"] == row["id"]
          and (e["review"] == "verified" or (include_open and e["review"] == "open" and e["quote_check"] == "passed"))]
    if not ok:
        return None
    # Nur Belege, die den aktuell gespeicherten Wert stützen.
    fields = {e["field"] for e in ok if e["value"] == _as_text(row.get(e["field"]))}
    out = {k: v for k, v in row.items() if k not in SKIP and v is not None
           and (k in fields or k in REQUIRED[TABLES[typ]] or k in ("version", "url", "app_topics"))}
    if "active" in out:
        out["active"] = bool(out["active"])
    out["sources"] = sorted({(e["url"], e["page"] or 0, e["source_title"] or "") for e in ok if e["field"] in fields})
    out["sources"] = [{"url": u, **({"page": p} if p else {}), **({"title": t} if t else {})} for u, p, t in out["sources"]]
    out["verified"] = all(e["review"] == "verified" for e in ok if e["field"] in fields)
    return out


def _as_text(v) -> str:
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def export(con, unis: list[dict], out: Path, include_open: bool, xlsx: bool) -> dict:
    (out / "universities").mkdir(parents=True, exist_ok=True)
    index, flat, skipped = [], {"Module": [], "Professoren": [], "Prüfungen": []}, []
    for u in unis:
        evs = evidence(con, u["id"])
        head = _entity(loads(u), "university", evs, include_open) or {"name": u["name"], "sources": [], "verified": False}
        doc = {"schemaVersion": SCHEMA_VERSION, "id": u["slug"], **head}
        for typ, name, sheet in (("module", "modules", "Module"), ("professor", "professors", "Professoren"), ("exam", "exams", "Prüfungen")):
            rows = [loads(r) for r in con.execute(f"SELECT * FROM {TABLES[typ]} WHERE university_id=? ORDER BY id", (u["id"],))]
            if typ == "professor":
                rows = [r for r in rows if r["active"] != 0]
            items = [x for x in (_entity(r, typ, evs, include_open) for r in rows) if x]
            if typ == "exam":
                items.sort(key=lambda x: semester_key(x.get("version")), reverse=True)
            doc[name] = items
            for x in items:
                flat[sheet].append({"Hochschule": u["name"], **{k: _cell(v) for k, v in x.items() if k != "sources"},
                                    "Quelle": x["sources"][0]["url"] if x["sources"] else ""})
        if not (doc["modules"] or doc["professors"] or doc["exams"]):
            skipped.append(u["slug"])
            continue
        _write(out / "universities" / f"{u['slug']}.json", doc)
        index.append({"id": u["slug"], "name": u["name"], "state": u["state"], "city": u["city"],
                      "modules": len(doc["modules"]), "professors": len(doc["professors"]), "exams": len(doc["exams"])})
    _write(out / "index.json", {"schemaVersion": SCHEMA_VERSION, "generatedAt": now(), "includesUnverified": include_open, "universities": index})
    if xlsx:
        import pandas as pd
        with pd.ExcelWriter(out / "recherche.xlsx", engine="openpyxl") as w:
            for sheet, rows in flat.items():
                pd.DataFrame(rows).to_excel(w, sheet_name=sheet, index=False)
    return {"out": str(out), "universities": index, "skipped_without_data": skipped}


def _cell(v):
    v = ", ".join(map(str, v)) if isinstance(v, list) else v
    # Fremdtext darf in Excel nie als Formel ausgeführt werden.
    return "'" + v if isinstance(v, str) and v[:1] in "=+-@" and v else v


def _write(p: Path, data) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
