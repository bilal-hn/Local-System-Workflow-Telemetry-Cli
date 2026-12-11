"""Retention Guard: Failsafe mechanism preventing accidental or silent screenshot pruning."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("corz.retention_guard")


class RetentionSafetyError(RuntimeError):
    """Raised when an unauthorized or unconfirmed deletion of screenshot files is attempted."""
    pass


class RetentionGuard:
    """Guards screenshot archives against unintended deletion or silent pruning."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        cfg = config or {}
        ret_cfg = cfg.get("retention", {})
        # Safety lock defaults to True (deletion strictly blocked)
        self.safety_lock: bool = ret_cfg.get("safety_lock", True)
        self.auto_deletion_enabled: bool = ret_cfg.get("enable_auto_deletion", False)

    def can_delete_screenshots(self, force: bool = False) -> tuple[bool, str]:
        """Checks if screenshot deletion is permitted."""
        if self.safety_lock and not force:
            msg = (
                "🛡️ RETENTION FAILSAFE ACTIVE: Screenshot deletion is blocked by safety_lock. "
                "To allow deletion, set retention.safety_lock: false in config.yaml or pass force=True."
            )
            logger.warning(msg)
            return False, msg

        if not self.auto_deletion_enabled and not force:
            msg = (
                "🛡️ RETENTION FAILSAFE ACTIVE: Automatic screenshot deletion is disabled. "
                "Explicit user confirmation is required."
            )
            logger.warning(msg)
            return False, msg

        return True, "Deletion permitted."

    def assert_safe_to_delete(self, target_paths: List[Path | str], force: bool = False) -> None:
        """Enforces the failsafe. Raises RetentionSafetyError if deletion is attempted without explicit authorization."""
        allowed, reason = self.can_delete_screenshots(force=force)
        if not allowed:
            raise RetentionSafetyError(
                f"{reason} (Blocked attempt to delete {len(target_paths)} screenshot file(s))"
            )
