"""Crash-safe SQLite state store for agentd tasks, runs, events, and agent states."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class StateStore:
    """Thread-safe SQLite persistence for the 24/7 supervisor daemon."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    prompt TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    route_reason TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'cli',
                    status TEXT NOT NULL DEFAULT 'queued',
                    priority INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    exit_code INTEGER,
                    log_path TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    est_cost_usd REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    next_run_at TEXT
                );

                CREATE TABLE IF NOT EXISTS agent_state (
                    name TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'sleeping',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    active_task_id TEXT,
                    pid INTEGER,
                    last_wake_at TEXT,
                    last_sleep_at TEXT,
                    total_runs INTEGER NOT NULL DEFAULT 0,
                    total_failures INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    agent_name TEXT NOT NULL DEFAULT '',
                    task_id TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── Agents ──────────────────────────────────────────────────────────

    def sync_agents(self, agent_names_enabled: dict[str, bool]) -> None:
        with self._lock:
            for name, default_enabled in agent_names_enabled.items():
                self._conn.execute(
                    """
                    INSERT INTO agent_state (name, status, enabled)
                    VALUES (?, 'sleeping', ?)
                    ON CONFLICT(name) DO NOTHING
                    """,
                    (name, 1 if default_enabled else 0),
                )
            # Recover any stale 'running' state after a hard crash
            self._conn.execute(
                """
                UPDATE agent_state
                SET status = 'sleeping', active_task_id = NULL, pid = NULL
                WHERE status IN ('running', 'waking')
                """
            )
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'queued', started_at = NULL
                WHERE status = 'running'
                """
            )
            self._conn.commit()

    def get_agent_states(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_state ORDER BY name ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_disabled_agents(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM agent_state WHERE enabled = 0"
            ).fetchall()
            return {str(r["name"]) for r in rows}

    def set_agent_enabled(self, name: str, enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE agent_state
                SET enabled = ?, status = CASE WHEN ? = 0 AND status = 'sleeping' THEN 'disabled'
                                               WHEN ? = 1 AND status = 'disabled' THEN 'sleeping'
                                               ELSE status END
                WHERE name = ?
                """,
                (1 if enabled else 0, 1 if enabled else 0, 1 if enabled else 0, name),
            )
            self._conn.commit()

    def mark_agent_running(self, name: str, task_id: str, pid: int | None) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE agent_state
                SET status = 'running', active_task_id = ?, pid = ?, last_wake_at = ?
                WHERE name = ?
                """,
                (task_id, pid, utc_now_iso(), name),
            )
            self._conn.commit()

    def mark_agent_sleeping(self, name: str, failed: bool = False) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE agent_state
                SET status = CASE WHEN enabled = 1 THEN 'sleeping' ELSE 'disabled' END,
                    active_task_id = NULL,
                    pid = NULL,
                    last_sleep_at = ?,
                    total_runs = total_runs + 1,
                    total_failures = total_failures + ?
                WHERE name = ?
                """,
                (utc_now_iso(), 1 if failed else 0, name),
            )
            self._conn.commit()

    # ── Tasks ───────────────────────────────────────────────────────────

    def enqueue_task(
        self,
        *,
        prompt: str,
        agent_name: str,
        route_reason: str = "",
        source: str = "cli",
        priority: int = 0,
        est_cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        task_id = uuid.uuid4().hex[:10]
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tasks (
                    id, prompt, agent_name, route_reason, source,
                    status, priority, est_cost_usd, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)
                """,
                (
                    task_id,
                    prompt,
                    agent_name,
                    route_reason,
                    source,
                    priority,
                    est_cost_usd,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_task(task_id) or {}

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_tasks(
        self, *, limit: int = 50, status: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def fetch_ready_tasks(self, busy_agents: set[str], limit: int) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM tasks
                WHERE status = 'queued'
                  AND (next_run_at IS NULL OR next_run_at <= ?)
                ORDER BY priority DESC, created_at ASC
                """,
                (now,),
            ).fetchall()
            ready: list[dict[str, Any]] = []
            seen_agents = set(busy_agents)
            for row in rows:
                item = dict(row)
                if item["agent_name"] in seen_agents:
                    continue
                ready.append(item)
                seen_agents.add(item["agent_name"])
                if len(ready) >= limit:
                    break
            return ready

    def mark_task_running(self, task_id: str, log_path: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'running',
                    attempts = attempts + 1,
                    started_at = ?,
                    log_path = ?
                WHERE id = ?
                """,
                (utc_now_iso(), log_path, task_id),
            )
            self._conn.commit()

    def mark_task_finished(
        self,
        task_id: str,
        *,
        status: str,
        exit_code: int | None,
        error: str = "",
        next_run_at: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    exit_code = ?,
                    error = ?,
                    finished_at = CASE WHEN ? = 'queued' THEN NULL ELSE ? END,
                    next_run_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    exit_code,
                    error,
                    status,
                    utc_now_iso(),
                    next_run_at,
                    task_id,
                ),
            )
            self._conn.commit()

    # ── Daily Budget / Rate Caps ────────────────────────────────────────

    def daily_usage(self) -> dict[str, Any]:
        day_prefix = utc_today_str() + "%"
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT agent_name, COUNT(*) AS runs, COALESCE(SUM(est_cost_usd), 0.0) AS cost
                FROM tasks
                WHERE started_at LIKE ?
                GROUP BY agent_name
                """,
                (day_prefix,),
            ).fetchall()
            per_agent = {
                str(r["agent_name"]): {"runs": int(r["runs"]), "cost": float(r["cost"])}
                for r in rows
            }
            total_runs = sum(v["runs"] for v in per_agent.values())
            total_cost = sum(v["cost"] for v in per_agent.values())
            return {
                "date": utc_today_str(),
                "total_runs": total_runs,
                "total_cost_usd": round(total_cost, 4),
                "per_agent": per_agent,
            }

    # ── Events ──────────────────────────────────────────────────────────

    def log_event(
        self, kind: str, message: str, *, agent_name: str = "", task_id: str = ""
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO events (ts, kind, agent_name, task_id, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (utc_now_iso(), kind, agent_name, task_id, message),
            )
            self._conn.commit()

    def list_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
