---
name: resume-research
description: Setzt eine unterbrochene Recherche am gespeicherten Stand fort. Nur starten, wenn der Nutzer es ausdrücklich anfordert.
argument-hint: "[Hochschule oder Bundesland]"
---

Setze die Recherche fort: **$ARGUMENTS** (leer = alle)

1. Bereich bestimmen: Bundesland → `--state`, Hochschule → `--uni`, leer → ohne Filter.
2. `./research task resume <Bereich>` gibt abgelaufene Aufgaben frei und zeigt den Stand. Aufgaben laufen nach 45 Minuten ab.
3. Steht noch etwas unter `still_running`: Laufen in dieser Sitzung keine Recherche-Agenten, den Nutzer fragen, ob eine andere Sitzung daran arbeitet. Falls nein: `./research task resume <Bereich> --force`.
4. Ist nichts unterbrochen oder offen, das sagen und aufhören.
5. Offene Aufgaben (`ready`) weiterführen wie in `.claude/skills/research-university/SKILL.md`, Schritte 2 bis 4; bei einem Bundesland mit den Paketgrenzen aus `.claude/skills/research-state/SKILL.md`. Den Agenten sagen, dass es eine Wiederaufnahme ist und Gespeichertes nicht wiederholt wird.
6. Aufgaben unter `failed` mit Grund auflisten. Nur bei behebbarer Ursache `task reopen`.
