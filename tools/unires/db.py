import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS universities(
  id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, short_name TEXT,
  aliases TEXT NOT NULL DEFAULT '[]', kind TEXT, sponsorship TEXT, state TEXT, city TEXT, locations TEXT,
  domain TEXT, website TEXT, faculties TEXT, notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS programs(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  name TEXT NOT NULL, degree TEXT, abbreviation TEXT, faculty TEXT, priority INTEGER, duration_semesters INTEGER,
  url TEXT, notes TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS regulations(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  title TEXT NOT NULL, program TEXT, issued TEXT, valid_from TEXT, status TEXT, notes TEXT,
  updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS modules(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  name TEXT NOT NULL, code TEXT, aliases TEXT, faculty TEXT, status TEXT NOT NULL DEFAULT 'pending', notes TEXT,
  updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS module_versions(
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL REFERENCES modules(id), version TEXT NOT NULL,
  regulation TEXT, ects REAL, sws REAL, workload_h INTEGER, language TEXT, goals TEXT, contents TEXT,
  prerequisites TEXT, exam_form TEXT, exam_duration_min INTEGER, aids TEXT, responsible TEXT, lecturers TEXT,
  literature TEXT, notes TEXT, updated_at TEXT NOT NULL, UNIQUE(module_id, version));
CREATE TABLE IF NOT EXISTS module_programs(
  module_id INTEGER NOT NULL REFERENCES modules(id), program_id INTEGER NOT NULL REFERENCES programs(id),
  semester INTEGER, mandatory INTEGER, version TEXT NOT NULL DEFAULT '', PRIMARY KEY(module_id, program_id));
CREATE TABLE IF NOT EXISTS lecturers(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  name TEXT NOT NULL, academic_title TEXT, role TEXT, faculty TEXT, teaching_areas TEXT, profile_url TEXT,
  active INTEGER, notes TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS offerings(
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL REFERENCES modules(id), key TEXT NOT NULL, semester TEXT NOT NULL,
  programs TEXT, lecturers TEXT, exam_form TEXT, exam_duration_min INTEGER, aids TEXT, notes TEXT,
  updated_at TEXT NOT NULL, UNIQUE(module_id, key));
CREATE TABLE IF NOT EXISTS offering_lecturers(
  offering_id INTEGER NOT NULL REFERENCES offerings(id), name TEXT NOT NULL, role TEXT NOT NULL,
  lecturer_id INTEGER REFERENCES lecturers(id), PRIMARY KEY(offering_id, name, role));
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, path TEXT NOT NULL, text_path TEXT, content_type TEXT,
  pages INTEGER, ocr_pages INTEGER, title TEXT, type TEXT, university_id INTEGER REFERENCES universities(id),
  module_id INTEGER REFERENCES modules(id), lecturer_id INTEGER REFERENCES lecturers(id), program TEXT, semester TEXT,
  published TEXT, quality TEXT, license TEXT, rights TEXT NOT NULL DEFAULT 'unclear', duplicate_of INTEGER REFERENCES documents(id),
  notes TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, university_id INTEGER REFERENCES universities(id),
  type TEXT, title TEXT, status TEXT NOT NULL DEFAULT 'queued', document_id INTEGER REFERENCES documents(id),
  http_status INTEGER, method TEXT, error TEXT, note TEXT, fetched_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL, field TEXT NOT NULL, value TEXT,
  source_id INTEGER NOT NULL REFERENCES sources(id), page INTEGER, quote TEXT NOT NULL, quote_check TEXT NOT NULL,
  review TEXT NOT NULL DEFAULT 'open', review_note TEXT, created_at TEXT NOT NULL,
  UNIQUE(entity_type, entity_id, field, source_id, quote));
CREATE TABLE IF NOT EXISTS topic_evidence(
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL REFERENCES modules(id), lecturer_id INTEGER REFERENCES lecturers(id),
  topic_id TEXT NOT NULL, kind TEXT NOT NULL, semester TEXT NOT NULL DEFAULT '', emphasis INTEGER, occurrences INTEGER,
  source_id INTEGER NOT NULL REFERENCES sources(id), page INTEGER, quote TEXT NOT NULL, quote_check TEXT NOT NULL,
  note TEXT, review TEXT NOT NULL DEFAULT 'open', review_note TEXT, created_at TEXT NOT NULL,
  UNIQUE(module_id, topic_id, kind, source_id));
CREATE TABLE IF NOT EXISTS exams(
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL REFERENCES modules(id), key TEXT NOT NULL, title TEXT NOT NULL,
  exam_type TEXT NOT NULL, lecturer_id INTEGER REFERENCES lecturers(id), semester TEXT, programs TEXT, duration_min INTEGER,
  points REAL, aids TEXT, access TEXT, source_id INTEGER REFERENCES sources(id), duplicate_of INTEGER REFERENCES exams(id),
  notes TEXT, updated_at TEXT NOT NULL, UNIQUE(module_id, key));
CREATE TABLE IF NOT EXISTS exam_questions(
  id INTEGER PRIMARY KEY, exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE, number TEXT NOT NULL,
  description TEXT NOT NULL, points REAL, difficulty INTEGER, minutes INTEGER, task_types TEXT, methods TEXT, page INTEGER,
  UNIQUE(exam_id, number));
CREATE TABLE IF NOT EXISTS question_topics(
  question_id INTEGER NOT NULL REFERENCES exam_questions(id) ON DELETE CASCADE, topic_id TEXT NOT NULL,
  role TEXT NOT NULL, PRIMARY KEY(question_id, topic_id));
CREATE TABLE IF NOT EXISTS conflicts(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), module_id INTEGER REFERENCES modules(id),
  description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', resolution TEXT, created_at TEXT NOT NULL,
  UNIQUE(university_id, description));
CREATE TABLE IF NOT EXISTS profiles(
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL REFERENCES modules(id), lecturer_id INTEGER REFERENCES lecturers(id),
  profile_type TEXT NOT NULL, method TEXT NOT NULL, stats TEXT NOT NULL, generated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profile_topics(
  profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, topic_id TEXT NOT NULL, intensity INTEGER,
  evidence_status TEXT NOT NULL, confidence REAL NOT NULL, components TEXT NOT NULL, rationale TEXT NOT NULL,
  source_ids TEXT NOT NULL, overridden INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(profile_id, topic_id));
CREATE TABLE IF NOT EXISTS overrides(
  id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_key TEXT NOT NULL, field TEXT NOT NULL, value TEXT,
  reason TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(entity_type, entity_key, field));
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), phase TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, claimed_by TEXT, scope TEXT,
  lease_until TEXT, note TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, phase));
CREATE TABLE IF NOT EXISTS state_lists(
  state TEXT PRIMARY KEY, source_url TEXT NOT NULL, expected INTEGER NOT NULL, notes TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, university_id INTEGER, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_evidence_entity ON evidence(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_topic_evidence ON topic_evidence(module_id, topic_id);
CREATE INDEX IF NOT EXISTS ix_sources_uni ON sources(university_id, status);
"""

TABLES = {"university": "universities", "program": "programs", "regulation": "regulations", "module": "modules",
          "module_version": "module_versions", "lecturer": "lecturers", "offering": "offerings", "exam": "exams"}
JSON_COLS = {"aliases", "locations", "faculties", "teaching_areas", "contents", "literature", "lecturers", "responsible",
             "programs", "task_types", "methods", "stats", "components", "source_ids"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    con = sqlite3.connect(config.DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    return con


@contextmanager
def tx(con):
    """Alles oder nichts; IMMEDIATE verhindert Konflikte paralleler Agenten."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def log(con, message: str, uni_id: int | None = None) -> None:
    con.execute("INSERT INTO activity(at,university_id,message) VALUES(?,?,?)", (now(), uni_id, message))


def dumps(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v


def loads(row) -> dict:
    d = dict(row)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return d


def rows(con, sql: str, args=()) -> list[dict]:
    return [loads(r) for r in con.execute(sql, args)]


# Welche Entitäten zu einer Hochschule gehören (für Belege, Prüfung, Export).
SCOPE = {
    "university": "SELECT id FROM universities WHERE id=?",
    "program": "SELECT id FROM programs WHERE university_id=?",
    "regulation": "SELECT id FROM regulations WHERE university_id=?",
    "module": "SELECT id FROM modules WHERE university_id=?",
    "lecturer": "SELECT id FROM lecturers WHERE university_id=?",
    "module_version": "SELECT v.id FROM module_versions v JOIN modules m ON m.id=v.module_id WHERE m.university_id=?",
    "offering": "SELECT o.id FROM offerings o JOIN modules m ON m.id=o.module_id WHERE m.university_id=?",
    "exam": "SELECT x.id FROM exams x JOIN modules m ON m.id=x.module_id WHERE m.university_id=?",
}
