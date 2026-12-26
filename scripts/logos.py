"""Logos der Hochschulen von Wikimedia Commons laden, mit Lizenz und Quelle. Ohne KI.

  .venv/bin/python -I scripts/logos.py            fehlende Logos laden
  .venv/bin/python -I scripts/logos.py --dry      nur Zuordnung anzeigen
Zuordnung über die Website der Hochschule, bei mehreren Treffern über den Namen. Ablage: catalog/logos (nur lokal).
Ohne Treffer bei Wikidata: Dateinamen der deutschen Wikipedia in config/logo_files.json, sie gehen immer vor.
Fehlt dort eines: Adressen von den Startseiten der Hochschulen in config/logo_sites.json, laden mit --sites. Diese Logos haben keine freie Lizenz.
Von Hand ergänzte Einträge in catalog/logos/logos.json bleiben erhalten.
"""
import io
import json
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect, rows  # noqa: E402

OUT = ROOT / "catalog" / "logos"
WEB = requests.Session()
WEB.headers["User-Agent"] = "UniLogoFetcher/1.0 (python-requests)"
QUERY = """SELECT ?u ?uLabel ?site ?logo WHERE { ?u wdt:P17 wd:Q183; wdt:P856 ?site; wdt:P154 ?logo. ?u wdt:P31/wdt:P279* wd:Q38723.
SERVICE wikibase:label { bd:serviceParam wikibase:language "de". } }"""


def host(url: str) -> str:
    return re.sub(r"^www\d?\.", "", urlsplit(url if "//" in url else "//" + url).netloc.lower())


def words(name: str) -> set:
    return set(re.findall(r"\w{4,}", name.lower()))


def wikidata() -> list[dict]:
    r = WEB.get("https://query.wikidata.org/sparql", params={"query": QUERY, "format": "json"}, timeout=60)
    r.raise_for_status()
    return [{"name": b["uLabel"]["value"], "host": host(b["site"]["value"]), "file": unquote(b["logo"]["value"].rsplit("/", 1)[-1]), "item": b["u"]["value"].rsplit("/", 1)[-1]}
            for b in r.json()["results"]["bindings"]]


def info(files: list[str]) -> dict:
    """Lizenz, Urheber und Adressen je Datei, bis zu 50 auf einmal."""
    out = {}
    for i in range(0, len(files), 50):
        r = WEB.get("https://de.wikipedia.org/w/api.php", timeout=60, params={"action": "query", "format": "json", "prop": "imageinfo", "iiprop": "url|mime|extmetadata",
                    "titles": "|".join("Datei:" + f for f in files[i:i + 50])})
        r.raise_for_status()
        q = r.json()["query"]
        back = {n["to"]: n["from"] for n in q.get("normalized", [])}
        for p in q["pages"].values():
            if p.get("imageinfo"):
                out[back.get(p["title"], p["title"]).split(":", 1)[1]] = p["imageinfo"][0]
    return out


def fetch(url: str) -> bytes:
    """Ein Abruf. Drosselt der Server, die genannte Zeit warten (mindestens 60 s). Verlangt er mehr als eine Viertelstunde, aufhören: ein späterer Start setzt fort."""
    for _ in range(4):
        r = WEB.get(url, timeout=40)
        if r.status_code != 429:
            r.raise_for_status()
            return r.content
        wait = int(r.headers.get("Retry-After") or 600)
        if wait > 900:
            break
        time.sleep(max(60, wait + 20))
    raise SystemExit(f"Server drosselt, in {wait} Sekunden erneut starten. Geladene Logos sind gespeichert.")


def save(slug: str, mime: str, data: bytes) -> dict:
    """Original ablegen und daraus ein PNG mit höchstens 500 Pixeln Breite erzeugen."""
    if mime == "image/svg+xml":
        (OUT / f"{slug}.svg").write_bytes(data)
        subprocess.run(["rsvg-convert", "-w", "500", "-a", str(OUT / f"{slug}.svg"), "-o", str(OUT / f"{slug}.png")], check=True)
        return {"png": f"{slug}.png", "svg": f"{slug}.svg"}
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    im.thumbnail((500, 500))
    im.save(OUT / f"{slug}.png")
    return {"png": f"{slug}.png"}


