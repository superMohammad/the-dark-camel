import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('fact', 'task')),
  status TEXT NOT NULL CHECK (status IN ('open', 'running', 'verified', 'failed')),
  content TEXT NOT NULL,
  evidence TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE TABLE IF NOT EXISTS edges (
  src INTEGER NOT NULL REFERENCES nodes(id),
  dst INTEGER NOT NULL REFERENCES nodes(id),
  PRIMARY KEY (src, dst)
);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES nodes(id),
  passed INTEGER NOT NULL,
  note TEXT NOT NULL,
  steps INTEGER NOT NULL,
  tokens INTEGER NOT NULL,
  created REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE TABLE IF NOT EXISTS checkpoints (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES nodes(id),
  step INTEGER NOT NULL,
  messages TEXT NOT NULL,
  tokens INTEGER NOT NULL,
  created REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE INDEX IF NOT EXISTS checkpoints_task ON checkpoints (task_id, step);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    return db


def add_task(db: sqlite3.Connection, content: str, after: tuple[int, ...] = ()) -> int:
    task_id = db.execute(
        "INSERT INTO nodes (kind, status, content) VALUES ('task', 'open', ?)",
        (content,),
    ).lastrowid
    db.executemany("INSERT INTO edges VALUES (?, ?)", [(node, task_id) for node in after])
    return task_id


def recover(db: sqlite3.Connection, max_attempts: int) -> None:
    db.execute(
        "UPDATE nodes SET status = CASE WHEN attempts >= ? THEN 'failed' ELSE 'open' END"
        " WHERE status = 'running'",
        (max_attempts,),
    )


def claim_next(db: sqlite3.Connection) -> Optional[sqlite3.Row]:
    return db.execute(
        "UPDATE nodes SET status = 'running', attempts = attempts + 1 WHERE id = ("
        " SELECT id FROM nodes t WHERE kind = 'task' AND status = 'open' AND NOT EXISTS ("
        "  SELECT 1 FROM edges JOIN nodes d ON d.id = src"
        "  WHERE dst = t.id AND d.status != 'verified')"
        " ORDER BY id LIMIT 1) RETURNING *"
    ).fetchone()


def linked_facts(db: sqlite3.Connection, task_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT DISTINCT f.* FROM nodes f"
        " JOIN edges made ON made.dst = f.id JOIN edges need ON need.src = made.src"
        " WHERE need.dst = ? AND f.kind = 'fact' ORDER BY f.id",
        (task_id,),
    ).fetchall()


def failed_notes(db: sqlite3.Connection, task_id: int, limit: int = 3) -> list[str]:
    rows = db.execute(
        "SELECT note FROM sessions WHERE task_id = ? AND passed = 0 ORDER BY id DESC LIMIT ?",
        (task_id, limit),
    ).fetchall()
    return [row["note"] for row in reversed(rows)]


def close(
    db: sqlite3.Connection,
    task: sqlite3.Row,
    passed: bool,
    note: str,
    evidence: Optional[str],
    steps: int,
    tokens: int,
    max_attempts: int,
) -> None:
    status = "verified" if passed else "failed" if task["attempts"] >= max_attempts else "open"
    with db:
        db.execute("BEGIN")
        db.execute(
            "UPDATE nodes SET status = ?, evidence = ? WHERE id = ?",
            (status, evidence, task["id"]),
        )
        db.execute(
            "INSERT INTO sessions (task_id, passed, note, steps, tokens) VALUES (?, ?, ?, ?, ?)",
            (task["id"], int(passed), note, steps, tokens),
        )
        if passed:
            fact_id = db.execute(
                "INSERT INTO nodes (kind, status, content, evidence)"
                " VALUES ('fact', 'verified', ?, ?)",
                (note, evidence),
            ).lastrowid
            db.execute("INSERT INTO edges VALUES (?, ?)", (task["id"], fact_id))


def save_checkpoint(db: sqlite3.Connection, task_id: int, step: int, messages: list[dict], tokens: int, keep_last: int) -> int:
    with db:
        checkpoint_id = db.execute(
            "INSERT INTO checkpoints (task_id, step, messages, tokens) VALUES (?, ?, ?, ?)",
            (task_id, step, json.dumps(messages), tokens),
        ).lastrowid
        db.execute(
            "DELETE FROM checkpoints WHERE task_id = ? AND id NOT IN ("
            " SELECT id FROM checkpoints WHERE task_id = ? ORDER BY id DESC LIMIT ?)",
            (task_id, task_id, keep_last),
        )
    return checkpoint_id


def latest_checkpoint(db: sqlite3.Connection, task_id: int) -> Optional[dict[str, Any]]:
    row = db.execute(
        "SELECT * FROM checkpoints WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "step": row["step"],
        "messages": json.loads(row["messages"]),
        "tokens": row["tokens"],
    }


def task_summary(db: sqlite3.Connection) -> dict[str, int]:
    return dict(
        db.execute("SELECT status, COUNT(*) FROM nodes WHERE kind = 'task' GROUP BY status").fetchall()
    )
