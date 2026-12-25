---
name: research-university
description: Recherchiert eine Hochschule (Module, Themen, Lehrende, Klausuren, Termine). Standard ist der Schnellmodus, "deep" nur auf Wunsch. Nur starten, wenn der Nutzer eine Recherche ausdrücklich anfordert.
argument-hint: "<Hochschule> [deep]"
---

Recherchiere: **$ARGUMENTS**

Der Aufruf ist die Zustimmung zu Subagenten. Du koordinierst knapp und liest keine langen Dokumente. Höchstens 4 Agenten, jeder mit eigenem Bereich. Zwischenmeldungen höchstens zwei Sätze.

1. **Vorbereiten.** `./research uni list`. Fehlt die Hochschule: `./research uni add --name … --alias … --state … --city … --website … --kind …`. Name mehrdeutig: nachfragen. Dann `./research task plan --uni SLUG` (Schnellmodus) oder mit `--mode deep`. Schon alles `done`: Stand nennen und fragen.
2. **Zuerst ohne Agenten:** eine Suche je Hochschule nach Handbüchern und Prüfungsplänen, dann `fetch`, `harvest`, `doc file`, `dates extract`. Eine Suche nach Klausuren, Sammlungen von Lehrenden mit `papers` auswerten. Reicht das, entfallen die Agenten.
   **Schnellmodus mit Agenten,** wenn Quellen schwer zu finden sind: `fast-researcher` (Phase `fast`), danach `exam-researcher` (Phase `exams`). Auftrag nur: Slug, Phase, Studiengänge, Besonderheiten. Nach jedem Agenten den gemeldeten Tokenverbrauch festhalten: `./research task usage --uni SLUG --phase fast --tokens N`.
   **Deep**, nur wenn ausdrücklich verlangt: zusätzlich `overview`, `documents`, `professors`, `materials`, `review` mit den Agenten aus `task next`.
3. **Prüfen, einmal:** `./research review auto --uni SLUG` nimmt eindeutige Belege aus offiziellen Quellen an. Die Einträge unter `sample` gegen das Dokument lesen, die unter `open` bestätigen oder verwerfen. Klausurfunde immer selbst ansehen: Hochschule, Lehrperson, Art. Zeigt die Stichprobe einen systematischen Fehler, alle Belege dieser Art prüfen, sonst nicht weiter kontrollieren.
4. **Auswerten:** `./research profiles --uni SLUG`, `./research validate --uni SLUG`. `profiles` schreibt auch Lücken und je Modul `reports/modules/…/exam_sources.md`. Modulstatus: `completed`, wenn Themen, Lehrende und Klausursuche erledigt sind, auch ohne Klausurfund; sonst `partial`.
5. **Abschluss:** `./research export`, `./research progress`, `./research stats`. Kurzer Bericht mit Modulen, Klausuren, Übungsblättern, Skripten, Lücken, Zeit und Tokens.

Klemmt etwas, Fehler vermerken und weiterarbeiten. Kein Umbau am Werkzeug während der Recherche.
