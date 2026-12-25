import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["UNIRES_DATA"] = tempfile.mkdtemp(prefix="unires-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from unires import config, db, extract, store  # noqa: E402
from unires.fetch import add_source  # noqa: E402
from unires.textutil import person_key, quote_in_text, semester_key  # noqa: E402
from unires.validate import validate  # noqa: E402

URL = "https://example.org/mhb.pdf"


def module(**kw):
    ev = kw.pop("evidence", [{"fields": ["name", "exam_duration_min"], "source": URL, "page": 1, "quote": "Mathematik I, schriftliche Prüfung 90 Minuten"}])
    return {"type": "module", "name": "Mathematik I", "program": "Maschinenbau", "version": "WiSe 2026/27", "exam_duration_min": 90, "evidence": ev, **kw}


class Base(unittest.TestCase):
    def setUp(self):
        for f in config.DATA.glob("research.sqlite*"):
            f.unlink()
        self.con = db.connect()
        self.addCleanup(self.con.close)
        self.uni = store.add_university(self.con, "Hochschule Test", state="Bayern")
        store._pages.cache_clear()
        name = extract.save_text("t", [{"page": 1, "text": "Mathematik I, schriftliche Prü-\nfung 90 Minuten"},
                                       {"page": 2, "text": "Mathematik I, Klausur 60 Minuten"}])
        add_source(self.con, URL, self.uni["id"], "modulhandbuch")
        self.con.execute("UPDATE sources SET text_path=?,status='fetched' WHERE url=?", (name, URL))

    def save(self, *recs):
        return store.save(self.con, json.dumps({"university": "hochschule-test", "records": list(recs)}))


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


class StoreTests(Base):
    def test_invented_quote_saves_nothing(self):
        bad = module(evidence=[{"fields": ["name"], "source": URL, "quote": "Diese Aussage steht nirgendwo im Text"}])
        with self.assertRaises(store.UserError):
            self.save(module(), bad)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM modules").fetchone()[0], 0)

    def test_page_is_corrected_and_save_is_idempotent(self):
        ev = [{"fields": ["name", "exam_duration_min"], "source": URL, "page": 2, "quote": "schriftliche Prüfung 90 Minuten"}]
        r = self.save(module(evidence=ev))
        self.save(module(evidence=ev))
        self.assertIn("Seite korrigiert 2 -> 1", r["warnings"][0])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM modules").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 2)

    def test_old_version_never_overwrites_new(self):
        self.save(module())
        self.save(module(version="WiSe 2020/21", exam_duration_min=60,
                         evidence=[{"fields": ["exam_duration_min"], "source": URL, "quote": "Klausur 60 Minuten"}]))
        self.assertEqual(self.con.execute("SELECT exam_duration_min FROM modules").fetchone()[0], 90)

    def test_conflict_and_rejection(self):
        self.save(module())
        add_source(self.con, URL + "2", self.uni["id"])
        self.con.execute("UPDATE sources SET text_path='t.json' WHERE url=?", (URL + "2",))
        self.save(module(exam_duration_min=60, evidence=[{"fields": ["exam_duration_min"], "source": URL + "2", "quote": "Klausur 60 Minuten"}]))
        self.assertTrue(any("Widerspruch" in e for e in validate(self.con, self.uni)["errors"]))
        i = self.con.execute("SELECT id FROM evidence WHERE value='60'").fetchone()[0]
        store.review(self.con, [i], "rejected", "alt")
        self.assertEqual(self.con.execute("SELECT exam_duration_min FROM modules").fetchone()[0], 90)

    def test_similar_name_is_not_same_university(self):
        store.add_university(self.con, "Technische Universität München", state="Bayern")
        with self.assertRaises(store.UserError):
            store.resolve(self.con, "Universität München")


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
        store.claim(self.con, uid, "exams", "a")
        store.claim(self.con, uid, "professors", "b")
        r = store.resume(self.con, [uid], True, "exams")  # der andere Agent läuft weiter
        self.assertEqual((r["reset"], r["still_running"]), (["hochschule-test/exams"], ["hochschule-test/professors"]))
        store.resume(self.con, [uid], True)
        self.assertEqual({t["phase"] for t in store.ready(self.con, [uid])}, {"professors", "exams"})


if __name__ == "__main__":
    unittest.main()
