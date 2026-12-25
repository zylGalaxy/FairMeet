"""Security-first inbound boundaries for official IM bot transports.

The transport SDK owns authentication, WebSocket lifecycle, and delivery.
FairMeet accepts only a small normalized text contract and deliberately drops
the raw event, attachments, cookies, login state, and transport credentials.
"""

from __future__ import annotations

import re
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .conversation import ConversationContext, ConversationMessage


class InboundRejected(ValueError):
    """An inbound event failed the local trust or shape boundary."""


@dataclass(frozen=True, slots=True)
class InboundTextMessage:
    """The only IM data allowed to cross into FairMeet's planning runtime."""

    platform: str
    conversation_id: str
    sender_id: str
    message_id: str
    content: str
    timestamp: datetime
    is_group: bool
    triggered: bool
    author_role: str = "user"

    def __post_init__(self) -> None:
        for name in ("platform", "conversation_id", "sender_id", "message_id", "content"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if self.timestamp.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")
        if self.author_role not in {"user", "assistant"}:
            raise ValueError("author_role must be user or assistant")

    def to_conversation_message(self) -> ConversationMessage:
        return ConversationMessage(
            message_id=self.message_id,
            sender_id=self.sender_id,
            content=self.content,
            timestamp=self.timestamp,
            author_role=self.author_role,
        )


@dataclass(frozen=True, slots=True)
class InboundPolicy:
    """Default-deny policy applied before extraction or any provider call."""

    allowed_conversation_ids: frozenset[str]
    allow_direct_messages: bool = False
    require_group_trigger: bool = True
    max_text_chars: int = 4096
    max_window_messages: int = 50
    preview_messages: int = 12
    history_page_messages: int = 50
    max_window_age_seconds: int = 604_800

    def __post_init__(self) -> None:
        if (
            self.max_text_chars < 1
            or self.max_window_messages < 1
            or self.preview_messages < 1
            or self.history_page_messages < 1
            or self.max_window_age_seconds < 1
        ):
            raise ValueError("inbound limits must be positive")
        if any(not item.strip() for item in self.allowed_conversation_ids):
            raise ValueError("allowlisted conversation ids must be non-empty")

    def validate_message(self, message: InboundTextMessage) -> None:
        if message.conversation_id not in self.allowed_conversation_ids:
            raise InboundRejected("conversation is not allowlisted")
        if not message.is_group and not self.allow_direct_messages:
            raise InboundRejected("direct messages are disabled")
        if len(message.content) > self.max_text_chars:
            raise InboundRejected("message exceeds the configured text limit")


def build_conversation_context(
    messages: Sequence[InboundTextMessage],
    policy: InboundPolicy,
) -> ConversationContext:
    """Build a bounded model-visible window without retaining raw payloads."""

    window = tuple(messages)
    if not window:
        raise InboundRejected("at least one inbound message is required")
    if len(window) > policy.max_window_messages:
        raise InboundRejected("conversation window exceeds the configured message limit")

    platform = window[0].platform
    conversation_id = window[0].conversation_id
    seen_ids: set[str] = set()
    for message in window:
        policy.validate_message(message)
        if message.platform != platform or message.conversation_id != conversation_id:
            raise InboundRejected("conversation window mixes platforms or conversations")
        if message.message_id in seen_ids:
            raise InboundRejected("conversation window contains a duplicate message")
        seen_ids.add(message.message_id)

    latest = window[-1]
    if policy.require_group_trigger and latest.is_group and not latest.triggered:
        raise InboundRejected("latest group message did not trigger FairMeet")

    trigger_message_id = next(
        (message.message_id for message in reversed(window) if message.triggered),
        None,
    )
    preview_count = min(policy.preview_messages, len(window))
    preview = window[-preview_count:]
    available_history = window[:-preview_count]
    return ConversationContext(
        conversation_id=conversation_id,
        messages=tuple(message.to_conversation_message() for message in preview),
        reference_time=latest.timestamp,
        trigger_message_id=trigger_message_id,
        source=platform,
        planning_context_id=uuid.uuid4().hex,
        available_history=tuple(
            message.to_conversation_message() for message in available_history
        ),
        history_page_size=policy.history_page_messages,
    )


class QQOfficialAdapter:
    """Normalize Tencent QQ Bot dispatches used by FairMeet.

    Authentication, reconnect, token refresh, attachments, and sending stay in
    Tencent's transport SDK. Only group @ events and optionally C2C text events
    are accepted here.
    """

    _GROUP_EVENT = "GROUP_AT_MESSAGE_CREATE"
    _C2C_EVENT = "C2C_MESSAGE_CREATE"
    _LEADING_MENTION = re.compile(r"^\s*@\S+\s*")

    @classmethod
    def from_dispatch(
        cls,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> InboundTextMessage:
        if event_type not in (cls._GROUP_EVENT, cls._C2C_EVENT):
            raise InboundRejected("unsupported QQ event type")

        author = _required_mapping(payload, "author")
        content = _required_string(payload, "content").strip()
        timestamp = _parse_timestamp(_required_string(payload, "timestamp"))
        if event_type == cls._GROUP_EVENT:
            conversation_id = _required_string(payload, "group_openid")
            sender_id = _required_string(author, "member_openid")
            content = cls._LEADING_MENTION.sub("", content).strip()
            is_group = True
        else:
            sender_id = _required_string(author, "user_openid")
            conversation_id = sender_id
            is_group = False

        if not content:
            raise InboundRejected("QQ text content is empty after mention removal")
        return InboundTextMessage(
            platform="qq_official",
            conversation_id=conversation_id,
            sender_id=sender_id,
            message_id=_required_string(payload, "id"),
            content=content,
            timestamp=timestamp,
            is_group=is_group,
            triggered=True,
        )


class OneBotV11Adapter:
    """Normalize NapCat OneBot v11 group-message events without raw retention."""

    @classmethod
    def from_event(
        cls,
        payload: Mapping[str, Any],
        *,
        expected_self_id: str | None = None,
    ) -> InboundTextMessage:
        if payload.get("post_type") != "message" or payload.get("message_type") != "group":
            raise InboundRejected("unsupported OneBot event type")
        self_id = _required_identifier(payload, "self_id")
        if expected_self_id is not None and self_id != expected_self_id:
            raise InboundRejected("OneBot event belongs to an unexpected bot account")
        user_id = _required_identifier(payload, "user_id")
        if user_id == self_id:
            raise InboundRejected("OneBot self messages are disabled")
        group_id = _required_identifier(payload, "group_id")
        message_id = _required_identifier(payload, "message_id")
        timestamp_value = payload.get("time")
        if isinstance(timestamp_value, bool) or not isinstance(timestamp_value, (int, float)):
            raise InboundRejected("OneBot event time must be a Unix timestamp")
        try:
            timestamp = datetime.fromtimestamp(timestamp_value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise InboundRejected("OneBot event time is invalid") from exc

        segments = payload.get("message")
        if not isinstance(segments, list):
            raise InboundRejected("OneBot message segments are required")
        parts: list[str] = []
        triggered = False
        for segment in segments:
            if not isinstance(segment, Mapping):
                raise InboundRejected("OneBot message segment must be an object")
            segment_type = segment.get("type")
            data = segment.get("data")
            if not isinstance(segment_type, str) or not isinstance(data, Mapping):
                raise InboundRejected("OneBot message segment is malformed")
            if segment_type == "text":
                text = data.get("text")
                if not isinstance(text, str):
                    raise InboundRejected("OneBot text segment is malformed")
                parts.append(text)
            elif segment_type == "at":
                mentioned = data.get("qq")
                if mentioned is not None and str(mentioned) == self_id:
                    triggered = True
                elif mentioned is not None and str(mentioned).casefold() == "all":
                    # @all includes the bot only as a group member.  It is not
                    # an explicit request for FairMeet and must never wake the
                    # planning runtime by itself.  Preserve only the kind of
                    # conversational act, not an account identifier.
                    parts.append("[mention:all]")
                else:
                    # Preserve the conversational act without disclosing the
                    # mentioned account identifier to downstream models.
                    parts.append("[mention:user]")
            # Images, files, replies, faces, JSON cards, and every unknown
            # segment are deliberately dropped at this first text-only gate.

        content = "".join(parts).strip()
        if not content:
            raise InboundRejected("OneBot text content is empty")
        return InboundTextMessage(
            platform="qq_onebot",
            conversation_id=group_id,
            sender_id=user_id,
            message_id=message_id,
            content=content,
            timestamp=timestamp,
            is_group=True,
            triggered=triggered,
        )


class InboundWindowBuffer:
    """In-memory, bounded, duplicate-safe message windows for live transports."""

    def __init__(self, policy: InboundPolicy) -> None:
        self.policy = policy
        self._windows: dict[str, deque[InboundTextMessage]] = {}
        self._seen: dict[str, set[str]] = {}
        self._seen_order: dict[str, deque[str]] = {}

    def accept(self, message: InboundTextMessage) -> ConversationContext | None:
        self.policy.validate_message(message)
        window = self._windows.setdefault(
            message.conversation_id,
            deque(maxlen=self.policy.max_window_messages),
        )
        seen = self._seen.setdefault(message.conversation_id, set())
        seen_order = self._seen_order.setdefault(
            message.conversation_id,
            deque(maxlen=max(100, self.policy.max_window_messages * 4)),
        )
        if message.message_id in seen:
            raise InboundRejected("duplicate inbound message")
        if window and message.timestamp < window[-1].timestamp:
            raise InboundRejected("conversation messages are out of chronological order")
        while window and (
            message.timestamp - window[0].timestamp
        ).total_seconds() > self.policy.max_window_age_seconds:
            window.popleft()
        window.append(message)
        seen.add(message.message_id)
        if len(seen_order) == seen_order.maxlen and seen_order:
            seen.discard(seen_order[0])
        seen_order.append(message.message_id)
        if message.is_group and self.policy.require_group_trigger and not message.triggered:
            return None
        return build_conversation_context(tuple(window), self.policy)

    def observe(self, message: InboundTextMessage) -> None:
        """Retain a locally confirmed assistant message without emitting a turn."""

        if message.author_role != "assistant" or message.triggered:
            raise InboundRejected("observed local message must be a non-triggering assistant reply")
        self.accept(message)

    def clear(self) -> None:
        self._windows.clear()
        self._seen.clear()
        self._seen_order.clear()


class WeComOfficialAdapter:
    """Normalize official WeCom intelligent-bot text callback frames."""

    _MESSAGE_COMMAND = "aibot_msg_callback"

    @classmethod
    def from_frame(
        cls,
        frame: Mapping[str, Any],
        *,
        received_at: datetime,
    ) -> InboundTextMessage:
        if received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware")
        if _required_string(frame, "cmd") != cls._MESSAGE_COMMAND:
            raise InboundRejected("unsupported WeCom command")

        body = _required_mapping(frame, "body")
        if _required_string(body, "msgtype") != "text":
            raise InboundRejected("only WeCom text messages are accepted")
        chat_type = _required_string(body, "chattype")
        if chat_type not in ("group", "single"):
            raise InboundRejected("unsupported WeCom chat type")

        sender = _required_mapping(body, "from")
        sender_id = _required_string(sender, "userid")
        conversation_id = (
            _required_string(body, "chatid") if chat_type == "group" else sender_id
        )
        text = _required_mapping(body, "text")
        return InboundTextMessage(
            platform="wecom_official",
            conversation_id=conversation_id,
            sender_id=sender_id,
            message_id=_required_string(body, "msgid"),
            content=_required_string(text, "content"),
            timestamp=received_at,
            is_group=chat_type == "group",
            # WeCom intelligent-bot callbacks are already routed to this bot;
            # the protocol does not provide a separate mention flag.
            triggered=True,
        )


def _required_mapping(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise InboundRejected(f"required object is missing: {key}")
    return value


def _required_string(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InboundRejected(f"required string is missing: {key}")
    return value.strip()


def _required_identifier(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise InboundRejected(f"required OneBot identifier is missing: {key}")
    normalized = str(value).strip()
    if not normalized:
        raise InboundRejected(f"required OneBot identifier is missing: {key}")
    return normalized


def _parse_timestamp(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InboundRejected("invalid message timestamp") from exc
    if timestamp.tzinfo is None:
        raise InboundRejected("message timestamp must be timezone-aware")
    return timestamp
