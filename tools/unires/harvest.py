"""Wertet ein Modulhandbuch ohne KI aus: findet Mathematikmodule, liest Eckdaten und ordnet Inhalte dem Themenkatalog zu.
Jede Angabe trägt ein wörtliches Zitat. Was die Regeln nicht sicher erkennen, bleibt leer."""
import json
import re
import unicodedata
from functools import lru_cache

from . import config
from .db import now, rows, tx
from .textutil import person_key, title_key

NUMBERING = re.compile(r"^(?:modul(?:name|bezeichnung|titel)?\s*:?\s+)?(?:[A-Z]{0,3}\s?\d+(?:\.\d+)*\.?[:)]?\s+)?(?:\w{1,6}[-.]\w[\w.-]*\d[\w.-]*:?\s+)?", re.I)
TITLE = re.compile(
    r"^((wirtschafts|ingenieur|informatik|höhere|angewandte|applied|engineering|business)?[ -]?(mathemati(k|cs|sche (grundlagen|methoden)))|higher mathematics(?= [IV]+ [-–])|grundlagen (mathematik|algebra|analysis|der mathematik [A-Z])|mathematik als lösungspotenzial|matrix algebra and advanced calculus I+|probability and random processes|mathematische methoden [IV]+: [\w ]+|grundlagen der wirtschaftsmathematik( und statistik)?|(wirtschafts|ingenieur|wirtschaftsinformatik-)mathematik|höhere mathematik|angewandte mathematik|applied mathematics|"
    r"(logik und )?diskrete (mathematik|strukturen)|discrete (mathematics|structures)|(grundlagen der |einführung in die (?:gewöhnlichen |partiellen )?)?(differentialgleichungen|analysis|lineare algebra|stochastik|statistik|numerik|numerische mathematik)|"
    r"(einführung in die |introduction to )?(calculus|linear algebra|statistics|probability|stochastics|numerical (analysis|mathematics|methods))|numerische (methoden|verfahren|mathematik)|"
    r"wahrscheinlichkeits(rechnung|theorie)|(gewöhnliche |einführung in partielle )?differentialgleichungen|analytische geometrie und lineare algebra|funktionentheorie|funktionalanalysis|kommutative algebra|algebra$|geometrie|differentialgeometrie|(topologie|maßtheorie) und [\w ]*|vektoranalysis|optimierung|(induktive|deskriptive|angewandte|mathematische) statistik|statistische methoden)\b", re.I)
NOT_TITLE = re.compile(r"seminar|praktikum|mathematik-module|\(teil \d\)$|bis abitur|bearbeiten\b|project|projekt|thesis|\bmaster|vorkurs|brückenkurs|tutori|didakt|schwerpunkt|\.{4}|(\. ){4}|unterricht|kenntnisse|geschichte|wahlpflicht|modulgruppe|vertiefung|gymnasial|vermittel|eingeübt|empfohlen|\b(wird|werden|sind|ist|sollte\w*|o\. ä\.|und|sowie|der|die|in|für|mit|of|and|or|oder|bis|sowie)$|\b(wird|werden|sind|ist)\b|[;•,/]|[a-zäöü]{3}[.:]$", re.I)
LABELS = re.compile(r"\b(inhalte?|contents?|ects|leistungspunkte|credits?|cps?|literatur\w*|modulverantwortliche\S*|verantwortliche\S*|dozent\w*|lehrende\S*|lernziele|lernergebnisse?|qualif\w*ziele?|ziele|"
                    r"prüfung\w*|voraussetzung\w*|sws|lehrform\w*|lehrsprache|workload|arbeitsaufwand|turnus|learning outcomes?)\b", re.I)
CONTENT = re.compile(r"^\s*(?:\d\s+|\d\.\d\s+(?=Lerninhalte))?(studieninhalte(?=:)|(?:lehr|modul|lern)?inhalte?(?: des (?:teil)?moduls)?|(?:module |course )?contents?|inhalte? */ *contents?)\b(?: \([^)]*\))?\s*:?\s*(.*)$", re.I)
STOP = re.compile(r"^\s*(?:\d\s+(?:\d\.\d\s+)?)?(\[letzte änderung|modulkurzinf|literatur|empfohlene|lernziel|lernergebnis|lernform|qualif|ziele?\b|kompetenz|angestrebte|medien|voraussetz|vorkenntn|lehr(form|methode|- ?und|veranst|spra)|prüfung|studien|zuordn|angebot|workload|arbeitsauf|verwend|"
                  r"modulverant|modulhandb|modulkat|dozent|sprache|turnus|form (der|und)|art der|benotung|bemerk|sonstig|hinweis|unterrichtsspr|learning|objective|literature|recommended|examin|assessment|prerequisite|teaching|media|leistungsn|"
                  r"zugeordnete|kontaktzeit|stand:|ects|bezug zur|bonus|teilnahme|name des)", re.I)
PERSON = re.compile(r"((?:(?:apl\. |Hon\.-|Jun\.-)?Prof\.|PD|Dr\.|Dipl\.-\S+)(?:[ -]*(?:Dr|rer|nat|habil|Ing|phil|h|c|sc|math|pol|oec|techn)\.(?:-Ing\.)?|\s*\(?[A-Z]{2,4}\)?(?=\s+[A-Z]))*)\s+((?:[A-ZÄÖÜ][\w'-]+|[A-Z]\.|von|van|der|de|zu)(?:[ ](?:[A-ZÄÖÜ][\w'-]+|[A-Z]\.|von|van|der|de|zu))+)")


FIRST_NAMES = set("Jiri Erika Elke Miriam Jürgen Matthias Ada Terezia Giuseppe Tino Nadja Carolin Tijana Götz Felix Jana Nina Lena Laura Anja Silke Heiko Holger Jens Torsten Marc Mark Mathias Dirk Detlef Egbert Gerd Gero Henning Herbert Hermann Hubert Ina Ingrid Iris Jan Jakob Joachim Kerstin Kirsten Konrad Kristina Leonhard Ludwig Marcel Marina Mario Marion Martina Melanie Nadine Olaf Patrizia Pascal Regina Renate Richard Roman Siegfried Sonja Tanja Theo Till Timo Tatjana Veronika Viktor Wilhelm Winfried Wolfram Alexander Andrea Andreas Angelika Anna Armin Barbara Benjamin Bernd Bernhard Birgit Brigitte Christian Christina Christoph Claudia Clemens Daniel David Dieter Dirk Elisabeth Eva Fabian Felix Florian Frank "
                  "Franz Fritz Gabriele Georg Gerhard Gerold Günter Hans Harald Heike Helmut Holger Ingo Jan Joachim Jochen Johannes Jonas Jörg Josef Julia Jürgen Kai Karl Karsten Katharina Klaus Lars Lukas Manfred Marco Marcus Maria Markus "
                  "Martin Matthias Max Maximilian Michael Moritz Nicole Niklas Nils Norbert Oliver Otto Patrick Paul Peter Petra Philipp Rainer Ralf Reinhard Robert Roland Rolf Rudolf Sabine Sandra Sebastian Simon Stefan Stefanie Steffen "
                  "Stephan Susanne Sven Thomas Thorsten Tim Tobias Tomas Ulrich Ulrike Ursula Uwe Volker Walter Werner Wolfgang Yvonne".split())
SEVERAL = re.compile(r"mehrdimensional|skalarfeld|vektorfeld|mehrerer (reeller )?(variable|veränderlich)|several variables", re.I)
SINGLE = re.compile(r"eindimensional|einer (reellen )?(variable|veränderlich)|kurvendiskussion|folgen|potenz-|potenzreihe|power series|unbestimmte", re.I)
LIFT = {"optimization_1d": "multivariable_extrema", "taylor_polynomials": "multivariable_taylor", "definite_integral": "double_triple_integrals", "derivative_rules": "partial_derivative",
        "derivative_definition": None, "antiderivatives": None, "fundamental_theorem_calculus": None, "curve_sketching": None, "taylor_series": None, "mean_value_theorem": None}


