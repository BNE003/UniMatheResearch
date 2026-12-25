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
| `/export-app [Hochschule oder Land]` | Geprüfte Daten nach `export/unimathe/` (JSON für die App) |

Neue oder geänderte Agenten in `.claude/agents/` gelten erst in einer neu gestarteten Sitzung.

Dashboard im Browser: `./research dashboard`, dann http://127.0.0.1:8765 öffnen. Dort lassen sich Themen, Belege, Dokumente und Klausuranalysen ansehen und Lernintensitäten korrigieren.

## Eigene Unterlagen einbringen

Vieles liegt nur in Moodle und ist für die Recherche unerreichbar. Eigene PDFs lassen sich übernehmen, das Original bleibt unverändert:

```bash
./research doc import ~/Downloads/probeklausur.pdf --uni hochschule-landshut --type probeklausur --title "Probeklausur Mathematik II SoSe 2025"
```

Danach in Claude Code: „Werte die importierte Probeklausur aus.“ Die Datei bleibt lokal, exportiert werden nur Themen und Häufigkeiten. Teilnehmer- und Notenlisten lehnt das Werkzeug ab.

## Ablauf

`overview` → `documents`, `professors` → `materials`, `exams` → `review` → Lernprofile → Export

- Jede Angabe braucht ein wörtliches Zitat. Steht es nicht im Originaldokument, wird nichts gespeichert.
- Ein eigener Agent prüft danach, ob das Zitat die Angabe wirklich belegt. Nur Bestätigtes fließt in Profile und Export.
- Wie Lernintensität und Vertrauenswürdigkeit entstehen, steht in [docs/METHODIK.md](docs/METHODIK.md).
- Der Stand liegt nach jedem Schritt in `database/research.sqlite`. Was als Nächstes ansteht, steht in `progress/NEXT_TASK.md`.

## Einrichtung auf einem neuen Rechner (macOS)

```bash
brew install tesseract
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.lock.txt
PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright" .venv/bin/playwright install chromium
mkdir -p tessdata && for l in deu eng osd; do curl -fsSL -o tessdata/$l.traineddata https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/$l.traineddata; done
./research doctor
```

Der Themenkatalog entsteht aus der App und `catalog/topics.txt`:

```bash
.venv/bin/python scripts/build_app_catalog.py
.venv/bin/python scripts/build_math_catalog.py
```

## Sicherung

Datenbank, Dokumente, Katalog, Berichte und Exporte liegen **nicht in Git**, weil das Repository öffentlich ist. Für eine Sicherung die Ordner `database/`, `documents/`, `catalog/`, `reports/`, `export/` und `progress/` kopieren, wenn keine Recherche läuft.
