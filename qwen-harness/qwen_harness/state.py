"""What one job needs to continue after a crash: its steps, their outcomes and the latest checkpoint."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from qwen_harness.jsontypes import JsonObject

type StepStatus = Literal["open", "running", "verified", "failed", "blocked"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'running', 'verified', 'failed', 'blocked')),
  attempts INTEGER NOT NULL DEFAULT 0,
  result TEXT
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
  step_id INTEGER NOT NULL REFERENCES steps(id),
  kind TEXT NOT NULL CHECK (kind IN ('failed', 'blocked', 'answer')),
  text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversation (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  between_tasks INTEGER NOT NULL,
  session TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Step:
    id: int
    content: str
    status: StepStatus
    attempts: int
    result: JsonObject | None


type NoteKind = Literal["failed", "blocked", "answer"]


@dataclass(frozen=True)
class Note:
    kind: NoteKind
    text: str


@dataclass(frozen=True)
class Conversation:
    """between_tasks: the last task was settled, so the next one starts by being added to this conversation."""

    between_tasks: bool
    session: JsonObject


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, autocommit=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    return db


def _step(row: sqlite3.Row) -> Step:
    return Step(
        id=row["id"],
        content=row["content"],
        status=row["status"],
        attempts=row["attempts"],
        result=json.loads(row["result"]) if row["result"] else None,
    )


def add_steps(db: sqlite3.Connection, contents: Sequence[str]) -> None:
    placeholders = ", ".join("(?)" for _ in contents)
    db.execute(f"INSERT INTO steps (content) VALUES {placeholders}", tuple(contents))


def steps(db: sqlite3.Connection) -> list[Step]:
    return [_step(row) for row in db.execute("SELECT * FROM steps ORDER BY id")]


def claim_next(db: sqlite3.Connection) -> Step | None:
    """The first unfinished step. One that was already running keeps its attempt number, because it is a resume."""
    row = db.execute(
        "UPDATE steps SET attempts = attempts + (status = 'open'), status = 'running'"
        " WHERE id = (SELECT id FROM steps WHERE status != 'verified' ORDER BY id LIMIT 1)"
        " AND status IN ('open', 'running') RETURNING *"
    ).fetchone()
    return _step(row) if row else None


def _keep(db: sqlite3.Connection, between_tasks: bool, session: JsonObject) -> None:
    db.execute(
        "INSERT INTO conversation VALUES (1, ?, ?) ON CONFLICT (id) DO UPDATE"
        " SET between_tasks = excluded.between_tasks, session = excluded.session",
        (between_tasks, json.dumps(session)),
    )


def finish(db: sqlite3.Connection, step_id: int, result: JsonObject, session: JsonObject) -> None:
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("UPDATE steps SET status = 'verified', result = ? WHERE id = ?", (json.dumps(result), step_id))
        _keep(db, True, session)
        db.execute("COMMIT")
    except sqlite3.Error:
        db.execute("ROLLBACK")
        raise


def settle(db: sqlite3.Connection, step_id: int, status: StepStatus, kind: NoteKind, reason: str, session: JsonObject) -> None:
    """The step ended without a result. What was learned stays in the conversation."""
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("INSERT INTO notes (step_id, kind, text) VALUES (?, ?, ?)", (step_id, kind, reason))
        db.execute("UPDATE steps SET status = ? WHERE id = ?", (status, step_id))
        _keep(db, True, session)
        db.execute("COMMIT")
    except sqlite3.Error:
        db.execute("ROLLBACK")
        raise


def reopen(db: sqlite3.Connection, answer: str) -> None:
    """The person pressed Continue, and may have added something the model asked for."""
    row = db.execute("SELECT id FROM steps WHERE status != 'verified' ORDER BY id LIMIT 1").fetchone()
    if row and answer:
        db.execute("INSERT INTO notes (step_id, kind, text) VALUES (?, 'answer', ?)", (row["id"], answer))
        db.execute("UPDATE steps SET status = 'open', attempts = 0 WHERE id = ?", (row["id"],))
        db.execute("UPDATE conversation SET between_tasks = 1")
    db.execute("UPDATE steps SET status = 'open', attempts = 0 WHERE status IN ('failed', 'blocked')")


def notes(db: sqlite3.Connection, step_id: int) -> list[Note]:
    rows = db.execute("SELECT kind, text FROM notes WHERE step_id = ? ORDER BY id DESC LIMIT 4", (step_id,)).fetchall()
    return [Note(kind=row["kind"], text=row["text"]) for row in reversed(rows)]


def save_progress(db: sqlite3.Connection, session: JsonObject) -> None:
    _keep(db, False, session)


def load_conversation(db: sqlite3.Connection) -> Conversation | None:
    row = db.execute("SELECT between_tasks, session FROM conversation").fetchone()
    return Conversation(bool(row["between_tasks"]), cast(JsonObject, json.loads(row["session"]))) if row else None
