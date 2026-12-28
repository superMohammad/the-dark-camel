import re
import sqlite3
import time
from pathlib import Path
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY,
  scope TEXT NOT NULL,
  subject TEXT NOT NULL,
  content TEXT NOT NULL,
  source TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'replaced', 'retired')),
  checked REAL NOT NULL,
  expires REAL,
  helped INTEGER NOT NULL DEFAULT 0,
  hurt INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON lessons (scope, subject) WHERE status = 'active';
CREATE VIRTUAL TABLE IF NOT EXISTS lesson_text USING fts5 (subject, content, content='lessons', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS lesson_added AFTER INSERT ON lessons BEGIN
  INSERT INTO lesson_text (rowid, subject, content) VALUES (new.id, new.subject, new.content);
END;
CREATE TRIGGER IF NOT EXISTS lesson_removed AFTER DELETE ON lessons BEGIN
  INSERT INTO lesson_text (lesson_text, rowid, subject, content) VALUES ('delete', old.id, old.subject, old.content);
END;
"""


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def remember(
    db: sqlite3.Connection,
    scope: str,
    subject: str,
    content: str,
    source: str,
    verified: bool,
    days: Optional[int] = None,
) -> int:
    now = time.time()
    expires = now + days * 86400 if days else None
    with db:
        current = db.execute(
            "SELECT * FROM lessons WHERE scope = ? AND subject = ? AND status = 'active'",
            (scope, subject),
        ).fetchone()
        if verified and current and current["content"] == content:
            db.execute(
                "UPDATE lessons SET checked = ?, expires = ? WHERE id = ?",
                (now, expires, current["id"]),
            )
            return current["id"]
        if verified and current:
            db.execute("UPDATE lessons SET status = 'replaced' WHERE id = ?", (current["id"],))
        return db.execute(
            "INSERT INTO lessons (scope, subject, content, source, status, checked, expires)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (scope, subject, content, source, "active" if verified else "pending", now, expires),
        ).lastrowid


def recall(db: sqlite3.Connection, scope: str, query: str, limit: int = 3) -> list[sqlite3.Row]:
    words = " OR ".join(f'"{word}"' for word in re.findall(r"\w+", query))
    if not words:
        return []
    return db.execute(
        "SELECT lessons.* FROM lesson_text JOIN lessons ON lessons.id = lesson_text.rowid"
        " WHERE lesson_text MATCH ? AND scope = ? AND status = 'active'"
        " AND (expires IS NULL OR expires > ?) ORDER BY bm25(lesson_text) LIMIT ?",
        (words, scope, time.time(), limit),
    ).fetchall()


def feedback(db: sqlite3.Connection, lesson_ids: list[int], passed: bool) -> None:
    column = "helped" if passed else "hurt"
    with db:
        db.executemany(
            f"UPDATE lessons SET {column} = {column} + 1 WHERE id = ?",
            [(i,) for i in lesson_ids],
        )
        db.execute(
            "UPDATE lessons SET status = 'retired'"
            " WHERE status = 'active' AND hurt >= 3 AND hurt > helped"
        )


def forget_source(db: sqlite3.Connection, source: str) -> int:
    with db:
        return db.execute("DELETE FROM lessons WHERE source = ?", (source,)).rowcount
