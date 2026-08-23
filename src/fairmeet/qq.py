"""Provider-independent QQ shadow-mode message contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from .conversation import ConversationContext, ConversationMessage


@dataclass(frozen=True, slots=True)
class QQMessage:
    message_id: str
    sender: str
    text: str
    sent_at: datetime

    def __post_init__(self) -> None:
        if not self.message_id.strip() or not self.sender.strip() or not self.text.strip():
            raise ValueError("message_id, sender, and text are required")
        if self.sent_at.tzinfo is None:
            raise ValueError("sent_at must be timezone-aware")

    def to_conversation_message(self) -> ConversationMessage:
        """Convert the QQ wire message to the model-independent contract."""

        return ConversationMessage(
            message_id=self.message_id,
            sender_id=self.sender,
            content=self.text,
            timestamp=self.sent_at,
        )


@dataclass(frozen=True, slots=True)
class QQContext:
    group_id: str
    messages: tuple[QQMessage, ...]

    def __post_init__(self) -> None:
        if not self.group_id.strip():
            raise ValueError("group_id is required")
        if not self.messages:
            raise ValueError("at least one message is required")

    @property
    def triggered(self) -> bool:
        return any("@FairMeet" in message.text for message in self.messages)

    def to_conversation_context(self) -> ConversationContext:
        """Convert a QQ context without changing the QQ input schema."""

        trigger = next(
            (message.message_id for message in reversed(self.messages) if "@FairMeet" in message.text),
            None,
        )
        return ConversationContext(
            conversation_id=self.group_id,
            messages=tuple(message.to_conversation_message() for message in self.messages),
            reference_time=self.messages[-1].sent_at,
            trigger_message_id=trigger,
            source="qq",
        )


class QQAdapter:
    """Parse the existing QQ JSON format at the application boundary.

    Keeping this adapter separate means benchmark input can evolve without
    making the real-message shadow CLI accept benchmark-only fields.
    """

    @staticmethod
    def from_payload(payload: Mapping[str, Any]) -> QQContext:
        try:
            group_id = str(payload["group_id"])
            raw_messages = payload["messages"]
        except (KeyError, TypeError) as exc:
            raise ValueError("QQ payload requires group_id and messages") from exc
        if not isinstance(raw_messages, list):
            raise ValueError("QQ payload messages must be a list")
        try:
            messages = tuple(
                QQMessage(
                    message_id=str(item["message_id"]),
                    sender=str(item["sender"]),
                    text=str(item["text"]),
                    sent_at=datetime.fromisoformat(str(item["sent_at"])),
                )
                for item in raw_messages
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid QQ message; expected message_id, sender, text, sent_at") from exc
        return QQContext(group_id=group_id, messages=messages)
