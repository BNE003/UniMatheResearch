"""Prüfungsplan der HTW Dresden: öffentliche Suchmaske je Studiengang abfragen und als Quelle ablegen.

  .venv/bin/python -I scripts/htwd.py 041 042 …   (Nummern stehen in der Auswahlliste der Seite)
Danach: ./research dates extract QUELLEN-ID
"""
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from lxml import html

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from unires import fetch as f  # noqa: E402
from unires.db import connect  # noqa: E402

PAGE = "https://www.htw-dresden.de/studium/im-studium/pruefungsangelegenheiten/pruefungsplan"
FIELD = "tx_htwddexams_exams[studyprogramme]"

con = connect()
uid = con.execute("SELECT id FROM universities WHERE slug='hochschule-fuer-technik-und-wirtschaft-dresden'").fetchone()[0]
web = requests.Session()
web.headers["User-Agent"] = f.config.USER_AGENT
doc = html.fromstring(web.get(PAGE, timeout=30).content)
form = next(x for x in doc.forms if FIELD in [i.name for i in x.inputs])
for nr in sys.argv[1:]:
    label = next((o.text_content().strip() for o in form.iter("option") if o.get("value") == nr), nr)
    data = {i.name: i.value for i in form.inputs if i.name and i.name != FIELD} | {FIELD: nr}
    body = web.post(urljoin(PAGE, form.get("action")), data=data, timeout=30)
    body.raise_for_status()
    f._http = lambda url, r=body: (r.status_code, "text/html", r.content)
    res = f.fetch(con, f"{PAGE}?studiengang={nr}", uid, "pruefungsplan", refresh=True)
    con.commit()
    print(nr, label, "Quelle", res["id"], "Mathe-Zeilen:", sum("athemat" in x or "tochast" in x for x in body.text.splitlines()))
    time.sleep(3)
