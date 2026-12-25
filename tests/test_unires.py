import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["UNIRES_DATA"] = tempfile.mkdtemp(prefix="unires-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from unires import archive, config, db, export, extract, profiles, store  # noqa: E402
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
        self.assertLess(p["confidence"], .5)

    def test_handbook_editions_are_one_source(self):
        self.save(topics("module_handbook"))
        one = self.profile()["confidence"]
        self.source(URL + "alt")
        self.save(topics("module_handbook", src=URL + "alt"))
        p = self.profile()
        self.assertEqual((p["confidence"], p["evidence_status"]), (one, "supported"))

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

    def test_plan_skips_marginal_mentions(self):
        plan = profiles.app_plan([{"topic_id": "recursion", "intensity": 2}])
        self.assertEqual([p["topicId"] for p in plan], ["1.3"])

    def test_learning_order_respects_prerequisites(self):
        o = profiles.topic_order()
        for t in store.catalog().values():
            self.assertTrue(all(o[q] < o[t["id"]] for q in t["prerequisites"]))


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


if __name__ == "__main__":
    unittest.main()
