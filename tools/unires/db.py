import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS universities(
  id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, short_name TEXT,
  aliases TEXT NOT NULL DEFAULT '[]', kind TEXT, sponsorship TEXT, state TEXT, city TEXT,
  website TEXT, notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS professors(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  name TEXT NOT NULL, academic_title TEXT, role TEXT, faculty TEXT, teaching_areas TEXT,
  profile_url TEXT, active INTEGER, version TEXT, notes TEXT, updated_at TEXT NOT NULL,
  UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS modules(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  name TEXT NOT NULL, code TEXT, program TEXT, degree TEXT, faculty TEXT, recommended_semester INTEGER,
  ects REAL, topics TEXT, app_topics TEXT, exam_form TEXT, exam_duration_min INTEGER, aids TEXT,
  lecturers TEXT, responsible TEXT, version TEXT, notes TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS exams(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), key TEXT NOT NULL,
  title TEXT NOT NULL, kind TEXT NOT NULL, module TEXT, program TEXT, examiner TEXT, duration_min INTEGER,
  points REAL, aids TEXT, topics TEXT, app_topics TEXT, structure TEXT, access TEXT, url TEXT,
  version TEXT, notes TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, key));
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, university_id INTEGER REFERENCES universities(id),
  type TEXT, title TEXT, status TEXT NOT NULL DEFAULT 'queued', http_status INTEGER, content_type TEXT,
  sha256 TEXT, local_path TEXT, text_path TEXT, pages INTEGER, ocr_pages INTEGER, method TEXT,
  error TEXT, fetched_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL, field TEXT NOT NULL,
  value TEXT, source_id INTEGER NOT NULL REFERENCES sources(id), page INTEGER, quote TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT '', quote_check TEXT NOT NULL, review TEXT NOT NULL DEFAULT 'open',
  review_note TEXT, created_at TEXT NOT NULL,
  UNIQUE(entity_type, entity_id, field, source_id, version, quote));
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, university_id INTEGER NOT NULL REFERENCES universities(id), phase TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, claimed_by TEXT,
  lease_until TEXT, note TEXT, updated_at TEXT NOT NULL, UNIQUE(university_id, phase));
CREATE TABLE IF NOT EXISTS state_lists(
  state TEXT PRIMARY KEY, source_url TEXT NOT NULL, expected INTEGER NOT NULL, notes TEXT, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_evidence_entity ON evidence(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_sources_uni ON sources(university_id, status);
"""

TABLES = {"university": "universities", "professor": "professors", "module": "modules", "exam": "exams"}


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
    if "responsible" not in {r["name"] for r in con.execute("PRAGMA table_info(modules)")}:
        con.execute("ALTER TABLE modules ADD COLUMN responsible TEXT")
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


def dumps(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v


def loads(row) -> dict:
    d = dict(row)
    for k in ("aliases", "teaching_areas", "topics", "app_topics", "lecturers", "responsible", "structure"):
        if d.get(k):
            d[k] = json.loads(d[k])
    return d
