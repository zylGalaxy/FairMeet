"""Model-independent conversation contracts.

The QQ shadow runtime and the synthetic benchmark intentionally keep their
wire formats different.  They are converted at the boundary to these small
contracts before an extractor or decision backend sees the conversation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    """A single visible message in a conversation window."""

    message_id: str
    sender_id: str
    content: str
    timestamp: datetime
    message_type: str = "text"
    author_role: Literal["user", "assistant"] = "user"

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
        if self.author_role not in {"user", "assistant"}:
            raise ValueError("author_role must be user or assistant")


@dataclass(frozen=True, slots=True)
class MemoryFact:
    """One model-visible, locally stored fact about a participant.

    ``memory_id`` is an opaque local reference.  It lets the model request a
    precise deletion without seeing the QQ number or the store's identity key.
    """

    memory_id: str
    category: str
    value: str
    use_count: int
    last_used_at: datetime
    source: str

    def __post_init__(self) -> None:
        for name in ("memory_id", "category", "value", "source"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if self.use_count < 1:
            raise ValueError("memory use_count must be positive")
        if self.last_used_at.tzinfo is None:
            raise ValueError("memory last_used_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class ParticipantMemory:
    """Durable memories belonging to one real participant in this window."""

    participant_id: str
    facts: tuple[MemoryFact, ...]

    def __post_init__(self) -> None:
        if not self.participant_id.strip():
            raise ValueError("memory participant_id is required")
        ids = [fact.memory_id for fact in self.facts]
        if len(ids) != len(set(ids)):
            raise ValueError("memory ids must be unique per participant")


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
    planning_context_id: str | None = None
    participant_memories: tuple[ParticipantMemory, ...] = ()
    available_history: tuple[ConversationMessage, ...] = ()
    history_page_size: int = 50
    context_boundary_message_id: str | None = None
    boundary_reset_applied: bool = False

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
        if self.planning_context_id is not None and not self.planning_context_id.strip():
            raise ValueError("planning_context_id must be non-empty when provided")
        if self.history_page_size < 1:
            raise ValueError("history_page_size must be positive")
        if (
            self.context_boundary_message_id is not None
            and not self.context_boundary_message_id.strip()
        ):
            raise ValueError("context_boundary_message_id must be non-empty when provided")
        participant_ids = [item.participant_id for item in self.participant_memories]
        if len(participant_ids) != len(set(participant_ids)):
            raise ValueError("participant memories must have unique owners")
        message_ids = [message.message_id for message in (*self.available_history, *self.messages)]
        if len(message_ids) != len(set(message_ids)):
            raise ValueError("visible and available history message ids must be unique")

    @property
    def trigger_message(self) -> ConversationMessage | None:
        """Return the marked trigger message, if the adapter supplied one."""

        if self.trigger_message_id is None:
            return None
        return next(
            (message for message in self.messages if message.message_id == self.trigger_message_id),
            None,
        )

    @property
    def additional_history_count(self) -> int:
        return len(self.available_history)

    def with_available_history(self) -> "ConversationContext":
        """Append one newest-first page of older messages to the visible view."""

        if not self.available_history:
            return self
        page_size = min(self.history_page_size, len(self.available_history))
        page = self.available_history[-page_size:]
        remaining = self.available_history[:-page_size]
        return replace(
            self,
            messages=(*page, *self.messages),
            available_history=remaining,
            participant_memories=(),
        )

    def starting_at(self, message_id: str) -> "ConversationContext":
        """Start a new semantic window at one currently visible message."""

        start = next(
            (index for index, item in enumerate(self.messages) if item.message_id == message_id),
            None,
        )
        if start is None:
            raise ValueError("context boundary message is not visible")
        return replace(
            self,
            messages=self.messages[start:],
            available_history=(),
            participant_memories=(),
            context_boundary_message_id=message_id,
            boundary_reset_applied=True,
        )
