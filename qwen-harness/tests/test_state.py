"""The job database stamps and guards its schema version: fresh and pre-versioning databases open and
keep their rows, a database from a newer build is refused, and an unreadable file is refused untouched."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from qwen_harness import state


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

    def test_an_unreadable_file_is_refused_not_deleted(self) -> None:
        path = self.folder / "corrupt.db"
        path.write_bytes(b"this is not a sqlite database at all")
        with self.assertRaises(state.StateError):
            state.connect(path)
        self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
