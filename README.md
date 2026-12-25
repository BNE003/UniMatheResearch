# UniMatheResearch

Recherche zu Mathematik-Modulen, Lehrenden und Prüfungen an deutschen Hochschulen, mit Beleg für jede Angabe. Grundlage für die App UniMathe.

## Benutzung in Claude Code

Claude Code in diesem Ordner öffnen, dann:

| Befehl | Wirkung |
|---|---|
| `/research-university Hochschule Landshut` | Vollständige Recherche einer Hochschule |
| `/research-state Bayern` | Alle Hochschulen eines Landes, in Paketen von 3 (fragt vorher nach dem Umfang) |
| `/research-professor Name, Hochschule` | Eine Lehrperson |
| `/resume-research [Hochschule oder Land]` | Nach Abbruch oder Nutzungslimit weitermachen |
| `/validate-research [Hochschule oder Land]` | Belege, Widersprüche, Dubletten prüfen |
| `/export-app [Hochschule oder Land]` | Geprüfte Daten nach `exports/app/` (JSON und Excel) |

Neue oder geänderte Agenten in `.claude/agents/` gelten erst in einer neu gestarteten Sitzung.

## Ablauf

`overview` → `documents`, `professors`, `exams` (parallel) → `review` → Export

- Jede Angabe braucht ein wörtliches Zitat. Steht es nicht im Originaldokument, wird nichts gespeichert.
- Ein eigener Agent prüft danach, ob das Zitat die Angabe wirklich belegt. Nur Bestätigtes wird exportiert.
- Der Stand liegt nach jedem Schritt in `data/research.sqlite`. Abgebrochene Aufgaben werden nach 45 Minuten wieder frei, oder sofort mit `./research task resume --force`.

## Einrichtung auf einem neuen Rechner (macOS)

```bash
brew install tesseract
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.lock.txt
PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright" .venv/bin/playwright install chromium
mkdir -p tessdata && for l in deu eng osd; do curl -fsSL -o tessdata/$l.traineddata https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/$l.traineddata; done
./research doctor
```

`data/` und `exports/` liegen nicht in Git. Für eine Sicherung den Ordner `data/` kopieren, wenn keine Recherche läuft.