@lru_cache(maxsize=1)
def vocabulary():
    """Muster -> (ausdrücklich, Bestandteile, Quelle). Erst eigene Handbuchbegriffe, dann die Synonyme des Katalogs."""
    own = [(re.compile(p, re.I), tuple(a), tuple(b)) for p, a, b in json.loads((config.ROOT / "config" / "handbook_terms.json").read_text(encoding="utf-8"))["terms"]]
    syn = json.loads((config.CATALOG / "synonyms.json").read_text(encoding="utf-8"))["synonyms"]
    return own + [(re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", re.I), tuple(v), ()) for k, v in syn.items() if len(k) >= 8 and len(v) == 1]


@lru_cache(maxsize=1)
def _ignore():
    return re.compile("|".join(json.loads((config.ROOT / "config" / "handbook_terms.json").read_text(encoding="utf-8"))["ignore"]), re.I)


class _Titled(str):
    """Vereinheitlichte Titelzeile, `raw` ist der Wortlaut im Dokument für das Zitat."""
    raw = ""


def _titled(name: str, raw: str) -> _Titled:
    out = _Titled(f"Titel des Moduls: {re.sub(r' \([A-Z]{2,4}[0-9][.][A-Z]\)$', '', name.strip())}")
    out.raw = raw
    return out


def _dhbw(lines):
    """„      Mathematik (T4MB1005)“ über dem Block FORMALE ANGABEN; die Überschrift des Inhalts wiederholt sich auf jeder Seite."""
    out, inside = [], False
    for page, ln in lines:
        if m := re.match(r"\s{20,}(\S.{2,90}?) \(([A-Z]\d[A-Z]+_?\d+)\)$", ln):
            ln, inside = _titled(m[1], ln), False
        elif ln.strip() == "LERNEINHEITEN UND INHALTE":
            if inside:
                continue
            ln, inside = "Inhalte", True
        elif re.match(r"LEHR- UND LERNEINHEITEN\s|Stand vom \d\d\.\d\d\.\d{4}\s", ln):
            continue
        elif ln.strip() == "BESONDERHEITEN":
            ln = "Bemerkungen"
        out.append((page, ln))
    return out


def _marked(lines):
    """Titel, die nur an ihrer Umgebung erkennbar sind: Neubrandenburg, AKAD, FH Potsdam, HSBA, NBS, Nürtingen-Geislingen."""
    out = list(lines)
    near = lambda i, text, n=3: any(text in ln for _, ln in lines[i + 1:i + 1 + n])
    for i, (page, ln) in enumerate(lines):
        if (m := re.match(r"\s*[A-Z]{2,4}\.\d\d\.\d{3}\s{5,}(\S.*)$", ln)) and near(i, "Modultitel (englisch)"):
            out[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*(?:\d-\d\s+)?[A-Z]{3}\d{2,3}\s{8,}(\S.*)$", ln)) and near(i, "Kompetenzzuordnung"):
            out[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"(?:PM \d+\.\d+|\s{20,}PM \d+\.\d+) (\S.*)$", ln)) and i and "Name des Moduls" in lines[i - 1][1] or (m := re.match(r"[A-Z]{3} [IVX]+\.\d+ (\S.*)$", ln)) and near(i, "Modulcode"):
            out[i] = (page, _titled(m[1], ln))
        elif i and lines[i - 1][1].startswith("Modulbeschreibung/ Module description"):
            out[i] = (page, _titled(re.split(r"/ ", ln)[0], ln))
        elif (m := re.match(r"Modulbezeichnung\s{3,}(\S.*)$", ln)) and near(i, "Englische", 2):  # FH Westküste
            out[i] = (page, _titled(m[1], ln))
        elif i and lines[i - 1][1].lstrip().startswith("Code:") and "Modulbezeichnung (deutsch" in lines[i - 1][1] and (m := re.match(r"\s*[A-Z]-\S+\s{3,}(\S.*?)(?: ?/ |\s{3,}|$)", ln)):  # DHGE
            out[i] = (page, _titled(m[1], ln))
        elif i and (m := re.match(r"\s*B(?:A|Sc|Eng)-\w+-\w+-\d+: (\S.*)$", ln)) and any(m[0].strip() == x.strip() or x.strip().startswith(m[0].strip()) for _, x in lines[max(0, i - 2):i]) or i and m and near(i, "Vollzeit", 2):  # FH des Mittelstands: Titel steht doppelt
            out[i] = (page, _titled(f"{m[1]} {lines[i + 1][1].strip()}" if re.search(r" (und|für)$", m[1]) else m[1], ln))
        elif (m := re.fullmatch(r"\s{14,}(?:\d{4}\s+)?(?:Modul )?\d{3,4}(?: -)? (Mathemat|Wirtschaftsmathemat|Statist)(i?)(k.*)", ln)) and near(i, "Modulverantwortung"):  # HAWK: „ti“ geht beim Auslesen teils verloren
            out[i] = (page, _titled(f"{m[1]}i{m[3]}", ln))
        elif i and re.fullmatch(r"Modulname", lines[i - 1][1].strip()) and near(i, "Zusammenfassung", 2):  # Duale Hochschule Sachsen, Leipzig
            out[i] = (page, _titled(ln, ln))
        elif i and lines[i - 1][1].strip() == "Modulname Modulcode" and (m := re.match(r"(\S.*?) [A-Z]{2} \d-\d+$", ln)):  # HAWK, aus Bilddaten gelesen
            out[i] = (page, _titled(m[1], ln))
        elif i and re.match(r"Modulverantwortliche/r Fakult[aä]t$", lines[i - 1][1]):  # dieselbe Tabelle: Name und Fakultät stehen in einer Zeile
            out[i - 1], out[i] = (page, "Modulverantwortliche/r"), (page, re.sub(r" (Bauen und Erhalten|Ingenieurwissenschaften.*)$", "", ln))
        elif i > 1 and re.match(r"\s*Kenn-\s+Workload\s+Credit", ln) and re.match(r"\s*nummer\s", lines[i + 1][1]) and re.match(r"\s{0,20}\S", lines[i - 2][1]):  # Rheinische Hochschule Köln: deutscher, darunter englischer Titel
            out[i - 2] = (lines[i - 2][0], _titled(lines[i - 2][1], lines[i - 2][1]))
        elif (m := re.match(r"\s*Modulcode: ([A-Z][\w-]+)", ln)) and i > 1 and any(m[1] in x for _, x in lines[max(0, i - 4):i]) and re.match(r"\s{15,}\S", lines[i - 1][1]):  # IU: Titel über „Modulcode:“, der Stoff steht beim ersten Kurs unter „Kursinhalt“
            out[i - 1] = (lines[i - 1][0], _titled(lines[i - 1][1], lines[i - 1][1]))
            own = next((k for k in range(i + 1, min(i + 125, len(lines))) if re.match(r"\s*Kursinhalt", lines[k][1])), None)
            if own:
                out[own] = (lines[own][0], "Inhalte")
                for k in range(i, own):
                    if re.match(r"\s*(Lehrinhalt des Moduls|Module Contents)", lines[k][1], re.I):
                        out[k] = (lines[k][0], "Überblick")
        elif re.match(r"\s*Modulcode\s{3,}Modultyp", ln, re.I):  # Duale Hochschule Sachsen: Titel, Absatz, dann „Modulcode“
            top = next((k for k in range(i - 1, max(0, i - 25), -1) if lines[k - 1][0] != page or re.match(r"\s{40,}|Studiengang ", lines[k - 1][1])), None)
            if top and 4 < len(lines[top][1].strip()) < 90 and not lines[top][1].startswith(" "):
                name = lines[top][1].strip()
                out[top] = (page, _titled(re.sub(r"\b(Für|Und|Der|Des|In)\b", lambda x: x[0].lower(), name.title()) if name.isupper() else name, name))
                if name.isupper() and (k := next((k for k in range(i, min(i + 30, len(lines) - 1)) if re.fullmatch(r"[A-ZÄÖÜ ,\-]{8,}", lines[k][1]) and lines[k][1][0] != " "), None)):
                    out[k] = (lines[k][0], "Inhalte " + lines[k][1])
        elif re.match(r"\s*Nr\.?(\s|$)", ln) and (i and "Workload" in ln + lines[i + 1][1]):  # Hochschule Bielefeld, Campus Minden und Wirtschaft
            k = i - 1
            while k > max(0, i - 5) and re.match(r"\s*((Credit\s+)?Studien ?-|ECTS\s+Studien)|\s{70,}\S", lines[k][1]):
                k -= 1
            name = re.sub(r" \d+ [A-Z]+/[A-Z] \d+$", "", _squash(re.split(r"\s{12,}(?=\S*[A-Z/])", lines[k][1].strip())[0]))
            if 4 < len(name) < 80 and not re.search(r"[.:]$|modulid", name, re.I):
                out[k] = (lines[k][0], _titled(name.capitalize() if name.isupper() else name, lines[k][1]))
        elif re.match(r"Inhalte der Lehrveranstaltung\b", ln):
            out[i] = (page, "Inhalte")
        elif (m := re.match(r"\s*[A-Z]{1,3}-[A-Z]{1,2}\d{1,2}: (\S.*?)(?:\s{5,}.*)?$", ln)) and near(i, "Modulverantwortung"):
            more = [x.strip() for _, x in lines[i + 1:i + 3] if re.match(r"\s{0,8}[A-Za-zÄÖÜäöü]", x) and "Modulverantwortung" not in x] if re.search(r"(und|-|,)$", m[1]) else []
            out[i] = (page, _titled(" ".join([m[1], *(re.split(r"\s{5,}", x)[0] for x in more)]), ln))
            top = next((k for k in range(i, min(i + 25, len(lines))) if re.match(r"\s*in Stunden\)", lines[k][1])), None)  # „Inhalte“ steht mittig neben dem Text
            if top and (k := next((k for k in range(top + 1, min(top + 40, len(lines))) if re.match(r"\s*Inhalte\b", lines[k][1])), None)):
                out[top], out[k] = (lines[top][0], "Inhalte"), (lines[k][0], re.sub(r"^\s*Inhalte", "", lines[k][1]))
                if end := next((x for x in range(k + 1, min(k + 40, len(lines))) if re.match(r"\s{20,}Die Studierenden", lines[x][1])), None):
                    out[end] = (lines[end][0], f"Lernziele {lines[end][1].strip()}")
    return out


def _lines(text_path):
    from .extract import load_text
    lines = [(p["page"], ln.replace("\xa0", " ").rstrip()) for p in load_text(text_path) for ln in p["text"].splitlines() if ln.strip()]
    if any(re.match(r"MODULNUMMER\s+VERORTUNG IM STUDIENVERLAUF", ln) for _, ln in lines[:200]):  # Duale Hochschule Baden-Württemberg
        lines = _dhbw(lines)
    lines = _marked(lines)
    for i, (page, ln) in enumerate(lines[:-1]):  # Beschriftung allein in der Zeile, Titel darunter (Köln)
        if re.fullmatch(r"\s*Titel des Moduls\s*", ln):
            lines[i] = (page, f"Titel des Moduls: {lines[i + 1][1].strip()}")
        elif m := re.match(r"\s*Modul [A-Z\d]+[.-][\w.-]*\d[\w.-]*: (\S.*)", ln):  # „Modul B.Mat.0801: X“ (Göttingen, Bremen)
            lines[i] = (page, _titled(m[1], ln))
        elif re.match(r"\s*Modulnummer:\s{2,}Modultitel:", ln) and len(c := re.split(r"\s{3,}", lines[i + 1][1].strip())) > 1:  # Titel in der zweiten Spalte darunter (Tübingen)
            lines[i] = (page, _titled(c[1], lines[i + 1][1]))
        elif (m := re.match(r"[BM]-[A-Za-z\d]+\s{2,}([A-ZÄÖÜ][^(]+?)\s*(?:\(.*)?$", ln)) and any(re.match(r"CP: ", x) for _, x in lines[i + 1:i + 4]):  # „B-LinADI   X (English)“ (Frankfurt)
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modulname\s{2,}(\S.*)", ln)) and i and re.match(r"\s*Nummer/Code", lines[i - 1][1]):  # Kassel
            lines[i] = (page, _titled(m[1], ln))
        elif re.match(r"\s*Studiensem\.\s+Regelst\.sem\.", lines[i + 1][1]):  # Titel links, Kürzel rechts (Saarland)
            lines[i] = (page, _titled(re.split(r"\s{4,}", ln.strip())[0], ln))
        elif (m := re.match(r"[A-Z]{3,5}\d{3} – (\S.*)", ln)) and lines[i + 1][1].strip() == "Modulbeschreibung:":  # Karlsruhe
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Titel\s{3,}(\S.*?)\s*/?$", ln)) and i and re.match(r"\s*Modulnummer\s", lines[i - 1][1]):  # Berliner Hochschule für Technik
            lines[i] = (page, _titled(re.sub(r"^(Mathematik I+) \(.*", r"\1", m[1]), ln))
        elif re.fullmatch(r"\s*1?\s*Modulname", ln) and re.match(r"\s*1\.1\s+Modulkürzel", lines[min(i + 2, len(lines) - 1)][1]):  # Darmstadt
            lines[i] = (page, _titled(lines[i + 1][1], lines[i + 1][1]))
    for i, (page, ln) in enumerate(lines[:-1]):
        if re.match(r"\s*1\s+(1\.1\s+)?Modulbezeichnung\b(?!:)", ln):  # Titel in der Zeile darunter, rechts die Kennnummer (Münster)
            lines[i + 1] = (lines[i + 1][0], _titled(re.split(r"\s{3,}|\s+/\s+", lines[i + 1][1].strip())[0], lines[i + 1][1]))
        elif (m := re.fullmatch(r"\s*(\S.*?) \([A-Z]{2,4}\d?\)\s*", ln)) and re.fullmatch(r"\d\. Semester", lines[i + 1][1].strip()):  # eine Webseite je Modul (Mannheim)
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul [A-Z]{2,4}-\d{3} (?:/ )?(\S.*)", ln)) and re.match(r"\s*Untertitel\s", lines[i + 1][1]):  # Hannover: „Mathematik 1“ steht teils nur im Untertitel
            sub = re.sub(r"^\s*Untertitel\s+", "", lines[i + 1][1]).strip()
            use = not TITLE.search(m[1]) or re.fullmatch(r"Mathematik \d", sub)
            lines[i] = (page, _titled(sub, lines[i + 1][1]) if use and TITLE.search(sub) else _titled(m[1], ln))
        elif i + 2 < len(lines) and lines[i + 2][1].strip() == "Allgemeine Informationen zum Modul" and ln.strip().isupper():  # Osnabrück: Titel in Großbuchstaben, englischer Titel darunter
            small = " ".join(w.replace("/", " und ") if "/" in w else w if re.fullmatch(r"[IVX\d]+|TI|MI|KI|BWL", w) else w.lower() if w in ("FÜR", "UND", "DER", "DIE", "IN", "MIT", "ZUR") else "-".join(x.capitalize() for x in w.split("-")) for w in ln.split())
            lines[i], lines[i + 1] = (page, _titled(small, ln)), (lines[i + 1][0], "")
        elif (m := re.match(r"\s*Modul\s{10,}(\S.*)", ln)) and any(re.match(r"\s*Modulnummer\s", x) for _, x in lines[i + 1:i + 5]):  # HTW Dresden
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.fullmatch(r"\s*[A-Z]{2,4}-(?:B )?\d\d: (\S.*?)\s*", ln)) and any(re.match(r"\s*(Empfohlene|Vorkenntnisse|Lehrform)\b", x) for _, x in lines[i + 1:i + 4]):  # Offenburg
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul\s+([A-ZÄÖÜ][^/]+?) / [A-Z]", ln)) and i + 1 < len(lines) and re.match(r"\s*Modul-Koordination\s", lines[i + 1][1]):  # Konstanz: „Mathematik I / Mathematics I“
            lines[i] = (page, _titled(m[1], ln))
            row = next((k for k in range(i + 5, min(i + 90, len(lines))) if re.match(rf"\s*{re.escape(m[1])} /", lines[k][1])), None)
            if row:  # der Tabellenkopf „Lehrinhalt“ steht rechts außen und oft auf der Seite davor
                lines[row] = (lines[row][0], "Inhalt")
        elif re.fullmatch(r"\s*Modulname\s{5,}Nummer", ln):  # Jade: Titel über mehrere Zeilen, rechts die Nummer
            part = []
            for _, x in lines[i + 1:i + 5]:
                if re.match(r"\s*(\(|Modulverantwort)", x):
                    break
                part.append(re.sub(r"\s{5,}\d+$|^\s{30,}\d+$", "", x).strip())
            if name := " ".join(x for x in part if x):
                k = next(k for k in range(i + 1, i + 5) if lines[k][1].strip() and re.sub(r"\s{5,}\d+$|^\s{30,}\d+$", "", lines[k][1]).strip())
                lines[k] = (page, _titled(name.split(",")[0], lines[k][1]))
        elif (m := re.match(r"\s*Modulbezeichnung:? (\S.*)", ln)) and i and lines[i - 1][1].strip() == m[1].strip():  # htw saar: Überschrift, darunter „Modulbezeichnung: X“
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"Modulbezeichnung\s{3,}(\S.*)", ln)) and re.match(r"Modulnummer\s{3,}\d", lines[i + 1][1]):  # TH OWL
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modultitel:\s{10,}(\S.*?)\s{5,}Sem:", ln)):  # Reutlingen
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.fullmatch(r"\s*(?:Modul|Veranstaltung) [A-Z]+\d*(?:\.\d+)? \d{6} (\S.*)", ln)):  # Heilbronn: Modul mit Veranstaltungen, der Stoff steht bei der Veranstaltung
            lines[i] = (page, _titled(m[1] if ln.lstrip().startswith("V") else "Modulrahmen", ln))
        elif (m := re.match(r"\s*\d+(?:\.\d+)+\.\s+(\S.*)", ln)) and re.match(r"\s*Modulkürzel\s", lines[i + 1][1]):  # Ulm
            k = next((k for k in range(i + 2, min(i + 9, len(lines) - 1)) if re.fullmatch(r"\s*Modultitel:?\s*", lines[k][1])), None)  # in der Überschrift fehlen teils Buchstaben („Stochastk“)
            lines[i] = (page, _titled(lines[k + 1][1], lines[k + 1][1]) if k else _titled(re.split(r", (?=[A-Z][a-z]+ (?:for|of|in)\b)", m[1])[0], ln))
        elif (m := re.fullmatch(r"\s{20,}(\S.*?)\s*", ln)) and re.match(r"\s*Prüfungsnummer\s+Workload\s+Credits", lines[i + 1][1]):  # FH Südwestfalen
            lines[i] = (page, _titled(re.sub(r"^(Mathematik \d) / (\w+)$", r"\1 (\2)", m[1]), ln))
        elif i + 2 < len(lines) and re.fullmatch(r"\s{20,}\d{5}", lines[i + 1][1]) and re.match(r"\s*Modulnummer\s", lines[i + 2][1]):  # Aalen
            lines[i] = (page, _titled(ln, ln))
        elif (m := re.match(r"\s*\d{4} ([A-Z]\S.*)", ln)) and re.match(r"\s*Modulname:\s", lines[i + 1][1]):  # Mittweida: „1607 Mathematik 2 - Schwerpunkt Analysis“
            lines[i] = (page, _titled(re.sub(r" - (Schwerpunkt|Stochastik).*$", "", m[1]), ln))
        elif (m := re.match(r"PTI\d{5} – (?:Mathematik ?/ ?)?(\S.*)", ln)) and lines[i + 1][1].strip() == "PDF erstellen":  # Zwickau, eine Seite je Modul
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*\d+\.\d+\s+[A-Z]{3}_[\d_]+_(\S.*)", ln)) and re.match(r"\s*1\.\s+Modulverantwortliche", lines[i + 1][1]):  # Anhalt, Maschinenbau
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modulbezeichnung\s{10,}(\S.*)", ln)) and i and re.match(r"\s*Modul-Nr\./Code\s", lines[i - 1][1]):  # Jena, Betriebswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*BA\d\d (\S.*)", ln)) and re.match(r"\s*(Wahlp|P)flichtmodul", lines[i + 1][1]):  # Anhalt, Verfahrenstechnik
            lines[i] = (page, _titled(m[1], ln))
        elif i + 2 < len(lines) and (m := re.match(r"[A-Z]{2}\d{4}\s{2,}(\S.*)", ln)) and re.match(r"\s*Modulcode FB:", lines[i + 2][1]):  # Fulda, Titel über zwei Zeilen
            lines[i], lines[i + 1] = (page, _titled(f"{m[1]} {lines[i + 1][1].strip()}", ln)), (lines[i + 1][0], "")
        elif (m := re.match(r"\s*Modulbezeichnung\s{10,}(\S.*)", ln)) and any(re.match(r"\s*Modulkürzel", x) for _, x in lines[i + 1:i + 3]) and any(re.match(r"\s*Modulverantwortlicher\s", x) for _, x in lines[i + 1:i + 5]):  # Hamm-Lippstadt
            lines[i] = (page, _titled(m[1], ln))
            if k := next((k for k in range(i + 5, min(i + 60, len(lines))) if re.match(r"\s*Studieninhalte\s{10,}\S", lines[k][1])), None):
                lines[k] = (lines[k][0], re.sub(r"^(\s*Studieninhalte)\s", r"\1:", lines[k][1]))
        elif (m := re.match(r"\s*(?:Modulbezeichnung deutsch\s{5,})?W?PM \d[\d.]*: (\S.*)", ln)) and (ln.lstrip().startswith("Modulb") or lines[i + 1][1].strip() == "Modulbezeichnung deutsch"):  # Wismar
            lines[i] = (page, _titled(m[1].replace(" / ", " und "), ln))
        elif (m := re.match(r"\s*Bezeichnung\s{3,}(\S.*)", ln)) and i and re.match(r"\s*Modul-Nr\.\s", lines[i - 1][1]):  # Nordhausen
            lines[i] = (page, _titled(m[1], ln))
        elif re.match(r"\s{10,}\S", ln) and lines[i + 1][1].strip() == "Modulname" and i + 2 < len(lines) and re.match(r"\s*Modulverantwortlicher/\s", lines[i + 2][1]):  # Schmalkalden
            lines[i] = (page, _titled(ln, ln))
        elif (m := re.match(r"\s*\d\.\d+ ([A-ZÄÖÜ].*)", ln)) and i and re.match(r"\s*Modulname\s{5,}Abkürzung", lines[i - 1][1]):  # Bremerhaven
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*B-[A-Z]{2}-[A-Z\d]+\s{1,}([A-ZÄÖÜ]\S.*)", ln)) and re.match(rf"\s*{re.escape(m[1].strip())} \([A-Z\d]+\)$", lines[i + 1][1]):  # Bingen
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modulname\s{3,}(\S.*)", ln)) and re.match(r"\s*Modulname englisch\s", lines[i + 1][1]):  # Ruhr West
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*\d{4} ([A-Z]\S.*)", ln)) and re.match(r"\s*Module name:\s", lines[i + 1][1]):  # Rhein-Waal
            lines[i] = (page, _titled(re.sub(r"\s+[-–]\s+.*$", "", m[1]), ln))
        elif (m := re.match(r"\s*Modulbezeichnung \(Kürzel\)\s{2,}(\S.*?)(?: \([\w-]+\))?$", ln)):  # Emden/Leer
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul\s{3,}[A-Z]{2,5}\d{4} - (\S.*)", ln)) and any(re.search(r"LV, Kürzel, Titel", x) for _, x in lines[i + 1:i + 3]):  # Stralsund
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul\s{3,}(\S.*)", ln)) and re.fullmatch(r"\s*V\d[A-Z]\d+", lines[i + 1][1]):  # Bonn, Mathematik
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.fullmatch(r"\s*Modul [A-Za-z]{2,5}-[A-Z]{1,2}-\d{3} (Wirtschaftsmathematik: Lineare)", ln)):  # Bamberg: Titel bricht nach dem Doppelpunkt um
            lines[i] = (page, _titled(f"{m[1]} Algebra", ln))
        elif (m := re.match(r"[a-z]{3}\d{3} - (\S.*)", ln)) and re.match(r"\s*Modulbezeichnung\s{5,}\S", lines[i + 1][1]):  # Oldenburg
            lines[i] = (page, _titled(m[1], ln))
            lines[i + 1] = (lines[i + 1][0], "Turnus")
            for k in range(i + 2, min(i + 7, len(lines))):
                if re.match(r"\s*Verantwortliche Einrichtung\s", lines[k][1]):
                    lines[k] = (lines[k][0], "Einrichtung")
        elif (m := re.match(r"Modul: (\S.*?) \(\d{1,2} Credits\)$", ln)) and re.match(r"\s*(Name im Diploma|Englischer)\s", lines[i + 1][1]):  # Duisburg-Essen, Wirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif i and lines[i - 1][1].strip() == "Modulname laut Prüfungsordnung" and lines[i + 1][1].strip() == "Module title English":  # Duisburg-Essen, Ingenieurwissenschaften
            lines[i] = (page, _titled(ln, ln))
            if k := next((k for k in range(i + 5, min(i + 40, len(lines))) if lines[k][1].strip() == "Beschreibung / Inhalt Deutsch"), None):
                lines[k] = (lines[k][0], "Inhalt")
                if e := next((e for e in range(k + 1, min(k + 70, len(lines))) if re.match(r"\s*(Beschreibung / Inhalt Englisch|Lernergebnisse / Kompetenzen)", lines[e][1])), None):
                    lines[e] = (lines[e][0], "Literatur")
        elif (m := re.match(r"\s*\d\d-\S+\s{10,}(\S.*?)\s{10,}\d{1,2} CP$", ln)) and any("erstmals angeboten" in x for _, x in lines[i + 1:i + 12]):  # Gießen: Titel in der Zeile der Kennung
            lines[i] = (page, _titled(re.sub(r"\s*\([A-Z]{1,2}\)$", "", m[1]), ln))
        elif (m := re.match(r"\s*\d\d-\S+.*\s{10,}\d{1,2} CP$", ln)) and any("erstmals angeboten" in x for _, x in lines[i + 1:i + 12]) and (k := next((k for k in range(i - 1, max(0, i - 4), -1) if not re.match(r"\s{20,}\S", lines[k][1]) or re.search(r"\d{2}\.\d{2}\.\d{4}|S\. \d", lines[k][1])), i - 1)) < i - 1:  # Gießen: Titel mittig über Kennung und CP
            name = " ".join(x.strip() for _, x in lines[k + 1:i])
            lines[k + 1] = (lines[k + 1][0], _titled(re.sub(r"\s*\([A-Z]{1,2}\)$", "", name.replace("tk", "tik") if "Mathematk" in name else name), lines[k + 1][1]))
        elif (m := re.match(r"\s*Modul \d\d\s{3,}(\S.*?)\s{5,}\d{1,2} Leistungspunkte$", ln)):  # Koblenz: Modul mit Veranstaltungen, deren Kennungen überall wiederholt werden
            name = m[1] if not (w := re.match(r"\s*\d\d[A-Z]{2}\d{4}\s{3,}(\S.*?)\s{5,}\S", lines[i + 1][1])) or w[1].startswith("Pflicht") else f"{m[1]} {w[1]}"
            lines[i] = (page, _titled(name.replace(" / ", " und "), ln))
            for k in range(i + 1, min(i + 200, len(lines))):
                if re.match(r"\s*Modul \d\d\s{3,}", lines[k][1]):
                    break
                if re.match(r"\s*\d{7} - ", lines[k][1]):
                    lines[k] = (lines[k][0], "")
        elif i + 2 < len(lines) and (m := re.match(r"Modul\s{2,}(\S.*?)\s{3,}[A-Z]\S*(?: \S+)?$", ln)) and any(x.startswith("Leistungspunkte / Credit Points:") for _, x in lines[i + 1:i + 5]):  # Helmut-Schmidt-Universität: englischer Titel und Zwischenüberschriften sind keine Module
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 200, len(lines))):
                if re.match(r"Modul\s{2,}\S.*\s{3,}\S+", lines[k][1]):
                    break
                if _title(lines[k][1]):
                    lines[k] = (lines[k][0], "")
        elif (m := re.match(r"\s*[A-Z]{2}\d{4}.* - ([A-ZÄÖÜ].*?) \([A-Za-z\d]+\)$", ln)) and re.match(r"Dauer:\s", lines[i + 1][1]):  # Lübeck
            lines[i] = (page, _titled(m[1], ln))
        elif i and re.match(r"Modul [A-Z]{2}\d{4}", lines[i - 1][1]) and lines[i + 1][1].strip() == "Dauer":  # Lübeck, eine Webseite je Modul
            lines[i] = (page, _titled(re.sub(r" \([A-Za-z\d]+\)$", "", ln.strip()), ln))
        elif (m := re.match(r"\s*Module Name\s{5,}(\S.*)", ln)) and re.match(r"\s*Module Code\s", lines[i + 1][1]):  # Constructor University
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 120, len(lines))):
                if re.match(r"\s*Module Name\s", lines[k][1]):
                    break
                if lines[k][1].strip() == "Module Description":
                    lines[k] = (lines[k][0], "Content")
                elif re.match(r"\s*(Usability and Relationship|Intended Learning)", lines[k][1]):
                    lines[k] = (lines[k][0], "Literature")
        elif (m := re.match(r"\s*Modul\s+\d{5}\s+(\S.*)", ln)) and re.match(r"\s*zugeordnet zu:", lines[i + 1][1]):  # Cottbus-Senftenberg
            lines[i] = (page, _titled(m[1], ln))
            events = False
            if n := next((n for n in range(i + 2, min(i + 12, len(lines))) if re.match(r"\s*Verantwortlich\s", lines[n][1])), None):
                lines[i + 2:n] = [(page, "")] * (n - i - 2)
            for k in range(i + 1, min(i + 160, len(lines))):
                x = lines[k][1]
                if re.match(r"\s*Modul\s+\d{5}\s", x):
                    break
                events = events or bool(re.match(r"\s*(Veranstaltungen (zum Modul|im aktuellen)|Zwingende Voraussetzungen|Empfohlene Voraussetzungen)", x))
                if re.match(r"\s*(Lehrformen|Modulprüfung|Prüfungsleistung)", x):
                    events = False
                if events or re.match(r"\s*(Modultitel\s|Stand: \d|Seite \d+ von|Brandenburgische Technische)", x):
                    lines[k] = (lines[k][0], "Voraussetzungen" if re.match(r"\s*(Empfohlene|Zwingende) V", x) else "")
        elif (m := re.match(r"\s*[A-Z]{2}-[A-Z][A-Za-z]{1,3}-\d{4}\s{5,}(\S.*)", ln)) and any("Modulbeauftragte" in x for _, x in lines[i + 1:i + 5]):  # Witten/Herdecke
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Name of module:\s{5,}(?:[A-Z]{2,4} \d{3} )?(\S.*)", ln)) and any(re.match(r"\s*Module director:", x) for _, x in lines[i + 1:i + 5]):  # KLU
            lines[i] = (page, _titled(m[1], ln))
        elif m := re.match(r"\s*Modul \d{6} \| (\S.*)", ln):  # Zeppelin
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Titel des Moduls\s{5,}(\S.*)", ln)) and re.match(r"\s*Modul-Code\s", lines[i + 1][1]):  # Greifswald
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul:\s{5,}(\S.*)", ln)) and re.match(r"\s*Modulabschluss:", lines[i + 1][1]):  # Ilmenau
            lines[i] = (page, _titled(m[1], ln))
            known = False
            for k in range(i + 1, min(i + 160, len(lines))):
                x = lines[k][1]
                if re.match(r"\s*Modul:\s{5,}", x):
                    break
                known = (known or x.strip() == "Vorkenntnisse") and x.strip() != "Inhalt"
                if known:
                    lines[k] = (lines[k][0], "Voraussetzungen" if x.strip() == "Vorkenntnisse" else "")
        elif (m := re.match(r"\s*Modulname:?\s{5,}(\S.*)", ln)) and any(re.match(r"\s*Modulverantwortlich\s", x) for _, x in lines[i + 1:i + 4]):  # Chemnitz
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 30, len(lines) - 1)):
                if re.match(r"\s*Inhalte und\s+Inhalte:", lines[k][1]):
                    lines[k] = (lines[k][0], "Inhalte")
                    lines[k + 1] = (lines[k + 1][0], re.sub(r"^\s*Qualifikationsziele", "", lines[k + 1][1]))
                    break
        elif (m := re.match(r"\s*Modulname:\s{5,}(\S.*)", ln)) and re.match(r"\s*\(englisch\):", lines[i + 1][1]):  # Freiberg: „Nachname, Vorname / Prof. Dr.“
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 75, len(lines))):
                x = lines[k][1]
                if re.match(r"\s*Modulname:", x):
                    break
                if "Leistungspunkten" in x:
                    lines[k] = (lines[k][0], re.sub(r"Leistungspunkten:?", "", x))
        elif re.match(r"\s*1a\. Modultitel \(deutsch\)", ln):  # Clausthal: nummerierte Felder, Werte jeweils in der Zeile darunter
            title = re.split(r"\s{3,}", lines[i + 1][1].strip())[0]
            lines[i + 1] = (page, _titled(re.sub(r"\s*\([A-Z][a-z]+ .*$", "", title), lines[i + 1][1]))
            for k in range(i + 2, min(i + 110, len(lines))):
                x = lines[k][1]
                if re.match(r"\s*1a\. Modultitel", x):
                    break
                if re.match(r"\s*3\. Modulverantwortliche", x):
                    lines[k] = (lines[k][0], "Modulverantwortliche(r)")
                    lines[k + 1] = (lines[k + 1][0], re.split(r"\s{3,}", lines[k + 1][1].strip())[0])
                elif m := re.match(r"\s*18a?\. Empf", x):
                    lines[k] = (lines[k][0], "Inhalte")
                elif m := re.match(r"(\s*)(?:19a?\. Inhalte|\d\da?\. (?=Medien|Literatur|Sonstiges))", x):
                    lines[k] = (lines[k][0], x[m.end():])
        elif (m := re.match(r"\s*MATH-\d{3}: (\S.*?)(?: \((?:Bachelor|Master|LaG|LbS)[^)]*\))?$", ln)) and not re.search(r"\.{4}", ln):  # Osnabrück, Mathematik
            lines[i] = (page, _titled(m[1], ln))
            if k := next((k for k in range(i + 1, min(i + 45, len(lines))) if re.match(r"\s*Exemplarische Inhalte\s", lines[k][1])), None):
                lines[k] = (lines[k][0], re.sub(r"^\s*Exemplarische ", "", lines[k][1]))
        elif (m := re.match(r"\s*Modulname / Module title\s{5,}(\S.*?)(?: / .*)?$", ln)) and i and re.match(r"\s*Nummer / Number", lines[i - 1][1]):  # Kassel, Mathematik: die Beschriftung steht mittig neben dem Inhalt
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 60, len(lines))):
                x = lines[k][1]
                if re.match(r"\s*(Modulname / Module title|Titel der Lehrveranstaltungen)", x):
                    lines[k] = (lines[k][0], x if "Modulname" in x else "Literatur")
                    break
                if re.match(r"\s*Types of Courses", x):
                    lines[k] = (lines[k][0], "Inhalte")
                elif "Lehrinhalte / Contents" in x:
                    lines[k] = (lines[k][0], x.replace("Lehrinhalte / Contents", ""))
        elif (m := re.match(r"\s*M\d+-\d: (\S.*)", ln)) and re.match(r"\s*Kennnummer\s", lines[i + 1][1]):  # Düsseldorf, Betriebswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"Modulbezeichnung:\s{10,}(\S.*)", ln)) and i and lines[i - 1][1].startswith("Modulnummer:"):  # TH Köln, Betriebswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul\s{10,}(\S.*)", ln)) and i and re.match(r"\s*Studiengang\s{10,}", lines[i - 1][1]):  # Münster, Mathematik
            lines[i] = (page, _titled(m[1], ln))
        elif m := re.match(r"\s*\d+\s+\d{2,3} h\s+\d{1,2}((?:Mathematik|Statistik)(?: \d)?)(?:\s{5,}|$)", ln):  # FH Südwestfalen, Mechatronik: Titel klebt an den Credits
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Modul: [A-Z]{2,3} \d{3} (\S.*?)(?:\s{5,}|$)", ln)) and (c := lines[i + 1][1].find("Angestrebte Lernergebnisse")) > 20:  # Mannheim, Betriebswirtschaft: Inhalt links, Lernziele rechts
            lines[i] = (page, _titled(m[1], ln))
            for k in range(i + 1, min(i + 70, len(lines))):
                if re.match(r"\s*(Modul: |Lehr- und Lernformen)", lines[k][1]):
                    break
                lines[k] = (lines[k][0], lines[k][1][:c - 2].rstrip())
        elif re.match(r"Art und Verwendbarkeit des Moduls:", lines[i + 1][1]):  # Mannheim, Volkswirtschaft
            lines[i] = (page, _titled(ln, ln))
            if k := next((k for k in range(i + 1, min(i + 40, len(lines))) if lines[k][1].startswith("Ziele und Inhalte des Moduls:")), None):
                lines[k] = (lines[k][0], lines[k][1].replace("Ziele und Inhalte des Moduls:", "Inhalte:"))
        elif (m := re.match(r"\s*[A-Z]{3,5}\d+[a-z]? // (\S.*)", ln)) and re.match(r"\s*Studiengang und\s", lines[i + 1][1]):  # Heidelberg, Volkswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Module:\s+W?P \d+ (\S.*)", ln)) and re.match(r"\s*Program\s", lines[i + 1][1]):  # LMU, Volkswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif m := re.match(r"\s*Modulbezeichnung:\s{5,}[A-Z]\d+: ((?:MATHEMATIK|Datenanalyse)( [IVX\d]+)?)\s*$", ln, re.I):  # Hochschule München, Wirtschaftsingenieurwesen
            lines[i] = (page, _titled(m[1].split()[0].capitalize() + (m[2] or ""), ln))
        elif (m := re.match(r"\s*Modulbezeichnung\s{10,}(\S.*)", ln)) and re.match(r"\s*Lehrveranstaltung\(en\)\s", lines[i + 1][1]):  # HAW Hamburg, Informatik
            lines[i] = (page, _titled(m[1], ln))
        elif (m := re.match(r"\s*Titel:\s{5,}(\S.*)", ln)) and i and re.match(r"\s*Modultyp:", lines[i - 1][1]):  # Universität Hamburg, Betriebswirtschaft
            lines[i] = (page, _titled(m[1], ln))
        elif i and re.match(r"\s*Modulnummer\s{5,}Modulname\s", "".join(lines[k][1] for k in (i - 1, max(0, i - 2)) if "Modulname" in lines[k][1])) and (m := re.match(r"(\s*[A-Z][\w-]*-[\w-]+\s{5,})(\S.*?)(?=\s{4,}|$)", ln)):  # TU Dresden: Titel über zwei Zeilen
            rest = lines[i + 1][1]
            col = len(m[1])
            more = re.split(r"\s{4,}", rest[col - 2:].strip())[0] if rest[col - 3:col - 1].strip() == "" and rest[col:col + 1].strip() and not re.match(r"\s*Qualifikationsziele", rest) else ""
            if more:
                lines[i] = (page, _titled(m[2][:-1] + more if m[2].endswith("-") and more[0].islower() else f"{m[2]} {more}", ln))
        elif (m := re.match(r"Modulbezeichnung\s{5,}(\S.*)", ln)) and re.match(r"Fachsemester\s", lines[i + 1][1]):  # Düsseldorf, Mathematik
            lines[i] = (page, _titled(m[1], ln))
        elif ln.strip() == "Modulbezeichnung" and re.match(r"Details :: ", next((x for _, x in lines[:3] if x.startswith("Details")), "")):  # Moduldatenbank der HAW Kiel, eine Seite je Modul
            lines[i + 1] = (lines[i + 1][0], _titled(lines[i + 1][1], lines[i + 1][1]))
    lines = [x for x in lines if x[1]]
    # Webseite mit einem Block je Veranstaltung: Titel, darunter allein „Inhalte“, dann „Kontaktzeit“ (RPTU)
    if len(hit := [i for i, (_, ln) in enumerate(lines[:-1]) if re.fullmatch(r"\s*Inhalte?\s*", lines[i + 1][1]) and any(re.fullmatch(r"\s*Kontaktzeit\s*", x) for _, x in lines[i + 2:i + 60])]) >= 5:
        for i in hit:
            lines[i] = (lines[i][0], _titled(lines[i][1], lines[i][1]))
    return lines


