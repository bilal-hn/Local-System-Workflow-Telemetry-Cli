"""CORZ Memory Manager: Centralized storage interface for SQLite."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("corz.memory")

from corz.memory.retention_guard import RetentionGuard, RetentionSafetyError

DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "corz"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "corz.db"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def get_current_iso_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryManager:
    """Thread-safe SQLite interface using WAL mode for concurrent, low-latency writes."""

    def __init__(self, db_path: Optional[Path | str] = None, config: Optional[Dict[str, Any]] = None) -> None:
        if db_path is None:
            configured_path = os.environ.get("CORZ_DB_PATH")
            self.db_path = Path(configured_path).expanduser() if configured_path else DEFAULT_DB_PATH
        else:
            self.db_path = Path(db_path).expanduser()

        self.retention_guard = RetentionGuard(config=config)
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

            cur.execute("SELECT COUNT(*) as count FROM conversation_episodes")
            total_conversations = cur.fetchone()["count"]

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
                "total_conversations": total_conversations,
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

    # ---------------- Conversation Episodes (Chat) ----------------
    def write_conversation_episode(
        self,
        participants: List[str] | str,
        context: str,
        transcript: List[Dict[str, Any]] | str,
        topic: Optional[str] = None,
        observed_patterns: Optional[List[str] | str] = None,
        consent_status: str = "granted",
    ) -> int:
        part_json = json.dumps(participants) if isinstance(participants, list) else str(participants)
        trans_json = json.dumps(transcript) if isinstance(transcript, list) else str(transcript)
        patt_json = json.dumps(observed_patterns) if isinstance(observed_patterns, list) else (str(observed_patterns) if observed_patterns else None)

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO conversation_episodes (
                    participants, context, topic, transcript, observed_patterns, consent_status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (part_json, context, topic, trans_json, patt_json, consent_status),
            )
            row_id = cur.lastrowid or 0

        # Automatically track people / friends participating in the conversation
        if isinstance(participants, list):
            for p in participants:
                self.upsert_person(display_name=str(p), topic=topic, consent_status=consent_status)

        return row_id

    def get_conversation_episodes(self, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, participants, context, topic, transcript, observed_patterns, consent_status
                FROM conversation_episodes
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            )
            rows = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["participants"] = json.loads(d["participants"])
                except Exception:
                    pass
                try:
                    d["transcript"] = json.loads(d["transcript"])
                except Exception:
                    pass
                try:
                    if d.get("observed_patterns"):
                        d["observed_patterns"] = json.loads(d["observed_patterns"])
                except Exception:
                    pass
                rows.append(d)
            return rows

    @staticmethod
    def normalize_name(raw: str) -> str:
        """Normalizes Discord display names across servers, removing server tags, non-standard unicode, and symbols."""
        # Replace non-breaking spaces and split by newline to take first line only
        cleaned = raw.replace("\u00a0", " ").strip()
        first_line = cleaned.split("\n")[0].strip()
        name = first_line.lstrip("@").strip()
        # Strip server tags: | PR, | PA, [SF], etc.
        name = re.sub(r"\s*[\|\[].*$", "", name).strip()
        # Non-standard homoglyphs / stylized letters
        name = name.replace("ø", "o").replace("Ø", "O")
        name = re.sub(r"A\$ce", "Asce", name, flags=re.IGNORECASE)
        # Strip extraneous emoji fluff if valid word chars remain
        clean_alpha = re.sub(r"^[^\w]+|[^\w]+$", "", name).strip()
        if clean_alpha and len(clean_alpha) >= 2:
            name = clean_alpha
        return name

    # ---------------- People & Personal Knowledge Base ----------------
    def upsert_person(
        self,
        display_name: str,
        relationship: Optional[str] = None,
        topic: Optional[str] = None,
        consent_status: str = "granted",
    ) -> int:
        clean_name = self.normalize_name(display_name)
        name_lower = clean_name.lower()
        if not clean_name or name_lower in ("unknown", "corz", "zcorz", "bihhlal") or name_lower.startswith("corz ") or name_lower.startswith("corz|"):
            return 0

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, display_name, relationship, known_topics, interaction_frequency FROM people WHERE LOWER(display_name) = LOWER(?)", (clean_name,))
            row = cur.fetchone()

            if row:
                person_id = row["id"]
                current_rel = relationship or row["relationship"] or "friend"

                existing_topics: List[str] = []
                try:
                    existing_topics = json.loads(row["known_topics"]) if row["known_topics"] else []
                except Exception:
                    pass
                if topic and topic not in existing_topics:
                    existing_topics.append(topic)

                freq_str = row["interaction_frequency"] or "0"
                cnt = 1
                try:
                    m = re.search(r'\d+', freq_str)
                    if m:
                        cnt = int(m.group()) + 1
                except Exception:
                    pass
                new_freq = f"{cnt} interactions"

                cur.execute(
                    """
                    UPDATE people
                    SET relationship = ?, known_topics = ?, interaction_frequency = ?, consent_status = ?
                    WHERE id = ?
                    """,
                    (current_rel, json.dumps(existing_topics), new_freq, consent_status, person_id),
                )
                return person_id
            else:
                topics_list = [topic] if topic else []
                cur.execute(
                    """
                    INSERT INTO people (display_name, relationship, known_topics, interaction_frequency, consent_status)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_name, relationship or "friend", json.dumps(topics_list), "1 interaction", consent_status),
                )
                return cur.lastrowid or 0

    def get_people(self) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, display_name, relationship, known_topics, interaction_frequency, consent_status FROM people ORDER BY id DESC")
            people = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["known_topics"] = json.loads(d["known_topics"]) if d.get("known_topics") else []
                except Exception:
                    d["known_topics"] = []
                people.append(d)
            return people

    def update_person(self, name: str, relationship: Optional[str] = None, topic: Optional[str] = None) -> bool:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, relationship, known_topics FROM people WHERE LOWER(display_name) = LOWER(?)", (name.strip(),))
            row = cur.fetchone()
            if not row:
                return False
            pid = row["id"]
            new_rel = relationship or row["relationship"] or "friend"
            topics = []
            try:
                topics = json.loads(row["known_topics"]) if row["known_topics"] else []
            except Exception:
                pass
            if topic and topic not in topics:
                topics.append(topic)
            cur.execute("UPDATE people SET relationship = ?, known_topics = ? WHERE id = ?", (new_rel, json.dumps(topics), pid))
            return True
