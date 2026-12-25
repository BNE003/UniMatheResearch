# Methodik (`intensity-2`)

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

## Vertrauen (getrennt von der Intensität)
Vier Stufen mit Begründung statt Prozentwerten, denn die Datenlage trägt keine genaue Zahl.

| Stufe | Bedingung |
|---|---|
| hoch | mindestens zwei unabhängige offizielle Quellen nennen das Thema ausdrücklich |
| mittel | eine offizielle Quelle nennt es ausdrücklich |
| niedrig | nur abgeleitet, nur schwache oder veraltete Quellen oder Widerspruch |
| nicht belegt | keine ausreichende Quelle |

## Unabhängige Quellen (`tools/unires/origins.py`)
Alle Ausgaben der Beschreibung eines Moduls stammen von derselben Stelle und sind **eine** Quelle, egal wie viele Semester vorliegen. Verglichen werden nur Ziele und Inhalte der konkreten Modulbeschreibung, nicht das ganze Handbuch: ab 97 von 100 Ähnlichkeit „unverändert“, ab 75 „überarbeitet“, sonst „neu“. Ältere Ausgaben zeigen so, ob ein Inhalt beständig ist. Beschreibungen verschiedener Module ab 90 zählen bei modulübergreifenden Auswertungen einmal, fast gleiche Dateien ab 95 ebenso. Texte unter 150 Zeichen werden nie zusammengefasst.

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
Die Lernreihenfolge folgt den Voraussetzungen im Themenkatalog. Diese stammen aus der Fachlogik, nicht aus dem Modul, und gelten **nicht** als Nachweis für Lehrstoff. `catalog/dependencies.json` enthält den Graphen für Unterthemen und App-Kapitel, getrennt nach zwingend (`required`) und hilfreich (`optional`). Fehlt einem Modulthema ab Intensität 2 eine Grundlage, auch über mehrere Stufen, kommt sie als kompakter Wiederholungsblock (`prerequisite`) davor in den Lernplan, ohne Lernintensität und als „mathematische Voraussetzung“ gekennzeichnet. Die Zuordnung zu UniMathe-Inhalten geschieht erst nach der Recherche und beeinflusst sie nicht.

App-Themen, die ein Unterthema nur in Übungen berühren, kommen höchstens einmal je Unterthema in den Lernplan, und nur, wenn es dafür kein eigenes Kapitel gibt.

## Rollen im Export
Jede Rolle trägt das letzte belegte Semester. `examiner`, `second_examiner`, `lecturer` und `tutor` (Praktikumsleitung) stammen aus Prüfungs- und Stundenplänen. `responsible` und `handbook_lecturer` stehen nur im Modulhandbuch: Wer dort als Dozent genannt ist, hat in diesem Semester nicht nachweislich gelesen.

## Prüfung
„Bestätigt“ heißt entweder von Hand geprüft oder automatisch angenommen (`review auto`, steht in `review_note`). Automatisch nur, wenn die Quelle auf der Domain der Hochschule liegt, das Zitat im Dokument steht und Zahl oder Themenbegriff im Zitat vorkommen. Klausuren, Klausurtermine mit Auffälligkeiten und Funde auf fremden Seiten werden immer gelesen. Dazu kommt eine Stichprobe von 8 %.

## Eignung für den App-Export
- **noch nicht geeignet:** kein Profil, kein ausdrücklich belegtes Thema oder ungeprüfte Belege.
- **eingeschränkt geeignet:** mehr abgeleitete als ausdrücklich belegte Themen, offener Widerspruch, oder UniMathe erklärt weniger als die Hälfte der belegten Themen.
- **geeignet:** sonst.

## Fehlende Lerninhalte (`tools/unires/gaps.py`)
**Abgleich.** Verglichen werden die wirklichen App-Inhalte, nicht Themennamen: erklärende Kapitel mit Schritten und Videos, Übungen nach Schwierigkeit, Karteikarten, Probeklausuraufgaben. Kapitel sind in `catalog/topics.txt` von Hand zugeordnet. Übungen und Karten haben in der App keine Themen-ID und werden über Fachbegriffe erkannt. 0 Treffer heißt deshalb „unklar, bitte prüfen“, nie „fehlt sicher“.

**Sicherheit.** „Bestätigt“: ausdrücklich belegtes Thema und sicher erkannte Lücke. „Vermutet“: belegtes Thema, Lücke nur automatisch erkannt. „Weitere Recherche notwendig“: in keinem Modul ausdrücklich belegt. Solche Themen bekommen keine Priorität.

**Priorität.** Eine Punkteregel zum Sortieren, begründete Setzung und keine Statistik:

