"""Shell Observer: Records executed terminal commands, directories, duration, and status."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.shell")

# Patterns that indicate sensitive credentials in commands
SENSITIVE_COMMAND_PATTERNS = [
    re.compile(r"export\s+.*(token|secret|key|pass|cred|auth)", re.IGNORECASE),
    re.compile(r"^\s*pass\s+", re.IGNORECASE),
    re.compile(r"^\s*gpg\s+.*--passphrase", re.IGNORECASE),
    re.compile(r"bearer\s+[a-zA-Z0-9_\-\.]{15,}", re.IGNORECASE),
]


class ShellObserver:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()

    def is_sensitive(self, command: str) -> bool:
        cmd_strip = command.strip()
        for pat in SENSITIVE_COMMAND_PATTERNS:
            if pat.search(cmd_strip):
                return True
        return False

    def record(
        self,
        command: str,
        cwd: str,
        exit_code: int = 0,
        duration_ms: Optional[float] = None,
        environment_id: Optional[str] = None,
    ) -> Optional[int]:
        if not command or not command.strip():
            return None

        clean_cmd = command.strip()
        if self.is_sensitive(clean_cmd):
            logger.info("Skipping sensitive terminal command recording.")
            clean_cmd = "[REDACTED_SENSITIVE_COMMAND]"

        duration_sec = (duration_ms / 1000.0) if duration_ms is not None else None
        env_id = environment_id or self.memory.get_state("current_environment_id") or "unknown_env"

        row_id = self.memory.write_terminal_command(
            environment_id=env_id,
            command=clean_cmd,
            cwd=cwd,
            exit_code=exit_code,
            duration_seconds=duration_sec,
        )
        return row_id

    @staticmethod
    def generate_fish_hook() -> str:
        return """# CORZ Terminal Activity Hook for Fish Shell
function __corz_record_postexec --on-event fish_postexec
    test -z "$argv[1]"; and return
    
    # Run CLI in background to avoid any latency
    if type -q corz
        command corz record-cmd --cmd "$argv[1]" --status "$status" --duration "$CMD_DURATION" --pwd "$PWD" >/dev/null 2>&1 &
    end
end
"""

    def install_fish_hook(self) -> Path:
        fish_conf_dir = Path.home() / ".config" / "fish" / "conf.d"
        fish_conf_dir.mkdir(parents=True, exist_ok=True)
        target_file = fish_conf_dir / "corz.fish"
        target_file.write_text(self.generate_fish_hook(), encoding="utf-8")
        logger.info(f"Installed Fish shell hook to {target_file}")
        return target_file
