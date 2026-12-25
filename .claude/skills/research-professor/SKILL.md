---
name: research-professor
description: Recherchiert eine einzelne Lehrperson im Fach Mathematik aus offiziellen Hochschulquellen. Nur starten, wenn der Nutzer es ausdrücklich anfordert.
argument-hint: "<Name>, <Hochschule>"
---

Recherchiere die Lehrperson: **$ARGUMENTS**

1. Hochschule bestimmen. Fehlt sie oder gibt es mehrere passende Personen, den Nutzer fragen. Nie raten, um wen es geht.
2. Hochschule bei Bedarf mit `./research uni add` anlegen. Kein `task plan`: Hier wird keine Vollrecherche gestartet.
3. Agent `professor-researcher` beauftragen, **ohne Phase**: nur diese Person, offizielle Profilseite, Lehrgebiete, Module und Prüfungen, in denen sie offiziell genannt ist. Nennen Dokumente Prüfungsangaben, parallel `exam-researcher` ohne Phase für genau diese Prüfungen.
4. `material-analyst` ohne Phase: Lehrmaterial dieser Person, Material früherer Hochschulen nur als Fundstelle, höchstens 2 Beispiele (`other_institution`).
5. Danach `quality-reviewer` ohne Phase nur für die neuen Belege.
6. `./research profiles --uni SLUG`, dann Bericht mit Quellenlinks. Nur dienstliche Angaben, keine Bewertungen oder privaten Informationen.
