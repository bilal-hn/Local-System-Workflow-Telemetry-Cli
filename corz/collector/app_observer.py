"""App Observer: Tracks active window, application class, and workspace on Hyprland & Linux."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from corz.collector.environment_detector import ensure_hyprland_env

logger = logging.getLogger("corz.app_observer")


@dataclass
class WindowState:
    application: str
    window_title: str
    workspace: str
    address: Optional[str] = None
    pid: Optional[int] = None
    geometry: Optional[Dict[str, Any]] = None
    visible_tiles: Optional[List[Dict[str, Any]]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AppObserver:
    def __init__(self) -> None:
        self.hyprctl_path = shutil.which("hyprctl")
        self._last_state: Optional[WindowState] = None
        self._focus_history: Dict[str, float] = {}

    def get_active_window(self) -> Optional[WindowState]:
        """Queries the active window via Hyprland IPC or fallback."""
        if self.hyprctl_path:
            state = self._query_hyprland()
            if state:
                self._last_state = state
                return state

        return self._last_state

    def _query_visible_tiles(
        self,
        active_ws: str,
        active_address: Optional[str],
        cursor: Optional[tuple[int, int]] = None,
    ) -> List[Dict[str, Any]]:
        """Queries all visible windows on the active workspace and classifies them into states:
        - 'focused': Window currently holding keyboard focus
        - 'co_active_reference': Window active recently (< 5m) or hovered over (active context)
        - 'idle_ambient': Window sitting idle (> 5m without interaction)
        """
        if not self.hyprctl_path:
            return []

        try:
            res = subprocess.run(
                [self.hyprctl_path, "clients", "-j"],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return []

            clients = json.loads(res.stdout)
            if not isinstance(clients, list):
                return []

            now = time.time()
            tiles: List[Dict[str, Any]] = []

            for c in clients:
                ws_name = str(c.get("workspace", {}).get("name") or c.get("workspace", {}).get("id"))
                if ws_name != active_ws or not c.get("mapped") or c.get("hidden"):
                    continue

                addr = c.get("address")
                app_class = c.get("class") or c.get("initialClass") or "Unknown"
                title = c.get("title") or c.get("initialTitle") or ""
                at = c.get("at", [0, 0])
                size = c.get("size", [0, 0])

                is_focused = bool(addr and active_address and addr == active_address)

                # Check if cursor is hovering over this tile's bounding box
                is_hovered = False
                if cursor and len(at) >= 2 and len(size) >= 2:
                    is_hovered = (
                        at[0] <= cursor[0] <= at[0] + size[0]
                        and at[1] <= cursor[1] <= at[1] + size[1]
                    )

                if is_focused:
                    state = "focused"
                    last_focused_sec = 0.0
                    if addr:
                        self._focus_history[addr] = now
                else:
                    last_seen = self._focus_history.get(addr, 0.0) if addr else 0.0
                    elapsed = round(now - last_seen, 1) if last_seen > 0 else 9999.0
                    last_focused_sec = elapsed

                    # If hovered or interacted within last 5 minutes (300s) -> co_active_reference
                    if is_hovered or elapsed <= 300.0:
                        state = "co_active_reference"
                    else:
                        state = "idle_ambient"

                tiles.append({
                    "class": app_class,
                    "title": title,
                    "state": state,
                    "last_focused_sec": last_focused_sec,
                    "at": at,
                    "size": size,
                    "is_hovered": is_hovered,
                })

            return tiles
        except Exception as e:
            logger.debug(f"Error querying visible tiles: {e}")
            return []

    def _query_hyprland(self) -> Optional[WindowState]:
        ensure_hyprland_env()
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
            active_address = data.get("address")

            if active_address:
                self._focus_history[active_address] = time.time()

            geometry = {
                "at": data.get("at", [0, 0]),
                "size": data.get("size", [0, 0]),
            }

            cursor_pos = self.get_cursor_pos()
            visible_tiles = self._query_visible_tiles(
                active_ws=workspace,
                active_address=active_address,
                cursor=cursor_pos,
            )

            return WindowState(
                application=app_class,
                window_title=title,
                workspace=workspace,
                address=active_address,
                pid=pid,
                geometry=geometry,
                visible_tiles=visible_tiles,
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
        ensure_hyprland_env()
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
