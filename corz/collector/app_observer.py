"""App Observer: Tracks active window, application class, and workspace on Hyprland & Linux."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger("corz.app_observer")


@dataclass
class WindowState:
    application: str
    window_title: str
    workspace: str
    pid: Optional[int] = None
    geometry: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AppObserver:
    def __init__(self) -> None:
        self.hyprctl_path = shutil.which("hyprctl")
        self._last_state: Optional[WindowState] = None

    def get_active_window(self) -> Optional[WindowState]:
        """Queries the active window via Hyprland IPC or fallback."""
        if self.hyprctl_path:
            state = self._query_hyprland()
            if state:
                self._last_state = state
                return state

        return self._last_state

    def _query_hyprland(self) -> Optional[WindowState]:
        try:
            res = subprocess.run(
                [self.hyprctl_path, "activewindow", "-j"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return None

            data = json.loads(res.stdout)
            if not data or not isinstance(data, dict):
                return WindowState(
                    application="Desktop",
                    window_title="Desktop",
                    workspace="unknown",
                )

            app_class = data.get("class") or data.get("initialClass") or "Unknown"
            title = data.get("title") or data.get("initialTitle") or ""
            ws_info = data.get("workspace", {})
            workspace = str(ws_info.get("name") or ws_info.get("id") or "1")
            pid = data.get("pid")

            geometry = {
                "at": data.get("at", [0, 0]),
                "size": data.get("size", [0, 0]),
            }

            return WindowState(
                application=app_class,
                window_title=title,
                workspace=workspace,
                pid=pid,
                geometry=geometry,
            )
        except subprocess.TimeoutExpired:
            logger.warning("hyprctl activewindow timed out")
            return None
        except Exception as e:
            logger.debug(f"Error querying active window: {e}")
            return None

    def get_cursor_pos(self) -> Optional[tuple[int, int]]:
        """Queries cursor position via Hyprland IPC in milliseconds."""
        if not self.hyprctl_path:
            return None
        try:
            res = subprocess.run(
                [self.hyprctl_path, "cursorpos"],
                capture_output=True,
                text=True,
                timeout=0.5,
            )
            if res.returncode == 0 and "," in res.stdout:
                parts = res.stdout.strip().split(",")
                return int(parts[0].strip()), int(parts[1].strip())
        except Exception:
            pass
        return None
