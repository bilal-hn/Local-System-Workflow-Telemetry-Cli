"""CORZ Chat Bridge: Live browser bridge receiver and historical chat importer."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from corz.memory.memory_manager import MemoryManager

logger = logging.getLogger("corz.chat_bridge")


@dataclass
class ChatMessage:
    sender: str
    text: str
    timestamp: str
    message_id: Optional[str] = None
    sender_id: Optional[str] = None
    is_self: bool = False
    reply_to: Optional[str] = None
    reply_to_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ChannelBuffer:
    """Manages an in-memory rolling buffer per channel to preserve context without logging lurked chats."""

    def __init__(
        self,
        channel_id: str,
        channel_name: str,
        guild_name: Optional[str],
        memory: MemoryManager,
        buffer_size: int = 8,
        idle_timeout_seconds: float = 180.0,
    ) -> None:
        self.channel_id = channel_id
        self.channel_name = channel_name
        self.guild_name = guild_name or "Direct Message"
        self.memory = memory
        self.buffer_size = buffer_size
        self.idle_timeout_seconds = idle_timeout_seconds

        self.recent_history: deque[ChatMessage] = deque(maxlen=buffer_size)
        self.active_burst: List[ChatMessage] = []
        self.last_self_ts: float = 0.0
        self.last_msg_ts: float = 0.0
        self._lock = threading.Lock()

    def add_message(self, msg: ChatMessage) -> Optional[int]:
        """Adds a message. Returns episode_id if a burst was finalized and written to DB."""
        with self._lock:
            now = time.time()
            episode_id = None

            # Ignore immediate duplicates
            if self.active_burst and self.active_burst[-1].text == msg.text and self.active_burst[-1].sender == msg.sender:
                return None
            if self.recent_history and self.recent_history[-1].text == msg.text and self.recent_history[-1].sender == msg.sender:
                return None

            # Check if previous burst expired
            if self.active_burst and (now - self.last_self_ts > self.idle_timeout_seconds):
                episode_id = self._commit_burst()

            if msg.is_self:
                if not self.active_burst:
                    # Start new burst seeded with preceding rolling context
                    self.active_burst.extend(list(self.recent_history))
                self.active_burst.append(msg)
                self.last_self_ts = now
            else:
                if self.active_burst and (now - self.last_self_ts <= self.idle_timeout_seconds):
                    # Active conversation ongoing; include follow-up replies
                    self.active_burst.append(msg)

            self.recent_history.append(msg)
            self.last_msg_ts = now
            return episode_id

    def check_idle_flush(self) -> Optional[int]:
        """Flushes burst if user has stopped messaging for longer than idle_timeout_seconds."""
        with self._lock:
            if self.active_burst and (time.time() - self.last_self_ts > self.idle_timeout_seconds):
                return self._commit_burst()
            return None

    def _commit_burst(self) -> Optional[int]:
        if not self.active_burst:
            return None

        # Clean consecutive duplicate turns
        deduped: List[ChatMessage] = []
        for m in self.active_burst:
            if not deduped or not (deduped[-1].text == m.text and deduped[-1].sender == m.sender):
                deduped.append(m)
        self.active_burst = deduped

        # Verify burst contains at least one message from user
        if not any(m.is_self for m in self.active_burst):
            self.active_burst.clear()
            return None

        participants = list(dict.fromkeys(m.sender for m in self.active_burst))
        context = f"Discord: #{self.channel_name} ({self.guild_name})"
        transcript = [
            {"sender": m.sender, "text": m.text, "ts": m.timestamp}
            for m in self.active_burst
        ]

        # Extract basic linguistic traits
        patterns = self._detect_patterns([m.text for m in self.active_burst if m.is_self])

        row_id = self.memory.write_conversation_episode(
            participants=participants,
            context=context,
            transcript=transcript,
            topic=f"Chat in #{self.channel_name}",
            observed_patterns=patterns,
            consent_status="granted",
        )
        logger.info(f"Recorded conversation episode [#{row_id}] in #{self.channel_name} ({len(self.active_burst)} messages)")
        self.active_burst.clear()
        return row_id

    @staticmethod
    def _detect_patterns(texts: List[str]) -> List[str]:
        patterns: List[str] = []
        if not texts:
            return patterns

        all_text = " ".join(texts)
        if all_text.islower():
            patterns.append("lowercase_dominant")
        if any(w in all_text.lower() for w in ("lol", "lmao", "lmfao", "haha", "kek")):
            patterns.append("humor_slang")
        if re.search(r"[\U00010000-\U0010ffff]", all_text):
            patterns.append("emoji_usage")
        if any(w in all_text.lower() for w in ("git", "code", "hypr", "linux", "script", "err", "bug", "terminal")):
            patterns.append("technical_context")
        return patterns


class ChatBridgeServer:
    """Local HTTP Server for ingesting live Discord chats from browser userscript."""

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        memory: Optional[MemoryManager] = None,
    ) -> None:
        cfg = (config or {}).get("chat_bridge", {})
        self.host = cfg.get("host", "127.0.0.1")
        self.port = int(cfg.get("port", 8989))
        self.my_username = (cfg.get("my_username") or "").lower().strip()
        self.buffer_size = int(cfg.get("rolling_buffer_size", 8))
        self.idle_timeout = float(cfg.get("session_idle_seconds", 180.0))
        self.record_all = bool(cfg.get("record_all_participated_chats", True))

        self.permitted_channels: Dict[str, str] = {}
        for ch in cfg.get("permitted_channels", []):
            cid = str(ch.get("id") or "").strip()
            name = str(ch.get("name") or cid).strip()
            if cid:
                self.permitted_channels[cid] = name
            if name:
                self.permitted_channels[name.lower()] = name

        self.memory = memory or MemoryManager()
        self.channel_buffers: Dict[str, ChannelBuffer] = {}
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._lock = threading.Lock()

    def is_channel_permitted(self, channel_id: str, channel_name: str) -> bool:
        """Enforces channel consent allowlist or allows all participated chats if configured."""
        if self.record_all or "*" in self.permitted_channels:
            return True
        if not self.permitted_channels:
            return False
        cid = str(channel_id).strip()
        cname = str(channel_name).strip().lower()
        return cid in self.permitted_channels or cname in self.permitted_channels

    def get_or_create_buffer(self, channel_id: str, channel_name: str, guild_name: Optional[str]) -> ChannelBuffer:
        with self._lock:
            key = channel_id or channel_name
            if key not in self.channel_buffers:
                self.channel_buffers[key] = ChannelBuffer(
                    channel_id=channel_id,
                    channel_name=channel_name,
                    guild_name=guild_name,
                    memory=self.memory,
                    buffer_size=self.buffer_size,
                    idle_timeout_seconds=self.idle_timeout,
                )
            return self.channel_buffers[key]

    def process_incoming_message(self, data: Dict[str, Any]) -> Dict[str, Any]:
        channel_id = str(data.get("channel_id") or "")
        channel_name = str(data.get("channel_name") or "unknown")
        guild_name = data.get("guild_name")
        sender = str(data.get("sender") or "Anonymous").strip()
        sender_id = str(data.get("sender_id") or "")
        text = str(data.get("text") or "").strip()
        ts = data.get("timestamp") or datetime.now(timezone.utc).isoformat()
        is_self = bool(data.get("is_self", False))

        # Infer is_self if username matches
        if not is_self and self.my_username and (self.my_username in sender.lower() or self.my_username == sender_id):
            is_self = True

        if not text:
            return {"status": "ignored", "reason": "empty_text"}

        if not self.is_channel_permitted(channel_id, channel_name):
            return {"status": "ignored", "reason": "channel_not_permitted"}

        buf = self.get_or_create_buffer(channel_id, channel_name, guild_name)
        msg = ChatMessage(
            sender=sender,
            sender_id=sender_id,
            text=text,
            timestamp=ts,
            is_self=is_self,
            reply_to=data.get("reply_to"),
        )
        episode_id = buf.add_message(msg)
        return {
            "status": "ok",
            "action": "buffered" if not episode_id else "episode_saved",
            "episode_id": episode_id,
        }

    def start_in_thread(self) -> None:
        """Starts the bridge server in a background daemon thread."""
        if self._running:
            return

        bridge_instance = self

        class ChatRequestHandler(BaseHTTPRequestHandler):
            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_GET(self) -> None:
                logger.info(f"Chat bridge HTTP GET: {self.path}")
                if self.path in ("/api/status", "/api/status/"):
                    res = {
                        "status": "running",
                        "permitted_channel_count": len(bridge_instance.permitted_channels),
                        "permitted_channels": list(bridge_instance.permitted_channels.values()),
                    }
                    self._send_json(200, res)
                elif self.path in ("/api/flush", "/api/flush/"):
                    flushed = []
                    with bridge_instance._lock:
                        for buf in bridge_instance.channel_buffers.values():
                            row_id = buf._commit_burst()
                            if row_id:
                                flushed.append(row_id)
                    self._send_json(200, {"status": "ok", "flushed_episodes": flushed})
                elif self.path in ("/corz-discord-bridge.user.js", "/corz.user.js"):
                    script_path = Path.home() / ".local" / "share" / "corz" / "corz-discord-bridge.user.js"
                    if script_path.exists():
                        content = script_path.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", "text/javascript; charset=utf-8")
                        self.send_header("Content-Length", str(len(content)))
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.end_headers()
                        self.wfile.write(content)
                    else:
                        self._send_json(404, {"error": "script_not_found"})
                else:
                    self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                logger.info(f"Chat bridge HTTP POST: {self.path}")
                if self.path in ("/api/chat", "/api/chat/"):
                    try:
                        content_len = int(self.headers.get("Content-Length", 0))
                        body = self.rfile.read(content_len).decode("utf-8")
                        payload = json.loads(body)
                        result = bridge_instance.process_incoming_message(payload)
                        self._send_json(200, result)
                    except Exception as e:
                        logger.warning(f"Error processing chat payload: {e}")
                        self._send_json(400, {"error": str(e)})
                else:
                    self._send_json(404, {"error": "not_found"})

            def _send_json(self, status: int, data: Dict[str, Any]) -> None:
                body = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                # Suppress noisy HTTP request logs in console
                pass

        try:
            self._server = HTTPServer((self.host, self.port), ChatRequestHandler)
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            logger.info(f"CORZ Chat Bridge active on http://{self.host}:{self.port}")
        except Exception as e:
            logger.warning(f"Could not bind Chat Bridge on {self.host}:{self.port}: {e}")

    def _run_loop(self) -> None:
        while self._running and self._server:
            try:
                self._server.handle_request()
                # Check periodic flushes
                with self._lock:
                    for buf in self.channel_buffers.values():
                        buf.check_idle_flush()
            except Exception:
                pass

    def stop(self) -> None:
        self._running = False
        if self._server:
            try:
                self._server.server_close()
            except Exception:
                pass
        # Flush all active buffers on shutdown
        with self._lock:
            for buf in self.channel_buffers.values():
                buf._commit_burst()


class HistoricalChatImporter:
    """Imports and standardizes historical chat dumps (e.g. DiscordChatExporter JSON)."""

    def __init__(self, memory: Optional[MemoryManager] = None) -> None:
        self.memory = memory or MemoryManager()

    def import_file(
        self,
        file_path: Path | str,
        target_username: str,
        channel_name: Optional[str] = None,
        context: Optional[str] = None,
        gap_minutes: float = 30.0,
        buffer_size: int = 8,
    ) -> Dict[str, Any]:
        path = Path(file_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Chat export file not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        messages_raw: List[Dict[str, Any]] = []
        cname = channel_name
        gname = "Export"

        if isinstance(data, dict):
            # DiscordChatExporter standard format
            cname = cname or (data.get("channel") or {}).get("name") or "chat"
            gname = (data.get("guild") or {}).get("name") or "Server"
            messages_raw = data.get("messages") or []
        elif isinstance(data, list):
            messages_raw = data

        if not messages_raw:
            return {"episodes_imported": 0, "messages_imported": 0, "status": "no_messages_found"}

        # Normalize raw messages into ChatMessage items
        parsed_msgs: List[ChatMessage] = []
        target_clean = target_username.lower().strip()

        # Extract message metadata (id, reply references, mentions)
        for m in messages_raw:
            author_info = m.get("author") or {}
            sender = (
                m.get("sender")
                or (author_info.get("nickname") if isinstance(author_info, dict) else None)
                or (author_info.get("name") if isinstance(author_info, dict) else str(author_info))
                or "Unknown"
            )
            sender_id = str(author_info.get("id", "")) if isinstance(author_info, dict) else ""
            msg_id = str(m.get("id") or "")
            ref = m.get("reference") or {}
            reply_to_id = str(ref.get("messageId") or "") if isinstance(ref, dict) else ""
            
            text = m.get("content") or m.get("text") or ""
            ts = m.get("timestamp") or datetime.now(timezone.utc).isoformat()
            is_self = target_clean in sender.lower() or (sender_id and target_clean == sender_id.lower())

            if text.strip():
                parsed_msgs.append(ChatMessage(
                    sender=sender,
                    sender_id=sender_id,
                    text=text.strip(),
                    timestamp=ts,
                    message_id=msg_id,
                    reply_to_id=reply_to_id,
                    is_self=is_self,
                ))

        # Segment messages into episodes using the sliding context window
        episodes_created = 0
        total_msgs = len(parsed_msgs)

        # Find all indices where target user sent a message
        self_indices = [i for i, m in enumerate(parsed_msgs) if m.is_self]
        if not self_indices:
            return {
                "episodes_imported": 0,
                "messages_imported": 0,
                "status": f"No messages found for user '{target_username}'. Check username matching.",
            }

        # Cluster self-message indices into distinct sessions based on time gaps
        gap_sec = gap_minutes * 60.0
        clusters: List[List[int]] = []
        current_cluster: List[int] = [self_indices[0]]

        for idx in self_indices[1:]:
            prev_idx = current_cluster[-1]
            try:
                t1 = datetime.fromisoformat(parsed_msgs[prev_idx].timestamp.replace("Z", "+00:00")).timestamp()
                t2 = datetime.fromisoformat(parsed_msgs[idx].timestamp.replace("Z", "+00:00")).timestamp()
                if t2 - t1 > gap_sec:
                    clusters.append(current_cluster)
                    current_cluster = [idx]
                else:
                    current_cluster.append(idx)
            except Exception:
                current_cluster.append(idx)
        clusters.append(current_cluster)

        # For each session cluster, extract dynamically relevant context:
        # 1. Direct reply links & mentions
        # 2. Temporal proximity (< 10 minutes before user's turn)
        # 3. Trailing replies from participants
        for cluster in clusters:
            user_turn_start = cluster[0]
            user_turn_end = cluster[-1]

            # Timestamps of the user's burst
            try:
                u_start_ts = datetime.fromisoformat(parsed_msgs[user_turn_start].timestamp.replace("Z", "+00:00")).timestamp()
                u_end_ts = datetime.fromisoformat(parsed_msgs[user_turn_end].timestamp.replace("Z", "+00:00")).timestamp()
            except Exception:
                u_start_ts = 0
                u_end_ts = 0

            # Gather reply references and active message IDs in this cluster
            referenced_ids: Set[str] = set()
            cluster_msg_ids: Set[str] = set()
            for i in cluster:
                m = parsed_msgs[i]
                if m.message_id:
                    cluster_msg_ids.add(m.message_id)
                if m.reply_to_id:
                    referenced_ids.add(m.reply_to_id)

            # Look backwards for preceding context (up to buffer_size * 2 raw candidates, pruned by relevance)
            pre_candidates: List[ChatMessage] = []
            lookback_limit = max(0, user_turn_start - (buffer_size * 2))
            for i in range(user_turn_start - 1, lookback_limit - 1, -1):
                candidate = parsed_msgs[i]
                is_direct_reply = candidate.message_id and candidate.message_id in referenced_ids
                
                # Check time proximity (within 10 minutes of burst start)
                time_diff = 0.0
                if u_start_ts:
                    try:
                        c_ts = datetime.fromisoformat(candidate.timestamp.replace("Z", "+00:00")).timestamp()
                        time_diff = u_start_ts - c_ts
                    except Exception:
                        time_diff = 0.0

                # Keep if directly referenced OR recent (< 600s)
                if is_direct_reply or (time_diff >= 0 and time_diff <= 600.0) or (not u_start_ts and len(pre_candidates) < buffer_size):
                    pre_candidates.insert(0, candidate)
                    if len(pre_candidates) >= buffer_size:
                        break

            # Middle: the user's active cluster + interleaved replies
            mid_slice = parsed_msgs[user_turn_start : user_turn_end + 1]

            # Look forwards for follow-up replies (up to 4 messages within 10 minutes of burst end)
            post_candidates: List[ChatMessage] = []
            lookahead_limit = min(total_msgs, user_turn_end + 8)
            for i in range(user_turn_end + 1, lookahead_limit):
                candidate = parsed_msgs[i]
                is_reply_to_user = candidate.reply_to_id and candidate.reply_to_id in cluster_msg_ids
                time_diff = 0.0
                if u_end_ts:
                    try:
                        c_ts = datetime.fromisoformat(candidate.timestamp.replace("Z", "+00:00")).timestamp()
                        time_diff = c_ts - u_end_ts
                    except Exception:
                        time_diff = 0.0

                if is_reply_to_user or (time_diff >= 0 and time_diff <= 600.0) or (not u_end_ts and len(post_candidates) < 4):
                    post_candidates.append(candidate)
                    if len(post_candidates) >= 4:
                        break

            session_slice = pre_candidates + mid_slice + post_candidates
            if not session_slice:
                continue

            participants = list(dict.fromkeys(m.sender for m in session_slice))
            ctx = context or f"Discord Export: #{cname} ({gname})"
            transcript = [
                {"sender": m.sender, "text": m.text, "ts": m.timestamp}
                for m in session_slice
            ]
            patterns = ChannelBuffer._detect_patterns([m.text for m in session_slice if m.is_self])

            self.memory.write_conversation_episode(
                participants=participants,
                context=ctx,
                transcript=transcript,
                topic=f"Historical chat in #{cname}",
                observed_patterns=patterns,
                consent_status="granted",
            )
            episodes_created += 1

        return {
            "status": "success",
            "episodes_imported": episodes_created,
            "total_messages_scanned": total_msgs,
            "user_messages_found": len(self_indices),
            "channel": cname,
        }
