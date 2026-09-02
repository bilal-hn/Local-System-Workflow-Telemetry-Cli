"""Data Verification Engine: Verifies training utility, integrity, and privacy hygiene."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from corz.memory.memory_manager import MemoryManager

SUSPICIOUS_PATTERNS = [
    re.compile(r"password\s*=\s*['\"][^'\"]+['\"]", re.IGNORECASE),
    re.compile(r"bearer\s+[a-zA-Z0-9_\-\.]{20,}", re.IGNORECASE),
    re.compile(r"(ghp|gho|ghu|ghs|ghr)_[a-zA-Z0-9]{36}"),
    re.compile(r"sk-[a-zA-Z0-9]{32,}"),
]


class DatasetVerifier:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()

    def run_full_verification(self) -> Dict[str, Any]:
        with self.memory._get_connection() as conn:
            cur = conn.cursor()

            # 1. Total volume
            cur.execute("SELECT COUNT(*) as cnt FROM raw_events")
            total_raw = cur.fetchone()["cnt"]

            cur.execute("SELECT COUNT(*) as cnt FROM input_shortcuts")
            total_shortcuts = cur.fetchone()["cnt"]

            cur.execute("SELECT COUNT(*) as cnt FROM terminal_history")
            total_terminal = cur.fetchone()["cnt"]

            if total_raw == 0:
                return {
                    "passed": False,
                    "score": 0.0,
                    "message": "Dataset is currently empty. Run 'corz run' to record your first session.",
                }

            # 2. Privacy & Hygiene Scan
            cur.execute("SELECT id, window_title FROM raw_events WHERE window_title IS NOT NULL")
            titles = cur.fetchall()
            leaks = []
            for r in titles:
                t = r["window_title"]
                for p in SUSPICIOUS_PATTERNS:
                    if p.search(t):
                        leaks.append(f"raw_events #{r['id']}")

            cur.execute("SELECT id, command FROM terminal_history WHERE command IS NOT NULL")
            cmds = cur.fetchall()
            for r in cmds:
                c = r["command"]
                for p in SUSPICIOUS_PATTERNS:
                    if p.search(c):
                        leaks.append(f"terminal_history #{r['id']}")

            hygiene_passed = len(leaks) == 0

            # 3. Environment Tagging Completeness
            cur.execute("SELECT COUNT(*) as cnt FROM raw_events WHERE environment_id IS NULL OR environment_id = ''")
            untagged_events = cur.fetchone()["cnt"]
            env_complete = untagged_events == 0

            # 4. Feature Entropy / Title Richness
            non_empty_titles = [r["window_title"] for r in titles if len(r["window_title"].strip()) > 3]
            title_richness_pct = (len(non_empty_titles) / total_raw) * 100.0 if total_raw > 0 else 0.0

            # 5. App Diversity
            cur.execute("SELECT DISTINCT application FROM raw_events")
            unique_apps = [r["application"] for r in cur.fetchall()]

            # 6. Timeline Continuity
            cur.execute("SELECT timestamp FROM raw_events ORDER BY id ASC")
            all_ts = [datetime.fromisoformat(r["timestamp"]) for r in cur.fetchall()]
            large_gaps = 0
            for i in range(1, len(all_ts)):
                delta_sec = (all_ts[i] - all_ts[i - 1]).total_seconds()
                if delta_sec > 900:  # Gap > 15 minutes
                    large_gaps += 1

            # Overall Score calculation
            score = 100.0
            if not hygiene_passed:
                score -= 40.0
            if not env_complete:
                score -= 20.0
            if title_richness_pct < 70.0:
                score -= 15.0
            if total_raw < 20:
                score -= 10.0

            return {
                "passed": score >= 70.0 and hygiene_passed,
                "overall_score": max(0.0, score),
                "total_raw_events": total_raw,
                "total_shortcuts": total_shortcuts,
                "total_terminal_commands": total_terminal,
                "unique_apps_observed": len(unique_apps),
                "app_list": unique_apps[:8],
                "title_richness_pct": round(title_richness_pct, 1),
                "privacy_hygiene_passed": hygiene_passed,
                "leaks_found": len(leaks),
                "environment_tagging_complete": env_complete,
                "large_timeline_gaps": large_gaps,
                "readiness": "Ready for Training Baseline" if score >= 80 else "Collecting Data (Need More Volume)",
            }
