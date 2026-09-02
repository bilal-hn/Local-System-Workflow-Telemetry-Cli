"""Exclusion Filter: Enforces privacy by blacklisting sensitive apps and window patterns."""

from __future__ import annotations

import fnmatch
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("corz.exclusions")

DEFAULT_EXCLUDED_APPS = [
    "1password",
    "keepassxc",
    "bitwarden",
    "org.keepassxc.keepassxc",
    "authpass",
    "enpass",
]

DEFAULT_TITLE_PATTERNS = [
    "*password*",
    "*private browsing*",
    "*incognito*",
    "*banking*",
    "*bitwarden*",
    "*keepass*",
    "*vault*",
    "*authenticator*",
]


class ExclusionFilter:
    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.excluded_apps: List[str] = [app.lower() for app in DEFAULT_EXCLUDED_APPS]
        self.title_patterns: List[str] = [p.lower() for p in DEFAULT_TITLE_PATTERNS]

        if config and "collection" in config and "exclusions" in config["collection"]:
            excl = config["collection"]["exclusions"]
            if "applications" in excl:
                self.excluded_apps.extend([a.lower() for a in excl["applications"]])
            if "window_title_patterns" in excl:
                self.title_patterns.extend([t.lower() for t in excl["window_title_patterns"]])

    def is_excluded(self, application: Optional[str], window_title: Optional[str]) -> bool:
        app_clean = (application or "").strip().lower()
        title_clean = (window_title or "").strip().lower()

        # 1. Check application match
        for excluded_app in self.excluded_apps:
            if excluded_app in app_clean or fnmatch.fnmatch(app_clean, f"*{excluded_app}*"):
                logger.debug(f"Exclusion triggered by app: '{app_clean}' matching '{excluded_app}'")
                return True

        # 2. Check window title patterns
        for pattern in self.title_patterns:
            if fnmatch.fnmatch(title_clean, pattern):
                logger.debug(f"Exclusion triggered by title: '{title_clean}' matching '{pattern}'")
                return True

        return False
