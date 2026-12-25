"""Sortiert Dokumente mit Metadaten in documents/DE/<Land>/<Hochschule>/... ein."""
import json
import re
import unicodedata

from . import config
from .db import log, now, tx
from .store import UserError, find_lecturer, find_module
from .textutil import semester_key

FOLDERS = {
    "modulhandbuch": "Modulhandbuch", "spo": "Pruefungsordnung", "studienplan": "Studienplan", "pruefungsplan": "Pruefungsplan",
    "hilfsmittel": "Pruefungsplan", "pruefungshinweise": "Pruefungshinweise", "altklausur": "Klausuren", "probeklausur": "Probeklausuren",
    "uebungsklausur": "Probeklausuren", "gedaechtnisprotokoll": "Gedaechtnisprotokolle", "skript": "Vorlesungsskripte",
    "folien": "Vorlesungsfolien", "uebungsblatt": "Uebungsblaetter", "musterloesung": "Musterloesungen", "tutorium": "Tutorien",
    "formelsammlung": "Formelsammlungen", "stundenplan": "Stundenplan", "vorlesungsverzeichnis": "Vorlesungsverzeichnis",
}
QUALITY = ["official_university", "official_lecturer", "verified_teaching", "verified_exam", "third_party", "student_protocol", "unverified"]
RIGHTS = ["free_license", "public_official", "public_unlicensed", "unclear", "restricted"]


_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def _safe(s: str) -> str:
    s = unicodedata.normalize("NFKD", unicodedata.normalize("NFC", s).translate(_UMLAUTS)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s.replace(".", "")).strip("_") or "Unbenannt"


def file(con, uni: dict, ref: str, **m) -> dict:
    src = con.execute("SELECT * FROM sources WHERE url=? OR id=?", (ref, int(ref) if ref.isdigit() else -1)).fetchone()
    if not src or not src["document_id"]:
        raise UserError("Quelle noch nicht abgerufen. Zuerst: ./research fetch URL")
    doc = dict(con.execute("SELECT * FROM documents WHERE id=?", (src["document_id"],)).fetchone())
    module = find_module(con, uni["id"], m["module"]) if m.get("module") else None
    person = find_lecturer(con, uni["id"], m["lecturer"]) if m.get("lecturer") else None
    if m.get("lecturer") and not person:
        raise UserError(f"Lehrperson '{m['lecturer']}' nicht angelegt")
    new = {"title": m.get("title"), "type": m.get("type") or src["type"], "university_id": uni["id"],
           "module_id": module and module["id"], "lecturer_id": person and person["id"], "program": m.get("program"),
           "semester": m.get("semester"), "published": m.get("published"), "quality": m.get("quality"),
           "license": m.get("license"), "rights": m.get("rights"), "notes": m.get("notes")}
    doc.update({k: v for k, v in new.items() if v})
    old = config.DOCUMENTS / doc["path"]
    rel = doc["path"]
    if old.suffix == ".pdf":  # Webseiten bleiben im Cache, sie sind keine Dokumente
        mod = con.execute("SELECT name FROM modules WHERE id=?", (doc["module_id"],)).fetchone()
        per = con.execute("SELECT name FROM lecturers WHERE id=?", (doc["lecturer_id"],)).fetchone()
        year, half = semester_key(doc["semester"])
        parts = [p for p in ["DE", _safe(uni["state"] or "Unbekannt"), _safe((json.loads(uni["aliases"]) or [uni["name"]])[0]),
                             _safe(doc["program"] or "Uebergreifend"), _safe(mod[0]) if mod else None,
                             _safe(per[0].split()[-1]) if per else None, FOLDERS.get(doc["type"], "Sonstiges")] if p]
        stem = "_".join(x for x in [str(year) if year else "oJ", {1: "SS", 2: "WS"}.get(half), _safe(mod[0]) if mod else None,
                                    _safe(per[0].split()[-1]) if per else None, _safe(doc["title"] or doc["type"] or "Dokument")[:70]] if x)
        target = config.DOCUMENTS.joinpath(*parts) / f"{stem}.pdf"
        if target != old and target.exists():
            target = target.with_stem(f"{stem}_{doc['sha256'][:6]}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target != old:
            old.rename(target)
        rel = str(target.relative_to(config.DOCUMENTS))
    try:
        with tx(con):
            cols = {k: doc[k] for k in new}
            con.execute(f"UPDATE documents SET path=?,{','.join(k + '=?' for k in cols)} WHERE id=?", (rel, *cols.values(), doc["id"]))
            log(con, f"Dokument einsortiert: {rel}", uni["id"])
    except BaseException:
        if rel != doc["path"]:
            (config.DOCUMENTS / rel).rename(old)
        raise
    return {"id": doc["id"], "path": rel, "at": now()}


def autofile(con, uni: dict) -> int:
    """Sortiert abgerufene PDFs anhand der Angaben an der Quelle ein, ohne KI."""
    from .hunt import EXAMS, MATERIAL, _hosts
    done = 0
    for s in con.execute("SELECT s.*,d.title AS doc_title FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.university_id=? AND s.excluded IS NULL AND d.quality IS NULL "
                         "AND d.path LIKE '_cache/%.pdf' AND s.type NOT IN ('sonstige','website') GROUP BY d.id", (uni["id"],)).fetchall():
        own = _hosts(s["url"]) == _hosts(uni["website"])
        teach = s["type"] in EXAMS or s["type"] in MATERIAL
        person = find_lecturer(con, uni["id"], s["lecturer"]) if s["lecturer"] else None
        code = con.execute("SELECT code,name FROM modules WHERE id=?", (s["module_id"],)).fetchone() if s["module_id"] else None
        file(con, uni, str(s["id"]), type=s["type"], semester=s["semester"], title=s["title"] or s["doc_title"], module=code and (code["code"] or code["name"]), lecturer=person and person["name"],
             quality=("official_lecturer" if teach else "official_university") if own else "third_party", rights="public_official" if own and not teach else "public_unlicensed")
        done += 1
    return done