LIGHT = {"berlin-international-university-of-applied-sciences", "constructor-university", "hochschule-macromedia", "katholische-stiftungshochschule-muenchen", "touro-university-berlin"}  # helle Logos, nur auf dunklem Grund lesbar


def on_dark(slug: str) -> None:
    from PIL import Image
    im = Image.open(OUT / f"{slug}.png").convert("RGBA")
    m = round(im.width * .08)
    bg = Image.new("RGBA", (im.width + 2 * m, im.height + 2 * m), (38, 38, 38, 255))
    bg.alpha_composite(im, (m, m))
    bg.save(OUT / f"{slug}.png")


def sites(known: dict, index: Path) -> None:
    """Logos direkt von der Hochschule: Bild auf ihrer eigenen Website, Nutzungsrecht ungeklärt."""
    for slug, url in json.loads((ROOT / "config" / "logo_sites.json").read_text(encoding="utf-8")).items():
        if slug in known:
            continue
        try:
            r = WEB.get(url, timeout=30)
            r.raise_for_status()
            mime = "image/svg+xml" if b"<svg" in r.content[:3000] else r.headers.get("content-type", "")
            known[slug] = {**save(slug, mime, r.content), "source": url, "license": "ungeklärt, Logo von der Website der Hochschule", "licenseUrl": None, "author": None,
                           "attributionRequired": False, "trademark": True, "fetched": date.today().isoformat()}
            if slug in LIGHT:
                on_dark(slug)
                known[slug]["background"] = "dark"
            index.write_text(json.dumps(known, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        except (requests.RequestException, OSError, subprocess.CalledProcessError) as e:
            print("nicht geladen:", slug, type(e).__name__, str(e)[:120])
    print("Mit Logo:", len(known))


def main() -> None:
    dry = "--dry" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    index = OUT / "logos.json"
    known = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    if "--sites" in sys.argv:
        return sites(known, index)
    unis = rows(connect(), "SELECT slug,name,website FROM universities ORDER BY slug")
    todo, found = [u for u in unis if u["slug"] not in known], wikidata()
    pick = {}
    for u in todo:
        hits = [f for f in found if f["host"] == host(u["website"] or "")] or [f for f in found if words(f["name"]) == words(u["name"])]
        if hits:  # Name am ähnlichsten, dann Vektorgrafik, dann neueste Jahreszahl im Dateinamen
            pick[u["slug"]] = max(hits, key=lambda f: (len(words(f["name"]) & words(u["name"])), f["file"].lower().endswith(".svg"), max(re.findall(r"20\d\d", f["file"]) or ["0"])))
    fixed = json.loads((ROOT / "config" / "logo_files.json").read_text(encoding="utf-8"))
    pick |= {u["slug"]: {"name": u["name"], "file": fixed[u["slug"]]} for u in todo if u["slug"] in fixed}
    meta = info(sorted({p["file"] for p in pick.values()}))
    for slug, p in pick.items():
        m = meta.get(p["file"])
        if not m:
            print("ohne Angaben:", slug, p["file"])
            continue
        x = {k: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", v["value"])).strip() for k, v in m["extmetadata"].items() if isinstance(v.get("value"), str)}
        print(f"{slug} | {p['name']} | {p['file']} | {x.get('LicenseShortName')}")
        if dry:
            continue
        rec = {**save(slug, m["mime"], fetch(m["url"])), "source": m["descriptionurl"], "license": x.get("LicenseShortName"), "licenseUrl": x.get("LicenseUrl"),
               "author": (x.get("Artist") or "")[:200] or None, "attributionRequired": x.get("AttributionRequired") == "true", "trademark": True, "fetched": date.today().isoformat()}
        known[slug] = rec
        index.write_text(json.dumps(known, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        time.sleep(20)
    print("Mit Logo:", len(known), "| ohne:", ", ".join(u["slug"] for u in unis if u["slug"] not in known and u["slug"] not in (pick if dry else {})))


if __name__ == "__main__":
    main()
