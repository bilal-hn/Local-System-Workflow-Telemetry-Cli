"""Git Observer: Automatically captures git repository context, branches, and commits."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.git")


class GitObserver:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()
        self._last_commit_per_repo: Dict[str, str] = {}

    def inspect_repo(self, directory: Path | str) -> Optional[Dict[str, Any]]:
        dir_path = Path(directory).expanduser()
        if not dir_path.exists():
            return None

        # Check if inside git work tree
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=str(dir_path),
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if res.returncode != 0 or res.stdout.strip() != "true":
                return None

            # Get root dir
            top_level = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=str(dir_path),
                capture_output=True,
                text=True,
                timeout=1.0,
            ).stdout.strip()

            repo_path = Path(top_level)
            repo_name = repo_path.name

            # Branch
            branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                timeout=1.0,
            ).stdout.strip()

            # Latest commit hash & message
            log_res = subprocess.run(
                ["git", "log", "-1", "--format=%h|%s"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                timeout=1.0,
            ).stdout.strip()

            commit_hash, commit_msg = (log_res.split("|", 1) if "|" in log_res else (log_res, ""))

            # Status (modified files count)
            status_res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                timeout=1.0,
            ).stdout.strip()

            files_changed = len([line for line in status_res.splitlines() if line.strip()])

            return {
                "repo_name": repo_name,
                "repo_path": str(repo_path),
                "branch": branch,
                "commit_hash": commit_hash,
                "commit_message": commit_msg,
                "files_changed": files_changed,
            }
        except Exception as e:
            logger.debug(f"Git inspection failed in {dir_path}: {e}")
            return None

    def record_repo_state(self, directory: Path | str, environment_id: str) -> Optional[int]:
        info = self.inspect_repo(directory)
        if not info:
            return None

        repo_name = info["repo_name"]
        commit_sig = f"{info['branch']}:{info['commit_hash']}:{info['files_changed']}"

        # If identical to last recorded state for this repo, skip
        if self._last_commit_per_repo.get(repo_name) == commit_sig:
            return None

        self._last_commit_per_repo[repo_name] = commit_sig

        row_id = self.memory.write_git_activity(
            environment_id=environment_id,
            repo_name=repo_name,
            repo_path=info["repo_path"],
            branch=info["branch"],
            commit_hash=info["commit_hash"],
            commit_message=info["commit_message"],
            files_changed=info["files_changed"],
        )
        logger.debug(f"Recorded git state for {repo_name} on {info['branch']} (commit {info['commit_hash']})")
        return row_id
