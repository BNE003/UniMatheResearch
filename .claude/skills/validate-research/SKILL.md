---
name: validate-research
description: Prüft gespeicherte Recherchedaten auf fehlende Belege, falsche Zitate, Widersprüche, Dubletten und veraltete Stände.
argument-hint: "[Hochschule oder Bundesland]"
---

Prüfe die Daten: **$ARGUMENTS** (leer = alle)

1. `./research validate` mit `--uni` oder `--state`. Exit-Code 2 bedeutet: Fehler gefunden.
2. `./research review auto` nimmt eindeutige offizielle Belege an. Stichprobe (`sample`) und Rest (`open`) selbst prüfen. Den Agenten `quality-reviewer` nur bei mehr als 50 offenen Belegen oder einem systematischen Fehler einsetzen. Bereits Bestätigtes nicht erneut prüfen.
3. Danach `validate` erneut ausführen.
4. Bei Klausurterminen: ungeprüfte und widersprüchliche mit Quelle nennen. Ein Abruf neuer Pläne gehört zu `/update-exam-dates`.
5. Bericht: zuerst Fehler, dann Warnungen nach Art gruppiert, je mit Vorschlag. Daten nicht eigenmächtig löschen oder überschreiben; Nachrecherche nur vorschlagen.
