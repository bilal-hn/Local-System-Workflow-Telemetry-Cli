"""Screenshot Observer: Captures and compresses Wayland displays via grim & WebP."""

from __future__ import annotations

import io
import logging
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from PIL import Image

from corz.collector.environment_detector import ensure_hyprland_env
from corz.collector.exclusion_filter import ExclusionFilter

logger = logging.getLogger("corz.screenshot")


class ScreenshotObserver:
    def __init__(
        self,
        base_dir: Optional[Path | str] = None,
        config: Optional[Dict[str, Any]] = None,
        exclusion_filter: Optional[ExclusionFilter] = None,
    ) -> None:
        if base_dir:
            self.base_dir = Path(base_dir).expanduser()
        else:
            self.base_dir = Path.home() / ".local" / "share" / "corz" / "screenshots"

        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.grim_path = shutil.which("grim")
        self.exclusion_filter = exclusion_filter or ExclusionFilter()

        # Load configs
        coll_cfg = (config or {}).get("collection", {})
        self.enabled: bool = coll_cfg.get("screenshot_enabled", True)
        self.quality: int = coll_cfg.get("screenshot_quality", 30)
        self.max_width: int = coll_cfg.get("screenshot_max_width", 1920)
        self.interval_seconds: float = float(coll_cfg.get("screenshot_interval_seconds", 20))
        self.last_capture_time: float = 0.0

    def should_capture(
        self,
        trigger_reason: str = "heartbeat",
        action_type: Optional[str] = None,
    ) -> bool:
        """Determines if a screenshot is warranted based on transition vs steady-state and content type."""
        if not self.enabled or not self.grim_path:
            return False

        # 1. Short-form video doomscrolling (Reels, TikTok, Shorts) -> Never take screenshots!
        if action_type in ("shorts", "doomscroll"):
            logger.debug("Screenshot suppressed for short-form video.")
            return False

        now = time.time()
        time_since_last = now - self.last_capture_time

        # 2. Video Streaming & Media Players (Anime, Donghua, Movies, YouTube Watch, MPV, VLC)
        # Capture 1 initial frame on new video/episode start, suppress all heartbeats while watching!
        if action_type in ("watch_anime", "watch_donghua", "watch_movie", "watch_video", "watch"):
            if trigger_reason in ("app_switch", "title_switch"):
                return time_since_last >= 5.0
            return False

        # 3. Reading Manga / Manhwa / Books (PDFs, EPUBs)
        # Capture 1 frame on chapter/book switch, throttle heavily during scrolling (5 mins)
        if action_type in ("read_manga", "read_book"):
            if trigger_reason in ("app_switch", "title_switch"):
                return time_since_last >= 5.0
            return time_since_last >= 300.0  # Max once per 5 minutes while reading

        # 4. Standard active workflows (coding, research, terminal, general browsing)
        if trigger_reason in ("app_switch", "title_switch"):
            return time_since_last >= 2.5

        # Steady-state heartbeat
        return time_since_last >= self.interval_seconds

    def capture(
        self,
        active_app: Optional[str] = None,
        window_title: Optional[str] = None,
        trigger_reason: str = "heartbeat",
        action_type: Optional[str] = None,
        force: bool = False,
    ) -> Optional[str]:
        """Captures screen if not excluded, grim is available, and rate limits permit."""
        if not force and not self.should_capture(trigger_reason, action_type=action_type):
            return None

        # Pre-capture exclusion check
        if self.exclusion_filter.is_excluded(active_app, window_title):
            logger.debug("Screenshot skipped due to active window exclusion.")
            return None

        try:
            ensure_hyprland_env()
            # Capture raw stream via grim
            proc = subprocess.run(
                [self.grim_path, "-t", "ppm", "-"],
                capture_output=True,
                timeout=2.0,
            )
            if proc.returncode != 0 or not proc.stdout:
                logger.warning(f"grim capture failed with returncode {proc.returncode}")
                return None

            # Compress and format with PIL
            img = Image.open(io.BytesIO(proc.stdout))

            # Resize if screen width exceeds max_width
            if img.width > self.max_width:
                scale = self.max_width / float(img.width)
                new_height = int(float(img.height) * scale)
                img = img.resize((self.max_width, new_height), Image.Resampling.LANCZOS)

            # Date partition directory: screenshots/YYYY-MM-DD/
            now = datetime.now(timezone.utc)
            date_folder = self.base_dir / now.strftime("%Y-%m-%d")
            date_folder.mkdir(parents=True, exist_ok=True)

            timestamp_str = now.strftime("%H%M%S_%f")[:10]
            output_file = date_folder / f"{timestamp_str}.webp"

            img.save(output_file, format="WEBP", quality=self.quality, method=4)
            self.last_capture_time = time.time()
            return str(output_file)

        except subprocess.TimeoutExpired:
            logger.warning("grim capture timed out.")
            return None
        except Exception as e:
            logger.warning(f"Error saving screenshot: {e}")
            return None
