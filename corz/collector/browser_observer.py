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


# 1. Anime Streaming Sites
ANIME_SITES = {
    "anikoto": "anikoto",
    "animepahe": "animepahe",
    "re:anime": "reanime",
    "reanime": "reanime",
    "miruro": "miruro",
    "mkissa": "mkissa",
    "anidb": "anidb",
    "anizone": "anizone",
    "animestream": "animestream",
    "crunchyroll": "crunchyroll",
    "kickassanime": "kickassanime",
    "aniwaves": "aniwaves",
    "anime nexus": "animenexus",
    "animenexus": "animenexus",
    "bilibili": "bilibili",
    "anineko": "anineko",
    "anibd": "anibd",
    "animeonsen": "animeonsen",
    "anify": "anify",
    "anisnatch": "anisnatch",
    "animex": "animex",
    "aniwatch": "aniwatch",
    "hianime": "hianime",
    "9anime": "9anime",
    "gogoanime": "gogoanime",
    "zoro.to": "zoro",
    "zoro": "zoro",
    "yugenanime": "yugenanime",
    "allanime": "allanime",
}

# 2. Donghua Streaming Sites
DONGHUA_SITES = {
    "animekhor": "animekhor",
    "animexin": "animexin",
    "donghuastream": "donghuastream",
    "myanime.live": "myanime.live",
    "lmanime": "lmanime",
    "anime cube": "animecube",
    "animecube": "animecube",
    "anoboye": "anoboye",
}

# 3. Manga / Manhwa / Webtoons Reading Sites
MANGA_SITES = {
    "comix": "comix",
    "mangadotnet": "mangadotnet",
    "atsumaru": "atsumaru",
    "mangaball": "mangaball",
    "onisaga": "onisaga",
    "mangafire": "mangafire",
    "weeb central": "weebcentral",
    "weebcentral": "weebcentral",
    "mangago": "mangago",
    "mkissa manga": "mkissa",
    "bookwalker": "bookwalker",
    "rakuten kobo": "kobo",
    "kobo": "kobo",
    "mangataro": "mangataro",
    "mangacloud": "mangacloud",
    "mangakatana": "mangakatana",
    "mangak": "mangak",
    "cubari": "cubari",
    "kaliscan": "kaliscan",
    "vymanga": "vymanga",
    "likemanga": "likemanga",
    "manga plus": "mangaplus",
    "mangaplus": "mangaplus",
    "chikari": "chikari.moe",
    "mangahub": "mangahub",
    "scans.gg": "scans.gg",
    "dynasty reader": "dynasty-scans",
    "dynasty-scans": "dynasty-scans",
    "manganato": "manganato",
    "asura": "asurascans",
    "asurascans": "asurascans",
    "reaper scans": "reaperscans",
    "reaperscans": "reaperscans",
    "reaper": "reaperscans",
    "flame comics": "flamecomics",
    "flamecomics": "flamecomics",
    "flamescans": "flamecomics",
    "mangadex": "mangadex",
    "webtoons": "webtoons",
    "webtoon": "webtoons",
    "tapas": "tapas",
    "bato.to": "batoto",
    "batoto": "batoto",
}

# 4. Movies / Series / Streaming Sites (Mainstream + Popular Pirate)
MOVIE_SITES = {
    "hydrahd": "hydrahd",
    "fmovies": "fmovies",
    "123movies": "123movies",
    "bflix": "bflix",
    "soap2day": "soap2day",
    "hurawatch": "hurawatch",
    "flixtor": "flixtor",
    "solarmovie": "solarmovie",
    "sflix": "sflix",
    "cineb": "cineb",
    "lookmovie": "lookmovie",
    "stremio": "stremio",
    "netflix": "netflix",
    "prime video": "primevideo",
    "primevideo": "primevideo",
    "disney+": "disneyplus",
    "disneyplus": "disneyplus",
    "hulu": "hulu",
    "max.com": "hbomax",
    "hbo max": "hbomax",
}

# 5. Short-form & Social Media (Doomscroll)
SOCIAL_SHORTS_SITES = {
    "instagram": "instagram",
    "tiktok": "tiktok",
    "reels": "reels",
}


@dataclass
class BrowserActivityEvent:
    domain: str
    action_type: str  # 'search', 'watch', 'watch_anime', 'watch_donghua', 'read_manga', 'watch_movie', 'read_book', 'shorts', 'prompt', 'repo', 'browse'
    query_or_title: str


