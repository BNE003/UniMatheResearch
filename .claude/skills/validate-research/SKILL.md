---
name: validate-research
description: Prüft gespeicherte Recherchedaten auf fehlende Belege, falsche Zitate, Widersprüche, Dubletten und veraltete Stände.
argument-hint: "[Hochschule oder Bundesland]"
---

Prüfe die Daten: **$ARGUMENTS** (leer = alle)

1. `./research validate` mit `--uni` oder `--state`. Exit-Code 2 bedeutet: Fehler gefunden.
2. Offene Belege (`counts.evidence.open` über 0) dem Agenten `quality-reviewer` geben, je Hochschule einen, höchstens 3 parallel. Phase nur nennen, wenn `review` laut `task status` noch aussteht, sonst ohne Phase.
3. Danach `validate` erneut ausführen.
4. Bei Klausurterminen: ungeprüfte und widersprüchliche mit Quelle nennen. Ein Abruf neuer Pläne gehört zu `/update-exam-dates`.
5. Bericht: zuerst Fehler, dann Warnungen nach Art gruppiert, je mit Vorschlag. Daten nicht eigenmächtig löschen oder überschreiben; Nachrecherche nur vorschlagen.
