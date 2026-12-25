"""Optional group-scoped preferences with atomic batches and a storage cap."""
from __future__ import annotations

import hashlib
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from .conversation import MemoryFact, ParticipantMemory
from .memory import MemoryApplyResult, MemoryOperationRejected, authorized_operations


class MealPreferences:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.execute("""CREATE TABLE IF NOT EXISTS preferences (
            id TEXT PRIMARY KEY, scope TEXT, owner TEXT, category TEXT, value TEXT,
            updated TEXT, UNIQUE(scope, owner, category, value))""")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _scope(context):
        return hashlib.sha256(context.source.encode()).hexdigest()

    def enrich(self, context):
        owners = tuple(dict.fromkeys(m.sender_id for m in context.messages if m.author_role == "user"))
        memories = []
        with self._connect() as connection:
            for owner in owners:
                rows = connection.execute(
                    "SELECT id,category,value,updated FROM preferences WHERE scope=? AND owner=? ORDER BY updated DESC,id",
                    (self._scope(context), owner)).fetchall()
                memories.append(ParticipantMemory(owner, tuple(MemoryFact(
                    r[0], r[1], r[2], 1, datetime.fromisoformat(r[3]), "explicit_user_statement") for r in rows)))
        return replace(context, participant_memories=tuple(memories))

    def apply(self, context, decision):
        parsed = authorized_operations(context, decision, explicit_only=True)
        scope, changed = self._scope(context), 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for op in parsed:
                owner = op["participant_id"]
                if op["operation"] == "DELETE":
                    changed += connection.execute("DELETE FROM preferences WHERE id=? AND scope=? AND owner=?",
                        (op["memory_id"], scope, owner)).rowcount
                else:
                    changed += connection.execute("INSERT OR IGNORE INTO preferences VALUES(?,?,?,?,?,?)",
                        (uuid.uuid4().hex, scope, owner, op["category"], op["value"],
                         context.reference_time.isoformat())).rowcount
                count = connection.execute("SELECT count(*) FROM preferences WHERE scope=? AND owner=?",
                    (scope, owner)).fetchone()[0]
                if count > 30:
                    raise MemoryOperationRejected("preference storage limit reached; forget an old preference first")
        return MemoryApplyResult(len(parsed), changed)