def _title(line: str) -> str | None:
    marked = line
    if re.search(r"(Modulname|Titel|Modulbezeichnung).*\S \| [A-Z]", line) or re.match(r"[^|]{4,60} \| [A-Z][a-z]+", line):
        line = line.split(" | ")[0]  # „Mathematik A | Mathematics A“
    if re.match(r"\s*•.*\(Teil \d\)", line):
        return None  # „• Differentialgleichungen (Teil 1)“ gliedert den Inhalt (Koblenz)
    if re.search(r"(\. ?){4}|\s{3,}\d{1,3}$", line.rstrip()):
        return None  # Inhaltsverzeichnis
    if len(line) - len(line.lstrip()) > 14:
        return None  # rechte Spalte oder Fließtext
    line = re.sub(r"^\s*\d+(\.\d+)*\.?\s+", "", line)
    line = re.sub(r"^\s*(modulname\s{2,}|modul:\s+)(?=[A-ZÄÖÜ])|(\s*\([a-z]+[A-Z]{2,}\d+-\w+\))?\s*\[[MT]-[A-Z]+-\d+\].*$", "", line, flags=re.I if line.lstrip().startswith("Modulname") else 0) if "[" in line or LABELED.match(line) else line
    line = re.sub(r"^\s*(Modul|Titel des Moduls):\s+|^[BAE]M (?=[A-ZÄÖÜ])", "", line)
    s = re.sub(r"\s*\(\d[^)]*(SWS|ECTS|CP|LP)[^)]*\)", "", re.split(r"\s{3,}|\s+/\s+", line.strip())[0])
    s = unicodedata.normalize("NFKC", NUMBERING.sub("", s, count=1)).strip(" :*")
    s = re.sub(r" \(\d{5}\)$", "", s)
    s = re.sub(r"\s*\(erstmalig.*$| \([A-Z][A-Za-z\d]{2,12}KP\d\d\)$", "", s)  # Hildesheim, Lübeck
    s = re.sub(r" \((MAT\d|IB\d*-MI\d|B-[A-Z]{2}-[A-Z]+\d+)\)$", "", s)
    s = re.sub(r": Vorlesung$|\s*\[[A-Z]+-?$| \((?:Engineering|Applied|Electrical Engineering) Math.*$| \(Statistics\)$|(?<= \w)Fischer: .*$|(?<=Geometrie)Fischer: .*$", "", s)  # Freiburg, KIT, Darmstadt
    s = s.replace("Diferen", "Differen")  # verlorene Ligatur
    s = re.sub(r"^Mathematics for MB (?=\d$)", "Mathematik für MB ", s)  # Erlangen: das Handbuch mischt die Sprachen
    if s.count("(") > s.count(")"):
        s = s[:s.rindex("(")].strip()  # abgeschnittener Klammerzusatz
    if isinstance(marked, _Titled) and re.fullmatch(r"Wirtschafts- und Finanzmathematik|Wirtschaftsmathematik/ ?Statistik|Statistik/ ?Operations Research|(Mathematik|Statistik) für [A-ZÄÖÜ][a-zäöü]+( I+| \d)?|Mathematics & Statistics|Agrarstatistik und EDV|Datenanalyse|Quantitative Methoden(?: [IVX\d]+)?(?:: [\w ]+)?|Grundlagen der Linearen Algebra|Elementare Lineare Algebra|Algebra und Diskrete Mathematik|Mathematisch.naturwissenschaftliche Grundlagen( I+)?", s):
        return s.replace("/", " und ").replace("&", "and").replace("  ", " ")
    return s if 5 <= len(s) <= 130 and TITLE.search(s) and not NOT_TITLE.search(s) else None


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _snippet(text: str, a: int, b: int, room: int = 45) -> str:
    """Kurzes Zitat um den Treffer, an Wortgrenzen."""
    i, j = max(0, a - room), min(len(text), b + room)
    while i > 0 and not text[i - 1].isspace():
        i -= 1
    while j < len(text) and not text[j].isspace():
        j += 1
    return _squash(text[i:j])[:290]


