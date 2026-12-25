"""Local, structured participant memory for live QQ planning.

The store is keyed by a local HMAC of the transport identity, never by a raw QQ
number on disk.  Chat text and message IDs are not retained.  The model sees
only memories for people present in the current isolated context and may emit
strict, evidence-bound operations to add or delete them.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .conversation import ConversationContext, MemoryFact, ParticipantMemory
from .decision import AgentDecision


MEMORY_CATEGORIES = frozenset(
    {"location", "cuisine_preference", "dietary_restriction"}
)
MEMORY_OPERATIONS = frozenset({"UPSERT", "DELETE"})


class MemoryOperationRejected(ValueError):
    """A model-requested memory mutation failed the local trust boundary."""


@dataclass(frozen=True, slots=True)
class MemoryConfig:
    database_path: Path
    identity_secret: str = field(repr=False)
    max_facts_per_user: int = 30
    max_location_candidates: int = 3

    def __post_init__(self) -> None:
        if not str(self.database_path).strip():
            raise ValueError("FAIRMEET_MEMORY_DB_PATH is required")
        if len(self.identity_secret) < 16:
            raise ValueError("FAIRMEET_MEMORY_IDENTITY_SECRET must contain at least 16 characters")
        if not 1 <= self.max_facts_per_user <= 100:
            raise ValueError("memory fact limit must be between 1 and 100")
        if not 1 <= self.max_location_candidates <= 10:
            raise ValueError("location candidate limit must be between 1 and 10")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "MemoryConfig":
        source = os.environ if environ is None else environ
        path = Path(source.get("FAIRMEET_MEMORY_DB_PATH", "runs/memory/fairmeet.sqlite3"))
        secret = source.get("FAIRMEET_MEMORY_IDENTITY_SECRET", "")
        try:
            max_facts = int(source.get("FAIRMEET_MEMORY_MAX_FACTS_PER_USER", "30"))
            max_locations = int(source.get("FAIRMEET_MEMORY_LOCATION_CANDIDATES", "3"))
        except ValueError as exc:
            raise ValueError("invalid numeric memory environment setting") from exc
        return cls(path, secret, max_facts, max_locations)


@dataclass(frozen=True, slots=True)
class MemoryApplyResult:
    attempted: int
    changed: int


def authorized_operations(context: ConversationContext, decision: AgentDecision, *, explicit_only=False):
    """Validate the full batch against this turn before either store writes."""
    if len(decision.memory_operations) > 20:
        raise MemoryOperationRejected("too many preference operations")
    authors = {m.message_id: m.sender_id for m in context.messages if m.author_role == "user"}
    owners = {f.memory_id: p.participant_id for p in context.participant_memories for f in p.facts}
    operations = [validate_memory_operation(op) for op in decision.memory_operations]
    for op in operations:
        owner = op["participant_id"]
        if explicit_only and (op["source"] != "explicit_management" or owner.startswith("guest")):
            raise MemoryOperationRejected("preference requires explicit owner management")
        evidence = op["evidence_message_ids"]
        if not evidence or any(authors.get(mid) != owner for mid in evidence):
            raise MemoryOperationRejected("memory evidence must be authored by its owner")
        if op["operation"] == "DELETE" and owners.get(op["memory_id"]) != owner:
            raise MemoryOperationRejected("memory deletion reference is not owned or visible")
    return operations


class SQLiteUserMemory:
    """Small SQLite memory store with one transaction per decision.

    Schema creation is lazy so ``--check-config`` does not create files.
    """

    def __init__(self, config: MemoryConfig) -> None:
        self.config = config

    def enrich(self, context: ConversationContext) -> ConversationContext:
        owners = tuple(
            dict.fromkeys(
                message.sender_id
                for message in context.messages
                if message.author_role == "user"
            )
        )
        memories = tuple(
            ParticipantMemory(owner, self.list_for_identity(context.source, owner))
            for owner in owners
        )
        return replace(context, participant_memories=memories)

    def list_for_identity(self, platform: str, identity: str) -> tuple[MemoryFact, ...]:
        user_key = self._identity_key(platform, identity)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT memory_id, category, value, use_count, last_used_at, source
                FROM memory_items
                WHERE user_key = ?
                ORDER BY
                    CASE category WHEN 'dietary_restriction' THEN 0 WHEN 'cuisine_preference' THEN 1 ELSE 2 END,
                    CASE WHEN category = 'location' THEN use_count ELSE 0 END DESC,
                    last_used_at DESC,
                    value ASC
                LIMIT ?
                """,
                (user_key, self.config.max_facts_per_user),
            ).fetchall()
        location_count = 0
        facts: list[MemoryFact] = []
        for row in rows:
            if row[1] == "location":
                location_count += 1
                if location_count > self.config.max_location_candidates:
                    continue
            facts.append(
                MemoryFact(
                    memory_id=row[0],
                    category=row[1],
                    value=row[2],
                    use_count=row[3],
                    last_used_at=datetime.fromisoformat(row[4]),
                    source=row[5],
                )
            )
        return tuple(facts)

    def apply(self, context: ConversationContext, decision: AgentDecision) -> MemoryApplyResult:
        if not decision.memory_operations:
            return MemoryApplyResult(0, 0)
        operations = authorized_operations(context, decision)
        timestamp = context.reference_time.isoformat()
        changed = 0
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for op in operations:
                owner = op["participant_id"]
                user_key = self._identity_key(context.source, owner)
                event_key = self._event_key(context.source, owner, op["operation"],
                                            op["evidence_message_ids"], op["memory_id"],
                                            op["category"], op["value"])
                if not connection.execute(
                    "INSERT OR IGNORE INTO memory_events (event_key, occurred_at) VALUES (?, ?)",
                    (event_key, timestamp),
                ).rowcount:
                    continue
                if op["operation"] == "DELETE":
                    if not connection.execute(
                        "DELETE FROM memory_items WHERE memory_id = ? AND user_key = ?",
                        (op["memory_id"], user_key),
                    ).rowcount:
                        raise MemoryOperationRejected("memory deletion target no longer exists")
                else:
                    connection.execute(
                        """INSERT INTO memory_items
                           (memory_id, user_key, category, value, normalized_value,
                            use_count, first_seen_at, last_used_at, source)
                           VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                           ON CONFLICT(user_key, category, normalized_value) DO UPDATE SET
                             value=excluded.value, use_count=use_count+1,
                             last_used_at=excluded.last_used_at, source=excluded.source""",
                        (uuid.uuid4().hex, user_key, op["category"], op["value"],
                         _normalize_value(op["value"]), timestamp, timestamp, op["source"]),
                    )
                changed += 1
        return MemoryApplyResult(len(operations), changed)

    def _identity_key(self, platform: str, identity: str) -> str:
        return hmac.new(
            self.config.identity_secret.encode("utf-8"),
            f"identity\0{platform}\0{identity}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _event_key(self, platform: str, identity: str, *parts: Any) -> str:
        material = "\0".join(
            ["event", platform, identity, *(str(part) for part in parts)]
        )
        return hmac.new(
            self.config.identity_secret.encode("utf-8"),
            material.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @contextmanager
    def _connection(self):
        self.config.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.config.database_path, timeout=5)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_items (
                    memory_id TEXT PRIMARY KEY,
                    user_key TEXT NOT NULL,
                    category TEXT NOT NULL,
                    value TEXT NOT NULL,
                    normalized_value TEXT NOT NULL,
                    use_count INTEGER NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    UNIQUE (user_key, category, normalized_value)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_events (
                    event_key TEXT PRIMARY KEY,
                    occurred_at TEXT NOT NULL
                )
                """
            )
            with connection:
                yield connection
        finally:
            connection.close()


def validate_memory_operation(operation: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {
        "operation",
        "participant_id",
        "memory_id",
        "category",
        "value",
        "source",
        "evidence_message_ids",
    }
    if not isinstance(operation, Mapping) or set(operation) - allowed:
        raise MemoryOperationRejected("memory operation contains unknown fields")
    kind = operation.get("operation")
    participant_id = operation.get("participant_id")
    evidence = operation.get("evidence_message_ids")
    source = operation.get("source")
    if kind not in MEMORY_OPERATIONS:
        raise MemoryOperationRejected("memory operation is invalid")
    if not isinstance(participant_id, str) or not participant_id.strip():
        raise MemoryOperationRejected("memory participant is invalid")
    if not isinstance(evidence, Sequence) or isinstance(evidence, (str, bytes)) or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        raise MemoryOperationRejected("memory evidence is invalid")
    if source not in {"meal_context", "explicit_management"}:
        raise MemoryOperationRejected("memory source is invalid")
    result = {
        "operation": kind,
        "participant_id": participant_id,
        "evidence_message_ids": tuple(evidence),
        "source": source,
    }
    if kind == "UPSERT":
        if operation.get("memory_id") is not None:
            raise MemoryOperationRejected("memory upsert id must be null")
        category = operation.get("category")
        value = operation.get("value")
        if category not in MEMORY_CATEGORIES:
            raise MemoryOperationRejected("memory category is invalid")
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise MemoryOperationRejected("memory value is invalid")
        result.update(category=category, value=value.strip(), memory_id=None)
    else:
        if operation.get("category") is not None or operation.get("value") is not None:
            raise MemoryOperationRejected("memory deletion category and value must be null")
        memory_id = operation.get("memory_id")
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise MemoryOperationRejected("memory deletion id is invalid")
        result.update(memory_id=memory_id, category=None, value=None)
    return result


def _normalize_value(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
