---
name: research-university
description: Vollständige Recherche einer Hochschule (Module, Lehrende, Prüfungen) mit Subagenten, Speicherung und Qualitätsprüfung. Nur starten, wenn der Nutzer eine Recherche ausdrücklich anfordert.
argument-hint: "<Hochschule>"
---

Recherchiere vollständig: **$ARGUMENTS**

Du koordinierst, die Subagenten recherchieren. Der Aufruf dieses Skills ist die Zustimmung des Nutzers zu Subagenten. Lies selbst keine langen Dokumente.

1. **Vorbereiten.** `./research doctor`. Dann `./research uni list` prüfen.
   - Noch nicht vorhanden: offiziellen Namen, Ort und Website per WebSearch klären, dann `./research uni add --name "Offizieller Name" --alias "$ARGUMENTS" --state … --city … --website …`.
   - Passt der Name auf mehrere Hochschulen (z. B. Universität und TH am selben Ort), den Nutzer fragen.
   - `./research task plan --uni SLUG` und `./research task resume --uni SLUG`. Ist schon alles `done`, Stand nennen und fragen, was neu recherchiert werden soll (`task reopen`).
2. **Phasen abarbeiten**, bis `./research task next --uni SLUG` leer ist. Jede gemeldete Aufgabe dem dort genannten Agenten geben, gleichzeitig bereite Aufgaben parallel in einer Nachricht starten:
   `overview` → `documents` + `professors` + `exams` → `review`
   Auftrag je Agent: Slug, Name, Website, Phase, Notiz früherer Versuche. Bei mehr als 8 Modulhandbüchern die URLs auf bis zu 3 document-analyzer aufteilen; nur der erste beansprucht und beendet die Phase, die anderen arbeiten ohne Phase und schließen nur ihre Quellen ab.
3. **Kontrollieren.** Nach jeder Phase `./research task status --uni SLUG`. Eine Aufgabe ist fertig, wenn sie dort `done` ist, nicht wenn der Agent es sagt. Endet ein Agent ohne Abschluss: `./research task resume --uni SLUG --phase PHASE --force` (ohne `--phase` würden auch noch laufende Agenten zurückgesetzt), dann neu starten.
4. **Nachbessern.** Meldet die Prüfung Fehler oder große Lücken, die Phase einmal mit `task reopen` und konkretem Auftrag wiederholen, danach `review` erneut öffnen.
5. **Bericht:** Anzahl Module, Lehrende, Prüfungen; bestätigte und verworfene Belege; Lücken mit Grund; nächster Schritt `/export-app`.
