"""Browser Observer: Extracts structured search queries, video watches, and AI prompts from browsers."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.browser")

KNOWN_BROWSER_CLASSES = {
    "brave-browser",
    "google-chrome",
    "firefox",
    "chromium",
    "zen-alpha",
    "zen",
    "librewolf",
    "vivaldi",
    "opera",
}

BROWSER_SUFFIX_RE = re.compile(
    r"\s*[-—–]\s*(Brave|Google Chrome|Mozilla Firefox|Chromium|Zen Browser|LibreWolf|Vivaldi|Opera)\s*$",
    re.IGNORECASE,
)


@dataclass
class BrowserActivityEvent:
    domain: str
    action_type: str  # 'search', 'watch', 'prompt', 'repo', 'browse'
    query_or_title: str


class BrowserObserver:
    def __init__(self, memory_manager: Optional[MemoryManager] = None) -> None:
        self.memory = memory_manager or MemoryManager()
        self._last_event: Optional[BrowserActivityEvent] = None

    def is_browser(self, app_class: Optional[str]) -> bool:
        if not app_class:
            return False
        clean = app_class.strip().lower()
        return any(b in clean for b in KNOWN_BROWSER_CLASSES)

    def parse_title(self, raw_title: str) -> Optional[BrowserActivityEvent]:
        if not raw_title or not raw_title.strip():
            return None

        # Clean off browser vendor suffix
        title = BROWSER_SUFFIX_RE.sub("", raw_title.strip()).strip()

        # Clean notification count prefix, e.g. "(3) WhatsApp", "(12) YouTube"
        title = re.sub(r"^\(\d+\)\s*", "", title)

        # 1. YouTube
        if re.search(r"[-—–]\s*YouTube$", title, re.IGNORECASE):
            yt_content = re.sub(r"\s*[-—–]\s*YouTube$", "", title, flags=re.IGNORECASE).strip()
            # Distinguish search vs watching a video
            if yt_content.lower().startswith("search:") or yt_content.lower().endswith("search"):
                clean_q = re.sub(r"(^search:\s*|\s*search$)", "", yt_content, flags=re.IGNORECASE).strip()
                return BrowserActivityEvent(domain="youtube.com", action_type="search", query_or_title=clean_q)
            else:
                return BrowserActivityEvent(domain="youtube.com", action_type="watch", query_or_title=yt_content)

        # 2. Google Search
        if re.search(r"[-—–]\s*Google Search$", title, re.IGNORECASE):
            query = re.sub(r"\s*[-—–]\s*Google Search$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="google.com", action_type="search", query_or_title=query)

        # 3. DuckDuckGo / Brave Search / Bing
        if re.search(r"[-—–]\s*(Brave Search|DuckDuckGo|Bing)$", title, re.IGNORECASE):
            query = re.sub(r"\s*[-—–]\s*(Brave Search|DuckDuckGo|Bing)$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="search", action_type="search", query_or_title=query)

        # 4. GitHub
        if re.search(r"[-—–]\s*GitHub$", title, re.IGNORECASE):
            content = re.sub(r"\s*[-—–]\s*GitHub$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="github.com", action_type="repo", query_or_title=content)

        # 5. AI Chat Interfaces (Claude, ChatGPT, Perplexity)
        if re.search(r"[-—–]\s*ChatGPT$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*ChatGPT$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="chatgpt.com", action_type="prompt", query_or_title=prompt_title)
        if re.search(r"[-—–]\s*Claude$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*Claude$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="claude.ai", action_type="prompt", query_or_title=prompt_title)
        if re.search(r"[-—–]\s*Perplexity$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*Perplexity$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="perplexity.ai", action_type="prompt", query_or_title=prompt_title)

        # 6. Reddit
        if re.search(r"[-—–]\s*Reddit$", title, re.IGNORECASE):
            content = re.sub(r"\s*[-—–]\s*Reddit$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="reddit.com", action_type="browse", query_or_title=content)

        # 7. Generic Website
        parts = re.split(r"\s*[-—–]\s*", title)
        if len(parts) >= 2:
            site = parts[-1].strip().lower()
            page_title = " - ".join(parts[:-1]).strip()
            return BrowserActivityEvent(domain=site, action_type="browse", query_or_title=page_title)

        return BrowserActivityEvent(domain="web", action_type="browse", query_or_title=title)

    def process_window(
        self,
        app_class: str,
        window_title: str,
        environment_id: str,
        raw_event_id: Optional[int] = None,
    ) -> Optional[int]:
        if not self.is_browser(app_class):
            return None

        event = self.parse_title(window_title)
        if not event:
            return None

        # Avoid redundant identical writes
        if self._last_event and (
            self._last_event.domain == event.domain
            and self._last_event.query_or_title == event.query_or_title
            and self._last_event.action_type == event.action_type
        ):
            return None

        self._last_event = event
        row_id = self.memory.write_browser_activity(
            environment_id=environment_id,
            domain=event.domain,
            action_type=event.action_type,
            query_or_title=event.query_or_title,
            raw_event_id=raw_event_id,
        )
        logger.debug(f"Logged browser activity: [{event.action_type}] {event.domain} -> {event.query_or_title}")
        return row_id
