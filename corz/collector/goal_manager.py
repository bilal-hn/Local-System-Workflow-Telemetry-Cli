"""Goal Manager: Frictionless goal tracking, episode management, and focus metrics."""

from __future__ import annotations

import logging
import shutil
import subprocess
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.goal")


class GoalManager:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()
        self.notify_path = shutil.which("notify-send")

    def _notify(self, title: str, message: str, urgency: str = "normal") -> None:
        if self.notify_path:
            try:
                subprocess.run(
                    [self.notify_path, "-u", urgency, "-a", "CORZ", title, message],
                    timeout=2.0,
                    check=False,
                )
            except Exception as e:
                logger.debug(f"Desktop notification failed: {e}")

    def set_goal(self, goal_text: str, environment_id: str) -> Dict[str, Any]:
        goal_clean = goal_text.strip()
        if not goal_clean:
            raise ValueError("Goal text cannot be empty.")

        episode_id = self.memory.start_episode(goal=goal_clean, environment_id=environment_id)
        self._notify("🎯 CORZ Goal Set", f'Now tracking episode: "{goal_clean}"')

        return {
            "status": "active",
            "episode_id": episode_id,
            "goal": goal_clean,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }

    def complete_goal(self, outcome: str = "completed") -> Optional[Dict[str, Any]]:
        active = self.memory.get_active_goal()
        if not active:
            return None

        episode_id = self.memory.finish_active_episode(outcome=outcome)
        goal = active.get("goal", "")
        self._notify("✅ CORZ Goal Finished", f'Completed: "{goal}" ({outcome})')

        return {
            "status": "finished",
            "episode_id": episode_id,
            "goal": goal,
            "outcome": outcome,
        }

    def get_status(self) -> Dict[str, Any]:
        active = self.memory.get_active_goal()
        if not active:
            return {"active": False, "message": "No active goal set."}

        start_ts = active.get("start_ts")
        elapsed_str = "unknown"
        if start_ts:
            try:
                start_dt = datetime.fromisoformat(start_ts)
                now_dt = datetime.now(timezone.utc)
                delta = now_dt - start_dt
                hours, remainder = divmod(int(delta.total_seconds()), 3600)
                minutes, seconds = divmod(remainder, 60)
                elapsed_str = f"{hours}h {minutes}m {seconds}s" if hours else f"{minutes}m {seconds}s"
            except Exception:
                pass

        return {
            "active": True,
            "episode_id": active["id"],
            "goal": active["goal"],
            "started_at": start_ts,
            "elapsed": elapsed_str,
            "environment_id": active.get("environment_id"),
        }
