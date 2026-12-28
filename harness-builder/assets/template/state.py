import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('fact', 'task')),
  status TEXT NOT NULL CHECK (status IN ('open', 'running', 'verified', 'failed')),
  content TEXT NOT NULL,
  evidence TEXT,
  attempts INTEGER NOT NULL DEFAULT 0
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
  tokens INTEGER NOT NULL
);
"""


def connect(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def add_task(db, content, after=()):
    task_id = db.execute(
        "INSERT INTO nodes (kind, status, content) VALUES ('task', 'open', ?)", (content,)
    ).lastrowid
    db.executemany("INSERT INTO edges VALUES (?, ?)", [(node, task_id) for node in after])
    return task_id


def recover(db, max_attempts):
    db.execute(
        "UPDATE nodes SET status = CASE WHEN attempts >= ? THEN 'failed' ELSE 'open' END"
        " WHERE status = 'running'",
        (max_attempts,),
    )


def claim_next(db):
    return db.execute(
        "UPDATE nodes SET status = 'running', attempts = attempts + 1 WHERE id = ("
        " SELECT id FROM nodes t WHERE kind = 'task' AND status = 'open' AND NOT EXISTS ("
        "  SELECT 1 FROM edges JOIN nodes d ON d.id = src"
        "  WHERE dst = t.id AND d.status != 'verified')"
        " ORDER BY id LIMIT 1) RETURNING *"
    ).fetchone()


def linked_facts(db, task_id):
    return db.execute(
        "SELECT DISTINCT f.* FROM nodes f"
        " JOIN edges made ON made.dst = f.id JOIN edges need ON need.src = made.src"
        " WHERE need.dst = ? AND f.kind = 'fact' ORDER BY f.id",
        (task_id,),
    ).fetchall()


def failed_notes(db, task_id, limit=3):
    rows = db.execute(
        "SELECT note FROM sessions WHERE task_id = ? AND passed = 0 ORDER BY id DESC LIMIT ?",
        (task_id, limit),
    ).fetchall()
    return [row["note"] for row in reversed(rows)]


def close(db, task, passed, note, evidence, steps, tokens, max_attempts):
    status = "verified" if passed else "failed" if task["attempts"] >= max_attempts else "open"
    with db:
        db.execute("BEGIN")
        db.execute(
            "UPDATE nodes SET status = ?, evidence = ? WHERE id = ?",
            (status, evidence, task["id"]),
        )
        db.execute(
            "INSERT INTO sessions (task_id, passed, note, steps, tokens) VALUES (?, ?, ?, ?, ?)",
            (task["id"], passed, note, steps, tokens),
        )
        if passed:
            fact_id = db.execute(
                "INSERT INTO nodes (kind, status, content, evidence)"
                " VALUES ('fact', 'verified', ?, ?)",
                (note, evidence),
            ).lastrowid
            db.execute("INSERT INTO edges VALUES (?, ?)", (task["id"], fact_id))