def _content(seg):
    """Zeilen des Inhaltsabschnitts als [(Seite, Text)]."""
    for i, (page, ln) in enumerate(seg):
        m = CONTENT.match(ln)
        if not m or re.search(r"\.{4}", ln):
            continue
        out = [(page, m[2])] if m[2] else []
        for pg, nxt in seg[i + 1:i + 60]:
            if STOP.match(nxt) and not nxt.lstrip().startswith(("•", "-", "–")):
                if re.match(r"^\s*(stand:|modulhandb|modulkat|name des)", nxt, re.I):
                    continue  # Kopf- oder Fußzeile mitten im Abschnitt
                break
            if not re.fullmatch(r"\s*\d{1,3}\s*", nxt):
                out.append((pg, re.sub(r"^\s{0,4}(course content|contents?)\s{2,}", "", nxt, flags=re.I).strip()))
        if sum(len(t) for _, t in out) >= 15:
            return out
    # Göttingen nennt den Stoff nur unter „Lernziele/Kompetenzen“, rechts daneben steht der Arbeitsaufwand
    if any(ln.startswith("English title:") for _, ln in seg[:4]) and (i := next((i for i, (_, ln) in enumerate(seg[:6]) if ln.startswith("Lernziele/Kompetenzen:")), None)):
        end = next((k for k, (_, ln) in enumerate(seg) if k > i and re.match(r"Lehrveranstaltung|Prüfung", ln)), i)
        return [(pg, x) for pg, ln in seg[i + 1:end] if (x := re.split(r"\s{4,}", ln.strip())[0]) and not re.match(r"\s{40}", ln)]
    return []


