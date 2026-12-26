"""Gegenprobe ohne KI: Prüfungspläne ohne Ergebnis, in deren Volltext doch Mathematik neben einem Datum steht.

  .venv/bin/python -I scripts/planscan.py "WiSe 2026/27" [ab Quelle]
Ein Treffer ist nur ein Hinweis (andere Fächer, Anmeldefristen, schon über einen anderen Plan erfasst).
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires.db import connect, rows  # noqa: E402
from unires.extract import load_text  # noqa: E402

MATH = re.compile(r"mathemat|statisti[ks]|analysis\b|algebra|stochast|numerik|wahrscheinl", re.I)
kind, year = sys.argv[1].split()
y = int(year[:4]) + (kind == "WiSe")
months, names = ((1, 2, 3, 4), "Januar|Februar|März|April") if kind == "WiSe" else ((6, 7, 8, 9, 10), "Juni|Juli|August|September|Oktober")
num = "|".join(f"0?{m}" for m in months)
DATE = re.compile(rf"\b\d{{1,2}}\. ?(?:(?:{num})\. ?(?:20)?{y % 100}\b|(?:{names}) {y})|{y}-(?:{'|'.join(f'{m:02d}' for m in months)})-\d\d")
for s in rows(connect(), """SELECT s.id,u.short_name,s.url,d.text_path FROM sources s JOIN documents d ON d.id=s.document_id JOIN universities u ON u.id=s.university_id
        WHERE s.type='pruefungsplan' AND s.status IN ('skipped','fetched') AND s.id>=? AND NOT EXISTS (SELECT 1 FROM exam_date_sources x WHERE x.source_id=s.id) ORDER BY s.id""", (int((sys.argv[2:] or [0])[0]),)):
    lines = [re.sub(r"\s+", " ", x).strip() for p in load_text(s["text_path"]) for x in p["text"].splitlines() if x.strip()]
    hits = [f"{x[:100]} @ {m[0]}" for i, x in enumerate(lines) if MATH.search(x) and (m := DATE.search(" # ".join(lines[max(0, i - 1):i + 3])))]
    if hits:
        print(f"{s['id']} {s['short_name']} {s['url'][:110]} [{len(hits)}]", *hits[:4], sep="\n   ")