| Kriterium | Punkte |
|---|---|
| Umfang: vollständig fehlend / teilweise oder ohne Vertiefung | 3 / 2 |
| Module mit eigener Beschreibung, die das Thema ausdrücklich nennen: 1 / 2 bis 3 / ab 4 | 1 / 2 / 3 |
| Hochschulen: 2 bis 3 / ab 4 | 1 / 2 |
| in tatsächlichen Klausuren belegt / dort im Mittel ab 10 % der Punkte | 1 / 2 |
| in einem Modul Schwerpunkt (Intensität 3) | 1 |
| zwingende Voraussetzung eines anderen belegten Themas | 1 |

Ab 7 sehr hoch, ab 5 hoch, ab 3 mittel, sonst niedrig. Ist die Erklärung vorhanden und fehlt nur Video, Übung oder Karte, höchstens mittel. Eine fehlende Vorstufe erbt die Priorität des Themas, das sie braucht, und steht davor. Bei Gleichstand kommt der kleinere Aufwand zuerst. Studierendenzahlen fließen nicht ein, es gibt keine verlässlichen Daten je Modul. Ohne ausgewertete Klausur steht „unbekannt“, nicht 0.

**Abdeckung.** „x von y“ zählt ausdrücklich belegte Themen je Modul, die ein Kapitel in UniMathe erklärt. Ein Thema zählt in jedem Modul, wortgleiche Module einmal. „Nach den ersten 10 Lücken“ nimmt an, dass die zehn obersten Inhaltslücken geschlossen sind. Zurückgestellte und nicht relevante Themen zählen dabei nicht.

## Klausurtermine (`tools/unires/exam_dates.py`)
1. Quelle sind Prüfungspläne der Hochschule. Gespeichert werden nur mathematische Prüfungen. Nichts wird abgeleitet oder hochgerechnet, Unbekanntes bleibt leer.
2. Automatisch bestätigt ist ein Termin nur, wenn Tabelle und Textebene des Plans dieselben Werte zeigen. Sonst wartet er auf Prüfung (`review list`, Präfix `d`).
3. Dieselbe Prüfung in mehreren Plänen ist ein Datensatz. Unterscheiden sich Zeit oder Ort, bleiben es zwei.
4. Der Modulbezug ist sicher, wenn die Modulnummer passt oder ein Studiengang des Plans das Modul führt. Reine Namensgleichheit bleibt „unsicher“ und wird nicht exportiert.
5. Der neuere Plan gewinnt, die alte Angabe steht im Änderungsverlauf (`verschoben` bei Datum oder Uhrzeit, sonst `geändert`). Nennen zwei gleich alte Quellen verschiedene Zeiten, ist der Termin `widersprüchlich`.
6. Fehlt eine Prüfung im neueren Plan, ist sie zu klären und nicht automatisch abgesagt.
7. „Vergangen“ ergibt sich beim Lesen aus dem Datum und wird nie gespeichert.
8. `exam_dates.json` enthält nur geprüfte, kommende Termine mit sicherem Modulbezug und abgesagte. `dataVersion` steigt nur, wenn sich der Inhalt ändert.
9. `index.json` nennt je Hochschule unter `logo` Dateien (`png`, `svg`), Lizenz, Urheber und Quelle. Bei `attributionRequired: true` muss die App Urheber und Lizenz nennen. Logos sind unabhängig davon als Marken geschützt: nur zur Kennzeichnung der Hochschule verwenden, nicht verändern und keine Partnerschaft andeuten.

## Auswertung ohne KI

`harvest` und `papers` lesen Dokumente mit festen Wortlisten (`config/handbook_terms.json`, `config/exam_terms.json`).

- **Handbuch:** Ein Modul zählt nur, wenn Titel und mindestens vier typische Felder zusammenstehen. Themen kommen nur aus dem Inhaltsabschnitt. Feste Wendungen mit anderer Bedeutung („Kernel Methods“) sind ausgenommen. Jedes Zitat wird vor dem Speichern im Dokument gesucht.
- **Gleiche Module:** Derselbe Name mit mindestens 70 % gleichen Themen gilt als ein Modul (50 % bei gleicher verantwortlicher Person), sonst entsteht ein eigenes Modul des Studiengangs.
- **Klausur:** Die Aufgabenpunkte müssen die Summe auf dem Deckblatt ergeben, sonst wird nichts gespeichert. Hauptthema ist das am häufigsten angesprochene. Gespeichert werden Themen, Punkte und Aufgabentyp in eigenen Worten, als Zitat nur der Fachbegriff.
- **Klausurtermin:** Der Modulbezug ist nur sicher, wenn neben dem Namen ein zweites Merkmal passt: Modulnummer, Studiengang oder Prüfer.
- **Grenze:** Die Listen erkennen Formulierungen, keinen Sinn. Deshalb wird je Paket eine Stichprobe von 5 bis 10 % gegen das Original gelesen. Erste Pakete (25.12.2026): 43 von 45 Themen und 16 von 16 Klausuraufgaben richtig.
