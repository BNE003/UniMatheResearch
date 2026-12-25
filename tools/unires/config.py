import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# UNIRES_DATA erlaubt Tests auf einer getrennten Datenbank.
DATA = Path(os.environ.get("UNIRES_DATA", ROOT / "data"))
DB_PATH = DATA / "research.sqlite"
DOWNLOADS = DATA / "downloads"
TEXTS = DATA / "text"
LOCKS = DATA / "locks"
EXPORTS = ROOT / "exports"
TESSDATA = ROOT / "tessdata"
APP_TOPICS = ROOT / "config" / "app_topics.json"

os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(ROOT / ".playwright")
if TESSDATA.exists():
    os.environ["TESSDATA_PREFIX"] = str(TESSDATA)

# Bewusst generisch, ohne Kontaktdaten.
USER_AGENT = "Mozilla/5.0 (compatible; UniResearchBot/1.0)"
HOST_DELAY_S = 1.5
MAX_BYTES = 80 * 1024 * 1024

STATES = [
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg",
    "Hessen", "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen",
    "Rheinland-Pfalz", "Saarland", "Sachsen", "Sachsen-Anhalt",
    "Schleswig-Holstein", "Thüringen",
]


def ensure_dirs() -> None:
    for p in (DATA, DOWNLOADS, TEXTS, LOCKS):
        p.mkdir(parents=True, exist_ok=True)
