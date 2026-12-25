"""Loopback NapCat OneBot v11 sidecar with optional clarification replies."""

from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import os
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Mapping

from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request, Response

from .conversation import ConversationContext
from .im import (
    InboundPolicy,
    InboundRejected,
    InboundTextMessage,
    InboundWindowBuffer,
    OneBotV11Adapter,
)


ONEBOT_LOOPBACK_HOST = "127.0.0.1"
ONEBOT_DEFAULT_PATH = "/onebot/v11/ws"


@dataclass(frozen=True, slots=True)
class OneBotLocalLogConfig:
    """Local daily JSONL retention for the live pilot."""

    directory: Path = Path("runs/onebot-live")
    history_paths: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.directory).strip():
            raise ValueError("FAIRMEET_ONEBOT_LOG_DIR must be non-empty")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "OneBotLocalLogConfig":
        source = os.environ if environ is None else environ
        history_paths = tuple(
            Path(item.strip())
            for item in source.get("FAIRMEET_ONEBOT_HISTORY_PATHS", "").split(os.pathsep)
            if item.strip()
        )
        return cls(
            Path(source.get("FAIRMEET_ONEBOT_LOG_DIR", "runs/onebot-live")),
            history_paths,
        )


class OneBotLocalLog:
    """Append normalized messages and operational events to local JSONL files."""

    def __init__(self, config: OneBotLocalLogConfig, *, echo_audit: bool = False) -> None:
        self.config = config
        self.echo_audit = echo_audit
        self._lock = threading.Lock()

    def message(self, item: InboundTextMessage) -> None:
        self._append(
            "messages",
            {
                "record_type": "message",
                "direction": "inbound",
                "recorded_at": self._now().isoformat(),
                "platform": item.platform,
                "group_id": item.conversation_id,
                "sender_id": item.sender_id,
                "message_id": item.message_id,
                "message_at": item.timestamp.isoformat(),
                "content": item.content,
                "triggered": item.triggered,
            },
        )

    def outbound(
        self,
        *,
        group_id: str,
        sender_id: str,
        local_message_id: str,
        content: str,
        kind: str,
        trigger_message_id: str,
    ) -> None:
        now = self._now()
        self._append(
            "messages",
            {
                "record_type": "message",
                "direction": "outbound",
                "recorded_at": now.isoformat(),
                "platform": "qq_onebot",
                "group_id": group_id,
                "sender_id": sender_id,
                "message_id": local_message_id,
                "message_at": now.isoformat(),
                "content": content,
                "triggered": False,
                "reply_kind": kind,
                "trigger_message_id": trigger_message_id,
            },
        )

    def context_boundary(
        self,
        *,
        group_id: str,
        message_id: str,
        message_at: datetime,
    ) -> None:
        """Persist an Agent-selected soft conversation boundary."""

        self._append(
            "boundaries",
            {
                "record_type": "context_boundary",
                "recorded_at": self._now().isoformat(),
                "group_id": group_id,
                "message_id": message_id,
                "message_at": message_at.isoformat(),
            },
        )

    def load_context_boundary(
        self,
        *,
        group_id: str,
        before: datetime,
        max_age_seconds: int,
    ) -> tuple[str, datetime] | None:
        """Return the latest recent Agent-selected boundary for one group."""

        earliest = before - timedelta(seconds=max_age_seconds)
        selected: tuple[datetime, str, datetime] | None = None
        with self._lock:
            for path in self.config.directory.glob("boundaries-*.jsonl"):
                for row in self._history_rows(path):
                    if row.get("record_type") != "context_boundary":
                        continue
                    if str(row.get("group_id", "")) != group_id:
                        continue
                    try:
                        recorded_at = datetime.fromisoformat(
                            str(row["recorded_at"]).replace("Z", "+00:00")
                        )
                        message_at = datetime.fromisoformat(
                            str(row["message_at"]).replace("Z", "+00:00")
                        )
                        message_id = str(row["message_id"]).strip()
                    except (KeyError, ValueError):
                        continue
                    if (
                        not message_id
                        or recorded_at.tzinfo is None
                        or message_at.tzinfo is None
                        or not earliest <= message_at <= before
                    ):
                        continue
                    candidate = (recorded_at, message_id, message_at)
                    if selected is None or candidate[0] > selected[0]:
                        selected = candidate
        return None if selected is None else (selected[1], selected[2])

    def audit(self, event: str, **fields: Any) -> None:
        payload = {
            "record_type": "audit",
            "recorded_at": self._now().isoformat(),
            "event": event,
            **fields,
        }
        self._append("audit", payload)
        if self.echo_audit:
            print(json.dumps(payload, ensure_ascii=False, default=str), flush=True)

    def load_history(
        self,
        *,
        group_id: str,
        before: datetime,
        max_messages: int,
        max_age_seconds: int,
    ) -> tuple[InboundTextMessage, ...]:
        """Load normalized user and delivered-assistant conversation history."""

        if before.tzinfo is None:
            raise ValueError("history cutoff must be timezone-aware")
        if max_messages < 1 or max_age_seconds < 1:
            raise ValueError("history limits must be positive")
        earliest = before - timedelta(seconds=max_age_seconds)
        by_id: dict[str, tuple[int, InboundTextMessage]] = {}
        sequence = 0
        with self._lock:
            for path in self._history_files():
                for row in self._history_rows(path):
                    message = self._history_message(row)
                    if message is None or message.conversation_id != group_id:
                        continue
                    if not earliest <= message.timestamp <= before:
                        continue
                    existing = by_id.get(message.message_id)
                    if existing is None or message.timestamp >= existing[1].timestamp:
                        by_id[message.message_id] = (sequence, message)
                    sequence += 1
        ordered = [
            item
            for _, item in sorted(
                by_id.values(),
                key=lambda entry: (entry[1].timestamp, entry[0]),
            )
        ]
        return tuple(ordered[-max_messages:])

    def _history_files(self) -> tuple[Path, ...]:
        files = list(self.config.directory.glob("messages-*.jsonl"))
        for source in self.config.history_paths:
            if source.is_dir():
                files.extend(
                    path
                    for path in source.iterdir()
                    if path.is_file() and path.suffix.lower() in {".json", ".jsonl", ".txt"}
                )
            elif source.is_file():
                files.append(source)
        unique: dict[str, Path] = {}
        for path in files:
            unique[str(path.resolve())] = path
        return tuple(sorted(unique.values(), key=lambda item: str(item)))

    @staticmethod
    def _history_rows(path: Path) -> tuple[Mapping[str, Any], ...]:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return ()
        if path.suffix.lower() == ".json":
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                return ()
            if isinstance(payload, Mapping):
                payload = payload.get("messages", [])
            if not isinstance(payload, list):
                return ()
            return tuple(item for item in payload if isinstance(item, Mapping))
        rows: list[Mapping[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, Mapping):
                rows.append(payload)
                continue
            if path.suffix.lower() != ".txt":
                continue
            fields = line.split("\t", 4)
            if len(fields) == 5:
                rows.append(
                    {
                        "message_at": fields[0],
                        "group_id": fields[1],
                        "sender_id": fields[2],
                        "message_id": fields[3],
                        "content": fields[4],
                        "direction": "inbound",
                    }
                )
        return tuple(rows)

    @staticmethod
    def _history_message(row: Mapping[str, Any]) -> InboundTextMessage | None:
        if row.get("record_type", "message") != "message":
            return None
        direction = row.get("direction", "inbound")
        if direction not in {"inbound", "outbound"}:
            return None
        group_id = row.get("group_id", row.get("conversation_id"))
        sender_id = row.get("sender_id", row.get("user_id"))
        message_id = row.get("message_id", row.get("id"))
        content = row.get("content")
        timestamp_value = row.get("message_at", row.get("timestamp"))
        if any(value is None for value in (group_id, sender_id, message_id, timestamp_value)):
            return None
        if not isinstance(content, str) or not content.strip():
            return None
        try:
            timestamp = datetime.fromisoformat(str(timestamp_value).replace("Z", "+00:00"))
        except ValueError:
            return None
        if timestamp.tzinfo is None:
            return None
        try:
            return InboundTextMessage(
                str(row.get("platform", "qq_onebot")),
                str(group_id),
                str(sender_id),
                str(message_id),
                content.strip(),
                timestamp,
                True,
                bool(row.get("triggered", False)),
                "assistant" if direction == "outbound" else "user",
            )
        except ValueError:
            return None

    def path_for(self, kind: Literal["audit", "messages", "boundaries"]) -> Path:
        return self.config.directory / f"{kind}-{self._now().date().isoformat()}.jsonl"

    @staticmethod
    def _now() -> datetime:
        return datetime.now().astimezone()

    def _append(
        self,
        kind: Literal["audit", "messages", "boundaries"],
        payload: Mapping[str, Any],
    ) -> None:
        path = self.path_for(kind)
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(line + "\n")


@dataclass(frozen=True, slots=True)
class OneBotSidecarConfig:
    access_token: str = field(repr=False)
    allowed_group_ids: frozenset[str] = field(repr=False)
    self_id: str = field(repr=False)
    port: int = 8765
    path: str = ONEBOT_DEFAULT_PATH
    max_event_bytes: int = 65_536
    max_text_chars: int = 4096
    max_window_messages: int = 50
    max_window_age_seconds: int = 604_800
    preview_messages: int = 12
    history_max_messages: int = 500
    history_page_messages: int = 50
    history_max_age_seconds: int = 604_800

    def __post_init__(self) -> None:
        if not self.access_token.strip():
            raise ValueError("FAIRMEET_ONEBOT_ACCESS_TOKEN is required")
        if not self.allowed_group_ids or any(not item.strip() for item in self.allowed_group_ids):
            raise ValueError("at least one allowed OneBot group ID is required")
        if not self.self_id.isdigit() or int(self.self_id) <= 0:
            raise ValueError("FAIRMEET_ONEBOT_SELF_ID must be a positive QQ number")
        if not 1 <= self.port <= 65535:
            raise ValueError("OneBot sidecar port is invalid")
        if self.path != ONEBOT_DEFAULT_PATH:
            raise ValueError(f"OneBot sidecar path must be {ONEBOT_DEFAULT_PATH}")
        if not 1024 <= self.max_event_bytes <= 1_048_576:
            raise ValueError("OneBot max event bytes must be between 1024 and 1048576")
        if (
            self.history_max_messages < 1
            or self.history_page_messages < 1
            or self.history_max_age_seconds < 1
        ):
            raise ValueError("OneBot history limits must be positive")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "OneBotSidecarConfig":
        source = os.environ if environ is None else environ
        token = source.get("FAIRMEET_ONEBOT_ACCESS_TOKEN", "").strip()
        groups = frozenset(
            item.strip()
            for item in source.get("FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS", "").split(",")
            if item.strip()
        )
        self_id = source.get("FAIRMEET_ONEBOT_SELF_ID", "").strip()
        try:
            port = int(source.get("FAIRMEET_ONEBOT_PORT", "8765"))
            max_event = int(source.get("FAIRMEET_ONEBOT_MAX_EVENT_BYTES", "65536"))
            max_text = int(source.get("FAIRMEET_ONEBOT_MAX_TEXT_CHARS", "4096"))
            max_window = int(source.get("FAIRMEET_ONEBOT_MAX_WINDOW_MESSAGES", "50"))
            max_window_age = int(
                source.get("FAIRMEET_ONEBOT_MAX_WINDOW_AGE_SECONDS", "604800")
            )
            preview_messages = int(
                source.get("FAIRMEET_ONEBOT_PREVIEW_MESSAGES", "12")
            )
            history_max_messages = int(
                source.get("FAIRMEET_ONEBOT_HISTORY_MAX_MESSAGES", "500")
            )
            history_page_messages = int(
                source.get("FAIRMEET_ONEBOT_HISTORY_PAGE_MESSAGES", "50")
            )
            history_max_age_seconds = int(
                source.get("FAIRMEET_ONEBOT_HISTORY_MAX_AGE_SECONDS", "604800")
            )
        except ValueError as exc:
            raise ValueError("invalid numeric OneBot environment setting") from exc
        return cls(
            token,
            groups,
            self_id,
            port,
            ONEBOT_DEFAULT_PATH,
            max_event,
            max_text,
            max_window,
            max_window_age,
            preview_messages,
            history_max_messages,
            history_page_messages,
            history_max_age_seconds,
        )

    def inbound_policy(self) -> InboundPolicy:
        return InboundPolicy(
            self.allowed_group_ids,
            allow_direct_messages=False,
            require_group_trigger=True,
            max_text_chars=self.max_text_chars,
            max_window_messages=self.max_window_messages,
            preview_messages=self.preview_messages,
            history_page_messages=self.history_page_messages,
            max_window_age_seconds=self.max_window_age_seconds,
        )


@dataclass(slots=True)
class OneBotSidecarAudit:
    authenticated_connections: int = 0
    rejected_connections: int = 0
    accepted_messages: int = 0
    rejected_events: int = 0
    ignored_housekeeping_events: int = 0
    contexts_emitted: int = 0
    clarification_attempts: int = 0
    clarification_confirmed: int = 0
    clarification_failed: int = 0
    clarification_duplicate_skips: int = 0
    draft_attempts: int = 0
    draft_confirmed: int = 0
    draft_failed: int = 0
    draft_duplicate_skips: int = 0


@dataclass(frozen=True, slots=True)
class OneBotGroupReply:
    """A locally generated, trigger-bound group reply."""

    group_id: str = field(repr=False)
    trigger_message_id: str = field(repr=False)
    text: str = field(repr=False)
    kind: Literal["clarification", "draft"] = "clarification"

    def __post_init__(self) -> None:
        if not self.group_id.strip() or not self.trigger_message_id.strip():
            raise ValueError("OneBot reply target and trigger are required")
        if not self.text.strip() or len(self.text) > 4000:
            raise ValueError("OneBot reply text must contain 1 to 4000 characters")
        if self.kind not in {"clarification", "draft"}:
            raise ValueError("OneBot reply kind is invalid")


ContextConsumer = Callable[
    [ConversationContext],
    Awaitable[OneBotGroupReply | None] | OneBotGroupReply | None,
]
DeliveryConsumer = Callable[[str, bool], None]


class OneBotV11Sidecar:
    """Accept NapCat events and send only caller-approved clarifications."""

    def __init__(
        self,
        config: OneBotSidecarConfig,
        on_context: ContextConsumer,
        *,
        on_delivery: DeliveryConsumer | None = None,
        local_log: OneBotLocalLog | None = None,
    ) -> None:
        self.config = config
        self.on_context = on_context
        self.on_delivery = on_delivery
        self.local_log = local_log
        self.buffer = InboundWindowBuffer(config.inbound_policy())
        self.audit = OneBotSidecarAudit()
        self._reply_triggers: set[tuple[str, str]] = set()
        self._pending_echoes: dict[str, str] = {}
        self._pending_replies: dict[str, OneBotGroupReply] = {}
        self._echo_sequence = 0

    def process_request(
        self,
        connection: ServerConnection,
        request: Request,
    ) -> Response | None:
        if request.path != self.config.path:
            self.audit.rejected_connections += 1
            self._record("connection_rejected", reason="invalid_path")
            return connection.respond(HTTPStatus.NOT_FOUND, "Not Found\n")
        supplied_values = request.headers.get_all("Authorization")
        supplied = supplied_values[0] if len(supplied_values) == 1 else ""
        expected = f"Bearer {self.config.access_token}"
        if not hmac.compare_digest(supplied, expected):
            self.audit.rejected_connections += 1
            self._record("connection_rejected", reason="invalid_authorization")
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        self.audit.authenticated_connections += 1
        self._record("connection_authenticated")
        return None

    async def handle_connection(self, connection: ServerConnection) -> None:
        self._record("connection_opened")
        try:
            async for frame in connection:
                if not isinstance(frame, str):
                    self.audit.rejected_events += 1
                    self._record("event_rejected", reason="binary_frame")
                    await connection.close(code=1003, reason="text JSON events only")
                    return
                message: InboundTextMessage | None = None
                try:
                    payload = json.loads(frame)
                    if not isinstance(payload, dict):
                        raise InboundRejected("OneBot event must be an object")
                    if self._accept_action_response(payload):
                        continue
                    if self._is_housekeeping_event(payload):
                        self.audit.ignored_housekeeping_events += 1
                        continue
                    message = OneBotV11Adapter.from_event(
                        payload,
                        expected_self_id=self.config.self_id,
                    )
                    context = self.buffer.accept(message)
                    if context is not None:
                        context = self._with_persistent_history(context, message)
                except (json.JSONDecodeError, InboundRejected, TypeError, ValueError) as exc:
                    self.audit.rejected_events += 1
                    fields: dict[str, Any] = {"reason": str(exc)}
                    if message is not None:
                        fields.update(
                            group_id=message.conversation_id,
                            sender_id=message.sender_id,
                            message_id=message.message_id,
                        )
                    self._record("event_rejected", **fields)
                    continue
                self.audit.accepted_messages += 1
                if self.local_log is not None:
                    self.local_log.message(message)
                self._record(
                    "message_accepted",
                    group_id=message.conversation_id,
                    sender_id=message.sender_id,
                    message_id=message.message_id,
                    triggered=message.triggered,
                )
                if context is None:
                    continue
                self._record(
                    "context_emitted",
                    group_id=context.conversation_id,
                    trigger_message_id=context.trigger_message_id,
                    visible_message_count=len(context.messages),
                    additional_history_count=context.additional_history_count,
                    assistant_message_count=sum(
                        item.author_role == "assistant" for item in context.messages
                    ),
                    context_boundary_message_id=context.context_boundary_message_id,
                    planning_context_id=context.planning_context_id,
                )
                result = self.on_context(context)
                if inspect.isawaitable(result):
                    result = await result
                self.audit.contexts_emitted += 1
                if result is not None:
                    try:
                        await self._send_reply(connection, context, result)
                    except InboundRejected as exc:
                        # A malformed or cross-target reply fails closed without
                        # terminating the authenticated inbound connection.
                        self.audit.rejected_events += 1
                        self._record("reply_rejected", reason=str(exc))
        finally:
            self._record("connection_closed")

    def _with_persistent_history(
        self,
        context: ConversationContext,
        trigger: InboundTextMessage,
    ) -> ConversationContext:
        if self.local_log is None:
            return context
        persisted = self.local_log.load_history(
            group_id=context.conversation_id,
            before=trigger.timestamp,
            max_messages=self.config.history_max_messages,
            max_age_seconds=self.config.history_max_age_seconds,
        )
        combined_by_id = {
            item.message_id: item.to_conversation_message() for item in persisted
        }
        for item in (*context.available_history, *context.messages):
            combined_by_id[item.message_id] = item
        combined = list(combined_by_id.values())[-self.config.history_max_messages :]
        boundary = self.local_log.load_context_boundary(
            group_id=context.conversation_id,
            before=trigger.timestamp,
            max_age_seconds=self.config.history_max_age_seconds,
        )
        boundary_id: str | None = None
        if boundary is not None:
            boundary_id, boundary_at = boundary
            boundary_index = next(
                (
                    index
                    for index, item in enumerate(combined)
                    if item.message_id == boundary_id
                ),
                None,
            )
            combined = (
                combined[boundary_index:]
                if boundary_index is not None
                else [item for item in combined if item.timestamp >= boundary_at]
            )
        preview_count = min(self.config.preview_messages, len(combined))
        return replace(
            context,
            messages=tuple(combined[-preview_count:]),
            available_history=tuple(combined[:-preview_count]),
            history_page_size=self.config.history_page_messages,
            context_boundary_message_id=boundary_id,
        )

    @staticmethod
    def _is_housekeeping_event(payload: Mapping[str, object]) -> bool:
        """Recognize normal OneBot lifecycle/heartbeat frames.

        They keep the reverse WebSocket healthy but are not inbound chat and
        should not inflate rejection counters or daily error logs.
        """

        return payload.get("post_type") == "meta_event" and payload.get(
            "meta_event_type"
        ) in {"heartbeat", "lifecycle"}

    def _accept_action_response(self, payload: Mapping[str, object]) -> bool:
        echo = payload.get("echo")
        if not isinstance(echo, str) or echo not in self._pending_echoes:
            return False
        kind = self._pending_echoes.pop(echo)
        reply = self._pending_replies.pop(echo, None)
        delivered = payload.get("status") == "ok" and payload.get("retcode") == 0
        if kind == "clarification" and delivered:
            self.audit.clarification_confirmed += 1
        elif kind == "clarification":
            self.audit.clarification_failed += 1
        elif delivered:
            self.audit.draft_confirmed += 1
        else:
            self.audit.draft_failed += 1
        if delivered and reply is not None:
            delivered_at = datetime.now().astimezone()
            if self.local_log is not None:
                self.local_log.outbound(
                    group_id=reply.group_id,
                    sender_id=self.config.self_id,
                    local_message_id=echo,
                    content=reply.text,
                    kind=reply.kind,
                    trigger_message_id=reply.trigger_message_id,
                )
            self.buffer.observe(
                InboundTextMessage(
                    "qq_onebot",
                    reply.group_id,
                    self.config.self_id,
                    echo,
                    reply.text,
                    delivered_at,
                    True,
                    False,
                    "assistant",
                )
            )
        if self.on_delivery is not None:
            self.on_delivery(kind, delivered)
        self._record("delivery_receipt", kind=kind, delivered=delivered)
        return True

    async def _send_reply(
        self,
        connection: ServerConnection,
        context: ConversationContext,
        reply: OneBotGroupReply,
    ) -> None:
        if (
            reply.group_id != context.conversation_id
            or reply.group_id not in self.config.allowed_group_ids
            or reply.trigger_message_id != context.trigger_message_id
        ):
            raise InboundRejected("outbound clarification target is not trigger-bound")
        reply_key = (reply.kind, reply.trigger_message_id)
        if reply_key in self._reply_triggers:
            if reply.kind == "clarification":
                self.audit.clarification_duplicate_skips += 1
            else:
                self.audit.draft_duplicate_skips += 1
            return
        self._reply_triggers.add(reply_key)
        self._echo_sequence += 1
        echo = f"fairmeet-{reply.kind}-{self._echo_sequence}"
        self._pending_echoes[echo] = reply.kind
        self._pending_replies[echo] = reply
        if reply.kind == "clarification":
            self.audit.clarification_attempts += 1
        else:
            self.audit.draft_attempts += 1
        self._record(
            "reply_attempted",
            kind=reply.kind,
            group_id=reply.group_id,
            trigger_message_id=reply.trigger_message_id,
        )
        await connection.send(
            json.dumps(
                {
                    "action": "send_group_msg",
                    "params": {
                        "group_id": reply.group_id,
                        "message": [{"type": "text", "data": {"text": reply.text}}],
                    },
                    "echo": echo,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    def _record(self, event: str, **fields: Any) -> None:
        if self.local_log is not None:
            self.local_log.audit(event, **fields)

    async def run_forever(self) -> None:
        async with self.server():
            await asyncio.Future()

    def server(self):
        """Return the configured WebSocket server context manager."""

        return serve(
            self.handle_connection,
            ONEBOT_LOOPBACK_HOST,
            self.config.port,
            origins=[None],
            compression=None,
            process_request=self.process_request,
            server_header=None,
            max_size=self.config.max_event_bytes,
            max_queue=4,
            ping_interval=20,
            ping_timeout=20,
        )
