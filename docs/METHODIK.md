# Methodik der Lernprofile (`intensity-1`)

Alle Werte berechnet `./research profiles` aus bestätigten Belegen (`tools/unires/profiles.py`). Gleiche Daten ergeben immer dasselbe Ergebnis. Die Lernintensität ist eine **Empfehlung**, keine Aussage über künftige Klausuren.

## Nachweisarten
| Art | Bedeutung |
|---|---|
| `module_handbook` | Thema steht ausdrücklich im Modulhandbuch |
| `indirect` | Kernbestandteil eines genannten Oberbegriffs (z. B. Substitution bei „Integralrechnung“), selbst nicht genannt |
| `lecture_material`, `exercise_sheet` | in Skript, Folien oder Übungsblatt dieses Moduls behandelt |
| `past_exam` | in einer tatsächlich geschriebenen Klausur |
| `practice_exam` | in einer Übungs- oder Probeklausur |
| `memory_protocol`, `student_material` | studentische Quelle, schwächer |
| `exam_info` | Klausurhinweis der Lehrperson |
| `prerequisite` | wird vorausgesetzt |
| `excluded` | ausdrücklich ausgeschlossen |
| `insufficient` | oft Teil des Oberbegriffs, hier aber nicht belegt; bleibt `null` und zeigt, was zu klären ist |
| `other_institution` | Material derselben Person von einer anderen Hochschule. Nur Hintergrund, zählt nie |

## Lernintensität
`0` ausgeschlossen, `1` Grundlagen, `2` Standard, `3` Intensiv, `null` unbekannt.

1. Nur `excluded` → 0. Widerspricht ein anderer Nachweis, wird normal gerechnet und der Status ist `conflicting`.
2. Nur `insufficient` → `null`. Nur `prerequisite` → 1.
3. **Nur Handbuch bekannt** → 2 für Themen des neuesten Stands, 1 für Themen älterer Stände. Eine 3 ist ohne Lehrmaterial oder Klausuren nicht möglich.
4. Sonst gewichteter Mittelwert der vorhandenen Bausteine (fehlende zählen nicht mit):

| Baustein | Gewicht | Wert 0 bis 1 |
|---|---|---|
| Handbuch (neuester Stand) | 0,25 | 1 ausdrücklich, 0,5 nur Oberbegriff |
| Vorlesungsmaterial | 0,25 | Umfang / 3 |
| Übungsblätter | 0,20 | Anteil der Blätter mit dem Thema / 25 %, höchstens 1 (ab 3 Blättern, sonst 0,6) |
| Tatsächliche Klausuren | 0,30 | mittlerer Punkteanteil / 12 %, höchstens 1; ohne Punkte Anteil der Klausuren × 0,8 |
| Übungsklausuren | 0,15 | wie Klausuren |

- **3** ab 0,6, wenn zwei Bausteine außer dem Handbuch mindestens 0,6 erreichen, oder einer, falls Klausuren mindestens 0,5 beitragen.
- **2** ab 0,25, sonst **1**. Steht ein Thema im Handbuch, fehlt aber im gefundenen Material, bleibt es 2: Fehlen ist kein Beweis für Wegfall.

Die Gewichte sind eine begründete Setzung, keine gemessene Größe: Klausuren zeigen am direktesten, was geprüft wird, Übungsklausuren nur, was geübt werden soll.

## Vertrauenswürdigkeit (getrennt von der Intensität)
`confidence = 1 − Π(1 − q)`, höchstens 0,98. Je unabhängiger Herkunft zählt der stärkste Nachweis. Mehrere Ausgaben desselben Modulhandbuchs gelten als **eine** Quelle. Es ist `q = Quellenqualität × Art × Aktualität`.
Qualität: offiziell oder Lehrperson 0,6; bestätigtes Lehrmaterial 0,5; Dritte und Protokolle 0,25; ungeprüft 0,15. Art: indirekt × 0,5, Voraussetzung × 0,4. Alter: bis 2 Jahre × 1, bis 5 Jahre × 0,8, älter × 0,6.

| Status | Bedingung |
|---|---|
| `confirmed` | mindestens zwei unabhängige offizielle Quellen (z. B. Handbuch und Übungsblatt) nennen das Thema ausdrücklich |
| `supported` | eine offizielle Quelle |
| `inferred` | nur indirekt oder als Voraussetzung |
| `uncertain` | nur schwache Quellen |
| `conflicting` | Quellen widersprechen sich |
| `unknown` | nicht ausreichend belegt |

## Profile
- `module_general`: alle Nachweise des Moduls.
- `lecturer_specific`: nur, wenn Lehr- oder Prüfungsmaterial nachweislich von dieser Person zu diesem Modul stammt. Ein Name im Handbuch oder Prüfungsplan genügt nicht.
- Rückfall in der App: Lehrperson → Modul → Studiengang → allgemeine UniMathe-Vorlage → manuelle Auswahl.

## Klausurstatistik
Tatsächliche Klausuren und Übungsklausuren werden nie zusammengezählt. Jede Angabe trägt ihre Stichprobengröße, unter 3 tatsächlichen Klausuren gilt sie als nicht belastbar (`reliable: false`). Punkte einer Teilaufgabe verteilen sich gleichmäßig auf ihre Hauptthemen.

## Reihenfolge und App-Inhalte
Die Lernreihenfolge folgt den Voraussetzungen im Themenkatalog. Diese stammen aus der Fachlogik, nicht aus dem Modul, und gelten **nicht** als Nachweis für Lehrstoff (`prerequisiteTopicIds`). Die Zuordnung zu UniMathe-Inhalten geschieht erst nach der Recherche und beeinflusst sie nicht.

App-Themen, die ein Unterthema nur in Übungen berühren, kommen höchstens einmal je Unterthema in den Lernplan, und nur, wenn es dafür kein eigenes Kapitel gibt.

## Rollen im Export
Jede Rolle trägt das letzte belegte Semester. `examiner`, `second_examiner`, `lecturer` und `tutor` (Praktikumsleitung) stammen aus Prüfungs- und Stundenplänen. `responsible` und `handbook_lecturer` stehen nur im Modulhandbuch: Wer dort als Dozent genannt ist, hat in diesem Semester nicht nachweislich gelesen.