def _ects(seg):
    if seg and (m := re.match(r"Modul: \S.* \((\d{1,2}) Credits\)$", getattr(seg[0][1], "raw", ""))):  # Duisburg-Essen, Wirtschaft
        return float(m[1]), seg[0][0], _squash(m[0])[:200]
    if (i := next((i for i, (_, ln) in enumerate(seg[:14]) if re.match(r"Kreditpunkte\s+Turnus\s+Sprache", ln)), None)) is not None and (m := re.match(r"(\d{1,2})\s{5,}", seg[i + 1][1])):  # Duisburg-Essen, Ingenieurwissenschaften
        return float(m[1]), seg[i + 1][0], _squash(seg[i + 1][1])[:200]
    if m := next((m for _, ln in seg if (m := re.fullmatch(r"\s*(\d{1,2}(?:,\d)?) Leistungspunkte\s*", ln))), None):  # Kiel, eigene Zeile weit hinten
        return float(m[1].replace(",", ".")), seg[0][0], m[0].strip()
    if (i := next((i for i, (_, ln) in enumerate(seg[:-1]) if re.match(r"WORKLOAD INSGESAMT.*ECTS-LEISTUNGSPUNKTE$", ln)), None)) is not None and (m := re.match(r"\d+\s.*\s(\d{1,2})$", seg[i + 1][1])):
        return float(m[1]), seg[i + 1][0], _squash(m[0])  # Duale Hochschule Baden-Württemberg
    if i := next((i for i, (_, ln) in enumerate(seg[:14]) if re.match(r"\s*6\. Sprache\s+7\. LP\s", ln)), None):  # Clausthal
        if m := next((m for _, ln in seg[i + 1:i + 3] if (m := re.match(r"\s*[A-Za-z/ ]+?\s{3,}(\d{1,2})\s{3,}", ln))), None):
            return float(m[1]), seg[i + 1][0], _squash(m.string)[:200]
    if x := next(((pg, m) for pg, ln in seg[:6] if (m := re.match(r"Leistungspunkte / Credit Points: (\d{1,2})$", ln))), None):  # Helmut-Schmidt-Universität
        return float(x[1][1]), x[0], x[1][0]
    if m := next((m for _, ln in seg[:2] if (m := re.match(r"\s*Modul \d\d\s{3,}\S.*?\s{5,}(\d{1,2}) Leistungspunkte$", getattr(ln, "raw", "")))), None):  # Koblenz
        return float(m[1]), seg[0][0], _squash(m[0])[:200]
    if x := next(((pg, m) for pg, ln in seg if (m := re.match(r"\s*LP des Moduls\s{3,}(\d{1,2}) LP", ln))), None):  # Osnabrück, Mathematik
        return float(x[1][1]), x[0], _squash(x[1][0])
    if m := next((m for _, ln in seg[:9] if (m := re.match(r"\s*M\.\d{3}\.\d+\s{3,}\d{2,3}\s{3,}(\d{1,2})\s{3,}\d", ln))), None):  # Paderborn
        return float(m[1]), seg[0][0], _squash(m.string)[:200]
    for i, (page, ln) in enumerate(seg[:40]):
        if m := re.match(r"\s*LP\s{2,}(\d{1,2}(?:[.,]5)?)\s*$", ln) or re.match(r"LP\s{5,}\S", ln) and i + 1 < len(seg) and re.match(r"(\d{1,2})\s{5,}\S", seg[i + 1][1]):
            return float(m[1].replace(",", ".")), page if "LP" in m[0] else seg[i + 1][0], _squash(m[0] if "LP" in m[0] else seg[i + 1][1])[:200]
    for i, (page, ln) in enumerate(seg):
        if (m := re.match(r"\s*(?:ECTS und Gewichtung der(?: Note)?\s+(\d{1,2})(?: Credit Points)?(?:\s{5,}\S+)?|Credits\s{5,}(\d{1,2})\s{5,}Modul geht in .*|ECTS-Punkte \(Dauer\)\s+(\d{1,2}(?:,5)?) \(.*)$", ln)):  # Schmalkalden, Merseburg, Bremerhaven, Emden/Leer
            return float(next(g for g in m.groups() if g).replace(",", ".")), page, _squash(ln)[:200]
        if ln.strip() == "ECTS-Punkte" and i and (m := re.match(r"\s{20,}(\d{1,2})\s{5,}Workload", seg[i - 1][1])):  # Hamm-Lippstadt
            return float(m[1]), page, _squash(seg[i - 1][1])[:200]
        if (m := re.search(r"\s(\d{1,2}) Creditpoints\s", ln)) or (m := re.fullmatch(r"\s{10,}\d{1,2}\s{4,}(\d{1,2})", ln)) and any(re.search(r"\(SWS\)\s+Leistungs-", x) for _, x in seg[max(0, i - 6):i]):  # Flensburg
            return float(m[1]), page, _squash(ln)[:200]
        if i < 9 and (m := re.match(r"\s*(\d{1,2})\s{3,}(?:\d\. Semester|Jedes)", ln)) and any("Leistungs-" in x for _, x in seg[max(0, i - 3):i]):  # Bingen
            return float(m[1]), page, _squash(ln)[:200]
    for page, ln in seg:
        if m := re.match(r"\s*Anzahl Credits für das\D{3,}(\d{1,2})\b", ln):  # Kassel, am Ende der Tabelle
            return float(m[1]), page, _squash(ln)[:200]
    if i := next((i for i, (_, ln) in enumerate(seg[:-1]) if re.search(r"\bPL\s+CP$", ln)), None):  # Mittweida: letzte Spalte der Prüfungstabelle
        if m := next((m for _, ln in seg[i + 1:i + 5] if (m := re.search(r"\s[A-Z][a-z]{0,2}/\d{2,3}\S*\s+(\d{1,2})$", ln))), None):
            return float(m[1]), seg[i + 1][0], _squash(m.string)[-200:]
    for i, (page, ln) in enumerate(seg):
        if (m := re.match(r"\s*Summe\s+–\s+–\s+–\s+\d+\s+\d+\s+(\d{1,2}(?:,5)?)\s", ln) or re.match(r"\s*Credit Points:\s+(\d{1,2})$|\s*(?:Bewertung\s+)?(\d{1,2})(?:\.00)?\sCredits$|Leistungspunkte\s{5,}(\d{1,2})(?: ECTS)?$", ln)
                or re.search(r"\s{10}Credit Points:\s+(\d{1,2})$", ln)):  # Koblenz, Magdeburg-Stendal, Anhalt, Zwickau, Jena
            return float(next(g for g in m.groups() if g).replace(",", ".")), page, _squash(ln)[:200]
        if re.match(r"\s*Leistungspunkte \(ECTS$", ln) and i + 1 < len(seg) and (m := re.fullmatch(r"\s*(\d{1,2})\s*", seg[i + 1][1])):
            return float(m[1]), page, f"{ln.strip()} {m[1]}"
    for page, ln in seg[:3]:
        if m := re.search(r"\s{10}(\d{1,2}) C$", ln):  # „Georg-August-Universität Göttingen      9 C“
            return float(m[1]), page, _squash(ln)[:200]
    for page, ln in seg[:15]:
        if m := re.match(r"\d{2,3} (?:Std\.|h)\s{3,}(\d{1,2})\s{3,}(?:\d\b|[A-Z]{2,4}\d)", ln.strip()):  # Furtwangen: Workload, Credits, Studiensemester
            return float(m[1]), page, _squash(ln)[:200]
        if m := re.match(r"ECTS-Leistungspunkte und Benotung\s+(\d{1,2}(?:\.5)?)", ln.strip()):  # Osnabrück
            return float(m[1]), page, _squash(ln)[:200]
    for i, (page, ln) in enumerate(seg[:60]):
        if m := re.search(r"SWS\s*/\s*ECTS\s+\d*\s*/\s*(\d{1,2}(?:[.,]5)?)", ln):  # „SWS / ECTS   3 / 5,0“
            return float(m[1].replace(",", ".")), page, _squash(ln)[:200]
        for rx in (r"(?:ects|leistungspunkte|kreditpunkte|credits?|\bcps?)(?: \(LP\))?\S*\s*:?\s*(\d{1,2}(?:[.,]5)?)(?:\.0)?(?![\d.]|\s*SWS)", r"(\d{1,2}(?:[.,]5)?)\s*(?:ects|leistungspunkte|cp\b|lp\b)"):
            if (m := re.search(rx, ln, re.I)) and 2 <= float(m[1].replace(",", ".")) <= 24:
                return float(m[1].replace(",", ".")), page, _squash(ln)[:200]
        if m := re.search(r"\bects|leistungspunkte", ln, re.I):  # Tabellenkopf: Zahl in derselben Spalte darunter
            for pg, below in seg[i + 1:i + 4]:
                near = [(abs(x.start() - m.start()), x) for x in re.finditer(r"(?<![\w.+(-])\d{1,2}(?:,5)?(?![\w.+)-])(?!\s*SWS)", below)]
                if near and min(near, key=lambda z: z[0])[0] <= 14:
                    x = min(near, key=lambda z: z[0])[1]
                    if 2 <= float(x[0].replace(",", ".")) <= 24:
                        return float(x[0].replace(",", ".")), pg, (_squash(below) if len(_squash(below)) > 2 else _squash(f"{ln} {below}"))[:200]  # „ECTS-Punkte: / 5“ (htw saar)
    for i, (page, ln) in enumerate(seg[:30]):
        if m := re.search(r"\bLP\s*:\s*(\d{1,2}(?:[.,]5)?)", ln):
            return float(m[1].replace(",", ".")), page, _squash(ln)[:200]
        if m := re.search(r"(?:(?<=\s)|^)(LP|CP|Credits:?)(?=\s|$)", ln):  # Tabellenkopf „Studienabschnitt   LP   Aufwand“
            for pg, below in seg[i + 1:i + 3]:
                for x in re.finditer(r"(?<![\w.,+(-])\d{1,2}(?:,5)?(?![\w.,+)-])", below):
                    if abs(x.start() - m.start()) <= 5 and 3 <= float(x[0].replace(",", ".")) <= 24:
                        return float(x[0].replace(",", ".")), pg, _squash(below)[:200]
    return None


def _people(seg, label):
    """Personen neben oder unter der Beschriftung, ohne Wörter aus der Tabelle, die wie Nachnamen aussehen."""
    page, names = _people_raw(seg, label) or (None, [])
    names = [x for x in names if not re.search(r"Lehrveranstaltung|voraussetzung|^(Professur|Notwendige|Sprachen) |^(Start|Deutsch|Englisch|Veranstaltung|Lehreinheit|Art|Diskussionen|Lecturers|Moodle|Mitwirkende|Skripte|Tafel|Beamer|Veranstaltungsdetails|Verwendbarkeit|Zusatzmaterial|Übungsblätter|Übungsleitende|Online-Tutorium)$", x[1])]
    return (page, names) if names else None


