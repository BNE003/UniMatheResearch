import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# UNIRES_DATA erlaubt Tests auf getrennten Daten.
BASE = Path(os.environ.get("UNIRES_DATA", ROOT))
DB_PATH = BASE / "database" / "research.sqlite"
LOCKS = BASE / "database" / ".locks"
DOCUMENTS = BASE / "documents"
DOWNLOADS = DOCUMENTS / "_cache"  # Webseiten und noch nicht einsortierte Dateien
TEXTS = DOCUMENTS / "_text"
PROGRESS = BASE / "progress"
EXPORTS = BASE / "export"
CATALOG = ROOT / "catalog"
TESSDATA = ROOT / "tessdata"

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
    for p in (DB_PATH.parent, DOWNLOADS, TEXTS, LOCKS, PROGRESS):
        p.mkdir(parents=True, exist_ok=True)
