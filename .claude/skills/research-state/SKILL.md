---
name: research-state
description: Recherchiert alle Hochschulen eines Bundeslands in Paketen, jederzeit unterbrechbar. Nur starten, wenn der Nutzer es ausdrücklich anfordert.
argument-hint: "<Bundesland>"
---

Recherchiere alle Hochschulen in: **$ARGUMENTS**

1. **Liste erstellen**, falls `./research state "LAND"` noch keine hat: amtliche Liste suchen (Wissenschaftsministerium des Landes oder Hochschulkompass der HRK) und mit einer zweiten Quelle abgleichen. Alle anlegen (`./research uni add … --state "LAND"`), dann festhalten: `./research state "LAND" --source URL --expected ANZAHL --note "Umfang, Abweichungen"`. Kunst- und Musikhochschulen, Verwaltungshochschulen und reine Theologie ohne Mathematik nicht anlegen, aber in der Notiz nennen.
2. **Umfang bestätigen lassen.** Vor dem Start Anzahl und Reihenfolge zeigen und nach der Freigabe fragen: alle, nur staatliche oder ein erstes Paket. Ein ganzes Land verbraucht sehr viel Kontingent. Bei Wiederaufnahme nicht erneut fragen.
3. `./research task plan --state "LAND"`, dann `./research task resume --state "LAND"`.
4. **In Paketen arbeiten:** 5 Hochschulen im Schnellmodus, höchstens 4 Agenten gleichzeitig. `./research task next --state "LAND" --limit 4` liefert die nächsten Aufgaben, begonnene Hochschulen zuerst. Je Aufgabe den genannten Agenten starten, Ablauf und Kontrolle wie in `.claude/skills/research-university/SKILL.md`, Schritte 2 bis 4. Prüfung, `validate` und `export` einmal je Paket.
5. Nach jedem Paket eine kurze Zwischenmeldung aus `./research stats`: fertig, offen, Klausuren, Zeit. Nach drei gleichartigen Fehlern anhalten und die Ursache klären.
6. **Abschluss:** `./research state "LAND"` (angelegt gegen erwartet), `./research validate --state "LAND"`, Tabelle je Hochschule, Lücken mit Grund.

Nach Abbruch oder Nutzungslimit geht es mit `/resume-research LAND` ohne Datenverlust weiter.
