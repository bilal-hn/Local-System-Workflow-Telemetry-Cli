"""CORZ Memory Manager: Centralized storage interface for SQLite."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("corz.memory")

DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "corz"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "corz.db"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def get_current_iso_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryManager:
    """Thread-safe SQLite interface using WAL mode for concurrent, low-latency writes."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        if db_path is None:
            configured_path = os.environ.get("CORZ_DB_PATH")
            self.db_path = Path(configured_path).expanduser() if configured_path else DEFAULT_DB_PATH
        else:
            self.db_path = Path(db_path).expanduser()

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,  # Autocommit mode; transactions handled explicitly
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        if not SCHEMA_PATH.exists():
            logger.error(f"Schema file not found at {SCHEMA_PATH}")
            return

        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            schema_sql = f.read()

        with self._get_connection() as conn:
            conn.executescript(schema_sql)

    # ---------------- Environment ----------------
    def upsert_environment(
        self,
        environment_id: str,
        os_name: str,
        desktop_environment: Optional[str] = None,
        window_manager: Optional[str] = None,
        keybind_config_version: Optional[str] = None,
        browser: Optional[str] = None,
        editor: Optional[str] = None,
        other_software: Optional[List[str]] = None,
    ) -> str:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT environment_id FROM environment WHERE environment_id = ?",
                (environment_id,),
            )
            row = cur.fetchone()
            if row:
                return str(row["environment_id"])

            now = get_current_iso_timestamp()
            cur.execute(
                """
                INSERT INTO environment (
                    environment_id, os, desktop_environment, window_manager,
                    keybind_config_version, browser, editor, other_software, first_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    environment_id,
                    os_name,
                    desktop_environment,
                    window_manager,
                    keybind_config_version,
                    browser,
                    editor,
                    json.dumps(other_software or []),
                    now,
                ),
            )
            return environment_id

    # ---------------- Raw Events ----------------
    def write_raw_event(
        self,
        environment_id: str,
        application: str,
        window_title: Optional[str] = None,
        workspace: Optional[str] = None,
        input_summary: Optional[Dict[str, Any]] = None,
        screenshot_path: Optional[str] = None,
        collection_rule_id: Optional[int] = None,
        timestamp: Optional[str] = None,
    ) -> int:
        ts = timestamp or get_current_iso_timestamp()
        summary_json = json.dumps(input_summary) if input_summary else None

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO raw_events (
                    timestamp, environment_id, application, window_title,
                    workspace, input_summary, screenshot_path, collection_rule_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    environment_id,
                    application,
                    window_title,
                    workspace,
                    summary_json,
                    screenshot_path,
                    collection_rule_id,
                ),
            )
            return cur.lastrowid or 0

    # ---------------- Input Shortcuts ----------------
    def write_input_shortcut(
        self,
        environment_id: str,
        shortcut: str,
        raw_event_id: Optional[int] = None,
        inferred_action: Optional[str] = None,
        confidence: float = 1.0,
        timestamp: Optional[str] = None,
    ) -> int:
        ts = timestamp or get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO input_shortcuts (
                    raw_event_id, environment_id, timestamp, shortcut, inferred_action, confidence
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (raw_event_id, environment_id, ts, shortcut, inferred_action, confidence),
            )
            return cur.lastrowid or 0

    # ---------------- Terminal History ----------------
    def write_terminal_command(
        self,
        environment_id: str,
        command: str,
        cwd: Optional[str] = None,
        exit_code: Optional[int] = 0,
        duration_seconds: Optional[float] = None,
        timestamp: Optional[str] = None,
    ) -> int:
        ts = timestamp or get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO terminal_history (
                    timestamp, environment_id, command, cwd, exit_code, duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ts, environment_id, command, cwd, exit_code, duration_seconds),
            )
            return cur.lastrowid or 0

    # ---------------- Goals & Episodes ----------------
    def start_episode(self, goal: str, environment_id: str) -> int:
        ts = get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            # Close any previous active episode
            cur.execute(
                "UPDATE episodes SET end_ts = ?, outcome = 'auto_closed' WHERE end_ts IS NULL",
                (ts,),
            )
            cur.execute(
                """
                INSERT INTO episodes (goal, start_ts, environment_id)
                VALUES (?, ?, ?)
                """,
                (goal, ts, environment_id),
            )
            episode_id = cur.lastrowid or 0
            self.set_state("active_episode_id", str(episode_id))
            self.set_state("active_goal", goal)
            return episode_id

    def finish_active_episode(self, outcome: str = "completed") -> Optional[int]:
        active_id_str = self.get_state("active_episode_id")
        if not active_id_str:
            return None

        episode_id = int(active_id_str)
        ts = get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE episodes SET end_ts = ?, outcome = ? WHERE id = ?",
                (ts, outcome, episode_id),
            )
            self.set_state("active_episode_id", "")
            self.set_state("active_goal", "")
            return episode_id

    def get_active_goal(self) -> Optional[Dict[str, Any]]:
        active_id_str = self.get_state("active_episode_id")
        if not active_id_str:
            return None

        try:
            episode_id = int(active_id_str)
        except ValueError:
            return None

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM episodes WHERE id = ?", (episode_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    # ---------------- State Key-Value ----------------
    def set_state(self, key: str, value: str) -> None:
        now = get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO collector_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT value FROM collector_state WHERE key = ?", (key,))
            row = cur.fetchone()
            return row["value"] if row else default

    # ---------------- Stats & Summaries ----------------
    def get_stats_summary(self) -> Dict[str, Any]:
        with self._get_connection() as conn:
            cur = conn.cursor()

            cur.execute("SELECT COUNT(*) as count FROM raw_events")
            total_events = cur.fetchone()["count"]

            cur.execute("SELECT COUNT(*) as count FROM input_shortcuts")
            total_shortcuts = cur.fetchone()["count"]

            cur.execute("SELECT COUNT(*) as count FROM terminal_history")
            total_terminal = cur.fetchone()["count"]

            cur.execute("SELECT COUNT(*) as count FROM browser_activity")
            total_browser = cur.fetchone()["count"]

            cur.execute("SELECT COUNT(*) as count FROM git_activity")
            total_git = cur.fetchone()["count"]

            cur.execute("SELECT COUNT(*) as count FROM episodes")
            total_episodes = cur.fetchone()["count"]

            cur.execute("SELECT MIN(timestamp) as min_ts, MAX(timestamp) as max_ts FROM raw_events")
            ts_row = cur.fetchone()

            cur.execute(
                """
                SELECT application, COUNT(*) as app_count
                FROM raw_events
                GROUP BY application
                ORDER BY app_count DESC
                LIMIT 5
                """
            )
            top_apps = [dict(r) for r in cur.fetchall()]

            active_goal = self.get_active_goal()

            return {
                "total_raw_events": total_events,
                "total_shortcuts": total_shortcuts,
                "total_terminal_commands": total_terminal,
                "total_browser_activities": total_browser,
                "total_git_activities": total_git,
                "total_episodes": total_episodes,
                "first_recorded": ts_row["min_ts"] if ts_row else None,
                "last_recorded": ts_row["max_ts"] if ts_row else None,
                "top_applications": top_apps,
                "active_goal": active_goal,
                "db_path": str(self.db_path),
                "db_size_bytes": self.db_path.stat().st_size if self.db_path.exists() else 0,
            }

    # ---------------- Browser Activity ----------------
    def write_browser_activity(
        self,
        environment_id: str,
        domain: str,
        action_type: str,
        query_or_title: str,
        url: Optional[str] = None,
        raw_event_id: Optional[int] = None,
        timestamp: Optional[str] = None,
    ) -> int:
        ts = timestamp or get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO browser_activity (
                    raw_event_id, timestamp, environment_id, domain, action_type, query_or_title, url
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (raw_event_id, ts, environment_id, domain, action_type, query_or_title, url),
            )
            return cur.lastrowid or 0

    # ---------------- Git Activity ----------------
    def write_git_activity(
        self,
        environment_id: str,
        repo_name: str,
        repo_path: str,
        branch: str,
        commit_hash: Optional[str] = None,
        commit_message: Optional[str] = None,
        files_changed: Optional[int] = 0,
        lines_added: Optional[int] = 0,
        lines_deleted: Optional[int] = 0,
        timestamp: Optional[str] = None,
    ) -> int:
        ts = timestamp or get_current_iso_timestamp()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO git_activity (
                    timestamp, environment_id, repo_name, repo_path, branch,
                    commit_hash, commit_message, files_changed, lines_added, lines_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    environment_id,
                    repo_name,
                    repo_path,
                    branch,
                    commit_hash,
                    commit_message,
                    files_changed,
                    lines_added,
                    lines_deleted,
                ),
            )
            return cur.lastrowid or 0
