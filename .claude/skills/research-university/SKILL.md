---
name: research-university
description: Vollständige Recherche einer Hochschule (Module, Lehrende, Prüfungen) mit Subagenten, Speicherung und Qualitätsprüfung. Nur starten, wenn der Nutzer eine Recherche ausdrücklich anfordert.
argument-hint: "<Hochschule>"
---

Recherchiere vollständig: **$ARGUMENTS**

Du koordinierst, die Subagenten recherchieren. Der Aufruf dieses Skills ist die Zustimmung des Nutzers zu Subagenten. Lies selbst keine langen Dokumente. Höchstens 4 Agenten gleichzeitig, nie zwei an derselben Quelle.

1. **Vorbereiten.** `./research doctor`. Dann `./research uni list` prüfen.
   - Noch nicht vorhanden: offiziellen Namen, Ort und Website per WebSearch klären, dann `./research uni add --name "Offizieller Name" --alias "$ARGUMENTS" --state … --city … --website …`.
   - Passt der Name auf mehrere Hochschulen (z. B. Universität und TH am selben Ort), den Nutzer fragen.
   - `./research task plan --uni SLUG` und `./research task resume --uni SLUG`. Ist schon alles `done`, Stand nennen und fragen, was neu recherchiert werden soll (`task reopen`).
2. **Phasen abarbeiten**, bis `./research task next --uni SLUG` leer ist. Jede gemeldete Aufgabe dem dort genannten Agenten geben, gleichzeitig bereite Aufgaben parallel in einer Nachricht starten:
   `overview` → `documents` + `professors` → `materials` + `exams` → `review`
   Auftrag je Agent: Slug, Name, Website, Phase, Notiz früherer Versuche. Bei mehr als 8 Modulhandbüchern die URLs auf bis zu 3 document-analyzer aufteilen; nur der erste beansprucht und beendet die Phase, die anderen arbeiten ohne Phase und schließen nur ihre Quellen ab.
3. **Kontrollieren.** Nach jeder Phase `./research task status --uni SLUG`. Eine Aufgabe ist fertig, wenn sie dort `done` ist, nicht wenn der Agent es sagt. Endet ein Agent ohne Abschluss: `./research task resume --uni SLUG --phase PHASE --force` (ohne `--phase` würden auch noch laufende Agenten zurückgesetzt), dann neu starten.
4. **Nachbessern.** Bei Fehlern oder großen Lücken die Phase einmal wiederholen: `./research task reopen --uni SLUG --phase PHASE --scope "konkreter Auftrag"`, danach `review` erneut öffnen.
5. **Unabhängige Kontrolle.** Selbst mindestens 5 zufällige Belege und jede Klausurzuordnung gegen das Dokument prüfen. Offene Konflikte entscheiden oder begründet offen lassen (`type: conflict` mit `status: resolved` und `resolution`).
6. **Auswerten:** `./research profiles --uni SLUG`, `./research validate --uni SLUG`, `./research dates extract --uni SLUG`, `./research export`. `profiles` berechnet zugleich die fehlenden Lerninhalte neu und schreibt `reports/content_roadmap.md`, `.json` und `content_gaps.csv`. Neue Lücken ohne Vorschlag in `catalog/content_suggestions.txt` ergänzen, dann `./research gaps build`. Modulstatus setzen: `./research module CODE completed --uni SLUG` (`partial`, wenn nur das Handbuch vorliegt, `needs_review` bei offenen Konflikten).
7. **Abschluss:** `./research progress` und Bericht: Module, Lehrende mit Rollen, Klausuren, Klausurtermine, neue Inhaltslücken, bestätigte und verworfene Belege, Lücken mit Grund.
