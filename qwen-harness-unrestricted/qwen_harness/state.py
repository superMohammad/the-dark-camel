"""What one job needs to continue after a crash: its steps, their outcomes and the latest checkpoint."""

import json
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from qwen_harness.jsontypes import JsonObject

type StepStatus = Literal["open", "running", "verified", "failed", "blocked", "disputed"]
type DoneStatus = Literal["verified", "disputed"]

# A step that is settled and must not run again: a clean pass, or one accepted with the reviewer's
# objections unresolved. Both let the job finish; only "verified" means review passed.
DONE: tuple[StepStatus, ...] = ("verified", "disputed")

# The latest schema the running build writes. Bump it and add a _MIGRATIONS entry for every schema change.
SCHEMA_VERSION = 3

_ACCOUNTING = """
CREATE TABLE IF NOT EXISTS accounting (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  model_calls INTEGER NOT NULL DEFAULT 0,
  aux_calls INTEGER NOT NULL DEFAULT 0,
  calls_without_usage INTEGER NOT NULL DEFAULT 0,
  retries INTEGER NOT NULL DEFAULT 0,
  model_ms INTEGER NOT NULL DEFAULT 0,
  resumes INTEGER NOT NULL DEFAULT 0
);
"""

SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'running', 'verified', 'failed', 'blocked', 'disputed')),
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
    + _ACCOUNTING
)

def _add_disputed_status(db: sqlite3.Connection) -> None:
    """v1 -> v2: widen the steps status check to allow 'disputed'. SQLite cannot alter a CHECK, so the
    table is rebuilt (foreign keys are off during migration, so rebuilding a referenced table is safe)."""
    db.executescript(
        "CREATE TABLE steps_v2 ("
        "  id INTEGER PRIMARY KEY, content TEXT NOT NULL,"
        "  status TEXT NOT NULL DEFAULT 'open'"
        "  CHECK (status IN ('open', 'running', 'verified', 'failed', 'blocked', 'disputed')),"
        "  attempts INTEGER NOT NULL DEFAULT 0, result TEXT);"
        "INSERT INTO steps_v2 (id, content, status, attempts, result) SELECT id, content, status, attempts, result FROM steps;"
        "DROP TABLE steps;"
        "ALTER TABLE steps_v2 RENAME TO steps;"
    )


def _add_accounting(db: sqlite3.Connection) -> None:
    """v2 -> v3: add the cumulative resource-accounting table."""
    db.executescript(_ACCOUNTING)


# target version -> a function that upgrades a database from the previous version in one transaction.
_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {2: _add_disputed_status, 3: _add_accounting}


class StateError(RuntimeError):
    """A job database cannot be opened: it is from a newer build, or it is unreadable."""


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
    try:
        _prepare(db, path)
    except Exception:
        db.close()
        raise
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _prepare(db: sqlite3.Connection, path: Path) -> None:
    """Bring the database to SCHEMA_VERSION, or refuse it rather than touch data it does not understand.

    Foreign keys stay off here (SQLite's own advice for rebuilding a referenced table during migration);
    connect turns them on for the returned connection.
    """
    try:
        db.execute("PRAGMA journal_mode = WAL")
        version = cast(int, db.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.DatabaseError as error:
        raise StateError(f"the job database at {path} is unreadable and may be corrupt; it was left untouched ({error})") from error
    if version > SCHEMA_VERSION:
        raise StateError(
            f"the job database at {path} was written by a newer build (schema {version}, this build knows "
            f"{SCHEMA_VERSION}); it was left untouched. Update qwen-harness to open it."
        )
    if version == 0:
        fresh = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'steps'").fetchone() is None
        if fresh:
            db.executescript(SCHEMA)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return
        version = 1  # a database made before versioning carries the original schema
        db.execute("PRAGMA user_version = 1")
    for target in range(version + 1, SCHEMA_VERSION + 1):
        db.execute("BEGIN IMMEDIATE")
        try:
            _MIGRATIONS[target](db)
            db.execute(f"PRAGMA user_version = {target}")
            db.execute("COMMIT")
        except sqlite3.Error:
            db.execute("ROLLBACK")
            raise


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
    """The first unsettled step. One that was already running keeps its attempt number, because it is a resume."""
    row = db.execute(
        "UPDATE steps SET attempts = attempts + (status = 'open'), status = 'running'"
        " WHERE id = (SELECT id FROM steps WHERE status NOT IN ('verified', 'disputed') ORDER BY id LIMIT 1)"
        " AND status IN ('open', 'running') RETURNING *"
    ).fetchone()
    return _step(row) if row else None


def _keep(db: sqlite3.Connection, between_tasks: bool, session: JsonObject) -> None:
    db.execute(
        "INSERT INTO conversation VALUES (1, ?, ?) ON CONFLICT (id) DO UPDATE"
        " SET between_tasks = excluded.between_tasks, session = excluded.session",
        (between_tasks, json.dumps(session)),
    )


def finish(db: sqlite3.Connection, step_id: int, result: JsonObject, session: JsonObject, status: DoneStatus) -> None:
    """status is 'verified' when the result passed review, or 'disputed' when it was taken with the reviewer's objections unresolved."""
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("UPDATE steps SET status = ?, result = ? WHERE id = ?", (status, json.dumps(result), step_id))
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
    row = db.execute("SELECT id FROM steps WHERE status NOT IN ('verified', 'disputed') ORDER BY id LIMIT 1").fetchone()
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


@dataclass(frozen=True)
class Usage:
    """What a job has consumed so far, summed across every model call including auxiliary ones. Persisted
    per call, so it survives an interruption; calls_without_usage records calls whose token counts the
    model did not report, so missing numbers are explicit rather than counted as zero."""

    input_tokens: int
    output_tokens: int
    model_calls: int
    aux_calls: int
    calls_without_usage: int
    retries: int
    model_ms: int
    resumes: int


def add_usage(db: sqlite3.Connection, input_tokens: int, output_tokens: int, aux: bool, retries: int, seconds: float) -> None:
    """Add one completed model call to the running totals. Auxiliary calls (review, summarise) are counted too."""
    known = 1 if (input_tokens or output_tokens) else 0
    db.execute(
        "INSERT INTO accounting (id, input_tokens, output_tokens, model_calls, aux_calls, calls_without_usage, retries, model_ms)"
        " VALUES (1, ?, ?, 1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
        " input_tokens = input_tokens + excluded.input_tokens,"
        " output_tokens = output_tokens + excluded.output_tokens,"
        " model_calls = model_calls + excluded.model_calls,"
        " aux_calls = aux_calls + excluded.aux_calls,"
        " calls_without_usage = calls_without_usage + excluded.calls_without_usage,"
        " retries = retries + excluded.retries,"
        " model_ms = model_ms + excluded.model_ms",
        (input_tokens, output_tokens, 1 if aux else 0, 1 - known, retries, round(seconds * 1000)),
    )


def note_resume(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO accounting (id, resumes) VALUES (1, 1) ON CONFLICT(id) DO UPDATE SET resumes = resumes + 1")


def usage(db: sqlite3.Connection) -> Usage:
    row = db.execute("SELECT * FROM accounting WHERE id = 1").fetchone()
    if row is None:
        return Usage(0, 0, 0, 0, 0, 0, 0, 0)
    return Usage(
        input_tokens=row["input_tokens"],
        output_tokens=row["output_tokens"],
        model_calls=row["model_calls"],
        aux_calls=row["aux_calls"],
        calls_without_usage=row["calls_without_usage"],
        retries=row["retries"],
        model_ms=row["model_ms"],
        resumes=row["resumes"],
    )