def _clean_site_suffix(title: str, site_key: str) -> str:
    """Removes ' - SiteName' or '| SiteName' from window title while preserving chapter/episode numbers."""
    parts = re.split(r"\s*[-—–|/]\s*", title)
    clean_parts = [p.strip() for p in parts if site_key not in p.lower()]
    return " - ".join(clean_parts) if clean_parts else title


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
        title_lower = title.lower()

        # 1. Downloaded Books / PDFs viewed in browser
        if re.search(r"\.(pdf|epub|mobi|djvu)($|\s*[-—–])", title, re.IGNORECASE):
            clean_book = re.sub(r"\.(pdf|epub|mobi|djvu).*", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="pdf_reader", action_type="read_book", query_or_title=clean_book)

        # 2. YouTube
        if re.search(r"[-—–]\s*YouTube$", title, re.IGNORECASE) or title_lower.endswith("youtube"):
            yt_content = re.sub(r"\s*[-—–]\s*YouTube$", "", title, flags=re.IGNORECASE).strip()

            # YouTube Shorts
            if "#shorts" in yt_content.lower() or "shorts" in yt_content.lower():
                return BrowserActivityEvent(domain="youtube.com", action_type="shorts", query_or_title=yt_content)

            # YouTube Search
            if yt_content.lower().startswith("search:") or yt_content.lower().endswith("search"):
                clean_q = re.sub(r"(^search:\s*|\s*search$)", "", yt_content, flags=re.IGNORECASE).strip()
                return BrowserActivityEvent(domain="youtube.com", action_type="search", query_or_title=clean_q)

            # YouTube Watch
            return BrowserActivityEvent(domain="youtube.com", action_type="watch", query_or_title=yt_content)

        # 3. Donghua Streaming Sites (checked before anime for longer slugs like animexin)
        for site_key, domain in DONGHUA_SITES.items():
            if site_key in title_lower:
                clean_title = _clean_site_suffix(title, site_key)
                return BrowserActivityEvent(domain=domain, action_type="watch_donghua", query_or_title=clean_title)

        # 4. Anime Streaming Sites
        for site_key, domain in ANIME_SITES.items():
            if site_key in title_lower:
                clean_title = _clean_site_suffix(title, site_key)
                return BrowserActivityEvent(domain=domain, action_type="watch_anime", query_or_title=clean_title)

        # 5. Manga / Manhwa / Webtoons Reading Sites
        for site_key, domain in MANGA_SITES.items():
            if site_key in title_lower:
                clean_title = _clean_site_suffix(title, site_key)
                return BrowserActivityEvent(domain=domain, action_type="read_manga", query_or_title=clean_title)

        # 6. Movies & TV Shows (Mainstream + Pirate Sites)
        for site_key, domain in MOVIE_SITES.items():
            if site_key in title_lower:
                clean_title = _clean_site_suffix(title, site_key)
                return BrowserActivityEvent(domain=domain, action_type="watch_movie", query_or_title=clean_title)

        # 7. Short-form Social Media (Instagram Reels, TikTok)
        for site_key, domain in SOCIAL_SHORTS_SITES.items():
            if site_key in title_lower:
                return BrowserActivityEvent(domain=domain, action_type="shorts", query_or_title=title)

        # 8. Search Engines
        if re.search(r"[-—–]\s*Google Search$", title, re.IGNORECASE):
            query = re.sub(r"\s*[-—–]\s*Google Search$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="google.com", action_type="search", query_or_title=query)
        if re.search(r"[-—–]\s*(Brave Search|DuckDuckGo|Bing)$", title, re.IGNORECASE):
            query = re.sub(r"\s*[-—–]\s*(Brave Search|DuckDuckGo|Bing)$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="search", action_type="search", query_or_title=query)

        # 9. GitHub / GitLab
        if re.search(r"[-—–]\s*GitHub$", title, re.IGNORECASE):
            content = re.sub(r"\s*[-—–]\s*GitHub$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="github.com", action_type="repo", query_or_title=content)

        # 10. AI Chat Interfaces (Claude, ChatGPT, Perplexity)
        if re.search(r"[-—–]\s*ChatGPT$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*ChatGPT$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="chatgpt.com", action_type="prompt", query_or_title=prompt_title)
        if re.search(r"[-—–]\s*Claude$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*Claude$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="claude.ai", action_type="prompt", query_or_title=prompt_title)
        if re.search(r"[-—–]\s*Perplexity$", title, re.IGNORECASE):
            prompt_title = re.sub(r"\s*[-—–]\s*Perplexity$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="perplexity.ai", action_type="prompt", query_or_title=prompt_title)

        # 11. Reddit
        if re.search(r"[-—–]\s*Reddit$", title, re.IGNORECASE):
            content = re.sub(r"\s*[-—–]\s*Reddit$", "", title, flags=re.IGNORECASE).strip()
            return BrowserActivityEvent(domain="reddit.com", action_type="browse", query_or_title=content)

        # 12. Generic Website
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
