---
name: export-app
description: Exportiert geprüfte Recherchedaten als JSON für die UniMathe-App und als Excel-Datei.
argument-hint: "[Hochschule oder Bundesland]"
---

Exportiere für die App: **$ARGUMENTS** (leer = alle)

1. `./research validate` für denselben Bereich. Bei Fehlern die betroffenen Hochschulen nennen und fragen, ob sie ausgelassen oder erst korrigiert werden sollen.
2. `./research export` mit `--uni` oder `--state`. Standardziel ist `exports/app/`:
   - `index.json`: Übersicht der Hochschulen
   - `universities/<slug>.json`: Module, Lehrende, Prüfungen mit Quellen
   - `recherche.xlsx`: Ansicht zum Durchsehen
   Exportiert werden nur vom quality-reviewer **bestätigte** Angaben. `--include-open` nur auf ausdrücklichen Wunsch, die Datei ist dann mit `includesUnverified: true` markiert.
   `index.json` und die Excel-Datei enthalten immer nur den exportierten Bereich. Für die App am Ende ohne Filter exportieren.
3. Stichprobe: eine erzeugte JSON-Datei öffnen und drei Werte mit `./research uni show` vergleichen.
4. Bericht: Anzahl je Hochschule, ausgelassene Hochschulen (`skipped_without_data`), Ablageort. Nichts in andere Projektordner (z. B. UniMatheExpo) kopieren, außer der Nutzer verlangt es.
