"""Vergleicht Katalogthemen mit den wirklichen Inhalten der App: Schritte, Videos, Aufgaben, Karteikarten, Probeklausuren.

Die App wird nur gelesen. Gespeichert werden Zählwerte und Titel, keine Aufgabentexte.
Aufgaben und Karten tragen in der App keine Themen-IDs. Sie werden über Fachbegriffe erkannt; 0 Treffer heißt "nicht erkannt", nicht "fehlt".
"""
import json
import re
from collections import Counter
from pathlib import Path

from . import config
from .db import now
from .store import UserError, app_topics, catalog
from .textutil import fold

DEFAULT_APP = Path.home() / "Desktop/app/UniMatheApp/UniMathe/UniMathe"
FILE = config.CATALOG / "app_coverage.json"
EXERCISE_STEM = {"eigenwerte_und_eigenvektoren": "eigenwerte"}
_PROOF = re.compile(r"\b(zeige|zeigen sie|beweis|weise nach|begruende)", re.I)


def _norm(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", fold(re.sub(r"<[^>]+>|\$[^$]*\$|\\\(.*?\\\)", " ", s))).strip() + " "


def _strings(x) -> str:
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return " ".join(_strings(v) for k, v in x.items() if k not in ("id", "en", "topic"))
    return " ".join(map(_strings, x)) if isinstance(x, list) else ""


def terms(t: dict, generic: set[str] = frozenset()) -> list[str]:
    """Suchbegriffe eines Unterthemas, mit einfacher Behandlung deutscher Endungen."""
    out = set()
    title = t["title"]["de"]
    for s in [title, *t["synonyms"], *(title.split(",") if "," in title else [])]:
        n = _norm(re.sub(r"\(.*?\)", "", s)).strip()
        if len(n) >= 5 and n not in generic:
            out.add(n)
            out.add(re.sub(r"(en|e|n|s)$", "", n) if len(n) > 7 else n)
    return sorted(out)


def build(app: Path = DEFAULT_APP) -> dict:
    if not (app / "aufgaben/de").is_dir():
        raise UserError(f"App-Inhalte nicht gefunden: {app}")
    load = lambda p: json.loads(p.read_text(encoding="utf-8"))
    topics, ex, lessons = app_topics(), {}, {}
    for tid, t in topics.items():
        f = app / f"aufgaben/de/{EXERCISE_STEM.get(t['stem'], t['stem'])}.json"
        ex[tid] = [{"title": e["title"], "difficulty": e["difficulty"], "head": _norm(e["title"] + " " + _strings(e.get("description"))), "all": _norm(_strings(e)),
                    "proof": bool(_PROOF.search(fold(_strings(e.get("description")))))} for e in (load(f)["exercises"] if f.exists() else [])]
        g = app / f"beispiele/de/{t['stem']}_beispiel.json"
        lessons[tid] = _norm(_strings(load(g)["steps"])) if g.exists() else ""
    cards = {d["topicID"]: [_norm(_strings({k: v for k, v in c.items() if k != "id"})) for c in d["cards"]] for d in load(app / "karteikarten/karteikarten.json")["decks"]}
    exams = [_norm(e["topic"] + " " + e["title"]) for f in sorted((app / "klausuren/de").glob("*.json")) for e in load(f)["exercises"]]
    out = {}
    generic = {_norm(t["title"]["de"]).strip() for t in topics.values()}  # der Name des App-Themas trifft jede seiner Aufgaben
    for sid, s in catalog().items():
        ts, refs = terms(s, generic), s["unimathe"]["refs"]
        hit = lambda text: any(" " + x in text for x in ts)
        home = sorted({r["topicId"] for r in refs}, key=lambda x: [int(y) for y in x.split(".")])
        ch = [topics[r["topicId"]]["chapters"][r["chapter"] - 1] | {"topicId": r["topicId"]} for r in refs if r["chapter"] and not r["partial"]]
        found = [e for tid in home for e in ex[tid] if hit(e["head"])] or [e for tid in home for e in ex[tid] if hit(e["all"])]
        # Füllt das Unterthema mindestens die Hälfte eines App-Themas, gehören dessen Aufgaben dazu.
        main = [t for t in home if sum(c["topicId"] == t for c in ch) * 2 >= len(topics[t]["chapters"])]
        found = max(found, [e for t in main for e in ex[t]], key=len)
        out[sid] = {"chapters": [{"topicId": c["topicId"], "chapter": c["index"], "title": re.sub(r"^Kapitel \d+ · ", "", c["title"]), "steps": c["steps"], "checks": c["checks"], "videos": len(c["videos"])} for c in ch],
                    "steps": sum(c["steps"] for c in ch), "checks": sum(c["checks"] for c in ch), "videos": sum(len(c["videos"]) for c in ch),
                    "exercises": {"recognised": len(found), **{d: n for d, n in sorted(Counter(e["difficulty"] for e in found).items())}, "proofs": sum(e["proof"] for e in found), "inTopics": sum(len(ex[t]) for t in home)},
                    "flashcards": {"recognised": sum(t in main or hit(c) for t in home for c in cards.get(t, [])), "inTopics": sum(len(cards.get(t, [])) for t in home)},
                    "examTasks": sum(map(hit, exams)),
                    "mentionedIn": [t for t in topics if t not in home and any(" " + x in lessons[t] for x in ts if " " in x or len(x) >= 12 and x != "zusammenhang")]}
    # Kapitel ohne Zuordnung im Katalog: vielleicht neuer Inhalt, der eine Lücke schließt.
    mapped = {(r["topicId"], r["chapter"]) for s in catalog().values() for r in s["unimathe"]["refs"]}
    skip = re.compile(r"zusammenfassung|überblick|einführung|ausblick|übung|aufgabe|fazit|motivation", re.I)
    unmapped = []
    for tid, t in topics.items():
        for c in t["chapters"]:
            if (tid, c["index"]) not in mapped and (tid, None) not in mapped and not skip.search(c["title"]):
                name = re.sub(r"^Kapitel \d+ · ", "", c["title"])
                unmapped.append({"topicId": tid, "chapter": c["index"], "title": name, "maybe": [s for s, x in catalog().items() if x["unimathe"]["coverage"] != "full" and any(" " + y in _norm(name) for y in terms(x))]})
    # Der Katalog sagt "fehlt", eine Probeklausur behandelt das Thema aber: Zuordnung prüfen (x in topics.txt).
    doubtful = [s for s, x in catalog().items() if x["unimathe"]["coverage"] == "none" and out[s]["examTasks"]]
    commit = load(config.CATALOG / "unimathe_topics.json")["source"]["commit"]
    data = {"schemaVersion": 1, "generatedAt": now(), "appCommit": commit, "note": "recognised = über Fachbegriffe erkannt; 0 heißt nicht erkannt, nicht bewiesen fehlend", "unmappedChapters": unmapped, "doubtful": doubtful, "topics": out}
    FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def load() -> dict:
    if not FILE.exists():
        raise UserError("catalog/app_coverage.json fehlt. Erzeugen mit: ./research app sync")
    return json.loads(FILE.read_text(encoding="utf-8"))
