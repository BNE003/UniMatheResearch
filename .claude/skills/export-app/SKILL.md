---
name: export-app
description: Exportiert geprüfte Recherchedaten als JSON für die UniMathe-App (kompakt, offline nutzbar).
argument-hint: "[Hochschule oder Bundesland]"
---

Exportiere für die App: **$ARGUMENTS** (leer = alle)

1. `./research profiles` und `./research validate` für denselben Bereich. Bei Fehlern die betroffenen Hochschulen nennen und fragen, ob sie ausgelassen oder erst korrigiert werden sollen.
2. `./research export` (Ziel `export/unimathe/`): `index.json`, `topics.json`, `universities/<slug>.json`. Es zählen nur bestätigte Belege. Der Index enthält nur den exportierten Bereich, für die App am Ende ohne Filter exportieren.
3. Stichprobe: drei Werte einer Datei mit dem Dashboard oder `./research uni show` vergleichen. Es dürfen keine Aufgabentexte, E-Mails oder lokalen Pfade enthalten sein.
4. Bericht: Anzahl je Hochschule, Module ohne Profil (`without_profiles`), Ablageort. Nichts in andere Projektordner kopieren, außer der Nutzer verlangt es.
