"""Model-independent conversation contracts.

The QQ shadow runtime and the synthetic benchmark intentionally keep their
wire formats different.  They are converted at the boundary to these small
contracts before an extractor or decision backend sees the conversation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    """A single visible message in a conversation window."""

    message_id: str
    sender_id: str
    content: str
    timestamp: datetime
    message_type: str = "text"

    def __post_init__(self) -> None:
        if not self.message_id.strip():
            raise ValueError("message_id is required")
        if not self.sender_id.strip():
            raise ValueError("sender_id is required")
        if not self.content.strip():
            raise ValueError("content is required")
        if self.timestamp.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")
        if not self.message_type.strip():
            raise ValueError("message_type is required")


@dataclass(frozen=True, slots=True)
class ConversationContext:
    """Visible context passed to an extractor or model backend.

    Deliberately absent are benchmark labels, hidden state, generation traces,
    and provider facts.  Those belong to an evaluation case, not to the model
    input.  ``source`` is diagnostic metadata only (for example ``"qq"`` or
    ``"sim"``) and does not contain labels.
    """

    conversation_id: str
    messages: tuple[ConversationMessage, ...]
    reference_time: datetime
    trigger_message_id: str | None = None
    source: str = "unknown"

    def __post_init__(self) -> None:
        if not self.conversation_id.strip():
            raise ValueError("conversation_id is required")
        if not self.messages:
            raise ValueError("at least one message is required")
        if self.reference_time.tzinfo is None:
            raise ValueError("reference_time must be timezone-aware")
        if not self.source.strip():
            raise ValueError("source is required")
        if self.trigger_message_id is not None and not self.trigger_message_id.strip():
            raise ValueError("trigger_message_id must be non-empty when provided")

    @property
    def trigger_message(self) -> ConversationMessage | None:
        """Return the marked trigger message, if the adapter supplied one."""

        if self.trigger_message_id is None:
            return None
        return next(
            (message for message in self.messages if message.message_id == self.trigger_message_id),
            None,
        )
