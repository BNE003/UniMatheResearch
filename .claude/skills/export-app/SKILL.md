---
name: export-app
description: Exportiert geprüfte Recherchedaten als JSON für die UniMathe-App (kompakt, offline nutzbar).
argument-hint: "[Hochschule oder Bundesland]"
---

Exportiere für die App: **$ARGUMENTS** (leer = alle)

1. `./research profiles` und `./research validate` für denselben Bereich. Bei Fehlern die betroffenen Hochschulen nennen und fragen, ob sie ausgelassen oder erst korrigiert werden sollen.
2. `./research export` (Ziel `export/unimathe/`): `index.json`, `topics.json`, `universities/<slug>.json` und `exam_dates.json`. Es zählen nur bestätigte Belege, bei Terminen nur geprüfte, kommende mit sicherem Modulbezug. `exam_dates.json` hat eine eigene `dataVersion` und lässt sich mit `./research export --only-dates` allein erneuern. Der Index enthält nur den exportierten Bereich, für die App am Ende ohne Filter exportieren.
3. Stichprobe: drei Werte einer Datei mit dem Dashboard oder `./research uni show` vergleichen. Es dürfen keine Aufgabentexte, E-Mails oder lokalen Pfade enthalten sein. Voraussetzungen müssen als `prerequisite` gekennzeichnet sein, kein Termin darf in der Vergangenheit liegen.
4. Bericht: Anzahl je Hochschule, Module ohne Profil (`without_profiles`), eingeschränkt geeignete Module (`quality.export`), Zahl und Version der Termine, Ablageort. Nichts in andere Projektordner kopieren, außer der Nutzer verlangt es.
