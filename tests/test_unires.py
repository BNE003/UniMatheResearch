import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ["UNIRES_DATA"] = tempfile.mkdtemp(prefix="unires-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from unires import archive, config, db, exam_dates, export, extract, gaps, harvest, hunt, origins, papers, profiles, store  # noqa: E402
from unires.fetch import _is_roster, add_source, import_local  # noqa: E402
from unires.textutil import person_key, quote_in_text, semester_key  # noqa: E402
from unires.validate import validate  # noqa: E402

URL = "https://example.org/mhb.pdf"


TOPIC = "partial_integration"


def module(**kw):
    return {"type": "module", "name": "Mathematik I", "code": "M1", "programs": [{"name": "Informatik", "degree": "B.Sc.", "semester": 1}],
            "evidence": [{"fields": ["name"], "source": URL, "page": 1, "quote": "Mathematik I, schriftliche Prüfung"}], **kw}


def version(minutes=90, v="WiSe 2026/27", quote="schriftliche Prüfung 90 Minuten", src=URL, **kw):
    return {"type": "module_version", "module": "M1", "version": v, "exam_duration_min": minutes,
            "evidence": [{"fields": ["exam_duration_min"], "source": src, "quote": quote}], **kw}


def lecturer(name="Anna Muster"):
    return {"type": "lecturer", "name": name, "evidence": [{"fields": ["name"], "source": URL, "quote": "Mathematik I, Klausur"}]}


def topics(kind, topic=TOPIC, src=URL, **kw):
    item = {"topic": topic, "quote": "Klausur 60 Minuten", **{k: kw.pop(k) for k in ("emphasis", "quote") if k in kw}}
    return {"type": "topics", "module": "M1", "source": src, "kind": kind, "semester": "SoSe 2026", "items": [item], **kw}


class Base(unittest.TestCase):
    def setUp(self):
        for f in config.DB_PATH.parent.glob("research.sqlite*"):
            f.unlink()
        self.con = db.connect()
        self.addCleanup(self.con.close)
        self.uni = store.add_university(self.con, "Hochschule Test", state="Bayern")
        store._pages.cache_clear()
        self.source(URL)

    def source(self, url, quality="official_university"):
        """Jede Adresse ist ein eigenes Dokument mit demselben Testtext."""
        key = f"d{abs(hash(url))}"
        name = extract.save_text(key, [{"page": 1, "text": "Mathematik I, schriftliche Prü-\nfung 90 Minuten"},
                                       {"page": 2, "text": "Mathematik I, Klausur 60 Minuten"}])
        (config.DOWNLOADS / f"{key}.pdf").write_bytes(b"%PDF-1.4 " + key.encode())
        add_source(self.con, url, self.uni["id"], "modulhandbuch")
        self.con.execute("INSERT INTO documents(sha256,path,text_path,university_id,quality,type,created_at) VALUES(?,?,?,?,?,'modulhandbuch','x')",
                         (key, f"_cache/{key}.pdf", name, self.uni["id"], quality))
        self.con.execute("UPDATE sources SET document_id=(SELECT id FROM documents WHERE sha256=?),status='fetched' WHERE url=?", (key, url))

    def save(self, *recs):
        return store.save(self.con, json.dumps({"university": "hochschule-test", "records": list(recs)}))

    def one(self, sql):
        return self.con.execute(sql).fetchone()[0]

    def profile(self, ptype="module_general", topic=TOPIC):
        self.con.execute("UPDATE topic_evidence SET review='verified' WHERE review='open'")
        profiles.build(self.con, self.uni["id"])
        r = self.con.execute("SELECT t.* FROM profile_topics t JOIN profiles p ON p.id=t.profile_id WHERE p.profile_type=? AND t.topic_id=?", (ptype, topic)).fetchone()
        return dict(r) if r else None


class TextTests(unittest.TestCase):
    def test_quote_numbers_must_match(self):
        t = "Die schriftliche Prüfung dauert insgesamt 90 Minuten"
        self.assertTrue(quote_in_text("schriftliche  Prüfung dauert insgesamt 90 Minuten", t))
        self.assertFalse(quote_in_text("schriftliche Prüfung dauert insgesamt 60 Minuten", t))

    def test_split_umlauts(self):
        for broken in ("Grundlagen fu\u00a8r Pru\u00a8fung", "Grundlagen f\u00a8ur Pr\u00a8ufung", "Grundlagen fu\u0308r Pru\u0308fung"):
            self.assertTrue(quote_in_text("Grundlagen für Prüfung", broken))

    def test_person_key(self):
        self.assertEqual(person_key("Prof. Dr.-Ing. Müller, Anna"), person_key("Anna Müller"))

    def test_semester_order(self):
        o = ["SoSe 2025", "WiSe 2025/26", "SoSe 2026", "WiSe 2026/27"]
        self.assertEqual(sorted(reversed(o), key=semester_key), o)


    def test_student_lists_are_recognised(self):
        self.assertTrue(_is_roster("Anmeldungen " + " ".join(str(2500000 + i) for i in range(40))))
        self.assertFalse(_is_roster("Mathematik II Klausur 90 Minuten " * 30 + "2500000"))


class StoreTests(Base):
    def test_invented_quote_saves_nothing(self):
        bad = module(evidence=[{"fields": ["name"], "source": URL, "quote": "Diese Aussage steht nirgendwo im Text"}])
        with self.assertRaises(store.UserError):
            self.save(module(), bad)
        self.assertEqual(self.one("SELECT COUNT(*) FROM modules"), 0)

    def test_page_is_corrected_and_save_is_idempotent(self):
        m = module(evidence=[{"fields": ["name"], "source": URL, "page": 2, "quote": "schriftliche Prüfung 90 Minuten"}])
        r = self.save(m)
        self.save(m)
        self.assertIn("Seite korrigiert 2 -> 1", r["warnings"][0])
        self.assertEqual((self.one("SELECT COUNT(*) FROM modules"), self.one("SELECT COUNT(*) FROM evidence")), (1, 1))

    def test_versions_stay_separate(self):
        self.save(module(), version(), version(60, "WiSe 2020/21", "Klausur 60 Minuten"))
        self.assertEqual([r[0] for r in self.con.execute("SELECT exam_duration_min FROM module_versions ORDER BY id")], [90, 60])
        self.assertFalse(any("Widerspruch" in e for e in validate(self.con, self.uni)["errors"]))

    def test_shared_module_is_stored_once(self):
        self.save(module(), module(programs=[{"name": "Künstliche Intelligenz", "degree": "B.Sc."}]))
        self.assertEqual((self.one("SELECT COUNT(*) FROM modules"), self.one("SELECT COUNT(*) FROM module_programs")), (1, 2))

    def test_conflict_and_rejection(self):
        self.source(URL + "2")
        self.save(module(), version(), version(60, quote="Klausur 60 Minuten", src=URL + "2"))
        self.assertTrue(any("Widerspruch" in e for e in validate(self.con, self.uni)["errors"]))
        store.review(self.con, [str(self.one("SELECT id FROM evidence WHERE value='60'"))], "rejected", "alt")
        self.assertEqual(self.one("SELECT exam_duration_min FROM module_versions"), 90)

    def test_manual_correction_survives_research(self):
        self.save(module(), version())
        store.override(self.con, "module_version", 1, "exam_duration_min", 120, "Aushang")
        r = self.save(version())
        self.assertEqual(self.one("SELECT exam_duration_min FROM module_versions"), 120)
        self.assertIn("nicht überschrieben", r["warnings"][0])

    def test_unknown_topic_and_unknown_lecturer_are_rejected(self):
        self.save(module())
        for bad in (topics("module_handbook", "gibt_es_nicht"), topics("exercise_sheet", lecturer="Nie Gesehen")):
            with self.assertRaises(store.UserError):
                self.save(bad)
        self.assertEqual(self.one("SELECT COUNT(*) FROM topic_evidence"), 0)

    def test_roles_and_late_linking(self):
        off = {"type": "offering", "module": "M1", "semester": "WiSe 2026/27", "lecturers": [{"name": "Muster", "role": "examiner"}],
               "evidence": [{"fields": ["lecturers"], "source": URL, "quote": "Mathematik I, Klausur"}]}
        self.save(module(), off, lecturer())
        self.assertEqual(tuple(self.con.execute("SELECT name,role,lecturer_id FROM offering_lecturers").fetchone()), ("Anna Muster", "examiner", 1))
        self.save(lecturer("Bernd Muster"))
        self.assertIsNone(store.find_lecturer(self.con, self.uni["id"], "Muster"))

    def test_import_own_file(self):
        import pymupdf
        f = config.BASE / "eigene.pdf"
        d = pymupdf.open()
        d.new_page().insert_text((50, 80), "Probeklausur Mathematik I, Bearbeitungszeit 90 Minuten, erlaubte Hilfsmittel siehe Aushang und weitere Angaben der Lehrperson")
        d.save(f)
        r = import_local(self.con, f, self.uni["id"], "probeklausur", None)
        self.assertTrue(import_local(self.con, f, self.uni["id"], "probeklausur", None)["duplicate"])
        self.save(module(), topics("practice_exam", src=r["url"], quote="Bearbeitungszeit 90 Minuten"))
        self.assertEqual(self.one("SELECT quote_check FROM topic_evidence"), "passed")

    def test_file_document(self):
        self.save(module(), lecturer())
        a = {"module": "M1", "lecturer": "Muster", "program": "Informatik BSc", "semester": "SoSe 2021", "type": "probeklausur", "title": "Probeklausur"}
        r = archive.file(self.con, self.uni, URL, **a)
        self.assertEqual(r["path"], "DE/Bayern/Hochschule_Test/Informatik_BSc/Mathematik_I/Muster/Probeklausuren/2021_SS_Mathematik_I_Muster_Probeklausur.pdf")
        self.assertTrue((config.DOCUMENTS / r["path"]).exists())
        self.assertEqual(archive.file(self.con, self.uni, URL, **a)["path"], r["path"])

    def test_similar_name_is_not_same_university(self):
        store.add_university(self.con, "Technische Universität München", state="Bayern")
        with self.assertRaises(store.UserError):
            store.resolve(self.con, "Universität München")


    def test_initial_and_full_name_are_one_person(self):
        self.save(lecturer("Anna Muster"), lecturer("A. Muster"), lecturer("Bernd Muster"))
        self.assertEqual([r[0] for r in self.con.execute("SELECT name FROM lecturers ORDER BY id")], ["Anna Muster", "Bernd Muster"])

    def test_foreign_series_is_blocked_before_download(self):
        from types import SimpleNamespace as NS
        from unires.cli import check_foreign
        self.con.execute("UPDATE universities SET website='https://www.example.org'")
        store.plan(self.con, [self.uni["id"]])
        ask = lambda urls, why=None, counts=False: check_foreign(self.con, self.uni["id"], NS(urls=urls, why=why, counts=counts, module=None))
        ask(["https://math.example.org/blatt1.pdf"])
        far = [f"https://uni-fern.de/blatt{i}.pdf" for i in range(3)]
        for urls, why in ((far[:1], None), (far, "Stil der Aufgaben")):
            with self.assertRaises(store.UserError):
                ask(urls, why)
        ask(far[:2], "Stil der Aufgaben")
        ask(far, counts=True)


class HuntTests(Base):
    def test_dashboard_views_load(self):
        from unires import dashboard
        self.save(module(), version(), topics("module_handbook"))
        store.plan(self.con, [self.uni["id"]], "fast")
        d = dashboard.overview(self.con)
        self.assertEqual((d["stats"][0]["modules"], d["kpis"]["Module"]), (1, 1))
        self.assertEqual(dashboard.module(self.con, d["modules"][0]["id"])["finds"], [])
        self.assertIn("exams", dashboard.dates(self.con))
        self.assertIn("gaps", dashboard.content(self.con))

    def test_filter_spares_exams(self):
        day = date(2026, 12, 1)
        skip = lambda u, t: hunt.skip_reason("https://x.de/" + u, None, t, day)
        self.assertIn("Verwaltungsdokument", skip("3_Aenderungssatzung_IF.pdf", "spo"))
        self.assertIn("veraltet", skip("Modulhandbuch_WS2019.pdf", "modulhandbuch"))
        for u, t in (("Modulhandbuch_SoSe2026.pdf", "modulhandbuch"), ("Klausur_WS08.pdf", "altklausur"), ("Blatt3_2011.pdf", "uebungsblatt"), ("Pruefungsplan_WS26-27.pdf", "pruefungsplan")):
            self.assertIsNone(skip(u, t), u)

    def test_repeated_search_is_answered_from_cache(self):
        ask = {"tool_name": "WebSearch", "tool_input": {"query": "Muster Mathe 1 Klausur"}}
        self.assertIsNone(hunt.hook(self.con, {**ask, "hook_event_name": "PreToolUse"}))
        hunt.hook(self.con, {**ask, "hook_event_name": "PostToolUse", "tool_response": {"results": ['Links: [{"title":"SS21 Mathe1","url":"https://scribd.com/document/1/x"}]']}})
        r = hunt.hook(self.con, {"tool_name": "WebSearch", "tool_input": {"query": "klausur mathe 1 MUSTER"}, "hook_event_name": "PreToolUse"})
        self.assertEqual(r["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("scribd.com/document/1/x", r["hookSpecificOutput"]["permissionDecisionReason"])

    def test_plan_uses_short_names_and_skips_done_searches(self):
        self.save(module(), version(responsible=["Anna Muster"], evidence=[{"fields": ["exam_duration_min", "responsible"], "source": URL, "quote": "schriftliche Prüfung 90 Minuten"}]))
        m = store.find_module(self.con, self.uni["id"], "M1")
        uni = store.resolve(self.con, self.uni["slug"])
        first = hunt.plan(self.con, uni, m)["todo"]
        self.assertEqual(len(first), hunt.budget()["exam"])
        self.assertIn("Muster Mathe 1", first[0]["query"])
        hunt.log_search(self.con, first[0]["query"], [], first[0]["allowed_domains"], uni["id"], m["id"])
        self.assertNotIn(first[0], hunt.plan(self.con, uni, m)["todo"])

    def test_find_without_download_is_kept_and_listed(self):
        self.save(module())
        with self.assertRaises(store.UserError):
            hunt.find(self.con, self.uni, "https://studydrive.net/d/1", module="M1", type="altklausur", access="login_required")
        hunt.find(self.con, self.uni, "https://studydrive.net/d/1", module="M1", type="altklausur", access="login_required", title="Klausur SS19", note="Anmeldung nötig")
        hunt.write_sources(self.con, self.uni)
        text = next((config.BASE / "reports" / "modules").rglob("exam_sources.md")).read_text()
        self.assertIn("[Klausur SS19](https://studydrive.net/d/1)", text)
        self.assertIn("Anmeldung nötig", text)

    def test_platform_page_drops_uploader(self):
        from unires.fetch import platform_text
        page = "SS21 Mathe2 | PDF\nHochgeladen von\nErika Beispiel\nAls PDF herunterladen\nHerunterladen\n" + "Aufgabe 1 Grenzwerte " * 20 + "\nDas könnte Ihnen auch gefallen\nFremdes"
        got = platform_text("https://de.scribd.com/document/1/x", page)
        self.assertIn("Aufgabe 1", got)
        for bad in ("Erika", "Fremdes"):
            self.assertNotIn(bad, got)

    def test_auto_review_accepts_only_clear_official_evidence(self):
        self.con.execute("UPDATE universities SET website='https://www.example.org' WHERE id=?", (self.uni["id"],))
        far = "https://fremd.net/x.pdf"
        self.source(far)
        self.save(module(), version(), topics("indirect"), topics("module_handbook", topic="continuity"), topics("practice_exam", src=far))
        r = hunt.auto_review(self.con, store.resolve(self.con, self.uni["slug"]))
        left = " ".join(r["open"])
        self.assertIn("continuity", left)  # Zitat nennt das Thema nicht
        self.assertIn("practice_exam", left)
        self.assertNotIn("exam_duration_min", left)

    def test_fast_mode_has_two_phases(self):
        store.plan(self.con, [self.uni["id"]])
        store.plan(self.con, [self.uni["id"]], "fast")
        self.assertEqual({t["phase"] for t in store.tasks(self.con, [self.uni["id"]])}, {"fast", "exams"})
        self.assertEqual([r["phase"] for r in store.ready(self.con, [self.uni["id"]])], ["fast"])


class ProfileTests(Base):
    def setUp(self):
        super().setUp()
        self.save(module(), lecturer())

    def test_handbook_only_is_standard_without_lecturer_profile(self):
        self.save(topics("module_handbook"))
        p = self.profile()
        self.assertEqual((p["intensity"], p["evidence_status"]), (2, "supported"))
        self.assertIsNone(self.profile("lecturer_specific"))

    def test_sheet_and_exam_make_it_intensive_for_that_lecturer(self):
        self.source(URL + "s", "official_lecturer")
        self.con.execute("UPDATE sources SET type='uebungsblatt' WHERE url=?", (URL + "s",))
        self.save(topics("module_handbook"), topics("exercise_sheet", src=URL + "s", lecturer="Anna Muster"), self.exam())
        p = self.profile("lecturer_specific")
        self.assertEqual((p["intensity"], p["evidence_status"]), (3, "confirmed"))

    def test_material_from_other_university_never_counts(self):
        self.save(topics("module_handbook"), topics("other_institution", "substitution", lecturer="Anna Muster"))
        self.assertIsNone(self.profile(topic="substitution"))
        self.assertIsNone(self.profile("lecturer_specific"))

    def test_umbrella_term_is_only_inferred(self):
        self.save(topics("indirect"))
        p = self.profile()
        self.assertEqual((p["intensity"], p["evidence_status"]), (2, "inferred"))
        self.assertEqual(p["trust"], "low")

    def test_handbook_editions_are_one_source(self):
        self.save(topics("module_handbook"))
        one = self.profile()["trust"]
        self.source(URL + "alt")
        self.save(topics("module_handbook", src=URL + "alt"))
        p = self.profile()
        self.assertEqual((p["trust"], p["evidence_status"], p["independent_sources"]), (one, "supported", 1))

    def exam(self, points=60):
        return {"type": "exam", "module": "M1", "title": "Probeklausur", "exam_type": "official_practice_exam", "lecturer": "Anna Muster", "points": 60,
                "questions": [{"number": "1", "description": "Integral berechnen", "points": points, "topics": [{"topic": TOPIC}]}],
                "evidence": [{"fields": ["points"], "source": URL, "quote": "Klausur 60 Minuten"}]}

    def test_practice_exam_never_counts_as_real_exam(self):
        self.save(self.exam())
        s = profiles.exam_stats(self.con, 1, None)
        self.assertEqual(s["counts"], {"official_practice_exam": 1})
        self.assertNotIn("past", s["topics"][TOPIC])

    def test_points_must_add_up(self):
        self.save(self.exam(50))
        self.assertTrue(any("Aufgabenpunkte 50 statt 60" in e for e in validate(self.con, self.uni)["errors"]))

    def test_excluded_and_conflicting(self):
        self.save(topics("excluded"))
        self.assertEqual(self.profile()["intensity"], 0)
        self.save(topics("module_handbook"))
        p = self.profile()
        self.assertEqual(p["evidence_status"], "conflicting")
        self.assertNotEqual(p["intensity"], 0)

    def test_unreviewed_evidence_is_ignored_and_override_wins(self):
        self.save(topics("module_handbook"))
        self.assertEqual(profiles.build(self.con, self.uni["id"]), {})
        store.override_intensity(self.con, 1, None, TOPIC, 3, "eigene Erfahrung")
        p = self.profile()
        self.assertEqual((p["intensity"], p["overridden"]), (3, 1))

    def test_export_has_no_task_text_and_valid_app_ids(self):
        self.save(topics("module_handbook"), self.exam(), version())
        self.profile()
        out = config.EXPORTS / "t"
        export.export(self.con, [self.uni], out)
        raw = (out / "universities" / "hochschule-test.json").read_text(encoding="utf-8")
        self.assertNotIn("Integral berechnen", raw)
        app = {t["id"] for t in json.loads((config.CATALOG / "unimathe_topics.json").read_text(encoding="utf-8"))["topics"]}
        prof = json.loads(raw)["modules"][0]["profiles"][0]
        self.assertTrue(prof["appPlan"] and {t["topicId"] for t in prof["appPlan"]} <= app)

    def test_export_keeps_surname_only_lecturers(self):
        ev = [{"fields": ["responsible"], "source": URL, "quote": "schriftliche Prüfung 90 Minuten"}]
        self.save(topics("module_handbook"), version() | {"responsible": ["Beispielberg", "N.N."], "evidence": ev})
        self.profile()
        out = config.EXPORTS / "t"
        export.export(self.con, [self.uni], out)
        doc = json.loads((out / "universities" / "hochschule-test.json").read_text(encoding="utf-8"))
        self.assertIn({"id": "beispielberg", "name": "Beispielberg", "title": None, "surnameOnly": True}, doc["lecturers"])
        self.assertEqual([x["id"] for x in doc["modules"][0]["lecturers"]], ["beispielberg"])

    def test_export_lists_handbook_lecturers_with_own_role(self):
        ev = [{"fields": ["exam_duration_min", "responsible", "lecturers"], "source": URL, "quote": "schriftliche Prüfung 90 Minuten"}]
        self.save(topics("module_handbook"), lecturer(), version(v="SoSe 2026", responsible=["Anna Muster"], lecturers=["Anna Muster"], evidence=ev))
        self.profile()
        out = config.EXPORTS / "t2"
        export.export(self.con, [self.uni], out)
        d = json.loads((out / "universities" / "hochschule-test.json").read_text(encoding="utf-8"))
        self.assertEqual(d["modules"][0]["lecturers"], [{"id": "anna-muster", "roles": [
            {"role": "handbook_lecturer", "lastSemester": "SoSe 2026"}, {"role": "responsible", "lastSemester": "SoSe 2026"}]}])
        self.assertEqual([l["name"] for l in d["lecturers"]], ["Anna Muster"])

    def test_compact_export_leaves_out_what_the_app_computes(self):
        ev = [{"fields": ["responsible"], "source": URL, "quote": "schriftliche Prüfung 90 Minuten"}]
        self.save(topics("module_handbook"), version() | {"responsible": ["Beispielberg"], "evidence": ev})
        self.profile()
        out, f = config.EXPORTS / "t3", config.EXPORTS / "t3.json"
        export.export(self.con, [self.uni], out)
        self.assertEqual(export.compact(out, f)["modules"], 1)
        u = json.loads(f.read_text(encoding="utf-8"))["universities"][0]
        self.assertEqual(set(u), {"id", "name", "shortName", "city", "programs", "lecturers", "modules"})
        self.assertIs(u["lecturers"][0]["surnameOnly"], True)
        prof = u["modules"][0]["profiles"][0]
        self.assertEqual(set(prof), {"profileType", "lecturerId", "topics", "examProfile"})
        self.assertEqual(set(prof["topics"][0]), {"topicId", "intensity", "trust"})

    def test_plan_skips_marginal_mentions(self):
        plan = profiles.app_plan([{"topic_id": "recursion", "intensity": 2}])
        self.assertEqual([p["topicId"] for p in plan], ["1.3"])

    def test_learning_order_respects_prerequisites(self):
        o = profiles.topic_order()
        for t in store.catalog().values():
            self.assertTrue(all(o[q] < o[t["id"]] for q in t["prerequisites"]))


    def test_missing_basics_become_marked_repetition(self):
        plan = profiles.learning_plan([{"topic_id": "eigenvalues", "intensity": 2, "evidence_status": "supported"}])
        kinds = [(p["type"], p["topicId"]) for p in plan]
        own = kinds.index(("module_topic", "3.5"))
        pre = [p for p in plan if p["type"] == "prerequisite" and p["required"]]
        self.assertIn("determinant_computation", [t for p in pre for t in p["topicIds"]])
        self.assertTrue(all(plan.index(p) < own for p in pre))
        self.assertTrue(all("intensity" not in p for p in pre))

    def test_requested_dependencies_exist(self):
        c, order = store.catalog(), profiles.topic_order()

        def needs(t):
            return {q for d in c[t]["prerequisites"] for q in ({d} | needs(d))}
        for topic, basis in (("eigenvalues", "determinant_computation"), ("eigenvectors", "linear_system_solvability"), ("diagonalization", "eigenvalues"), ("diagonalization", "eigenvectors"),
                             ("taylor_polynomials", "higher_derivatives"), ("partial_fractions", "factorization"), ("improper_integrals", "limits_functions"), ("gram_schmidt", "dot_product")):
            self.assertIn(basis, needs(topic), topic)
            self.assertLess(order[basis], order[topic])

    def test_same_description_counts_once_across_modules(self):
        text = "inhalte lineare gleichungssysteme matrizen determinanten eigenwerte und vektorräume mit anwendungen in der informatik " * 2
        other = "inhalte wahrscheinlichkeitsrechnung verteilungen schätzer testverfahren regression und stichproben in der betriebswirtschaft " * 2
        self.assertGreaterEqual(origins.similarity(text, text.replace("matrizen", "matrix")), origins.IDENTICAL)
        self.assertLess(origins.similarity(text, other), origins.REVISED)
        self.save(*(module(name=f"Modul {i}", code=f"X{i}") for i in range(2, 6)))
        ids = [r[0] for r in self.con.execute("SELECT id FROM modules WHERE code LIKE 'X%' ORDER BY id")]
        for mid, t in zip(ids, (text, text, other, "kurz")):
            self.con.execute("INSERT INTO description_versions(module_id,source_id,semester,change,text) VALUES(?,1,'SoSe 2026','first',?)", (mid, t))
        self.assertEqual(origins.module_groups(self.con), dict(zip(ids, (ids[0], ids[0], ids[2], ids[3]))))


class DateTests(Base):
    ROW = {"title": "Mathematik I", "programs": ["Informatik"], "examiners": ["Muster"], "second_examiners": [], "status": "confirmed", "date": "2027-01-28", "start_time": "10:30",
           "duration_min": 60, "exam_form": "Klausur", "page": 2, "quote": "Mathematik I, Klausur 60 Minuten", "agrees": True, "code": None, "room": "A1", "aids": None, "aids_note": None, "attempt": None}

    def setUp(self):
        super().setUp()
        self.save(module(), lecturer())
        self.con.execute("UPDATE universities SET website='https://example.org'")
        self.uni = store.resolve(self.con, "hochschule-test")

    def ingest(self, *rows, url=URL, stand="2026-12-15", **kw):
        if not self.con.execute("SELECT 1 FROM sources WHERE url=?", (url,)).fetchone():
            self.source(url)
        src = dict(self.con.execute("SELECT s.*,d.text_path,d.quality FROM sources s JOIN documents d ON d.id=s.document_id WHERE s.url=?", (url,)).fetchone())
        return exam_dates.ingest(self.con, self.uni, src, "WiSe 2026/27", [{**self.ROW, **r} for r in rows], stand, **kw)

    def only(self):
        ls = exam_dates.listing(self.con, today=date(2026, 12, 25))
        self.assertEqual(len(ls), 1)
        return ls[0]

    def test_cells(self):
        self.assertEqual([exam_dates.parse_date(s) for s in ("Do 2027-01-28", "26.01.27", "31.02.2027", "KW 4")], ["2027-01-28", "2027-01-26", None, None])
        self.assertTrue(exam_dates.in_period("2027-02-01", "WiSe 2026/27"))
        self.assertFalse(exam_dates.in_period("2027-07-01", "WiSe 2026/27"))

    def test_repeat_run_changes_nothing(self):
        self.assertEqual(self.ingest({})["new"], 1)
        self.assertEqual(self.ingest({})["unchanged"], 1)
        e = self.only()
        self.assertEqual((e["starts_at"], e["end_time"], e["changes"], e["registration_deadline"]), ("2027-01-28T10:30:00+01:00", "11:30", [], None))

    def test_rereading_the_same_plan_does_not_question_manual_dates(self):
        self.ingest({})
        before = self.only()["review"]
        self.assertEqual(self.ingest()["missing"], 0)
        self.assertEqual(self.only()["review"], before)

    def test_shared_exam_in_two_plans_is_one_date(self):
        self.ingest({})
        self.assertEqual(self.ingest({"programs": ["Elektrotechnik"]}, url="https://example.org/plan-et.pdf", stand=None)["merged"], 1)
        e = self.only()
        self.assertEqual(({p["label"] for p in e["programs"]}, len(e["sources"])), ({"Informatik", "Elektrotechnik"}, 2))

    def test_move_is_recorded_and_disappearance_is_no_cancellation(self):
        self.ingest({})
        self.assertEqual(self.ingest({"date": "2027-02-02"}, stand="2027-01-05")["changed"], 1)
        e = self.only()
        self.assertEqual((e["date"], e["status"], e["changes"][0]["old"], e["changes"][0]["new"]), ("2027-02-02", "postponed", "2027-01-28", "2027-02-02"))
        self.assertEqual(self.ingest(stand="2027-01-10")["missing"], 1)
        self.assertEqual((self.only()["review"], self.only()["status"]), ("open", "postponed"))

    def test_retake_is_its_own_exam(self):
        self.ingest({})
        self.assertEqual(self.ingest({"date": "2027-03-30", "attempt": "retake"}, stand="2027-01-05")["new"], 1)
        self.assertEqual({e["status"] for e in exam_dates.listing(self.con, today=date(2026, 12, 25))} & {"postponed"}, set())

    def test_older_plan_never_wins(self):
        self.ingest({"date": "2027-02-02"}, stand="2027-01-05")
        self.ingest({}, stand="2026-12-15")
        self.assertEqual(self.only()["date"], "2027-02-02")

    def test_contradiction_is_shown_and_not_exported(self):
        self.ingest({})
        self.assertEqual(self.ingest({"start_time": "13:00"}, url="https://example.org/plan-et.pdf")["conflicting"], 1)
        self.assertEqual(self.only()["status"], "conflicting")
        self.assertEqual(export.exam_dates(self.con, date(2026, 12, 25)), [])

    def test_manual_correction_survives_new_plan(self):
        self.ingest({})
        exam_dates.correct(self.con, 1, "start_time", "14:00", "Aushang")
        self.ingest({"start_time": "08:00"}, stand="2027-01-05")
        e = self.only()
        self.assertEqual((e["start_time"], e["end_time"], e["overridden"]), ("14:00", "15:00", ["start_time"]))
        for bad in (("date", "28.01.2027"), ("status", "past"), ("id", "3")):
            with self.assertRaises(store.UserError):
                exam_dates.correct(self.con, 1, *bad, "x")

    def test_export_versions_and_past_dates(self):
        out = config.EXPORTS / "dates"
        self.ingest({})
        a = export.export_dates(self.con, out, date(2026, 12, 25))
        self.assertEqual((a["exams"], export.export_dates(self.con, out, date(2026, 12, 26))["dataVersion"]), (1, a["dataVersion"]))
        b = export.export_dates(self.con, out, date(2027, 1, 29))
        self.assertEqual((b["exams"], b["dataVersion"]), (0, a["dataVersion"] + 1))
        self.assertEqual(exam_dates.listing(self.con, today=date(2027, 1, 29))[0]["effective_status"], "past")

    def test_uncertain_module_is_not_exported(self):
        self.ingest({"programs": ["Maschinenbau"]})
        self.assertFalse(self.only()["modules"][0]["certain"])
        self.assertEqual(export.exam_dates(self.con, date(2026, 12, 25)), [])


class GapTests(Base):
    """Quaternionen sind bewusst nicht für die App vorgesehen und bleiben deshalb eine Lücke, auch wenn die App wächst."""

    def setUp(self):
        super().setUp()
        self.save(module(), topics("module_handbook", "quaternions"), topics("indirect", "graph_basics"))
        self.profile(topic="quaternions")

    def gap(self, t="quaternions"):
        return next((g for g in gaps.listing(self.con) if g["topic_id"] == t), None)

    def second_university(self):
        u = store.add_university(self.con, "Universität Zweitstadt", state="Hessen")
        store.save(self.con, json.dumps({"university": u["slug"], "records": [module(name="Höhere Mathematik", code="HM"), {**topics("module_handbook", "quaternions"), "module": "HM"}]}))
        self.con.execute("UPDATE topic_evidence SET review='verified'")
        profiles.build(self.con, u["id"])

    def test_one_entry_across_universities(self):
        gaps.build(self.con)
        one = self.gap()
        self.second_university()
        gaps.build(self.con)
        g = self.gap()
        self.assertEqual((len(one["affected"]["universities"]), g["affected"]["states"]), (1, ["Bayern", "Hessen"]))
        self.assertEqual((g["first_seen"], g["independent_sources"]), (one["first_seen"], 2))
        self.assertLessEqual(list(gaps.PRIORITY).index(g["priority"]), list(gaps.PRIORITY).index(one["priority"]))

    def test_status_and_note_survive_and_unknown_never_gets_priority(self):
        gaps.build(self.con)
        gaps.set_status(self.con, "quaternions", "planned", "Kapitel in Kurs 2")
        self.second_university()
        gaps.build(self.con)
        self.assertEqual((self.gap()["status"], self.gap()["note"]), ("planned", "Kapitel in Kurs 2"))
        self.assertEqual((self.gap("graph_basics")["priority"], self.gap("graph_basics")["certainty"]), ("research", "research"))
        self.assertIsNone(self.gap()["exam_evidence"])  # unbekannt ist nicht 0
        with self.assertRaises(store.UserError):
            gaps.set_status(self.con, "quaternions", "egal", None)

    def test_gap_closes_when_topic_disappears_but_keeps_history(self):
        gaps.build(self.con)
        gaps.set_status(self.con, "quaternions", "in_progress", None)
        self.con.execute("UPDATE topic_evidence SET review='rejected' WHERE topic_id='quaternions'")
        profiles.build(self.con, self.uni["id"])
        self.assertEqual(gaps.build(self.con)["closed"], 1)
        self.assertTrue(self.gap()["closed_at"] and self.gap()["status"] == "in_progress")

    def test_reports(self):
        gaps.refresh(self.con)
        r = config.BASE / "reports"
        self.assertIn("Quaternionen", (r / "content_roadmap.md").read_text(encoding="utf-8"))
        self.assertTrue(json.loads((r / "content_roadmap.json").read_text(encoding="utf-8"))["gaps"])
        self.assertIn("Quaternionen", (r / "content_gaps.csv").read_text(encoding="utf-8-sig"))


class HarvestTests(unittest.TestCase):
    """Auswertung ohne KI: Handbuch, Prüfungsplan ohne Tabelle, Klausur."""

    def text(self, *pages):
        return extract.save_text(f"h{abs(hash(pages))}", [{"page": i, "text": t} for i, t in enumerate(pages, 1)])

    def test_handbook_module_with_topics(self):
        name = self.text("Mathematik 1 (Lineare Algebra)\nModulverantwortliche    Prof. Dr. Anna Muster\nLeistungspunkte    7 ECTS\nPrüfungsform    Klausur, 90 Min.\nVoraussetzungen    keine\n"
                         "Inhalte\n• Eigenwerte und Eigenvektoren, Limit theorems\n• Kernel Methods, Decision trees\nLiteratur\nFischer: Determinanten")
        m, = harvest.read(name)
        found = {t["topic"] for t in m["topics"] if t["kind"] == "module_handbook"}
        self.assertEqual((m["name"], m["ects"][0], m["responsible"][1][0][1]), ("Mathematik 1 (Lineare Algebra)", 7, "Anna Muster"))
        self.assertLessEqual({"eigenvalues", "eigenvectors"}, found)
        self.assertFalse(found & {"limits_functions", "kernel_image", "trees", "determinant_properties"})  # feste Wendungen und Literatur zählen nicht

    def test_ligatures_and_ode_systems(self):
        """Passau setzt „ff“ und „fi“ als ein Zeichen, und ein Differentialgleichungssystem ist kein lineares Gleichungssystem."""
        pages = extract.load_text(self.text("Gewöhnliche Di\ufb00erentialgleichungen und Di\ufb00erentialgleichungssysteme"))
        found = {t["topic"] for t in harvest.topics_in([(1, pages[0]["text"])])}
        self.assertLessEqual({"ode_basics", "ode_systems"}, found)
        self.assertNotIn("linear_system_solvability", found)

    def test_handbook_with_surnames_only(self):
        """LMU: „Prof. Dr. Hainzl“, Passau: „Kaiser, Müller-Gronbach“. Auch wenn die Angabe weit unten im Modul steht."""
        seg = lambda *ls: [(1, x) for x in ("Inhalt",) * 90 + ls]
        got = lambda *ls: [x[1] for x in (harvest._people(seg(*ls), "modulverantwortlich\\S*") or (0, []))[1]]
        self.assertEqual(got("Modulverantwortliche/r    Prof. Dr. Hainzl", "Unterrichtssprache(n)    Deutsch"), ["Hainzl"])
        self.assertEqual(got("Modulverantwortliche(r)    Kaiser, Müller-Gronbach, Sauer", "Module convenor"), ["Kaiser", "Müller-Gronbach", "Sauer"])
        self.assertEqual(got("Modulverantwortliche(r)    Thomas Augustin"), ["Thomas Augustin"])
        self.assertEqual(got("Modulverantwortliche/r", "Unterrichtssprache(n)    Deutsch"), [])

    def test_plan_without_table_lines(self):
        rows = exam_dates.text_rows([{"page": 1, "text": "Mathematik für Wirtschaft     Mittwoch, 10. Februar 2027    14:30-16:00 Uhr   SP   35400   Prof. Dr. Anna Muster\n"
                                      "Do  11.02.2027  13.00—15.00  WP3  P10  Stochastik   Beispiel  H\nFr  02.04.2027  10.00—12.00  WP1  Numerik  Beispiel   W\nH = Hauptklausur, W = Wiederholungsklausur\nOptimierung   Beispiel   H"}], "confirmed")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"], r["attempt"], r["agrees"]) for r in rows],
                         [("Mathematik für Wirtschaft", "2027-02-10", "14:30", 90, None, True), ("Stochastik", "2027-02-11", "13:00", 120, None, True), ("Numerik", "2027-04-02", "10:00", 120, "retake", True)])
        self.assertEqual((rows[0]["examiners"], rows[1]["tags"]), (["Anna Muster"], ["WP3", "P10"]))

    def test_paper_tasks_and_points(self):
        e = papers.read(self.text("Klausur Statistik\nPrüfer   Muster\nPrüfungsdatum   20. Januar 2022\nBearbeitungszeit:   90 Minuten\nPunkte:   30\nAufgabe  1  2\nPunkte\n",
                                  "Aufgabe 1    12 Punkte\nBestimmen Sie die Eigenwerte der Matrix.\nAufgabe 2    18 Punkte\nLegen Sie den Betrag nachschüssig zu einem Zinssatz an."))
        self.assertEqual((e["semester"], e["duration"][0], e["points"][0]), ("WiSe 2021/22", "90", "30"))
        self.assertEqual([(t["number"], t["points"], t["topics"][0]["topic"]) for t in e["tasks"]], [("1", 12, "eigenvalues"), ("2", 18, "financial_mathematics")])

    def test_vocabulary_uses_known_topics(self):
        ids = store.topic_ids()
        self.assertFalse({t for _, t, _ in papers.terms()[0]} - ids)
        self.assertFalse({t for _, a, b in harvest.vocabulary() for t in (*a, *b)} - ids)


class TaskTests(Base):
    def test_order_lease_resume_and_gate(self):
        uid = self.uni["id"]
        store.plan(self.con, [uid])
        with self.assertRaises(store.UserError):
            store.claim(self.con, uid, "documents", "a")
        store.claim(self.con, uid, "overview", "a")
        with self.assertRaises(store.UserError):
            store.claim(self.con, uid, "overview", "b")
        self.assertEqual(store.resume(self.con, [uid], False)["still_running"], ["hochschule-test/overview"])
        self.con.execute("UPDATE tasks SET lease_until='2000-01-01' WHERE status='running'")
        self.assertEqual(store.resume(self.con, [uid], False)["reset"], ["hochschule-test/overview"])
        store.claim(self.con, uid, "overview", "b")
        store.finish(self.con, uid, "overview", "done", "ok")
        store.claim(self.con, uid, "documents", "a")
        with self.assertRaises(store.UserError):  # Dokument noch nicht ausgewertet
            store.finish(self.con, uid, "documents", "done", "ok")
        self.con.execute("UPDATE sources SET status='analyzed'")
        store.finish(self.con, uid, "documents", "done", "ok")
        with self.assertRaises(store.UserError):  # professors gehört zum selben Rang und fehlt noch
            store.claim(self.con, uid, "exams", "a")
        store.claim(self.con, uid, "professors", "b")
        store.finish(self.con, uid, "professors", "done", "ok")
        store.claim(self.con, uid, "exams", "a")
        store.claim(self.con, uid, "materials", "b")
        r = store.resume(self.con, [uid], True, "exams")  # der andere Agent läuft weiter
        self.assertEqual((r["reset"], r["still_running"]), (["hochschule-test/exams"], ["hochschule-test/materials"]))
        store.resume(self.con, [uid], True)
        self.assertEqual({t["phase"] for t in store.ready(self.con, [uid])}, {"materials", "exams"})


class FormatTests(unittest.TestCase):
    def test_faculty_subdomain_is_official(self):
        from unires.exam_dates import _own_site
        self.assertTrue(_own_site("https://www.maschinenbau.uni-hannover.de/plan.pdf", "https://www.uni-hannover.de"))
        self.assertFalse(_own_site("https://uni-hannover.de.example.com/plan.pdf", "https://www.uni-hannover.de"))
        self.assertFalse(_own_site("https://example.com/plan.pdf", None))

    def test_numbered_task_heading(self):
        from unires.papers import _heading, tasks
        text = _heading("1. Aufgabe (Komplexe Zahlen)        (3 Punkte)\nBestimmen Sie den Betrag der komplexen Zahl.\n2 . Aufgabe 9 Punkte\nBerechnen Sie die Determinante.")
        self.assertEqual([(t["number"], t["points"]) for t in tasks([{"page": 1, "text": text}])], [("1", 3.0), ("2", 9.0)])

    def test_points_only_heading_with_decimals_and_choice(self):
        from unires.papers import _heading, tasks
        text = _heading("4. (9.5 Punkte)\na) Lösen Sie mit der Laplace-Transformation das Anfangswertproblem.\n"
                        "b) Bei dieser Ankreuzaufgabe ist zu entscheiden: Jede stetige Funktion ist differenzierbar, die Fourier-Reihe existiert.\n")
        t = tasks([{"page": 1, "text": text}])[0]
        self.assertEqual((t["number"], t["points"], t["topics"][0]["topic"]), ("4", 9.5, "laplace_transform"))

    def test_points_below_need_every_task(self):
        from unires.papers import _points_below
        page = lambda s: [{"page": 1, "text": s}]
        self.assertIn("Aufgabe 2 (12 Punkte)", _points_below(page("Aufgabe 1\nText\n (8 Punkte)\nAufgabe 2\nText\n (12 Punkte)\n"))[0]["text"])
        self.assertNotIn("Aufgabe 1 (8", _points_below(page("Aufgabe 1\nText\n (8 Punkte)\nAufgabe 2\nText\n"))[0]["text"])

    def test_plain_headings_without_points(self):
        from unires.papers import _plain, tasks
        page = lambda *t: [{"page": i + 1, "text": x} for i, x in enumerate(t)]
        nums = lambda pages: [(t["number"], t["points"]) for t in tasks(_plain(pages))]
        self.assertEqual(nums(page("Aufgabe 1 2 3\nAufgabe A1. Berechnen Sie die Determinante.\nProblem 2 (2+3 points): Eigenwerte\nAufgabe 3\nTaylorpolynom")), [("1", 0), ("2", 5), ("3", 0)])
        self.assertEqual(nums(page("Aufgabe I.1\nEigenwerte\nAufgabe I.2\nDeterminante\nAufgabe II.1 Taylorpolynom")), [("1", 0), ("2", 0), ("3", 0)])
        self.assertEqual(nums(page("1. Eigenwerte\n2. Determinante\n3. Taylorpolynom")), [])  # nur drei nummerierte Zeilen genügen nicht
        listing = "1. Eigenwerte\n2. Determinante\n3. Taylorpolynom\n4. Gradient"
        self.assertEqual(len(nums(page(listing, "", "1. a) Fourierreihe\n2. Laplace-Transformation\n5. Rang"))), 4)  # angehängte Lösungen zählen nicht

    def test_sheet_numbering_continues(self):
        from unires.papers import _plain, tasks
        count = lambda t: len(tasks(_plain([{"page": 1, "text": t}], sheet=True)))
        self.assertEqual(count("3. Übungsblatt\n1. (Cauchy-Riemann)\n2. (Potenzreihen)\n3. (Residuen)"), 3)
        self.assertEqual(count("Ü19. Matrizen\nÜ20. (a) Rang\nH21 Basis"), 3)
        self.assertEqual(count("2.3. Gradient\n2.4. Taylorpolynom\n2.5. Stetigkeit"), 3)

    def test_lecturer_on_cover(self):
        from unires.papers import cover_lecturer
        for text, name in (("TU Musterstadt\nDoz.: A. Muster-Beispiel, B. Zweite\nAss.: C. Dritte\n", "A. Muster-Beispiel"), ("Institut für Mathematik\nB. Beispiel   17. Juli 2019\n", "B. Beispiel"),
                           ("Prof. Dr. rer. nat. Anna Muster, Dr. B. Zweite\n", "Anna Muster"), ("Ass.: C. Dritte\nName: Vorname:\nAufgabe 1\n", None)):
            self.assertEqual(cover_lecturer(HarvestTests.text(self, text)), name)

    def test_points_at_end_of_named_task(self):
        from unires.papers import _heading, _points_below, tasks
        pages = [{"page": 1, "text": _heading("A1) (Extremwertaufgabe)\nHesse-Matrix\n   (4+4=8 Punkte)")}, {"page": 2, "text": _heading("A2) (Kurvenintegrale)\nVektorfeld\n   (9 Punkte)")}]
        self.assertEqual([(t["number"], t["points"], t["page"]) for t in tasks(_points_below(pages))], [("1", 8, 1), ("2", 9, 2)])

    def test_points_from_cover_table(self):
        from unires.papers import _points_from_cover, tasks
        text = "Aufgaben      max. Punktzahl     erreichte Punktzahl\n   1     Grenzwerte     12\n   2     Extremwerte     13\n   3\nPunktzahl Gesamt:     25\n" \
               "   Aufgabe 1     Grenzwerte\nBerechnen Sie den Grenzwert.\n   Aufgabe 2     Extremwerte\nBestimmen Sie das Maximum von W(d,t).\n   Aufgabe 2     (Forts.)\nWann wird der Wert maximal?\n"
        got = tasks(_points_from_cover([{"page": 1, "text": text}]))
        self.assertEqual([(t["number"], t["points"]) for t in got], [("1", 12.0), ("2", 13.0)])
        self.assertEqual(got[1]["topics"][0]["topic"], "multivariable_extrema")
        short = text.replace("   2     Extremwerte     13\n", "")
        self.assertEqual(_points_from_cover([{"page": 1, "text": short}])[0]["text"], short)  # Tabelle und Aufgaben passen nicht zusammen

    def test_names_with_initials(self):
        from unires.harvest import _people
        got = _people([(1, "Modulverantwortliche(r)"), (1, "C. Bach, A. Jahn"), (1, "Weitere Lehrende")], r"(modul)?verantwort(ung|liche?\S*)")
        self.assertEqual([x[1] for x in got[1]], ["C. Bach", "A. Jahn"])

    def test_names_with_comma_and_title(self):
        from unires.harvest import _people
        got = _people([(1, "Modulverantwortliche(r)     Sprengel, Frauke, Prof. Dr."), (1, "Weitere Lehrende")], r"(modul)?verantwort(ung|liche?\S*)")
        self.assertEqual([x[1] for x in got[1]], ["Frauke Sprengel"])

    def test_organizer_blocks(self):
        from unires.exam_dates import organizer_rows
        block = "15.02.2027\n08:00 - 09:30\nMathematik 1\nKlausur\nLehrende:\nMuster, A.\n{}\nRaum 1\n"
        got = organizer_rows([{"page": 1, "text": block.format("ELI.1") + block.format("ME.2") + "16.02.2027\n08:00 - 09:30\nMathematik 2\nVorlesung\nMuster, A.\n"}], "confirmed")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"], r["examiners"], r["programs"]) for r in got],
                         [("Mathematik 1", "2027-02-15", "08:00", 90, ["Muster"], ["ELI", "ME"])])

    def test_organizer_pages_are_separate_series(self):
        from unires.exam_dates import _series
        url = "https://www.thm.de/organizer/fb-a/klausurtermine.html"
        self.assertNotEqual(_series(url), _series(url + "?start=50"))
        self.assertNotEqual(_series(url), _series(url.replace("fb-a", "fb-b")))

    def test_same_exam_of_many_programs_is_one(self):
        from unires.exam_dates import _by_curriculum
        row = lambda t, who: {"title": t, "date": "2027-01-21", "start_time": "10:30", "examiners": who, "quote": t, "agrees": True, "code": None, "programs": []}
        got = _by_curriculum([row("Mathematik 1 MAB-101", ["Muster", "Anna"]), row("Mathematik 1 KTD-101", ["Beispiel", "Udo"])])
        self.assertEqual([(r["title"], r["code"], r["programs"], r["examiners"]) for r in got], [("Mathematik 1", "MAB-101, KTD-101", ["KTD", "MAB"], ["Anna Muster", "Udo Beispiel"])])


class SourceSpellingTests(Base):
    def test_encoded_and_plain_address_are_one_source(self):
        plain = "https://example.org/Übungsblatt01.pdf"
        a = store.add_source(self.con, plain, self.uni["id"])
        self.assertEqual(store.add_source(self.con, "https://example.org/%C3%9Cbungsblatt01.pdf", self.uni["id"]), a)
        self.assertEqual(store._source(self.con, "https://example.org/%C3%9Cbungsblatt01.pdf")["id"], a)


class LogoTests(unittest.TestCase):
    def test_export_copies_files_with_license(self):
        import tempfile
        from unittest import mock
        from unires import config, export
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "CATALOG", Path(d)):
            src = Path(d) / "logos"
            src.mkdir()
            (src / "a.png").write_bytes(b"x")
            rec = {"png": "a.png", "license": "CC BY-SA 4.0", "licenseUrl": None, "author": "Muster", "attributionRequired": True, "source": "https://example.org"}
            (src / "logos.json").write_text(json.dumps({"a": rec, "b": rec | {"png": "fehlt.png"}}), encoding="utf-8")
            got = export.export_logos(Path(d) / "out")
            self.assertEqual((list(got), got["a"]["png"], got["a"]["attributionRequired"]), (["a"], "logos/a.png", True))
            self.assertTrue((Path(d) / "out/logos/a.png").exists())


