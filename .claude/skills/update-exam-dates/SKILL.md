---
name: update-exam-dates
description: Aktualisiert nur die Klausurtermine (alle Hochschulen, ein Bundesland, eine Hochschule oder ein Modul), ohne Handbücher neu auszuwerten. Nur starten, wenn der Nutzer es ausdrücklich anfordert.
argument-hint: "[Bundesland | Hochschule | Hochschule, Modul]"
---

Aktualisiere die Klausurtermine: **$ARGUMENTS** (leer = alle erfassten Hochschulen)

1. Bereich bestimmen: Bundesland → `--state "LAND"`, Hochschule → `--uni SLUG`, Modul → `--uni SLUG --module CODE`, leer → ohne Filter. Der Aufruf erlaubt nur den Abruf von Prüfungsplänen und ihren Übersichtsseiten, keine weitere Recherche.
2. **Lokal zuerst:** `./research dates extract <Bereich>` wertet gespeicherte Pläne aus, ohne Internet.
3. **Neu abrufen:** `./research dates refresh <Bereich>` holt bekannte Pläne des laufenden und kommender Semester und meldet neue Planlinks unter `new_links`.
4. Neue Links prüfen (richtige Hochschule, Fakultät mit Mathematik, laufendes oder kommendes Semester). Passende: `./research fetch URL --uni SLUG --type pruefungsplan`, einsortieren mit `./research doc file ID --uni SLUG --type pruefungsplan --semester "…" --title "…" --quality official_university --rights public_official`, dann `dates extract ID --uni SLUG` und `source done`. Übrige: `source skip ID --note "Grund"`.
5. Meldet `extract` „Keine Tabelle erkannt“, die mathematischen Zeilen selbst lesen (`./research text ID`) und als `exam_date` speichern (`./research schema --type exam_date`).
6. **Offenes klären:** `./research review list --uni SLUG --grep TERMIN`. Jede Zeile gegen das Original lesen, dann `review verified|rejected --ids d3`. Widersprüche offen lassen und nennen.
7. `./research validate <Bereich>`, dann `./research export --only-dates`. Das erneuert nur `export/unimathe/exam_dates.json` und erhöht dort `dataVersion`.
8. Bericht: neu, geändert, verschoben, abgesagt, widersprüchlich, nicht mehr aufgeführt, Module ohne Termin.

**Nie** einen Termin aus früheren Semestern ableiten oder schätzen. Unbekanntes bleibt leer. Steht eine Prüfung nicht mehr im Plan, ist sie „zu klären“, nicht „abgesagt“. Manuelle Korrekturen bleiben bestehen.
