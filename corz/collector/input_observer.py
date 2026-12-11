"""Input Observer: Layered input observation model (coarse counters + Level 2 shortcut allowlist)."""

from __future__ import annotations

import fnmatch
import glob
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("corz.input")

DEFAULT_SHORTCUT_ALLOWLIST = [
    "SUPER+*",
    "CTRL+C",
    "CTRL+V",
    "CTRL+X",
    "CTRL+Z",
    "CTRL+S",
    "CTRL+SHIFT+*",
    "ALT+TAB",
    "ALT+F4",
    "SUPER+Enter",
    "SUPER+Q",
]


class InputObserver:
    def __init__(self, allowlist: Optional[List[str]] = None) -> None:
        self.allowlist: List[str] = [s.upper() for s in (allowlist or DEFAULT_SHORTCUT_ALLOWLIST)]
        self.keyboard_count: int = 0
        self.mouse_count: int = 0
        self.pending_shortcuts: List[str] = []
        self._lock = threading.Lock()

        # Pressed modifier tracking
        self.active_modifiers: Set[str] = set()
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False
        self.evdev_available: bool = self._check_evdev_permission()

    @staticmethod
    def _check_evdev_permission() -> bool:
        try:
            import evdev  # type: ignore
            devices = [evdev.InputDevice(path) for path in glob.glob("/dev/input/event*")]
            return any(os.access(dev.path, os.R_OK) for dev in devices)
        except Exception:
            return False

    def start(self) -> None:
        """Attempts to start evdev background listeners for keyboard/mouse."""
        self._running = True
        try:
            import evdev  # type: ignore

            # Check if any event device is readable
            devices = [evdev.InputDevice(path) for path in glob.glob("/dev/input/event*")]
            readable_devices = []
            for dev in devices:
                try:
                    # Test read permission
                    os.access(dev.path, os.R_OK)
                    readable_devices.append(dev)
                except Exception:
                    pass

            if readable_devices:
                self.evdev_available = True
                self._thread = threading.Thread(
                    target=self._evdev_loop,
                    args=(readable_devices,),
                    daemon=True,
                )
                self._thread.start()
                logger.info(f"InputObserver active on {len(readable_devices)} input devices.")
            else:
                logger.info(
                    "InputObserver: /dev/input not accessible by current user. "
                    "Run 'sudo usermod -aG input $USER' for full global keystroke counts."
                )
        except Exception as e:
            logger.debug(f"evdev initialization skipped or failed: {e}")

    def stop(self) -> None:
        self._running = False

    def _evdev_loop(self, devices: list) -> None:
        import select
        from evdev import ecodes  # type: ignore

        MODIFIER_MAP = {
            ecodes.KEY_LEFTCTRL: "CTRL",
            ecodes.KEY_RIGHTCTRL: "CTRL",
            ecodes.KEY_LEFTALT: "ALT",
            ecodes.KEY_RIGHTALT: "ALT",
            ecodes.KEY_LEFTSHIFT: "SHIFT",
            ecodes.KEY_RIGHTSHIFT: "SHIFT",
            ecodes.KEY_LEFTMETA: "SUPER",
            ecodes.KEY_RIGHTMETA: "SUPER",
        }

        fd_to_dev = {dev.fd: dev for dev in devices}

        while self._running:
            try:
                r, _, _ = select.select(list(fd_to_dev.keys()), [], [], 1.0)
                for fd in r:
                    dev = fd_to_dev.get(fd)
                    if not dev:
                        continue
                    for event in dev.read():
                        if event.type == ecodes.EV_KEY:
                            with self._lock:
                                self.keyboard_count += 1

                            key_code = event.code
                            key_val = event.value  # 0=release, 1=press, 2=hold

                            # Track modifier state
                            if key_code in MODIFIER_MAP:
                                mod_name = MODIFIER_MAP[key_code]
                                if key_val == 1:
                                    self.active_modifiers.add(mod_name)
                                elif key_val == 0:
                                    self.active_modifiers.discard(mod_name)

                            elif key_val == 1 and self.active_modifiers:
                                # A non-modifier key was pressed while a modifier was held
                                key_str = ecodes.KEY.get(key_code, f"KEY_{key_code}")
                                if key_str.startswith("KEY_"):
                                    key_str = key_str[4:]

                                mod_prefix = "+".join(sorted(self.active_modifiers))
                                combo = f"{mod_prefix}+{key_str}".upper()

                                # Check against Level 2 allowlist
                                if self._matches_allowlist(combo):
                                    with self._lock:
                                        self.pending_shortcuts.append(combo)

                        elif event.type in (ecodes.EV_REL, ecodes.EV_ABS):
                            with self._lock:
                                self.mouse_count += 1

            except Exception as e:
                logger.debug(f"evdev read loop encountered: {e}")
                time.sleep(0.5)

    def _matches_allowlist(self, combo: str) -> bool:
        for pat in self.allowlist:
            if fnmatch.fnmatch(combo, pat):
                return True
        return False

    def record_activity_ping(self, keyboard: int = 1, mouse: int = 0) -> None:
        """Manual activity registration (used when window focus changes or shell commands fire)."""
        with self._lock:
            self.keyboard_count += keyboard
            self.mouse_count += mouse

    def get_and_reset_counts(self) -> Dict[str, int]:
        with self._lock:
            counts = {
                "keyboard_events": self.keyboard_count,
                "mouse_events": self.mouse_count,
            }
            self.keyboard_count = 0
            self.mouse_count = 0
            return counts

    def pop_shortcuts(self) -> List[str]:
        with self._lock:
            shortcuts = list(self.pending_shortcuts)
            self.pending_shortcuts.clear()
            return shortcuts
