"""Collector Engine: Central orchestrator daemon for all observers on CachyOS / Linux."""

from __future__ import annotations

import logging
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from corz.collector.adaptive_sampler import AdaptiveSampler
from corz.collector.app_observer import AppObserver, WindowState
from corz.collector.browser_observer import BrowserObserver
from corz.collector.environment_detector import EnvironmentDetector, ensure_hyprland_env
from corz.collector.exclusion_filter import ExclusionFilter
from corz.collector.git_observer import GitObserver
from corz.collector.goal_manager import GoalManager
from corz.collector.input_observer import InputObserver
from corz.collector.screenshot_observer import ScreenshotObserver
from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.engine")

STATUS_FILE = Path.home() / ".local" / "share" / "corz" / "collector.status"


class CollectorEngine:
    def __init__(self, config_path: Optional[Path | str] = None) -> None:
        self.config = self._load_config(config_path)
        self.memory = MemoryManager()
        self.env_detector = EnvironmentDetector(self.memory)
        self.environment_id = self.env_detector.get_or_register_environment()
        self.memory.set_state("current_environment_id", self.environment_id)

        self.exclusion_filter = ExclusionFilter(self.config)
        self.app_observer = AppObserver()
        self.screenshot_observer = ScreenshotObserver(
            config=self.config,
            exclusion_filter=self.exclusion_filter,
        )
        self.input_observer = InputObserver(
            allowlist=self.config.get("environment", {}).get("keybind_shortcut_allowlist")
        )
        self.adaptive_sampler = AdaptiveSampler(self.config)
        self.goal_manager = GoalManager(self.memory)
        self.browser_observer = BrowserObserver(self.memory)
        self.git_observer = GitObserver(self.memory)

        self.chat_bridge = None
        if self.config.get("chat_bridge", {}).get("enabled", False):
            try:
                from corz.integrations.chat_bridge import ChatBridgeServer
                self.chat_bridge = ChatBridgeServer(self.config, self.memory)
            except Exception as e:
                logger.warning(f"Failed to initialize ChatBridgeServer: {e}")

        self._last_cursor_pos: Optional[tuple[int, int]] = None
        self._running = False
        self._wake_event = threading.Event()
        self._hypr_thread: Optional[threading.Thread] = None

    def _load_config(self, path: Optional[Path | str]) -> Dict[str, Any]:
        default_conf_path = Path(__file__).parent.parent / "config" / "config.yaml"
        target_path = Path(path) if path else default_conf_path
        if target_path.exists():
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    return yaml.safe_load(f) or {}
            except Exception as e:
                logger.warning(f"Failed to load config from {target_path}: {e}")
        return {}

    @property
    def is_paused(self) -> bool:
        if STATUS_FILE.exists():
            try:
                return STATUS_FILE.read_text(encoding="utf-8").strip().lower() == "paused"
            except Exception:
                return False
        return False

    def pause(self) -> None:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text("paused", encoding="utf-8")
        self.memory.set_state("collector_status", "paused")
        self.goal_manager._notify("⏸️ CORZ Paused", "Observation and data recording paused.")
        logger.info("Collector paused.")

    def resume(self) -> None:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text("running", encoding="utf-8")
        self.memory.set_state("collector_status", "running")
        self.goal_manager._notify("▶️ CORZ Resumed", "Observation active.")
        logger.info("Collector resumed.")

    def get_status(self) -> Dict[str, Any]:
        paused = self.is_paused
        return {
            "status": "paused" if paused else "running",
            "environment_id": self.environment_id,
            "evdev_active": self.input_observer.evdev_available,
            "active_goal": self.memory.get_active_goal(),
            "status_file": str(STATUS_FILE),
        }

    def _hyprland_socket_listener(self) -> None:
        """Listens to Hyprland IPC event socket to wake up sampler instantly on window changes."""
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"

        while self._running:
            instance = ensure_hyprland_env()
            if not instance:
                time.sleep(2.0)
                continue

            sock_path = Path(runtime_dir) / "hypr" / instance / ".socket2.sock"
            if not sock_path.exists():
                time.sleep(2.0)
                continue

            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(str(sock_path))
                s.setblocking(True)
                logger.info("Hyprland event socket connected.")

                while self._running:
                    data = s.recv(1024)
                    if not data:
                        break
                    text = data.decode("utf-8", errors="ignore")
                    if any(
                        ev in text
                        for ev in (
                            "activewindow",
                            "workspace",
                            "focusedmon",
                            "openwindow",
                            "closewindow",
                        )
                    ):
                        self.adaptive_sampler.register_activity()
                        self.input_observer.record_activity_ping(keyboard=1, mouse=0)
                        self._wake_event.set()
                s.close()
            except Exception as e:
                logger.debug(f"Hyprland socket reconnecting: {e}")
                time.sleep(2.0)

    def step(self) -> None:
        if self.is_paused:
            time.sleep(1.0)
            return

        cursor_pos = self.app_observer.get_cursor_pos()
        if cursor_pos and cursor_pos != self._last_cursor_pos:
            self._last_cursor_pos = cursor_pos
            self.input_observer.record_activity_ping(keyboard=0, mouse=1)
            self.adaptive_sampler.register_activity()

        current_win = self.app_observer.get_active_window()
        input_counts = self.input_observer.get_and_reset_counts()
        shortcuts = self.input_observer.pop_shortcuts()

        has_activity = (
            input_counts.get("keyboard_events", 0) > 0
            or input_counts.get("mouse_events", 0) > 0
            or bool(shortcuts)
        )

        should_cap, trigger_reason = self.adaptive_sampler.should_capture(
            current_window=current_win,
            has_input_activity=has_activity,
        )

        if not should_cap or not current_win:
            return

        # Check exclusion rules
        if self.exclusion_filter.is_excluded(current_win.application, current_win.window_title):
            logger.debug(f"Skipping capture: window '{current_win.window_title}' is excluded.")
            self.adaptive_sampler.record_capture_done(current_win)
            return

        # Determine activity type for content-aware capture and retention
        action_type = None
        app_clean = (current_win.application or "").lower()
        title_clean = (current_win.window_title or "").lower()

        if self.browser_observer.is_browser(current_win.application):
            parsed_be = self.browser_observer.parse_title(current_win.window_title)
            if parsed_be:
                action_type = parsed_be.action_type
        elif any(p in app_clean for p in ("mpv", "vlc", "stremio", "celluloid", "totem", "kodi")):
            action_type = "watch_video"
        elif any(r in app_clean for r in ("okular", "zathura", "evince", "calibre", "foliate", "sioyek", "mupdf", "xreader")) or title_clean.endswith((".pdf", ".epub", ".mobi", ".djvu")):
            action_type = "read_book"

        # Take screenshot with content-aware action_type policy
        screenshot_path = self.screenshot_observer.capture(
            active_app=current_win.application,
            window_title=current_win.window_title,
            trigger_reason=trigger_reason,
            action_type=action_type,
        )

        # Build enriched input & tile context summary
        payload_summary = dict(input_counts)
        if current_win.visible_tiles:
            payload_summary["visible_tiles"] = current_win.visible_tiles

        # Write to SQLite raw_events
        raw_id = self.memory.write_raw_event(
            environment_id=self.environment_id,
            application=current_win.application,
            window_title=current_win.window_title,
            workspace=current_win.workspace,
            input_summary=payload_summary,
            screenshot_path=screenshot_path,
        )

        # Write shortcuts
        for sc in shortcuts:
            self.memory.write_input_shortcut(
                environment_id=self.environment_id,
                shortcut=sc,
                raw_event_id=raw_id,
            )

        # Process browser activities for active window OR co-active reference tiles
        tiles_to_check = current_win.visible_tiles or [
            {"class": current_win.application, "title": current_win.window_title, "state": "focused"}
        ]
        for tile in tiles_to_check:
            t_app = tile.get("class", "")
            t_title = tile.get("title", "")
            t_state = tile.get("state", "focused")
            # Only record browser activity for focused or active reference tiles (ignore idle ambient)
            if t_state in ("focused", "co_active_reference") and self.browser_observer.is_browser(t_app):
                self.browser_observer.process_window(
                    app_class=t_app,
                    window_title=t_title,
                    environment_id=self.environment_id,
                    raw_event_id=raw_id,
                )

        # Record Git activity if working in a repository
        self.git_observer.record_repo_state(os.getcwd(), self.environment_id)

        self.adaptive_sampler.record_capture_done(current_win)
        logger.debug(
            f"Observation recorded [#{raw_id}]: {current_win.application} - {current_win.window_title} ({trigger_reason})"
        )

    def run(self) -> None:
        self._running = True
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not STATUS_FILE.exists():
            STATUS_FILE.write_text("running", encoding="utf-8")

        self.input_observer.start()

        # Start reactive Hyprland event socket thread
        self._hypr_thread = threading.Thread(
            target=self._hyprland_socket_listener,
            daemon=True,
        )
        self._hypr_thread.start()

        # Start Chat Bridge if enabled
        if self.chat_bridge:
            self.chat_bridge.start_in_thread()

        # Signal handlers
        def _stop_handler(sig: int, frame: Any) -> None:
            logger.info("Termination signal received. Shutting down cleanly...")
            self._running = False
            self._wake_event.set()

        signal.signal(signal.SIGINT, _stop_handler)
        signal.signal(signal.SIGTERM, _stop_handler)

        logger.info(f"CORZ Collector daemon started. Environment: {self.environment_id}")
        self.goal_manager._notify(
            "🟢 CORZ Active",
            f"Recording started on {self.environment_id}.",
        )

        while self._running:
            try:
                self.step()
                # Wait for next tick or wake event
                self._wake_event.wait(timeout=1.0)
                self._wake_event.clear()
            except Exception as e:
                logger.error(f"Error in collector loop: {e}", exc_info=True)
                time.sleep(1.0)

        if self.chat_bridge:
            self.chat_bridge.stop()

        self.input_observer.stop()
        logger.info("CORZ Collector stopped.")
