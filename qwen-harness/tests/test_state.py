"""The job database stamps and guards its schema version: fresh and pre-versioning databases open and
keep their rows, a database from a newer build is refused, and an unreadable file is refused untouched."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from qwen_harness import state

# The schema as it was at version 1, whose steps status CHECK did not yet allow 'disputed'.
V1_SCHEMA = """
CREATE TABLE steps (
  id INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'running', 'verified', 'failed', 'blocked')),
  attempts INTEGER NOT NULL DEFAULT 0,
  result TEXT
);
CREATE TABLE notes (
  id INTEGER PRIMARY KEY,
  step_id INTEGER NOT NULL REFERENCES steps(id),
  kind TEXT NOT NULL CHECK (kind IN ('failed', 'blocked', 'answer')),
  text TEXT NOT NULL
);
"""


class SchemaVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())

    def _version(self, path: Path) -> int:
        raw = sqlite3.connect(path)
        try:
            return int(raw.execute("PRAGMA user_version").fetchone()[0])
        finally:
            raw.close()

    def test_fresh_database_is_stamped_with_the_current_version(self) -> None:
        path = self.folder / "fresh.db"
        db = state.connect(path)
        try:
            state.add_steps(db, ["one"])
            self.assertEqual([step.content for step in state.steps(db)], ["one"])
        finally:
            db.close()
        self.assertEqual(self._version(path), state.SCHEMA_VERSION)

    def test_pre_versioning_database_is_adopted_and_keeps_its_rows(self) -> None:
        path = self.folder / "legacy.db"
        raw = sqlite3.connect(path)
        raw.executescript(state.SCHEMA)
        raw.execute("INSERT INTO steps (content) VALUES ('kept')")
        raw.execute("PRAGMA user_version = 0")
        raw.commit()
        raw.close()

        db = state.connect(path)
        try:
            self.assertEqual([step.content for step in state.steps(db)], ["kept"])
        finally:
            db.close()
        self.assertEqual(self._version(path), state.SCHEMA_VERSION)

    def test_a_newer_schema_is_refused_without_touching_it(self) -> None:
        path = self.folder / "newer.db"
        raw = sqlite3.connect(path)
        raw.executescript(state.SCHEMA)
        raw.execute(f"PRAGMA user_version = {state.SCHEMA_VERSION + 1}")
        raw.commit()
        raw.close()

        with self.assertRaises(state.StateError):
            state.connect(path)
        self.assertEqual(self._version(path), state.SCHEMA_VERSION + 1)

    def test_migration_to_v2_allows_disputed_and_keeps_rows(self) -> None:
        path = self.folder / "v1.db"
        raw = sqlite3.connect(path)
        raw.executescript(V1_SCHEMA)
        raw.execute("INSERT INTO steps (content, status) VALUES ('kept', 'verified')")
        raw.execute("INSERT INTO notes (step_id, kind, text) VALUES (1, 'failed', 'a note')")
        raw.execute("PRAGMA user_version = 1")
        raw.commit()
        raw.close()

        db = state.connect(path)
        try:
            self.assertEqual({(s.content, s.status) for s in state.steps(db)}, {("kept", "verified")})
            self.assertEqual([n.text for n in state.notes(db, 1)], ["a note"])  # the FK child survived the rebuild
            db.execute("INSERT INTO steps (content, status) VALUES ('new', 'disputed')")  # the new status is now allowed
            self.assertEqual({(s.content, s.status) for s in state.steps(db)}, {("kept", "verified"), ("new", "disputed")})
        finally:
            db.close()
        self.assertEqual(self._version(path), state.SCHEMA_VERSION)

    def test_an_unreadable_file_is_refused_not_deleted(self) -> None:
        path = self.folder / "corrupt.db"
        path.write_bytes(b"this is not a sqlite database at all")
        with self.assertRaises(state.StateError):
            state.connect(path)
        self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
