"""Unabhängige Herkunft von Belegen. Erkennt gleiche Modulbeschreibungen über Semester, Dateien und Module hinweg.

Regel: Alle Ausgaben der Beschreibung eines Moduls sind EINE unabhängige Quelle, denn sie stammen von derselben Stelle.
Der Textvergleich zeigt zusätzlich, ob sich die Beschreibung geändert hat (Verlauf) und ob andere Module sie wörtlich mitbenutzen.
"""
import json
import re
from functools import lru_cache

from rapidfuzz import fuzz

from .db import rows
from .extract import load_text
from .textutil import norm_text, semester_key, title_key

DESCRIPTION_TYPES = ("modulhandbuch", "spo", "studienplan")
IDENTICAL, REVISED, COPY, SAME_DOC = 97, 75, 90, 95
MIN_CHARS = 150  # kürzere Texte sind zu ähnlich, um etwas zu beweisen
_START = re.compile(r"qualifikationsziel|lernziel|lernergebnis|modulziel|kompetenzziel|lehrinhalt|\binhalte?\b")
_END = re.compile(r"\bliteratur\b|\bmedien(formen)?\b|verwendbarkeit des moduls")


def core(text: str, name: str = "", code: str = "") -> str:
    """Ziele und Inhalte einer Modulbeschreibung, ohne Personen, Datum und Seitenangaben."""
    t = norm_text(text)
    for anchor in (code, name):  # Seiten können mehrere Module enthalten
        i = t.find(norm_text(anchor)) if anchor else -1
        if i > 0:
            t = t[i:]
            break
    a = _START.search(t)
    if a:
        t = t[a.start():]
        b = _END.search(t, 40)
        t = t[:b.start()] if b else t
    t = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b|\bseite \d+( von \d+)?\b|\b(wise|sose|ws|ss) ?\d\d(\d\d)?(/\d\d)?\b", " ", t)
    return re.sub(r"[^\w]+", " ", t).strip()


def similarity(a: str, b: str) -> int:
    if a == b:
        return 100
    if min(len(a), len(b)) < MIN_CHARS:
        return 0
    return round(max(fuzz.ratio(a, b), fuzz.token_sort_ratio(a, b)))


def descriptions(con, m: dict) -> list[dict]:
    """Beschreibungen eines Moduls in zeitlicher Folge mit Vergleich zur vorherigen Ausgabe."""
    pages = {}
    q = ("SELECT x.sid,x.page,s.document_id,d.semester,d.text_path FROM (SELECT source_id AS sid,page FROM topic_evidence WHERE module_id=? AND review<>'rejected' AND kind<>'other_institution' "
         "UNION SELECT e.source_id,e.page FROM evidence e JOIN module_versions v ON v.id=e.entity_id WHERE e.entity_type='module_version' AND e.field='contents' AND e.review<>'rejected' AND v.module_id=?) x "
         "JOIN sources s ON s.id=x.sid JOIN documents d ON d.id=s.document_id WHERE s.type IN (%s) AND x.page IS NOT NULL" % ",".join("?" * len(DESCRIPTION_TYPES)))
    for r in con.execute(q, (m["id"], m["id"], *DESCRIPTION_TYPES)):
        p = pages.setdefault(r["document_id"], {"source_id": r["sid"], "document_id": r["document_id"], "semester": r["semester"] or "", "text_path": r["text_path"], "pages": set()})
        p["pages"].add(r["page"])
    contents = {v["version"]: v["contents"] for v in rows(con, "SELECT version,contents FROM module_versions WHERE module_id=?", (m["id"],))}
    out = []
    for p in sorted(pages.values(), key=lambda p: (semester_key(p["semester"]), p["document_id"])):
        text = "\n".join(x["text"] for x in load_text(p["text_path"]) if x["page"] in p["pages"])
        d = {"source_id": p["source_id"], "document_id": p["document_id"], "semester": p["semester"], "text": core(text, m["name"], m["code"] or ""),
             "change": "first", "similarity": None, "added": [], "removed": []}
        if out:
            prev = out[-1]
            d["similarity"] = s = similarity(prev["text"], d["text"])
            d["change"] = "identical" if s >= IDENTICAL else "revised" if s >= REVISED else "new"
            a, b = ({title_key(c): c for c in contents.get(x["semester"]) or []} for x in (prev, d))
            if a and b:
                d["added"], d["removed"] = [b[k] for k in b.keys() - a.keys()], [a[k] for k in a.keys() - b.keys()]
        out.append(d)
    return out


def store_descriptions(con, m: dict) -> list[dict]:
    ds = descriptions(con, m)
    con.execute("DELETE FROM description_versions WHERE module_id=?", (m["id"],))
    con.executemany("INSERT INTO description_versions(module_id,source_id,semester,change,similarity,added,removed,text) VALUES(?,?,?,?,?,?,?,?)",
                    [(m["id"], d["source_id"], d["semester"], d["change"], d["similarity"], json.dumps(d["added"], ensure_ascii=False), json.dumps(d["removed"], ensure_ascii=False), d["text"]) for d in ds])
    return ds


def unchanged_since(ds: list[dict]) -> str | None:
    """Älteste Ausgabe, seit der die Beschreibung im Kern gleich geblieben ist."""
    since = None
    for d in reversed(ds):
        since = d["semester"]
        if d["change"] in ("first", "revised", "new"):
            break
    return since


def document_groups(con, doc_ids: set[int]) -> dict[int, int]:
    """Dokument -> stellvertretendes Dokument. Fast gleiche Dateien zählen als eine."""
    texts, out = {}, {}
    for r in con.execute(f"SELECT id,text_path,duplicate_of FROM documents WHERE id IN ({','.join('?' * len(doc_ids))}) ORDER BY id", tuple(doc_ids)):
        if r["duplicate_of"]:
            out[r["id"]] = r["duplicate_of"]
            continue
        t = re.sub(r"\s+", " ", norm_text(" ".join(p["text"] for p in load_text(r["text_path"])))) if r["text_path"] else ""
        same = next((k for k, v in texts.items() if len(t) >= MIN_CHARS and .8 < len(t) / max(1, len(v)) < 1.25 and fuzz.ratio(t, v) >= SAME_DOC), None)
        out[r["id"]] = same or r["id"]
        if not same:
            texts[r["id"]] = t
    return out


def module_groups(con) -> dict[int, int]:
    """Modul -> stellvertretendes Modul. Wörtlich gleiche Beschreibungen zählen bei Auswertungen über Module nur einmal."""
    latest = {}
    for r in con.execute("SELECT module_id,text,semester FROM description_versions ORDER BY module_id,id"):
        latest[r["module_id"]] = r["text"]
    return dict(_groups(tuple(latest.items())))


@lru_cache(maxsize=2)
def _groups(latest: tuple) -> dict[int, int]:
    """Der Vergleich aller Paare dauert einige Sekunden. Solange sich keine Beschreibung ändert, gilt das letzte Ergebnis."""
    out, reps, cut = {}, [], COPY - .5  # wie similarity(), das rundet. Mit Schwelle bricht der Vergleich früh ab und bleibt exakt.
    for mid, t in latest:
        # Zu kurze oder leere Texte beweisen keine Übernahme.
        if len(t) < MIN_CHARS:
            out[mid] = mid
            continue
        by_word = " ".join(sorted(t.split()))
        rep = next((k for k, a, b in reps if fuzz.ratio(a, t, score_cutoff=cut) or fuzz.ratio(b, by_word, score_cutoff=cut)), None)
        out[mid] = rep or mid
        if not rep:
            reps.append((mid, t, by_word))
    return out