def _people_raw(seg, label):
    # Mittweida: „Dozententeam (Rollen): Dr. Anna Muster (Planer) M.Sc. Kim Beispiel (Dozent, Inhaltverantwortlicher)“, über mehrere Zeilen
    if (k := next((k for k, (_, ln) in enumerate(seg) if "Dozententeam (Rollen):" in ln), None)) is not None:
        end = next((j for j in range(k + 1, min(k + 25, len(seg))) if re.match(r"\s*(Lerneinheitsformen|Modulstruktur|Prüfungen:)", seg[j][1])), k + 1)
        block = _squash(" ".join(ln for _, ln in seg[k:end]).split("(Rollen):", 1)[1])
        team = re.findall(r"(((?:(?:Prof|Dr|rer|nat|habil|M|Sc|B|Dipl)\.(?:-\w+\.)?(?:Sc\.)?\s?|Dipl\.-\w+\.? )*)([A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w.-]*)* [A-ZÄÖÜ][\w-]+) \(([^)]*)\))", block)
        want = "Dozent" if "dozent" in label else "Inhaltverantwortlicher"
        return seg[k][0], [(ti.strip(), name, full) for full, ti, name, roles in team if want in roles.split(", ")]
    if "verantwort" in label:  # Cottbus-Senftenberg: „Prof. Dr. rer. nat. habil. Muster, Kim“
        for page, ln in seg[:12]:
            if m := re.match(r"\s*Verantwortlich\s{10,}((?:(?:apl|Prof|PD|Dr|rer|nat|habil|pol|oec|phil|Ing|Dipl|Jun)\S*\s)+)([A-ZÄÖÜ][^,]+), ([A-ZÄÖÜ][\w.-]+(?: [A-ZÄÖÜ][\w.-]+)*)$", ln):
                return page, [(m[1].strip(), f"{m[3]} {m[2]}", _squash(f"{m[1]}{m[2]}, {m[3]}"))]
    if (k := next((k for k, (_, ln) in enumerate(seg[:8]) if re.match(r"\s*Dozent\(en\):" if "dozent" in label else r"\s*Verantwortlich\(e\):", ln)), None)) is not None:  # Freiberg: „Muster, Kim / Prof. Dr.“
        names = []
        for page, ln in seg[k:k + 6]:
            if not (m := re.match(r"(?:\s*\S+\(en?\):)?\s+([A-ZÄÖÜ][^,/:]*), ([^,/]+) / ((?:Prof|Dr|PD|Jun|Apl)\S*(?: \S+)*)\s*$", ln)) or names and re.match(r"\s*\S+\(en?\):", ln):
                break
            names.append((m[3], f"{m[2].strip()} {m[1].strip()}", _squash(re.sub(r"^\s*\S+\(en?\):", "", ln))))
        if names:
            return seg[k][0], names
    if "verantwort" in label and (k := next((k for k, (_, ln) in enumerate(seg[:-1]) if re.match(r"\s*Zuständige Personen\s+Modulverantwortung:", ln)), None)) is not None:  # Oldenburg
        names = [_squash(x) for x in seg[k + 1][1].split(",")]
        return (seg[k + 1][0], [("", x, x) for x in names if re.fullmatch(r"[A-ZÄÖÜ][\w.-]+(?: [\w.-]+)* [A-ZÄÖÜ][\w-]+", x)][:4]) or None
    if "verantwort" in label and (k := next((k for k, (_, ln) in enumerate(seg[:14]) if re.match(r"Verantwortung(\s+Lehreinheit)?\s*$", ln)), None)) is not None and k + 1 < len(seg) and any("Modul" in ln for _, ln in seg[:3]):  # Duisburg-Essen
        if m := re.match(r"((?:von |de |van )?[A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w-]+)?), ([A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w.-]*)*)(?:\s{3,}|$)", seg[k + 1][1]):
            return seg[k + 1][0], [("", f"{m[2]} {m[1]}", m[0].strip())]
        return None
    # Kiel: „Lehrperson(en)“, darunter je Zeile „Prof. Dr. Neumann, Claus (E-Mail)“
    if (k := next((k for k, (_, ln) in enumerate(seg) if ln.strip() == ("Lehrperson(en)" if "dozent" in label else "Modulverantwortlich(e)")), None)) is not None:
        names = []
        for page, ln in seg[k + 1:k + 8]:
            if not (m := re.match(r"\s*(((?:(?:Prof|Dr|Dipl)\.[\w.-]* ?)*)([A-ZÄÖÜ][\w -]+), ([A-ZÄÖÜ][\w-]+)[\w .-]*?)\s*\(\S+@", ln)):
                break
            names.append((m[2].strip(), f"{m[4]} {m[3]}", m[1]))
        return (seg[k + 1][0], names) if names else None
    # Ulm: „Modulverantwortung      Lehrpersonal“ als Tabellenkopf, die Namen in zwei Spalten darunter
    if (k := next((k for k, (_, ln) in enumerate(seg[:-1]) if re.match(r"\s*Modulverantwortung\s{3,}Lehrpersonal", ln)), None)) is not None:
        col, names = seg[k][1].index("Lehrpersonal"), []
        for page, ln in seg[k + 1:k + 5]:
            cell = ln[col - 3:] if "lehrende" in label else ln[:col - 3]
            if ln.strip() and not re.search(r"Prof|Dr\.|Dipl", ln):
                break
            names += [(_squash(x[1]), _squash(x[2]), _squash(x[0])) for x in PERSON.finditer(cell)]
        return (seg[k + 1][0], names) if names else None
    if "dozent" in label and (k := next((k for k, (_, ln) in enumerate(seg) if re.match(r"\s*Dozent\(in\)\s{5,}Titel der Lehrveranstaltung", ln)), None)) is not None:  # Jade
        names = []
        for page, ln in seg[k + 1:k + 5]:
            if not (m := re.match(r"\s{0,4}((?:Prof\. |Dr\.|Dipl\.)[\w.\- ]*?)\s?([A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?),?(?:\s{3,}|$)", ln)):
                break
            names.append(("", m[2], _squash(m[0]).strip(" ,")))
        if names:
            return seg[k + 1][0], names
    if (k := next((k for k, (_, ln) in enumerate(seg[:-1]) if re.match(r"MODULNUMMER\s+VERORTUNG IM STUDIENVERLAUF", ln)), None)) is not None:  # Duale Hochschule Baden-Württemberg
        m = re.search(r"Studienjahr\s+\d\s+(\S.*?)(?:\s{3,}|$)", seg[k + 1][1])
        names = [(_squash(x[1]), _squash(x[2]), _squash(x[0])) for x in PERSON.finditer(m[1])] if m and "verantwort" in label else []
        return (seg[k + 1][0], names) if names else None
    for page, ln in seg[:12]:  # Bremerhaven: „Lehrpersonal   NN, Muster, Kern   modulverantw.   NN“
        if m := re.match(r"\s*Lehrpersonal\s{5,}(\S.*?)\s{5,}modulverantw\.\s+(\S.*)$", ln):
            names = [x for x in re.split(r",\s*", m[1] if "dozent" in label else m[2]) if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?", x)]
            return (page, [("", x, x) for x in names]) if names else None
    seg = [x for x in seg if x[0] <= seg[0][0] + (3 if seg[0][1].startswith("Titel des Moduls: ") else 1)]  # weiter hinten steht schon das nächste Modul
    for i, (page, ln) in enumerate(seg):
        if not (m := re.search(label, ln, re.I)):
            continue
        rest = re.sub(r"^\s+Person\b", "", ln[m.end():])
        rest = re.sub(r"\s*/?\s*Dozent(?:\(in\)|en):.*$", "", rest)  # Albstadt-Sigmaringen: beide Rollen in einer Zeile
        found, tail = [], [rest] + [re.sub(r"\s*Dozent(?:\(in\)|en):.*$|^\s*Lehrende: .*$", "", t) for _, t in seg[i + 1:i + 12]]
        if m.start() > 40 and not rest.strip() and len(tail) > 1 and (c := re.split(r"\s{3,}", tail[1].strip()))[1:]:
            tail = [c[-1]]  # Beschriftung in der rechten Spalte: nur der Eintrag direkt darunter
        if back := re.findall(r"([A-ZÄÖÜ][\w'-]+(?: [A-ZÄÖÜ][\w-]+)?), ([A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w.-]*)?), (Prof(?:essor(?:in)?\b|\.(?: Dr\.(?:-Ing\.)?)?)|Dr\.)", rest):  # „Sprengel, Frauke, Prof. Dr.“ (Hannover)
            return page, [("" if ti.startswith("Professor") else ti, f"{vor} {nach}", f"{nach}, {vor}, {ti}") for nach, vor, ti in back]
        if i and re.match(r"\s*(modul-?|modulverant-?|verant-?)\s{2,}", seg[i - 1][1], re.I):  # Beschriftung umbrochen, der Name steht in der Zeile darüber
            tail = [re.sub(r"^\s*\S+", "", seg[i - 1][1])] + tail
        if not rest.strip(" :") and len(tail) > 1 and (m := re.fullmatch(r"\s*([A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w-]+)?), ([A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w.-]*)?)\s*", tail[1])):  # „Morisse, Karsten“ allein in der Zeile (Osnabrück)
            return seg[i + 1][0], [("", f"{m[2]} {m[1]}", m[0].strip())]
        if m := re.fullmatch(r"\s*(?:/in|/r)?\s{2,}([A-ZÄÖÜ][\w-]+), ([A-ZÄÖÜ][\w-]+)", rest) if ln.startswith("Dozent/in") else None:  # Ruhr West: „Muster, Kim“
            return page, [("", f"{m[2]} {m[1]}", f"{m[1]}, {m[2]}")]
        if m := re.fullmatch(r"\s*(Prof\.\s?(?:Dr\.)?[a-z.-]*) ([A-ZÄÖÜ][\w-]+), ([A-ZÄÖÜ][\w-]+)", rest):  # Zittau/Görlitz: „Prof.Dr.rer.nat. Muster, Kim“
            return page, [(m[1], f"{m[3]} {m[2]}", _squash(rest))]
        if ln.startswith("Dozent/in") and re.fullmatch(r"\s+[A-Za-z]+", rest):
            return None  # Ruhr West: beim Auslesen abgeschnittener Name
        if m := re.fullmatch(r"\s*(Prof\. Dr\.) ([A-Z])\.([A-ZÄÖÜ][a-zäöüß]+)", rest or (tail[1] if len(tail) > 1 else "")):  # Albstadt-Sigmaringen: „Prof. Dr. K.Muster“
            return page if rest else seg[i + 1][0], [(m[1], f"{m[2]}. {m[3]}", _squash(m[0]))]
        if m := re.search(r" hrw\\(\w+)\.([\w-]+)$", ln):  # Ruhr West nennt nur die Kennung, den Namen die Zeile „Dozent/in“
            full = next((x for _, t in seg[i + 1:i + 4] for x in re.findall(r"[A-ZÄÖÜ][\w-]+ [A-ZÄÖÜ][\w-]+", re.sub(r"([\w-]+), ([A-Z][\w-]+)$", r"\2 \1", t)) if x.lower() == f"{m[1]} {m[2]}"), None)
            return (page, [("", full, m[0].strip())]) if full else None
        if m := re.fullmatch(r"\s*([A-Z]\. (?:von|van|de) [A-ZÄÖÜ][\w-]+)", rest):
            return page, [("", m[1], m[1])]
        if re.fullmatch(r"\s*[A-Z]\. [A-ZÄÖÜ][\w-]+(?: / [A-Z]\. [A-ZÄÖÜ][\w-]+)*", rest):  # „I. Schiering / P. Riegler“ (Ostfalia)
            return page, [("", n, n) for n in rest.strip().split(" / ")]
        if re.match(r"\s*Modul-Koordination\s", ln) and len(tail) > 1 and (m := re.match(r"\s*((?:Prof\. )?(?:Dr\. )?([A-Z]\. [A-ZÄÖÜ][\w-]+)(?:(?:, | / |/)[A-Z]\. [A-ZÄÖÜ][\w-]+)*)\s{2,}", tail[1])):  # Konstanz: Name in der Spalte darunter
            return seg[i + 1][0], [("", n, n) for n in re.findall(r"[A-Z]\. [A-ZÄÖÜ][\w-]+", m[1])]
        for k, t in enumerate(tail):
            hits = [(_squash(x[1]), _squash(x[2]), _squash(x[0])) for x in PERSON.finditer(t)]
            plain = re.match(r"^\s*((?:[A-ZÄÖÜ](?:[\w-]+|\.) )(?:[A-Z]\. )?[A-ZÄÖÜ][\w-]+)\s*(?:\(|$)", t)
            if not hits and k <= 3:
                hits = _name_list(t) if not found or tail[k - 1].rstrip().endswith(",") else []
            if not hits and not found and k <= 1 and re.fullmatch(r"\s*[A-Z]\.(?:-?[A-Z][a-z]?\.)? ?[A-ZÄÖÜ][\w-]+(?:, [A-Z]\.(?:-?[A-Z][a-z]?\.)? ?[A-ZÄÖÜ][\w-]+)*\s*", t):  # „C. Bach, A. Jahn“
                hits = [("", n, n) for n in re.split(r",\s*", t.strip())]
            if not hits and not found and plain and k <= 1 and not LABELS.search(t):
                hits = [("", plain[1], plain[1])]
            elif not hits and not found and k <= (0 if tail[0].strip(" :()/*-") and not re.match(r"\s*(Prof|Dr|PD)\b", t) else 1):
                hits = _surnames(t)
            if not hits and (k > 1 or (k == 1 and found)):
                break
            found += hits
        found = [(x[0], *(re.sub(r"^Dr\.? |,? Ph\.? ?D?\.?$", "", y) for y in x[1:])) for x in found]
        found = [(x[0], re.sub(r"(?<=[a-zäöüß])(Informatik|Mathematik|Fakultät)$", "", x[1]), re.sub(r"(?<=[a-zäöüß])(Informatik|Mathematik|Fakultät)$", "", x[2])) for x in found]
        found = [x for x in found if not re.search(r"\b(Modul\w*|Module|Lehrveranstaltung\w*|Zulassungsvoraussetzung\w*|Start|Deutsch|Sprachen?|Einheit|Coordinator|Pflicht\w*|Studien\w*|Fakultät|Prüfung\w*|Dekan\w*|Institut|\w*[Mm]athematik|\w*[Aa]lgebra|Stochastik|Statistik|Analysis|Numerik|Rechnen|Fachbereich|Lehrpersonal|Studienleitung|Fachrichtungsleiter\w*|Lernen|Lehrveranstaltung|Informationen|Science)\b", x[1])]
        found = [x for x in found if x[1] not in FIRST_NAMES or x[1] in ("Walter", "Werner", "Ludwig", "Hermann", "Frank", "Franz", "Simon", "Paul", "Peter", "Otto", "Karl")]  # Vorname allein: der Nachname steht in der nächsten Zeile
        if not found and i:  # mittig gesetzte Beschriftung: Name in der Zeile darüber
            found = [(_squash(x[1]), _squash(x[2]), _squash(x[0])) for x in PERSON.finditer(seg[i - 1][1])]
        if found:
            short = lambda n: any(o[1] != n and re.match(r"[A-Z]\. ", n) and o[1].split()[-1] == n.split()[-1] and o[1][0] == n[0] for o in found)
            return page, list({x[1]: x for x in found if not short(x[1])}.values())
    name = r"[A-ZÄÖÜ][a-zäöüß]{2,}(?:-[A-ZÄÖÜ][a-zäöüß]+)?"
    for i, (page, ln) in enumerate(seg[:40]):  # Tabellenkopf „LP (ECTS)   Dozent/in   Prüfer/in“: Name in derselben Spalte darunter
        if (m := re.search(label, ln, re.I)) and len(re.split(r"\s{3,}", ln.strip())) > 1 and i + 1 < len(seg):
            for x in re.finditer(r"\S+(?: \S+)*", seg[i + 1][1]):
                if abs(x.start() - m.start()) <= 2 and re.fullmatch(rf"{name}(?: {name})?(?:, {name}(?: {name})?)*", x[0]) and not LABELS.search(x[0]) and not re.search(r"dekan|englisch|deutsch|sprache|titel|modul|mathemat|informat|sommer|winter|semester|jährlich|pflicht|vorlesung|übung|keine", x[0], re.I):
                    return seg[i + 1][0], [("", n, n) for n in x[0].split(", ")]
    return None


def _name_list(t: str) -> list[tuple[str, str, str]]:
    """„Herbert Urban, Alexander Hufnagel“ ohne Titel. Vornamen müssen bekannt sein, damit keine Fachbegriffe hineingeraten."""
    cell = re.sub(r"^LfbA ", "", _squash(re.split(r"\s{3,}", re.sub(r"^\s*(\([a-z/]+\)|[:*/])*\s*", "", t))[0]).strip(" ,"), flags=re.I)
    parts = [x.strip() for x in cell.split(",") if x.strip()]
    ok = [re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?(?: [A-Z]\.)?(?: (?:von|van|de))? [A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?", x) for x in parts]
    known = sum(x.split()[0].split("-")[0] in FIRST_NAMES for x in parts)
    return [("", x, x) for x in parts] if parts and all(ok) and known >= max(1, len(parts) / 3) else []


def _surnames(t: str) -> list[tuple[str, str, str]]:
    """„Prof. Dr. Hainzl“ oder „Kaiser, Kreuzer, Harks“: nur Nachnamen. Den vollen Namen ergänzt harvest() aus dem Personalverzeichnis."""
    cell = _squash(re.split(r"\s{3,}", re.sub(r"^\s*(\([a-z/]+\)|[:*/])*\s*", "", t))[0])
    one = r"(?:(?:Prof|PD|Dr|apl|rer|nat|habil)\.?(?:-Ing\.)? )*[A-ZÄÖÜ][a-zß-ÿ]{2,}(?:-[A-ZÄÖÜ][a-zß-ÿ]+)?"
    if not re.fullmatch(rf"{one}(?:(?:, | und |/| / ){one})*", cell) or LABELS.search(cell):
        return []
    out = []
    for part in re.split(r", | und | ?/ ?", cell):
        m = re.fullmatch(r"((?:(?:Prof|PD|Dr|apl|rer|nat|habil)\.?(?:-Ing\.)? )*)(.+)", part)
        out.append((m[1].strip(), m[2], part))
    return out


def _full_names(con, uni_id: int, people):
    """Nachnamen auflösen, wenn sie an der Hochschule eindeutig sind. „Müller-Gronbach, Rudolf“ können zwei Personen sein:
    Ist „Rudolf“ selbst als Nachname bekannt, bleiben es zwei, sonst ist es der Vorname."""
    from .store import find_lecturer
    if not people:
        return people
    page, ps = people[0], [p for p in people[1] if not p[1].startswith("Keine ") and not p[1].endswith("-")]  # „Keine Verwendung in anderen Studiengängen“, abgeschnittener Name
    if not ps:
        return None
    if len(ps) == 2 and " " not in ps[0][1] + ps[1][1] and ps[1][1] in FIRST_NAMES and not find_lecturer(con, uni_id, ps[1][1]):
        return page, [(ps[0][0], f"{ps[1][1]} {ps[0][1]}", f"{ps[0][2]}, {ps[1][2]}")]
    fold = lambda s: re.sub(r"f+", "f", s)  # „Stefen“ statt „Steffen“: beim Auslesen der PDF verlorene Ligatur
    known = {fold(r[0]): r[0] for r in con.execute("SELECT name FROM lecturers WHERE university_id=? AND name LIKE '%ff%'", (uni_id,))}
    ps = [(p[0], known.get(fold(p[1]), p[1]), p[2]) for p in ps]
    return page, [(p[0], (find_lecturer(con, uni_id, p[1]) or {"name": p[1]})["name"] if " " not in p[1] or re.match(r"[A-Z]\. ", p[1]) else p[1], p[2]) for p in ps]


def _duration(seg):
    hits = [(int(m[1]), page, _squash(ln)[:200]) for page, ln in seg if re.search(r"klausur|schriftl|schrp|prüfung|exam|\bKA (?:\w+ )?\[", ln, re.I) for m in re.finditer(r"\b(\d{2,3})[ -]*min", ln, re.I) if not re.search(r"\d\s*(-|–|bis)\s*$", ln[:m.start()])]  # „120-180 Min.“ legt nichts fest
    return hits[0] if len({h[0] for h in hits}) == 1 and 30 <= hits[0][0] <= 240 and hits[0][0] % 5 == 0 else None


def topics_in(content, name="") -> list[dict]:
    """Themen im Inhaltsabschnitt. Ausdrücklich Genanntes geht vor Bestandteilen eines Oberbegriffs."""
    named, parts = {}, {}
    text, at = "", []
    for page, t in content:
        at.append((len(text), page))
        if text.endswith("-\n") and t[:1].islower():
            text = text[:-2]
        text += t + "\n"
    # Feste Wendungen mit anderer Bedeutung („Kernel Methods“, „Decision trees“) ausblenden, Positionen bleiben gleich.
    plain = _ignore().sub(lambda m: "\0" * len(m[0]), text.replace("\n", " "))
    for rx, a, b in vocabulary():
        if m := rx.search(plain):
            page = [p for pos, p in at if pos <= m.start()][-1]
            q = _snippet(text, m.start(), m.end())
            for t in a:
                named.setdefault(t, (page, q, m[0]))
            for t in b:
                parts.setdefault(t, (page, q, m[0]))
    if re.search("mehrerer Var", name) or (SEVERAL.search(text) and not SINGLE.search(text)):  # reine mehrdimensionale Analysis
        for d in (named, parts):
            for t in [t for t in d if t in LIFT]:
                x = d.pop(t)
                if LIFT[t]:
                    d.setdefault(LIFT[t], x)
    return [{"topic": t, "kind": "module_handbook", "page": p, "quote": q, "word": w} for t, (p, q, w) in named.items()] + \
           [{"topic": t, "kind": "indirect", "page": p, "quote": q, "word": w, "note": f"Kernbestandteil von „{_squash(w)}“"} for t, (p, q, w) in parts.items() if t not in named]


LOOSE_TITLE = re.compile(r"((höhere|technische|angewandte|ingenieur|wirtschafts|computer|diskrete|numerische|grundlagen der|mathematische|einführung in die|elementare)[ -]?)*(ingenieur|wirtschafts|bio|finanz)?"
                         r"(mathemati(k|cs)|mathematische grundlagen|analysis|algebra|stochasti(k|cs)|statisti(k|cs)|numeri(k|cs)|numerische (methoden|verfahren)|optimierung|differential(rechnung|gleichungen)|wahrscheinlichkeitsrechnung|calculus|linear algebra|discrete mathematics|diskrete strukturen)\b", re.I)
INHALT = re.compile(r"(?:^|(?<=\s{3}))(?:\d{1,2}\.?\s+)?((?:(?:lehr|modul|lern|studien|fach)?inhalte?(?: des (?:moduls|kurses))?|(?:module |course )?contents?|themen(?:gebiete)?)(?: \([^)]*\))?(?: ?/ ?\w+)?\s*:?)(?=$|\s)", re.I)
LABELED = re.compile(r"\s*(?:\d[\d.]*\s+)?(?:modulname\s{2,}\S|modul:\s+\S.*\[[A-Z]+-|titel des moduls:\s+\S|modul:\s{3,}\S)", re.I)


def _labeled(lines) -> set[int]:
    """Zeilen mit beschriftetem Modultitel, wenn das Handbuch ihn durchgängig so setzt. Dann ist nichts anderes ein Titel."""
    hit = {i for i, (_, ln) in enumerate(lines[:-1]) if LABELED.match(ln) and (re.search(r"\[[A-Z]+-|^\s*Titel des Moduls:", ln) or re.match(r"\s*(nummer|.{0,40}$)", lines[i + 1][1], re.I) and any(re.match(r"\s*nummer\s", x, re.I) for _, x in lines[i + 1:i + 3]))}
    # „Modulname    X“ rechtsbündig beschriftet, darunter „Modultyp“ (Bayreuth)
    hit |= {i for i, (_, ln) in enumerate(lines) if re.match(r"\s*Modulname\s{2,}\S", ln) and any(re.match(r"\s*Modul(typ|nummer)\s", x) for _, x in lines[i + 1:i + 5])}
    # „Modul:   X“ mit englischem Titel „Module:   Y“ darunter (LUH Maschinenbau)
    hit |= {i for i, (_, ln) in enumerate(lines) if re.match(r"\s*Modul:\s{2,}\S", ln) and any(re.match(r"\s*Module:\s{2,}\S", x) for _, x in lines[i + 1:i + 4])}
    return hit if len(hit) >= 5 else set()

AWAY = re.compile(r"voraussetz|vorkenntn|literatur|prerequisite|knowledge|verwend", re.I)


def _loose_title(ln: str) -> str | None:
    """Mathetitel in irgendeiner Spalte: „1  M1 - Ingenieurmathematik 1“, „Modul: MT_01, Mathematik 1“, „Modulbezeichnung  Mathematik für EEI 1“."""
    if re.match(r"\s*•.*\(Teil \d\)", ln):
        return None
    for cell in re.split(r"\s{3,}|\t", ln.strip())[:4]:
        s = re.sub(r"^\d[\d.]*\s+(?=Modul:)|\s*\[[MT]-[A-Z]+-\d+\]?.*$", "", unicodedata.normalize("NFKC", cell).strip())
        s = re.sub(r"^(titel des moduls:?|modul(e|bezeichnung|name|titel)?( \((de|deutsch)\))?|bezeichnung|titel|name|nr\.?)\s*:?\s+", "", s, flags=re.I)
        s = re.sub(r"^(?=[^ ]*\d)[\w.-]{1,14}\s*[,:–-]?\s+(?:[-–]\s+)?", "", s)
        s = re.sub(r"^(?=[^ ]*\d)[\w.-]{1,14}\s*[,:–-]?\s+(?:[-–]\s+)?", "", s)
        s = re.sub(r"\s*\((?=[^)]*[A-Z\d])[\w .-]{1,8}\)$", "", s).strip(" :-–")
        s = re.sub(r"^[BAE]M (?=[A-ZÄÖÜ])|\s+[-–]\s+Vorlesung$", "", s)
        if 6 < len(s) <= 75 and s[0].isupper() and s.count("(") == s.count(")") and not re.search(r"\b[a-zäöü]{3,}$|semester|niveau|reife\b|physik\b", s) and LOOSE_TITLE.match(s) and not NOT_TITLE.search(re.sub(r"\b(für|und|der|in|mit)\b", "", s)) and not re.search(r"[.?!=]|\b(im|zur|zum|von|aus|kenntn\w*|vgl)\b", s):
            return s
    return None


def _item(lines, i) -> bool:
    """Zweiter oder späterer Punkt einer Aufzählung „3.  Komplexe Zahlen / 4.  Differentialgleichungen“."""
    m = re.match(r"\s*([2-9])\.\s", lines[i][1])
    return bool(m and i and re.match(rf"\s*{int(m[1]) - 1}\.\s", lines[i - 1][1]))


def _overview(lines, i) -> bool:
    """Zeile einer Modulliste „2.4  Physik / 2.5  Mathematik 2 / 2.6  Mechanik“ vor dem eigentlichen Modul (Jade)."""
    num = r"\s*\d+\.\d+\s+[A-ZÄÖÜ]"
    return bool(re.match(num, lines[i][1])) and any(0 <= k < len(lines) and re.match(num, lines[k][1]) for k in (i - 1, i + 1))


def _required(lines, i) -> bool:
    """Steht direkt unter „Empfohlene Voraussetzungen“: genanntes Vorwissen, kein Modultitel."""
    above = next((re.split(r"\s{3,}", re.sub(r"^\d{1,2}\s{3,}", "", ln.strip()))[0] for _, ln in reversed(lines[max(0, i - 3):i]) if ln.strip()), "")
    return len(above) < 60 and bool(re.search(r"voraussetz|vorkenntn|vorgeschrieben|prerequisite", above, re.I)) and not re.search(r"modul(name|titel|bezeichnung)", lines[i][1], re.I)


def _loose_content(seg):
    """Inhaltsabschnitt auch in rechten Spalten oder mit mittig gesetzter Beschriftung."""
    short = []
    for i, (page, ln) in enumerate(seg):
        m = INHALT.search(ln)
        if not m or re.search(r"\.{4}|verzeichnis", ln) or i and re.search(r"(lernziele|voraussetzungen) und(\s{3}|$)", seg[i - 1][1], re.I):  # umbrochene Abschnittsüberschrift
            continue
        col = m.start(1) if m.start(1) > 22 else 0  # rechte Spalte: links stehende Angaben abschneiden
        cut = lambda s: s[max(0, col - 2):] if col and not s[max(0, col - 3):col - 1].strip() else ("" if col else s)
        out = []
        if not col:  # Beschriftung steht mittig neben dem Text: nach oben bis zur vorigen Beschriftung
            for pg, up in reversed(seg[max(0, i - 25):i]):
                left = re.split(r"\s{3,}", up.strip())[0]
                if LABELS.search(left) and len(left) < 60 or re.match(r"\s{0,4}\d{1,2}\.? {2,}\S", up):
                    if AWAY.search(left):
                        out = []
                    break
                out.insert(0, (pg, up.strip()))
            else:
                out = []
        out.append((page, ln[m.end():].strip()))
        for pg, nxt in seg[i + 1:i + 60]:
            c = cut(nxt)
            if STOP.match(re.sub(r"^\s*\d{1,2}\.?\s+(?=[A-ZÄÖÜ])", "", c)) and not c.lstrip().startswith(("•", "-", "–", "*")):
                break
            if c.strip() and not re.fullmatch(r"\s*\d{1,3}\s*", c):
                out.append((pg, c.strip()))
        size = sum(len(x) for _, x in out)
        if size >= 120:
            return out
        short = short or (out if size >= 30 else [])  # kurze Fundstelle nur, wenn keine ausführliche folgt
    return short


FITS = [(re.compile(p, re.I), set(a.split())) for p, a in (
    (r"stochasti|statisti|wahrscheinlich|probabil", "stochastics"), (r"differential(rechnung|gleich)|calculus", "analysis multivariable ode"), (r"analysis", "analysis multivariable ode foundations"),
    (r"algebra", "algebra linear_algebra discrete"), (r"numeri", "numerics ode linear_algebra"), (r"diskret|discrete", "discrete foundations algebra"), (r"optimierung", "applied multivariable analysis"))]


@lru_cache(maxsize=1)
def _areas():
    return {x["id"]: x["areaId"] for x in json.loads((config.CATALOG / "mathematics_topics.json").read_text(encoding="utf-8"))["subtopics"]}


def _plausible(name, topics) -> bool:
    """Passt der Inhalt zum Titel? Fängt Überschriften ab, die zum Nachbarmodul geraten sind."""
    want = set().union(*(a for p, a in FITS if p.search(name)))
    ids = {x["topic"] for x in topics if x["kind"] == "module_handbook"}
    return not want or sum(_areas().get(i) in want for i in ids) >= .4 * len(ids)


def _loose(lines, have, inside) -> list[dict]:
    """Zweiter Leseweg für unbekannte Layouts. Das Modul endet, wo sich seine erste Beschriftung wiederholt."""
    found, free = {}, 0
    only = _labeled(lines)
    for i, (page, ln) in enumerate(lines):
        if i < free or (page, ln.strip()) in inside:
            continue  # Zwischenüberschrift im Inhalt eines anderen Moduls
        name = None if only and i not in only or _required(lines, i) else _loose_title(ln) if not re.search(r"(\. ?){4}|\s{3,}\d{1,3}$", ln) or re.search(r"modul", ln, re.I) else None
        if not name or re.search(r" (an|der|des|zu)$", name) or title_key(name) in have or title_key(name) in found:
            continue
        seg = lines[i:i + 150]
        near = [re.split(r"\s{3,}", x.strip())[0][:30] for _, x in seg[1:9]]
        first = re.split(r"\s{3,}", ln.strip())[0][:30]
        mark = first[:16] if first.startswith("Titel des Moduls") else first if re.fullmatch(r"modul(bezeichnung|name|titel).*", first, re.I) else next((c for c in near if LABELS.search(c) or re.match(r"(modul|kennnummer|kürzel|umfang|sprache|dauer|name des|studiengang)", c, re.I)), None)
        if not mark:
            continue
        if first.startswith("Titel des Moduls"):
            seg = seg[:next((k for k in range(1, len(seg)) if seg[k][1].startswith("Titel des Moduls: ")), len(seg))]
        elif re.match(r"\d", mark) is None:
            end = next((k for k in range(12, len(seg)) if re.split(r"\s{3,}", seg[k][1].strip())[0][:30] == mark), len(seg))
            seg = seg[:end]
        content = _loose_content(seg)
        topics = topics_in(content, name) if content else []
        if sum(x["kind"] == "module_handbook" for x in topics) < 2 or not _plausible(name, topics):
            continue
        last = content[-1][1]
        free = i + next((k for k in range(max(1, len(content) - 1), len(seg)) if last in seg[k][1]), 1)
        ids = {x["topic"] for x in topics}
        if any(page - m["page"] <= 2 and len(ids & m["ids"]) / len(ids | m["ids"]) >= .6 for m in found.values()):
            continue  # englischer Titel, Veranstaltungszeile oder Fortsetzung desselben Moduls
        found[title_key(name)] = {"ids": ids, "name": name, "head": name, "page": page, "code": None, "topics": topics, "contents": content, "ects": _ects([x for x in lines[max(0, i - 2):i] if re.search(r"\sCredit Points:\s+\d", x[1])] or seg),  # Magdeburg-Stendal nennt sie über dem Titel
                                 
                                  "responsible": _people(seg, r"(modul)?verantwort(ung|liche?\S*)|modulkoordinat\S*|modulbeauftragte\S*|modulpromotor\S*|modul-koordination|module coordinator|person in charge of module"),
                                  "lecturers": _people(seg, r"dozent\S*|dozierende\S*|lehrende\S*|lecturers?\b"), "duration": _duration(seg)}
    return list(found.values())


def read(text_path: str) -> list[dict]:
    out = _read(text_path)
    # Zwischenüberschrift „5  Lineare Algebra“ im Inhalt eines anderen Moduls ist kein eigenes Modul
    out = [m for m in out if not any(x is not m and x["page"] <= m["page"] and any(pg == m["page"] and re.sub(r"^[\d.\s]+", "", tx).strip() == m["name"] for pg, tx in x["contents"]) for x in out)]
    # Titel ohne Zusätze vergleichen, damit kein Modul doppelt erscheint
    have = {title_key(re.sub(r"\s*\(.*", "", m["name"])) for m in out}
    same = lambda m, x: 0 <= m["page"] - x["page"] <= 2 and len(m["ids"] & (y := {t["topic"] for t in x["topics"]})) >= .6 * len(m["ids"] | y)
    inside = {(p, t.strip()) for m in out for p, t in m["contents"] if t.strip()}
    return out + [m for m in _loose(_lines(text_path), have, inside) if not any(same(m, x) for x in out)]


def _read(text_path: str) -> list[dict]:
    lines, found = _lines(text_path), {}
    for i, (page, ln) in enumerate(lines[:-1]):  # ausdrücklich beschriftete Titel über zwei Zeilen
        nxt = lines[i + 1][1]
        if re.match(r"\s*modul(name|bezeichnung|titel)?\s*:\s*\S", ln, re.I) and len(ln) > 40 and len(nxt.strip()) < 75 and not LABELS.match(nxt.strip()) and not re.search(r"\s{3,}|^\s*(zuordn|name|studien)", nxt.strip(), re.I):
            lines[i] = (page, f"{ln} {nxt.strip()}")
        elif re.match(r"\s*W?P ?\d+ \S", ln) and re.match(r"\s*[a-zäöü]", nxt) and len(nxt.strip()) < 60:
            lines[i] = (page, f"{ln} {nxt.strip()}")
    only = _labeled(lines)
    starts = [i for i, (_, ln) in enumerate(lines) if (not only or i in only) and _title(ln) and not ln.endswith("):") and not (ln.endswith(":") and i and CONTENT.fullmatch(lines[i - 1][1].strip())) and not _required(lines, i) and not _item(lines, i) and not _overview(lines, i)]  # „Analysis (1-dimensional):“ gliedert nur den Inhalt
    for i in starts:
        name = _title(lines[i][1])
        seg = lines[i:i + 130]
        far = isinstance(lines[i][1], _Titled) and any(re.match(r"Kompetenzzuordnung|(?!Englische Modulbezeichnung$).*(Englische|Trimester|\bNr\.)|\s*Modulcode\b", ln, re.I) for _, ln in seg[1:25])  # erste Beschriftung erst weiter unten
        if not isinstance(lines[i][1], _Titled) and len({m[1].lower() for _, ln in seg[:50] for m in LABELS.finditer(ln)}) < 4 or not far and not any(LABELS.search(ln) for _, ln in seg[1:20 if re.match(r"\s*Modul\s{3,}[A-Z]{2,5}\d{4} - ", getattr(lines[i][1], "raw", "")) else 9]) and not (isinstance(lines[i][1], _Titled) and any("Modulname:" in ln for _, ln in seg[1:3])):
            continue
        # Ein anderes Modul beginnt: dort aufhören, sofern dazwischen schon ein Inhaltsabschnitt lag.
        cut = next((k - i for k in starts if k > i + 8 and title_key(_title(lines[k][1])) != title_key(name)), len(seg))
        cut = min([cut] + [k - i for k in only if i < k < i + cut])  # sicher gekennzeichneter nächster Titel
        seg = seg[:cut]
        if re.match(r"\s*\d\.\d+\s{2,}[A-ZÄÖÜ]", lines[i][1]):  # Jade: jedes Modul beginnt mit „2.6  Technische Mechanik“, auch die ohne Mathematik
            seg = seg[:next((k for k in range(8, len(seg)) if re.match(r"\s*\d\.\d+\s{2,}[A-ZÄÖÜ]", seg[k][1])), len(seg))]
        content = _content(seg)
        m = found.setdefault(title_key(name), {"name": name, "code": (re.search(r"\bPN (\d{4,7})\b|\b([A-Z]{2,4}\d{4,8})\b", lines[i][1]) or re.match(r"[A-Z]{2,5}\d{4}", (re.match(r"\s*Modul\s{3,}([A-Z]{2,5}\d{4}) - ", getattr(lines[i][1], "raw", "")) or re.search(r"\(([TW]\d[A-Z]+\d+)\)$", getattr(lines[i][1], "raw", "")) or ["", ""])[1]) or [None])[0], "page": lines[i][0], "head": _squash(getattr(lines[i][1], "raw", lines[i][1]))[:200], "topics": [], "contents": []})
        if content and not m["topics"]:
            m |= {"topics": topics_in(content, name), "contents": content, **({"page": lines[i][0], "ects": None, "responsible": None, "lecturers": None, "duration": None} if lines[i][0] > m["page"] + 5 else {})}  # vorher nur in einer Übersicht genannt
        for key, value in (("ects", _ects([x for x in lines[max(0, i - 2):i + 3] if re.search(r"\d ECTS / \d+ h|\s{10}\d+ C$", x[1])] or seg)), ("responsible", _people(seg, r"(modul)?verantwort(ung|liche?\S*)|modulkoordinat\S*|modulbeauftragte\S*|modulpromotor\S*|modul-koordination|module coordinator|\bresponsible\b|person in charge of module")),
                           ("lecturers", _people(seg, r"dozent\S*|dozierende\S*|lehrende\S*|lecturers?\b|teaching staff")), ("duration", _duration(seg))):
            m[key] = m.get(key) or value
    out = []
    for m in (m for m in found.values() if m["topics"]):
        twin = next((x for x in out if x["contents"] == m["contents"]), None)
        if not twin:
            out.append(m)
        elif len(m["name"]) > len(twin["name"]) and not re.match(r"(Mathematics|Stochastics|Statistics|Linear Algebra|Numerical|Discrete)\b", m["name"]):  # Modulgruppe und Veranstaltung auf derselben Seite
            twin |= {"name": m["name"], "head": m["head"], "page": m["page"]}
    return out


def _proof(text_path, page: int, quote: str, value: float) -> str | None:
    """Zitat für die ECTS-Zahl. In Tabellen steht zwischen Kopf und Zahl oft anderer Text: dann die Zeile mit der Zahl selbst."""
    from .extract import load_text
    from .store import check_quote
    ok = lambda q: len(q) >= 3 and check_quote(text_path, page, q)[0] == "passed"
    if ok(quote):
        return quote
    lines = [ln for p in load_text(text_path) if p["page"] == page for ln in p["text"].splitlines() if ln.strip()]
    for k, ln in enumerate(lines):
        if re.search(r"ECTS|Credit|Leistungspunkte|\bCP\b", ln):
            for nxt in lines[k + 1:k + 5]:
                if re.search(rf"(?<![\d.,]){value:g}(?![\d.,])", nxt):
                    if q := next((q for q in (_squash(nxt), _squash(f"{ln} {nxt}")) if ok(q)), None):
                        return q
    return None


def harvest(con, uni: dict, src: dict, program: str, semester: str, degree: str = "B.Sc.", dry: bool = False, skip: str | None = None) -> list[str]:
    from .store import check_quote, find_lecturer, save
    url, seen, out, records = src["url"], {}, [], []
    base = lambda s: title_key(re.sub(r"\s*\(.*", "", s))
    known = [m | {"ids": {r[0] for r in con.execute("SELECT topic_id FROM topic_evidence WHERE module_id=? AND kind IN ('module_handbook','indirect')", (m["id"],))}}
             for m in rows(con, "SELECT * FROM modules WHERE university_id=?", (uni["id"],))]
    mine = {r[0] for r in con.execute("SELECT module_id FROM topic_evidence WHERE source_id=?", (src["id"],))}  # erneutes Einlesen ersetzt die eigenen Belege
    ev = lambda page, quote, *fields: {"fields": list(fields), "source": url, "page": page, "quote": quote}
    for m in read(src["text_path"]):
        for x in m["topics"]:  # im Dokument stehen Zeilen manchmal verschränkt: dann kürzer zitieren, notfalls weglassen
            line = next((_squash(ln) for _, ln in m["contents"] if x["word"].lower() in ln.lower()), "")[:290]
            x["quote"] = next((q for q in (x["quote"], line, x.pop("word")) if len(q) >= 4 and check_quote(src["text_path"], x["page"], q)[0] == "passed"), None)
        m["topics"] = [x for x in m["topics"] if x["quote"]]
        if skip and re.search(skip, m["name"], re.I):
            continue
        for k in ("responsible", "lecturers"):
            m[k] = _full_names(con, uni["id"], m.get(k))
        if m.get("ects"):
            quote = _proof(src["text_path"], m["ects"][1], m["ects"][2], m["ects"][0])
            m["ects"] = (m["ects"][0], m["ects"][1], quote) if quote else None
        ids, name, same = {t["topic"] for t in m["topics"]}, m["name"], False
        code = (m["code"] or "").removeprefix("PN ") or None
        like = [x for x in known if (code and x["code"] == code) or base(x["name"]) == base(name)]
        old = max(like, key=lambda x: len(ids & x["ids"]) / max(1, len(ids | x["ids"])), default=None)
        staff = lambda names: {person_key(n) for n in names}
        shared = old and m.get("responsible") and staff(x[1] for x in m["responsible"][1]) & staff(n for r, in con.execute("SELECT responsible FROM module_versions WHERE module_id=? AND responsible IS NOT NULL", (old["id"],)) for n in json.loads(r))
        if own := [x for x in like if x["id"] in mine]:
            name = own[0]["name"]
        elif old and ((code and old["code"] == code) or re.search(r"\bfür\b", name) and title_key(old["name"]) == title_key(name) and ids & old["ids"] or len(ids & old["ids"]) / max(1, len(ids | old["ids"])) >= (.5 if shared else .7)):
            same, name = True, old["name"]
        elif bare := next((x for x in like if not x["ids"] and title_key(x["name"]) in (title_key(name), title_key(f"{name} ({program})")) and (len(name) > 15 or con.execute("SELECT 1 FROM module_programs mp JOIN programs p ON p.id=mp.program_id WHERE mp.module_id=? AND p.name=?", (x["id"], program)).fetchone())), None):
            name = bare["name"]  # bisher nur dem Namen nach bekannt: Themen dort ergänzen
        elif any(title_key(x["name"]) == title_key(name) for x in like):  # gleicher Name, anderer Inhalt: eigenes Modul des Studiengangs
            name = f"{name} ({program})"
        resp, lect = m.get("responsible"), m.get("lecturers")
        out.append(f"S. {m['page']:>3} {name} | ECTS {m['ects'][0]:g}" .replace("ECTS 0", "ECTS –") if m.get("ects") else f"S. {m['page']:>3} {name} | ECTS –")
        out[-1] += f" | {', '.join(x[1] for x in resp[1]) if resp else '–'} | {m['duration'][0] if m.get('duration') else '–'} min | " + ("wie vorhandenes Modul" if same else " ".join(t["topic"] + ("*" if t["kind"] == "indirect" else "") for t in m["topics"]))
        records.append({"type": "module", "name": name, **({"code": code} if code and not same else {}), "programs": [{"name": program, "degree": degree}], "evidence": [ev(m["page"], m["head"], *(["name", "code"] if code and not same else ["name"]))]})
        if same:
            continue
        v = {"type": "module_version", "module": name, "version": semester, "contents": [_squash(t).lstrip("•- ")[:200] for _, t in m["contents"] if len(t.strip()) > 3][:40],
             "evidence": [ev(m["contents"][0][0], _squash(next(t for _, t in m["contents"] if len(t.strip()) > 8))[:290], "contents")]}
        if m.get("ects"):
            v["ects"] = m["ects"][0]
            v["evidence"].append(ev(m["ects"][1], m["ects"][2], "ects"))
        if m.get("duration"):
            v["exam_duration_min"] = m["duration"][0]
            v["evidence"].append(ev(m["duration"][1], m["duration"][2], "exam_duration_min"))
        for key, who in (("responsible", resp), ("lecturers", lect)):
            if who:
                v[key] = [x[1] for x in who[1]]
                v["evidence"].append(ev(who[0], who[1][0][2], key))
                for title, n, raw in who[1]:
                    if " " not in n or find_lecturer(con, uni["id"], n):
                        continue  # nur Nachname: keine Person anlegen; bekannte Personen nicht doppelt belegen
                    seen.setdefault(person_key(n), {"type": "lecturer", "name": n, "evidence": [ev(who[0], raw, "name", *(["academic_title"] if title else []))]} | ({"academic_title": title} if title else {}))
        records.append(v)
        for kind in ("module_handbook", "indirect"):
            if items := [{k: x for k, x in t.items() if k != "kind"} for t in m["topics"] if t["kind"] == kind]:
                records.append({"type": "topics", "module": name, "source": url, "kind": kind, "semester": semester, "items": items})
    if dry or not records:
        return out or ["Kein Mathematikmodul erkannt"]
    records = list(seen.values()) + records
    with tx(con):
        names = [r["name"] for r in records if r["type"] == "module"]  # mit --skip bleiben die Belege der übersprungenen Module erhalten
        only = f" AND module_id IN (SELECT id FROM modules WHERE university_id=? AND name IN ({','.join('?' * len(names))}))" if skip else ""
        con.execute(f"DELETE FROM topic_evidence WHERE source_id=? AND review_note LIKE 'automatisch:%'{only}", (src["id"], *((uni["id"], *names) if skip else ())))
    last = [con.execute(f"SELECT COALESCE(MAX(id),0) FROM {t}").fetchone()[0] for t in ("evidence", "topic_evidence")]
    res = save(con, json.dumps({"university": uni["slug"], "records": records}, ensure_ascii=False))
    note = "automatisch: Begriff und Wert stehen im Zitat aus dem offiziellen Handbuch"
    with tx(con):
        for table, start in zip(("evidence", "topic_evidence"), last):
            con.execute(f"UPDATE {table} SET review='verified',review_note=? WHERE id>? AND source_id=? AND quote_check='passed'", (note, start, src["id"]))
        con.execute("UPDATE sources SET status='analyzed',analyzed_at=COALESCE(analyzed_at,?) WHERE id=?", (now(), src["id"])) if "analyzed_at" in src else \
            con.execute("UPDATE sources SET status='analyzed' WHERE id=?", (src["id"],))
        con.execute("UPDATE documents SET semester=COALESCE(semester,?),quality=CASE WHEN COALESCE(quality,'') IN ('','unverified') THEN 'official_university' ELSE quality END WHERE id=(SELECT document_id FROM sources WHERE id=?)", (semester, src["id"]))
    return out + [f"Gespeichert: {len(records)} Einträge, {len(res['warnings'])} Hinweise"] + [f"  {w}" for w in res["warnings"][:5]]
