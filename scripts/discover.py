"""Handbücher und Prüfungspläne einer Hochschule ohne KI finden: folgt den aussichtsreichsten Links ab der Startseite.

Zeilen: Name|Kürzel|Bundesland|Ort|Startseite[|weitere Startseiten …]
  .venv/bin/python -I scripts/discover.py LISTE [Seiten je Hochschule]
Legt die Hochschulen an und schreibt Fundstellen nach progress/funde/<slug>.txt (Art|Linktext|URL|gefunden auf).
Hält robots.txt und den Mindestabstand je Server ein, speichert keine Seiten. Vorhandene Fundlisten werden übersprungen.
"""
import heapq
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect  # noqa: E402
from unires.extract import extract_links  # noqa: E402
from unires.fetch import FetchError, HostGate, _http  # noqa: E402

OUT = ROOT / "progress" / "funde"
SUBJECT = r"informatik|informatics|computer|data.?science|k(ü|ue|u)nstliche|maschinenbau|mechanical|elektro|electrical|mechatroni|wirtschaftsing|industrial.eng|engineering|bauing|betriebswirt|business|bwl|wirtschaft|energie|umwelt|technik|software|cyber|physik|logisti|finance|digital"
BOOK = r"modul(e|)[-_ ]?(hand|katalog|beschr|buch|(ü|ue)bersicht|verzeichn|plan\b)|\bmhb|module[-_ ]?(hand|cat|desc|guide)|modulhb"
PLAN = r"(pr(ü|ue)fungs|klausur)[-_ ]?(plan|pl(ä|ae)ne|termin|(ü|ue)bersicht|zeitplan)|exam[-_ ]?(schedule|plan|dates)"
SPO = r"studien.{0,8}pr(ü|ue)fungsordnung|\bspo\b|studienplan|studienverlauf|curriculum|\bstupo|pr(ü|ue)fungsordnung"
BAD = r"/news|aktuelles|presse|/event|veranstaltung|kalender|/blog|podcast|forschung|research/|/person|mitarbeiter|/team|karriere|/jobs|stellen|alumni|login|datenschutz|impressum|barriere|leichte-sprache|gebaerden|bibliothek|/master|master-|international-office|incoming|outgoing|sport|mensa|instagram|facebook|linkedin|youtube|tel:|mailto|/en/|/eng/|sozial|pflege|theolog|design|architektur"
FILE = r"\.(pdf|docx?|xlsx?)$|/download|dumpfile|file=|/documents?/d/"
SKIP = r"\.(jpe?g|png|gif|svg|zip|mp4|ics|pptx?|docx?|xlsx?|css|js|xml|rss)$"


def score(text, url):
    s, p = f"{text} {unquote(url)}".lower(), 0
    p += 12 * bool(re.search(BOOK, s)) + 9 * bool(re.search(PLAN, s)) + 4 * bool(re.search(SPO, s))
    p += 5 * bool(re.search(SUBJECT, s)) + 4 * bool(re.search(r"bachelor|studieng(a|ä|ae)ng|studienangebot|degree|programm", s))
    p += 3 * bool(re.search(r"download|dokument|ordnung|formular|pr(ü|ue)fung|im-studium|studierende", s)) + 2 * bool(re.search(r"fakult|fachbereich|studium", s))
    return p - 9 * bool(re.search(BAD, s)) - urlsplit(url).path.count("/") * 0.4


def crawl(line, budget):
    name, short, state, city, *starts = line.split("|")
    r = subprocess.run([str(ROOT / "research"), "uni", "add", "--name", name, "--short", short, "--state", state, "--city", city, "--website", starts[0],
                        "--kind", "Hochschule für angewandte Wissenschaften"], capture_output=True, text=True, cwd=ROOT)
    m = re.search(r'"slug": "([^"]+)"', r.stdout)
    if not m:
        return f"FEHLER {name}: {(r.stdout + r.stderr)[-200:]}"
    out = OUT / f"{m[1]}.txt"
    if out.exists():
        return f"{m[1]}: schon vorhanden"
    site = lambda u: ".".join((urlsplit(u).hostname or "").split(".")[-2:])
    sites = {site(u) for u in starts}
    queue, seen, hits, n, errs, fails = [(-99, i, u) for i, u in enumerate(starts)], set(starts), {}, 0, "", 0
    while queue and n < budget and fails < 8:
        prio, _, url = heapq.heappop(queue)
        if -prio < 1:
            break
        n += 1
        try:
            with HostGate(urlsplit(url).netloc):
                _, ctype, body = _http(url)
            fails = 0
        except (FetchError, ValueError, OSError) as e:
            errs, fails = f"{url}: {e}", fails + 1
            continue
        if "html" not in ctype:
            continue
        sites.add(site(url))
        for ln in extract_links(body, url):
            u, t = ln["url"], ln["text"]
            if u in seen or len(u) > 500:
                continue
            seen.add(u)
            s, path = f"{t} {unquote(u)}", urlsplit(u).path.lower()
            isfile = bool(re.search(FILE, u, re.I))
            kind = next((k for k, rx in (("HANDBUCH", BOOK), ("PLAN", PLAN), ("ORDNUNG", SPO)) if re.search(rx, s, re.I)), None)
            if kind and (isfile or site(u) not in sites):
                hits[u] = (kind, re.sub(r"[|\s]+", " ", t), u, url)
            elif not isfile and site(u) in sites and not re.search(SKIP, path) and u.count("&") < 3:
                heapq.heappush(queue, (-score(t, u), len(seen), u))
    OUT.mkdir(exist_ok=True)
    out.write_text("\n".join("|".join(h) for h in sorted(hits.values())) + "\n", encoding="utf-8")
    c = [sum(h[0] == k for h in hits.values()) for k in ("HANDBUCH", "PLAN", "ORDNUNG")]
    return f"{m[1]}: {n} Seiten, Handbuch {c[0]}, Plan {c[1]}, Ordnung {c[2]}" + (f" | letzter Fehler {errs[:160]}" if errs and not c[0] else "")


if __name__ == "__main__":
    connect().close()
    lines = [x.strip() for x in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    budget = int(sys.argv[2]) if len(sys.argv) > 2 else 120
    with ThreadPoolExecutor(10) as ex:
        for msg in ex.map(lambda x: crawl(x, budget), lines):
            print(msg, flush=True)
