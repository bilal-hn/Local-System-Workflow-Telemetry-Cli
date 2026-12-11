"""Adaptive Sampler: Implements the adaptive sampling algorithm (SDD Section 6.1)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from corz.collector.app_observer import WindowState

logger = logging.getLogger("corz.adaptive")


class AdaptiveSampler:
    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        coll_cfg = (config or {}).get("collection", {})
        self.base_interval: float = float(coll_cfg.get("base_interval_seconds", 20.0))
        self.burst_interval: float = float(coll_cfg.get("burst_interval_seconds", 2.5))
        self.inactivity_threshold: float = float(coll_cfg.get("inactivity_threshold_seconds", 300.0))

        self.last_capture_time: float = 0.0
        self.last_activity_time: float = time.time()
        self.last_window: Optional[WindowState] = None
        self.in_burst: bool = False

    def register_activity(self) -> None:
        self.last_activity_time = time.time()

    def should_capture(self, current_window: Optional[WindowState], has_input_activity: bool) -> tuple[bool, str]:
        now = time.time()
        time_since_last = now - self.last_capture_time
        time_since_activity = now - self.last_activity_time

        if has_input_activity:
            self.last_activity_time = now

        # 1. Idle detection check
        if time_since_activity > self.inactivity_threshold:
            # User is inactive for >5 mins; back off
            return False, "inactive_backoff"

        # 2. Window switch trigger
        if current_window and self.last_window:
            app_changed = current_window.application != self.last_window.application
            title_changed = current_window.window_title != self.last_window.window_title
            workspace_changed = current_window.workspace != self.last_window.workspace
            address_changed = (
                bool(current_window.address)
                and bool(self.last_window.address)
                and current_window.address != self.last_window.address
            )

            if app_changed or workspace_changed or address_changed:
                self.in_burst = True
                return True, "app_switch"
            elif title_changed and time_since_last >= self.burst_interval:
                return True, "title_switch"

        # 3. Burst interval tick
        interval = self.burst_interval if self.in_burst else self.base_interval
        if time_since_last >= interval:
            self.in_burst = False
            return True, "heartbeat"

        return False, "waiting"

    def record_capture_done(self, window: Optional[WindowState]) -> None:
        self.last_capture_time = time.time()
        self.last_window = window