class PackageEightTests(Base):
    def test_numbered_rows_leipzig(self):
        from unires.exam_dates import numbered_rows
        text = """1 20INB1401(N662) INB 1401 N662.3 Mathematik für Informatiker I PF PC Prof. Dr. M. Muster Dr. K. Beispiel 19.02.2027 08:00 120 LI106-L 05.02.2027
2 20MIB1050(N662) MIB 1050 N662 Mathematik für Informatiker I PF PK Prof. Dr. M. Muster 19.02.2027 08:00 120 LI107-L 05.02.2027
Mathematik und Informatik für N101-S
72 20BIB1101(N476)BIB N476.2 PF PK Prof. Dr. P. Muster Prof. Dr. A. Beispiel 23.02.2027 10:30 120 09.02.2027
Bauingenieure I N102-S"""
        a, b = numbered_rows([{"page": 1, "text": text}], "confirmed")
        self.assertEqual((a["title"], a["date"], a["start_time"], a["duration_min"], a["examiners"], a["second_examiners"], a["programs"]),
                         ("Mathematik für Informatiker I", "2027-02-19", "08:00", 120, ["M. Muster"], ["K. Beispiel"], ["INB", "MIB"]))
        self.assertEqual((b["title"], b["programs"]), ("Mathematik und Informatik für Bauingenieure I", ["BIB"]))

    def test_session_rows_dresden(self):
        """Das Jahr steht nur in der Überschrift. Tage außerhalb des Abschnitts werden nicht geraten, sondern weggelassen."""
        from unires.exam_dates import session_rows
        row = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
        rows_ = [("I180 Mathematik I", "SP N/W", "01.02.", "14:30 - 17:00", "S 1", "Prof. F. Muster", "I41 - Informatik (Diplom) ##", ""), ("I180 Mathematik I", "SP", "01.02.", "14:30 - 17:00", "S 1", "Prof. F. Muster", "I41 - Informatik (Bachelor) ##", ""),
                 ("I280 Mathematik II", "SP N/W", "01.03.", "08:00 - 10:30", "S 1", "Prof. F. Muster", "", "")]
        text = "Prüfungsplan (Prüfungsabschnitt 01.02.-20.02.2027) " + " ".join(" ".join(r) for r in rows_)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "plan.html"
            f.write_text("<meta charset='utf-8'><table>" + "".join(row(*r) for r in rows_) + "</table>", encoding="utf-8")
            r, = session_rows(f, [{"page": 1, "text": text}], "confirmed")
        self.assertEqual((r["title"], r["code"], r["date"], r["duration_min"], r["attempt"], r["programs"], r["agrees"]), ("Mathematik I", "I180", "2027-02-01", 150, None, ["Informatik"], True))

    def test_same_title_other_code_is_no_postponement(self):
        from unires.exam_dates import _pairs, _series
        e = {"id": 1, "title": "Mathematik 1", "code": "I945", "date": "2027-02-04", "start_time": "08:00", "room": None, "attempt": None, "programs": {"X"}, "examiners": set(), "sources": {1}, "series": set()}
        r = {"title": "Mathematik 1", "code": "I950", "date": "2027-02-17", "start_time": "08:00", "room": None, "attempt": None, "programs": ["X"], "examiners": []}
        self.assertEqual(_pairs([r], [e], 1, "a"), [])
        self.assertEqual(len(_pairs([r | {"code": "I945"}], [e], 1, "a")), 1)
        self.assertNotEqual(_series("https://example.org/plan?studiengang=041"), _series("https://example.org/plan?studiengang=051"))

    def test_titles_of_new_handbooks(self):
        lines = lambda *ls: [(1, str(x)) for x in ls]
        self.assertTrue(harvest._item(lines("1. Funktionen", "2. Lineare Algebra"), 1))
        self.assertFalse(harvest._item(lines("Modulübersicht", "2. Lineare Algebra"), 1))
        self.assertTrue(harvest._overview(lines("2.4   Physik", "2.5   Mathematik 2"), 1))
        self.assertFalse(harvest._overview(lines("Bachelorstudiengang", "2.5   Mathematik 2", "Semester"), 1))

    def test_everyday_words_are_no_topics(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        for x, topic in (("mathematische Aussagen und Formeln lesen", "propositional_logic"), ("Verifizieren von Hypothesen", "hypothesis_tests"), ("Differenzierbare Mannigfaltigkeiten", "derivative_rules"),
                         ("Cauchy'scher Integralsatz und Cauchy'sche Integralformel", "surface_integrals"), ("Kern- und Teilchenphysik", "kernel_image")):
            self.assertNotIn(topic, ids(x), x)
        for x, topic in (("Aussagenlogik", "propositional_logic"), ("Testen von Hypothesen", "hypothesis_tests"), ("Integralsätze von Gauß und Stokes", "surface_integrals")):
            self.assertIn(topic, ids(x), x)

    def test_words_of_the_table_are_no_people(self):
        self.assertIsNone(harvest._people([(1, "Verantwortlich        Studiendekan:in Mathematik"), (1, "Lehrveranstaltungen   Veranstaltung    Art")], r"verantwortlich\S*"))

    def test_partial_differential_equations_are_not_ordinary(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        for x in ("Numerik partieller Differentialgleichungen", "Partielle Differentialgleichungen: Separationsansatz", "Cauchy-Riemannsche Differentialgleichungen"):
            self.assertNotIn("ode_basics", ids(x), x)
        self.assertIn("pde", ids("Numerik partieller Differentialgleichungen"))
        for x in ("gewöhnliche und partielle Differentialgleichungen", "Lineare Differentialgleichungen", "Differentialgleichungen erster Ordnung", "ordinary and partial differential equations"):
            self.assertIn("ode_basics", ids(x), x)
        self.assertNotIn("group_axioms", ids("Discussion in small groups"))
        self.assertIn("group_axioms", ids("Groups, rings and fields"))

    def test_deadline_after_exam_date_is_no_time(self):
        self.assertIsNone(exam_dates._ROW.search("09.02.2027 05.01.2027"))
        self.assertEqual(exam_dates._ROW.search("09.02.2027 10:00 - 12:00").group("a", "b"), ("10:00", "12:00"))

    def test_credits_and_lecturers_in_columns(self):
        self.assertEqual(harvest._ects([(1, "    180 h        6       AIN1, KIR1       Jedes Semester")])[0], 6)
        self.assertEqual(harvest._ects([(1, "ECTS-Leistungspunkte und Benotung   5.0")])[0], 5)
        seg = [(1, "   Dozent(in)          Titel der Lehrveranstaltung      SWS"), (1, "Prof. Dr.-Ing. Muster,         Mathematik 2      4"), (1, "Dipl.-Math. Beispiel"), (1, "          14")]
        self.assertEqual([x[1] for x in harvest._people(seg, r"dozent\S*")[1]], ["Muster", "Beispiel"])


class PackageNineTests(Base):
    def test_column_rows(self):
        """Zwei Prüfungszeiträume ergeben zwei Termine, derselbe Termin in zwei Studiengängen einen."""
        from unires.exam_dates import column_rows
        soest = ["Mathematik 1      MA2010     Modul+V    Muster    Beispiel    1    FPO 26    Klausur        29.01.2027        12.03.2027",
                 "Mathematik 2      MA2030     Modul+V    Muster    Beispiel    2    FPO 26    Klausur                          08.03.2027"]
        kiel = ["Bachelor Elektrotechnik     1       MA1      Mathematik 1       Muster C.      13.01.2027 13:00-15:00     C02", "Bachelor Informatik   3(K)    11915 MA1     Mathematik 1     Muster C.    13.01.2027 13:00-15:00     C02"]
        wh = ["SLA-2023   SLA   2023   6   2027-02-02 11:00   Klausur   60 Statistik und Lineare Algebra      Laura Muster       Kim Beispiel"]
        hagen = ["Analysis 2      Mo 25.01.2027     14:30    16:00     1,5    KL       Muster      Beispiel     Dritte      Audimax"]
        got = column_rows([{"page": 1, "text": "\n".join(soest + kiel + wh + hagen)}], "confirmed", "https://example.org/MB-Pruefungsplan.pdf")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"]) for r in got], [
            ("Mathematik 1", "2027-01-29", None, None), ("Mathematik 1", "2027-03-12", None, None), ("Mathematik 2", "2027-03-08", None, None),
            ("Mathematik 1", "2027-01-13", "13:00", 120), ("Statistik und Lineare Algebra", "2027-02-02", "11:00", 60), ("Analysis 2", "2027-01-25", "14:30", 90)])
        self.assertEqual((got[0]["programs"], got[3]["examiners"], got[3]["programs"][1:], got[4]["second_examiners"]), (["Maschinenbau"], ["C. Muster"], ["Elektrotechnik", "Informatik"], ["Kim Beispiel"]))

    def test_column_rows_stay_fast(self):
        import time
        from unires.exam_dates import column_rows
        t = time.time()
        column_rows([{"page": 1, "text": "\n".join(["Wort  " * 60] * 200)}], "confirmed")
        self.assertLess(time.time() - t, 2)

    def test_initial_is_not_a_title(self):
        from unires.textutil import person_key
        self.assertEqual([person_key(x) for x in ("C. Muster", "Prof. Dr. h. c. Muster", "Muster, Claus")], ["c-muster", "muster", "claus-muster"])

    def test_ects_quote_long_enough(self):
        value, _, quote = harvest._ects([(1, "ECTS-Punkte:"), (1, "5")])
        self.assertEqual((value, quote), (5, "ECTS-Punkte: 5"))

    def test_people_kiel_and_ulm(self):
        kiel = [(1, "Lehrperson(en)"), (1, "Prof. Dr. Muster, Claus (c.muster@example.org)"), (1, "Wird angeboten zum")]
        _, got = harvest._people(kiel, r"dozent\S*")
        self.assertEqual([x[1] for x in got], ["Claus Muster"])
        self.assertNotIn("@", got[0][2])
        ulm = [(1, "Modulverantwortung                    Lehrpersonal"), (1, "Prof. Dr. Anna Muster                 Prof. Dr. Kim Beispiel")]
        self.assertEqual([x[1] for x in harvest._people(ulm, "modulverantw")[1]], ["Anna Muster"])
        self.assertEqual([x[1] for x in harvest._people(ulm, "lehrende")[1]], ["Kim Beispiel"])

    def test_words_with_two_meanings(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        self.assertNotIn("group_axioms", ids("Die Studierenden können in Gruppen Aufgaben lösen"))
        self.assertIn("group_axioms", ids("Algebraische Strukturen: Gruppen, Ringe"))
        self.assertEqual(ids("Volumen von Rotationskörpern") & {"integral_applications", "geometric_transformations"}, {"integral_applications"})
        self.assertEqual(ids("Gradient, Divergenz, Rotation") & {"surface_integrals", "geometric_transformations"}, {"surface_integrals"})

    def test_true_false_has_no_main_topic(self):
        one, two = papers.tasks([{"page": 1, "text": "Aufgabe 1 (10 Punkte) Wahr oder Falsch?\nEin lineares Gleichungssystem ist immer lösbar.\nAufgabe 2 (5 Punkte) Lineare Gleichungssysteme\nLösen Sie das lineare Gleichungssystem.\n"}])
        self.assertEqual(({x["role"] for x in one["topics"]}, "multiple_choice" in one["task_types"]), ({"secondary"}, True))
        self.assertIn("main", {x["role"] for x in two["topics"]})

    def test_cover_table_with_extra_points(self):
        cover = "Aufgabe   1   2   3   Σ\nErreichte Punkte\nMögliche Punkte   10   8   4   18+4\n"
        pages = papers._points_from_cover([{"page": 1, "text": cover}, {"page": 2, "text": "Aufgabe 1. Gegeben sei x\nAufgabe 2\nAufgabe 3\n"}])
        self.assertIn("Aufgabe 2 (8 Punkte)", pages[1]["text"])


class PackageTenTests(Base):
    def test_column_rows_trier_and_kaiserslautern(self):
        from unires.exam_dates import column_rows
        trier = ["19520       523                  Lineare Algebra      Prof. Muster          1   WS+SS Mo. 01.02.2027          Aula    08:00     K (90)    21.12.2026     25.01.2027      28.01.2027",
                 "15209     423                   Statistische Methoden          Prof. Muster                3     WS           NV                            SL"]
        kl = ["Statistik      Ba       1456        2249         --       Do        25.02.2027        90 min  11:00    12:30  Muster      Beispiel     W",
              "Mathematik 1     Ba     1810     --     --     Mo      22.02.2027    120 min  14:00    16:00  Muster / Kern / BeispielBeispiel / Kern / Muster11     1",
              "Mathematik 2     Ba     1811     --     --     Mo      25.01.2027    90 min   14:00    15:30  Muster / Kern     Kern / Muster     2",
              "Mathematik 3     Ba     1859     --     --     Mi      24.02.2027    90 min   8:00     9:30   Kern     Muster     3"]
        got = column_rows([{"page": 1, "text": "\n".join(trier + kl)}], "confirmed", "https://example.org/Plan_B_WS26-27_ET_PZ1_V2.pdf")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"]) for r in got], [
            ("Lineare Algebra", "2027-02-01", "08:00", 90), ("Statistik", "2027-02-25", "11:00", 90), ("Mathematik 1", "2027-02-22", "14:00", 120),
            ("Mathematik 2", "2027-01-25", "14:00", 90), ("Mathematik 3", "2027-02-24", "08:00", 90)])  # Anmeldefristen sind keine Termine
        self.assertEqual((got[0]["programs"], got[2]["examiners"], got[3]["second_examiners"]), (["Elektrotechnik"], ["Muster", "Kern", "Beispiel"], ["Kern", "Muster"]))

    def test_people_mittweida_roles(self):
        seg = [(1, "   Dozententeam (Rollen):       Dr. Anna Muster (Planer)"), (1, "        Prof. Dr. rer. nat. habil. Kim Beispiel (Dozent, Inhaltverantwortlicher,"), (1, "        Prüfer)"),
               (1, "        M.Sc. David Kern (Dozent)"), (1, "   Lerneinheitsformen und     Modulstruktur")]
        names = lambda label: [x[1] for x in harvest._people(seg, label)[1]]
        self.assertEqual((names("(modul)?verantwort"), names(r"dozent\S*")), (["Kim Beispiel"], ["Kim Beispiel", "David Kern"]))

    def test_ects_formats(self):
        for text, want in (("Leistungspunkte          3", 3), ("6.00\xa0Credits", 6)):
            self.assertEqual((harvest._ects([(1, text)]) or [None])[0], want, text)

    def test_software_integration_is_no_calculus(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        self.assertNotIn("definite_integral", ids("Architecture, Python integration"))
        self.assertIn("definite_integral", ids("Differentiation und Integration"))


class PackageElevenTests(Base):
    def test_partial_differentiation_is_no_pde(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        for text in ("Partielle Differentiation, Gradient", "totale und partielle Differenzierbarkeit"):
            self.assertIn("partial_derivative", ids(text))
            self.assertNotIn("pde", ids(text))
        self.assertIn("pde", ids("Partielle Differentialgleichungen"))

    def test_people_new_layouts(self):
        names = lambda seg, label: [x[1] for x in (harvest._people(seg, label) or (0, []))[1]]
        bremerhaven = [(1, "Lehrpersonal          NN, Muster, Kern-Beispiel          modulverantw.      NN")]
        self.assertEqual((names(bremerhaven, r"dozent\S*"), names(bremerhaven, "modulverantw")), (["Muster", "Kern-Beispiel"], []))
        albstadt = [(1, "9       Modulverantwortliche(r):"), (1, "        Prof. Dr. rer. nat. Kim Muster"), (1, "        Lehrende: Dr.-Ing. Anna Beispiel, Prof. Dr. rer. nat. Kim Muster")]
        self.assertEqual(names(albstadt, r"modulverantwort\S*"), ["Kim Muster"])

    def test_ects_flensburg(self):
        self.assertEqual(harvest._ects([(1, "    150 h        5 Creditpoints      1. Semester")])[0], 5)

    def test_stacked_rows_stralsund_year_from_heading(self):
        text = """Prüfungsplan für Studiengang Prüfungszeitraum WiSe 2026
Maschinenbau             19.01.  14:00FMBMB1000         Mathematik I              Muster, Kim            Bachelor   1   K   120
Motorsport Engineering   19.01.  14:00FMBMB1000         Mathematik I              Muster, Kim            Bachelor   1   K   120
"""
        got = exam_dates.stacked_rows([{"page": 1, "text": text}], "confirmed")
        self.assertEqual([(r["date"], r["start_time"], r["duration_min"], r["programs"], r["examiners"]) for r in got],
                         [("2027-01-19", "14:00", 120, ["Maschinenbau", "Motorsport Engineering"], ["Kim Muster"])])

    def test_stacked_rows_flensburg_date_above(self):
        text = """Klausurtermine HS Flensburg
Bachelor-Studiengang: Maschinenbau
 Mo  18.01.2027   09 – 11     111 222    Mathematik 1
                  13 – 15     111 333    Mathematik 2
"""
        got = exam_dates.stacked_rows([{"page": 1, "text": text}], "confirmed")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"], r["programs"]) for r in got],
                         [("Mathematik 1", "2027-01-18", "09:00", 120, ["Maschinenbau"]), ("Mathematik 2", "2027-01-18", "13:00", 120, ["Maschinenbau"])])


class SecondSearchTests(Base):
    def test_table_in_embedded_frame(self):
        page = """<main><p>Prüfungstermine</p><iframe srcdoc="&lt;table&gt;&lt;tr&gt;&lt;td&gt;Analysis für Informatiker&lt;/td&gt;&lt;td&gt;15.03.27&lt;/td&gt;&lt;td&gt;Anna Muster&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;"></iframe></main>"""
        text = extract.extract_html(page)[1]
        self.assertIn("15.03.27", text)
        r = {"date": "2027-03-15", "start_time": None, "title": "Analysis für Informatiker"}
        self.assertEqual(exam_dates._source_line([{"page": 1, "text": text}], 1, r), ("Analysis für Informatiker 15.03.27 Anna Muster", True))

    def test_semester_column_names_programs(self):
        cols = exam_dates.header(["Prüfer", "Lehrveranstaltung", "Plansemester", "WH", "Datum, Uhrzeit", "HS"])
        r = exam_dates.parse_row(cols, ["Muster", "MATH1 Mathematik 1 Posthalle", "BIN2, BWI2", "X", "02.02.2027 11:00", "H.1.1"])
        self.assertEqual((r["programs"], r["title"], r["date"]), (["IN", "WI"], "Mathematik 1", "2027-02-02"))

    def test_pages_of_programs_do_not_replace_each_other(self):
        self.assertNotEqual(exam_dates._series("https://example.org/informatik/pruefungsamt"), exam_dates._series("https://example.org/physik/pruefungsamt"))
        self.assertEqual(exam_dates._series("https://example.org/a/plan-2026.pdf"), exam_dates._series("https://example.org/b/plan-2027.pdf"))


class PackageThirteenTests(Base):
    def test_titles_from_surroundings(self):
        got = lambda *lines: [str(x[1]) for x in harvest._marked([(1, ln) for ln in lines])]
        self.assertIn("Mathematik I", got("   BIW.21.001          Mathematik I", "   Modultitel (englisch)   Mathematics I")[0])
        self.assertIn("Wirtschaftsmathematik", got("Modulbezeichnung        Wirtschaftsmathematik", "Englische Bezeichnung   Business Mathematics")[0])
        plain = ["Analysis und Algebra", "Modulcode: FBE0070", "Verantwortung"]
        self.assertEqual(got(*plain), plain)  # ohne den Code darüber ist die Zeile kein Titel

    def test_dhbw_block(self):
        got = [str(x[1]) for x in harvest._dhbw([(1, " " * 30 + "Mathematik (T4MB1005)"), (1, "LERNEINHEITEN UND INHALTE"), (1, "Lineare Algebra"), (2, "LERNEINHEITEN UND INHALTE"), (2, "Stand vom 01.10.2026   T4MB1005 // Seite 2"), (2, "Analysis"), (2, "BESONDERHEITEN")])]
        self.assertIn("Mathematik", got[0])
        self.assertEqual(got[1:], ["Inhalte", "Lineare Algebra", "Analysis", "Bemerkungen"])

    def test_correlation_is_no_relation(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        self.assertNotIn("relation_properties", ids("Korrelationen und Regression"))
        self.assertEqual({"linear_regression"}, ids("Regression") & {"linear_regression", "least_squares"})
        self.assertEqual({"least_squares"}, ids("Methode der kleinsten Quadrate") & {"linear_regression", "least_squares"})
        self.assertNotIn("linear_regression", ids("logistische Regression"))
        self.assertIn("relation_properties", ids("Mengen, Relationen, Abbildungen"))

    def test_numbered_exam_and_groups(self):
        text = "Drei Punkte pro Aufgabe. Mindestpunktzahl: 15\n1. Bestimmen Sie die Ableitung von f.\n2. Lösen Sie die Betragsungleichung.\n"
        got = papers.tasks(papers._numbered([{"page": 1, "text": text}]))
        self.assertEqual([(x["number"], x["points"]) for x in got], [("1", 3), ("2", 3)])
        self.assertIn("inequalities", {t["topic"] for t in got[1]["topics"]})
        sheet = papers.grouped([{"page": 1, "text": "Seminargruppe A\n 1. Erste\n 2. Zweite\nSeminargruppe B\n 1. Dritte\n"}])[0]["text"]
        self.assertEqual([ln for ln in sheet.splitlines() if ln.startswith("Aufgabe")], ["Aufgabe 1", "Aufgabe 2", "Aufgabe 3"])
        plain = [{"page": 1, "text": "1. Kapitel\n2. Kapitel"}]
        self.assertEqual((papers.grouped(plain), papers._numbered(plain)), (plain, plain))

    def test_column_rows_duesseldorf(self):
        line = "Bachelor {}         2   10021 Mathematik II        Muster        Beispiel        25.01.2027        11:00        2 SK"
        text = "\n".join([line.format(x) for x in ("EUT", "MPE", "UVT", "WIM")] + ["Bachelor EUT      7   60221 Mathematik III       Muster        N.N.        21.01.2027        14:00        SB",
                "12011   Mathematik I            Bachelor EI (PI) 1       2022    5          22.02.27    Mo     15:30     1:30     Mensa + 05.1.001             Kern         KL            Muster             keine"])
        got = exam_dates.column_rows([{"page": 1, "text": text}], "confirmed")
        self.assertEqual([(r["title"], r["date"], r["start_time"], r["duration_min"], r["programs"], r["examiners"]) for r in got],
                         [("Mathematik II", "2027-01-25", "11:00", 120, ["EUT", "MPE", "UVT", "WIM"], ["Muster"]), ("Mathematik I", "2027-02-22", "15:30", 90, ["EI"], ["Kern"])])

    def test_xlsx_sheet_is_page(self):
        import datetime
        from openpyxl import Workbook
        book = Workbook()
        book.active.append(["Mathematik I", datetime.datetime(2027, 1, 19), datetime.time(11, 0)])
        book.create_sheet("leer").sheet_state = "hidden"
        path = config.DOWNLOADS / "plan.xlsx"
        book.save(path)
        self.assertEqual(extract.extract_xlsx(path), [{"page": 1, "method": "xlsx", "text": "Mathematik I    19.01.2027    11:00"}])


class GapRoundTests(Base):
    def test_distributions_and_congruent_figures(self):
        ids = lambda s: {t["topic"] for t in harvest.topics_in([(1, s)])}
        self.assertNotIn("exponential_functions", ids("stetige Verteilungen (Gleich-, Exponential-, Normalverteilung)"))
        self.assertIn("exponential_functions", ids("Exponential- und Logarithmusfunktionen"))
        self.assertNotIn("modular_arithmetic", ids("Kongruenzabbildungen und zentrische Streckungen"))
        self.assertIn("modular_arithmetic", ids("Teilbarkeit, Kongruenzen"))

    def test_segment_ends_before_the_next_section(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import segment
        lines = [(1, "Inhalt: Übersicht"), (2, "Inhalte:"), (2, "Folgen und Reihen"), (2, "Literatur"), (2, "Analysis")]
        self.assertEqual(segment.cut(lines, 2, 2, "^Inhalt", "Literatur"), lines[1:3])
        self.assertEqual(segment.cut(lines, 2, 2, "fehlt", "Literatur"), [])

    def test_merge_keeps_old_name_and_evidence(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import merge_modules
        for n in ("Mathe I", "Mathematik I"):
            self.con.execute("INSERT INTO modules(university_id,key,name,updated_at) VALUES(?,?,?,'x')", (self.uni["id"], n, n))
        old, new = (r[0] for r in self.con.execute("SELECT id FROM modules ORDER BY id"))
        self.con.execute("UPDATE sources SET module_id=?", (old,))
        merge_modules.merge(self.con, old, new)
        self.assertEqual(json.loads(self.one("SELECT aliases FROM modules")), ["Mathe I"])
        self.assertEqual(self.one("SELECT module_id FROM sources"), new)


if __name__ == "__main__":
    unittest.main()
