"""Environment Detector: Identifies the active OS, Desktop Environment, and Keybind profile."""

from __future__ import annotations

import hashlib
import logging
import os
import platform
import re
from pathlib import Path
from typing import Optional, Tuple

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.environment")


def ensure_hyprland_env() -> Optional[str]:
    """Ensures HYPRLAND_INSTANCE_SIGNATURE and WAYLAND_DISPLAY are populated in os.environ.
    Discovers active instances dynamically from runtime directories if needed.
    """
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")

    # If already set and socket exists, all good
    if sig and (Path(runtime_dir) / "hypr" / sig / ".socket2.sock").exists():
        return sig

    # Otherwise auto-discover from /run/user/<uid>/hypr/
    hypr_dir = Path(runtime_dir) / "hypr"
    if hypr_dir.exists():
        try:
            instances = sorted(
                [p for p in hypr_dir.iterdir() if p.is_dir() and (p / ".socket2.sock").exists()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if instances:
                sig = instances[0].name
                os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = sig

                if "WAYLAND_DISPLAY" not in os.environ:
                    wayland_socks = sorted(
                        Path(runtime_dir).glob("wayland-[0-9]*"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    if wayland_socks:
                        os.environ["WAYLAND_DISPLAY"] = wayland_socks[0].name
                    else:
                        os.environ["WAYLAND_DISPLAY"] = "wayland-1"

                if "XDG_CURRENT_DESKTOP" not in os.environ:
                    os.environ["XDG_CURRENT_DESKTOP"] = "Hyprland"

                return sig
        except Exception as e:
            logger.debug(f"Failed to auto-discover Hyprland instance: {e}")

    return None


class EnvironmentDetector:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()
        self.cached_env_id: Optional[str] = None

    def detect_os_info(self) -> str:
        os_release_file = Path("/etc/os-release")
        if os_release_file.exists():
            try:
                with open(os_release_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("NAME="):
                            return line.strip().split("=", 1)[1].strip('"\'')
            except Exception as e:
                logger.warning(f"Failed to read /etc/os-release: {e}")

        system = platform.system()
        if system == "Linux":
            return "Linux"
        elif system == "Windows":
            return f"Windows {platform.release()}"
        elif system == "Darwin":
            return f"macOS {platform.mac_ver()[0]}"
        return system

    def detect_desktop_environment(self) -> Tuple[Optional[str], Optional[str]]:
        ensure_hyprland_env()
        de = os.environ.get("XDG_CURRENT_DESKTOP")
        session = os.environ.get("DESKTOP_SESSION")
        wayland = os.environ.get("WAYLAND_DISPLAY")

        wm = None
        if de and "hyprland" in de.lower():
            wm = "Hyprland"
            de = "Hyprland"
        elif session and "hyprland" in session.lower():
            wm = "Hyprland"
            de = "Hyprland"
        elif wayland:
            wm = "Wayland-Compositor"

        return de, wm

    def hash_keybind_config(self) -> Tuple[Optional[str], Optional[str]]:
        """Locates and hashes the window manager's keybinding configuration."""
        candidate_paths = [
            Path.home() / ".config" / "hypr" / "config" / "binds.lua",
            Path.home() / ".config" / "hypr" / "hyprland.conf",
            Path.home() / ".config" / "i3" / "config",
            Path.home() / ".config" / "sway" / "config",
        ]

        for path in candidate_paths:
            if path.exists():
                try:
                    with open(path, "rb") as f:
                        content = f.read()
                    short_hash = hashlib.sha256(content).hexdigest()[:10]
                    return short_hash, str(path)
                except Exception as e:
                    logger.warning(f"Could not hash config {path}: {e}")
                    return None, None

        return None, None

    def get_or_register_environment(self) -> str:
        if self.cached_env_id:
            return self.cached_env_id

        os_name = self.detect_os_info()
        de, wm = self.detect_desktop_environment()
        keybind_hash, config_path = self.hash_keybind_config()

        # Generate slug identifier, e.g. "cachyos_hyprland_v1"
        os_slug = re.sub(r"[^a-zA-Z0-9]", "", os_name.lower())
        de_slug = re.sub(r"[^a-zA-Z0-9]", "", (de or wm or "desktop").lower())
        base_id = f"{os_slug}_{de_slug}"

        # Check existing environment records in memory
        with self.memory._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT environment_id, keybind_config_version
                FROM environment
                WHERE environment_id LIKE ?
                ORDER BY first_seen_at DESC
                """,
                (f"{base_id}%",),
            )
            existing = cur.fetchall()

            matched_env_id = None
            max_version = 0

            for row in existing:
                eid = row["environment_id"]
                cfg_ver = row["keybind_config_version"]

                # Extract version suffix
                ver_match = re.search(r"_v(\d+)$", eid)
                if ver_match:
                    max_version = max(max_version, int(ver_match.group(1)))

                if keybind_hash and cfg_ver == keybind_hash:
                    matched_env_id = eid
                    break

            if matched_env_id:
                env_id = matched_env_id
            else:
                next_version = max_version + 1 if max_version > 0 else 1
                env_id = f"{base_id}_v{next_version}"
                self.memory.upsert_environment(
                    environment_id=env_id,
                    os_name=os_name,
                    desktop_environment=de,
                    window_manager=wm,
                    keybind_config_version=keybind_hash,
                    other_software=[config_path] if config_path else [],
                )
                logger.info(f"Registered new environment profile: {env_id}")

        self.cached_env_id = env_id
        return env_id
