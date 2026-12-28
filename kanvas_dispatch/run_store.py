import os
import sqlite3
from contextlib import contextmanager


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, born TEXT NOT NULL, stage TEXT NOT NULL, branch TEXT, worktree TEXT,
    loops INTEGER NOT NULL DEFAULT 0, feedback TEXT NOT NULL DEFAULT '', mark INTEGER NOT NULL DEFAULT 0,
    started INTEGER NOT NULL DEFAULT 0, creating INTEGER NOT NULL DEFAULT 0, yolo_done INTEGER NOT NULL DEFAULT 0,
    reviewed INTEGER NOT NULL DEFAULT 0, merged_at REAL, pr TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    key TEXT PRIMARY KEY, task_id TEXT NOT NULL, born TEXT NOT NULL, role TEXT NOT NULL, state TEXT NOT NULL,
    runner TEXT NOT NULL, agent TEXT, model TEXT, effort TEXT, handle TEXT, cwd TEXT NOT NULL,
    result_path TEXT NOT NULL, summary TEXT, started REAL NOT NULL, idle_since REAL, ended REAL, head TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_run_per_task ON runs (task_id) WHERE state IN ('starting', 'running');
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL, task_id TEXT, run_key TEXT, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY, at REAL, run_key TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS waits (run_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, since REAL NOT NULL,
    notice TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scratch (run_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, branch TEXT NOT NULL, path TEXT,
    head TEXT, problem TEXT);
CREATE TABLE IF NOT EXISTS orchestrator (
    id INTEGER PRIMARY KEY CHECK (id = 1), run_id TEXT, sender TEXT, cwd TEXT, handle TEXT, problem TEXT,
    started REAL NOT NULL DEFAULT 0, tried REAL NOT NULL DEFAULT 0, ready INTEGER NOT NULL DEFAULT 0,
    silent REAL, told TEXT,
    failures INTEGER NOT NULL DEFAULT 0, down INTEGER NOT NULL DEFAULT 0, retire INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO orchestrator (id) VALUES (1);
CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, task_id TEXT NOT NULL, at REAL NOT NULL);
"""


class Store:
    def __init__(self, state_dir):
        os.makedirs(os.path.join(state_dir, "results"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(state_dir, "flow.db"), timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.depth = 0
        if "pr" not in [column["name"] for column in self.rows("PRAGMA table_info(tasks)")]:
            self.write("ALTER TABLE tasks ADD COLUMN pr TEXT")
            self.write("UPDATE tasks SET pr = 'before'")
        if "result_seen" not in [column["name"] for column in self.rows("PRAGMA table_info(runs)")]:
            self.write("ALTER TABLE runs ADD COLUMN result_seen REAL")
        if "question" not in [column["name"] for column in self.rows("PRAGMA table_info(runs)")]:
            self.write("ALTER TABLE runs ADD COLUMN question INTEGER")

    @contextmanager
    def atomic(self):
        self.depth += 1
        try:
            yield
        except BaseException:
            if self.depth == 1:
                self.db.rollback()
            raise
        else:
            if self.depth == 1:
                self.db.commit()
        finally:
            self.depth -= 1

    def rows(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def row(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def write(self, sql, *args):
        with self.atomic():
            self.db.execute(sql, args)

    def task(self, task_id):
        return self.row("SELECT * FROM tasks WHERE task_id = ?", task_id)

    def update(self, table, key, **values):
        column = "task_id" if table == "tasks" else "key"
        sets = ", ".join(f"{k} = ?" for k in values)
        self.write(f"UPDATE {table} SET {sets} WHERE {column} = ?", *values.values(), key)

    def active_run(self, task_id):
        return self.row("SELECT * FROM runs WHERE task_id = ? AND state IN ('starting', 'running')", task_id)

    def close(self):
        self.db.close()
