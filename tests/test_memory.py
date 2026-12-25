from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fairmeet.conversation import ConversationContext, ConversationMessage
from fairmeet.decision import AgentAction, AgentDecision
from fairmeet.memory import MemoryConfig, MemoryOperationRejected, SQLiteUserMemory


class SQLiteUserMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "memory.sqlite3"
        self.store = SQLiteUserMemory(
            MemoryConfig(self.path, "unit-test-memory-secret", max_location_candidates=3)
        )
        self.timestamp = datetime(2026, 8, 29, 12, 0, tzinfo=timezone.utc)

    def context(self, message_id: str, content: str, *, minutes: int = 0) -> ConversationContext:
        timestamp = self.timestamp + timedelta(minutes=minutes)
        return ConversationContext(
            "qq-group",
            (ConversationMessage(message_id, "raw-qq-123456", content, timestamp),),
            timestamp,
            trigger_message_id=message_id,
            source="qq_onebot",
            planning_context_id=f"context-{message_id}",
        )

    def test_batch_rolls_back_when_an_owned_visible_deletion_becomes_stale(self):
        context = self.context("a", "记住地址")
        self.store.apply(context, self.upsert("a", "A"))
        context = self.store.enrich(self.context("b", "换个地方"))
        fact = context.participant_memories[0].facts[0]
        delete = dict(operation="DELETE", participant_id="raw-qq-123456", memory_id=fact.memory_id,
                      source="explicit_management", evidence_message_ids=["b"])
        self.store.apply(context, AgentDecision(AgentAction.RESPOND, memory_operations=(delete,)))
        stale = self.store.enrich(self.context("c", "再修改"))
        stale = replace(stale, participant_memories=context.participant_memories)
        insert = self.upsert("c", "B")
        with self.assertRaises(MemoryOperationRejected):
            self.store.apply(stale, AgentDecision(AgentAction.RESPOND, memory_operations=(
                *insert.memory_operations, dict(delete, evidence_message_ids=["c"]))))
        self.assertFalse(self.store.list_for_identity("qq_onebot", "raw-qq-123456"))
        self.assertEqual(self.store.apply(stale, insert).changed, 1)

    def test_locations_do_not_hide_dietary_restrictions(self):
        store = SQLiteUserMemory(MemoryConfig(self.path, "unit-test-memory-secret", max_facts_per_user=2))
        for mid in ("1", "2", "3"):
            store.apply(self.context(mid, "地址"), self.upsert(mid, mid))
        store.apply(self.context("4", "忌口"), self.upsert("4", "花生", category="dietary_restriction"))
        self.assertIn("花生", [f.value for f in store.list_for_identity("qq_onebot", "raw-qq-123456")])

    def test_config_requires_and_hides_identity_secret(self) -> None:
        config = MemoryConfig.from_env(
            {
                "FAIRMEET_MEMORY_IDENTITY_SECRET": "never-print-memory-secret",
                "FAIRMEET_MEMORY_DB_PATH": str(self.path),
            }
        )
        self.assertNotIn("never-print-memory-secret", repr(config))
        with self.assertRaisesRegex(ValueError, "IDENTITY_SECRET"):
            MemoryConfig.from_env({})

    @staticmethod
    def upsert(message_id: str, value: str, *, category: str = "location") -> AgentDecision:
        return AgentDecision(
            AgentAction.RESPOND,
            response_text="已经记住了。",
            memory_operations=(
                {
                    "operation": "UPSERT",
                    "participant_id": "raw-qq-123456",
                    "memory_id": None,
                    "category": category,
                    "value": value,
                    "source": "meal_context",
                    "evidence_message_ids": [message_id],
                },
            ),
        )

    def test_locations_are_deduplicated_counted_and_ranked(self) -> None:
        first = self.store.enrich(self.context("m1", "我从徐家汇出发"))
        applied = self.store.apply(first, self.upsert("m1", "徐家汇"))
        self.assertEqual((applied.attempted, applied.changed), (1, 1))

        # Replaying one model result is idempotent and does not inflate usage.
        replay = self.store.apply(first, self.upsert("m1", "徐家汇"))
        self.assertEqual(replay.changed, 0)
        second = self.store.enrich(self.context("m2", "今天还是从徐家汇", minutes=1))
        self.store.apply(second, self.upsert("m2", "徐家汇"))
        third = self.store.enrich(self.context("m3", "我从张江高科出发", minutes=2))
        self.store.apply(third, self.upsert("m3", "张江高科"))
        fourth = self.store.enrich(self.context("m4", "也可能从静安寺", minutes=3))
        self.store.apply(fourth, self.upsert("m4", "静安寺"))

        facts = self.store.list_for_identity("qq_onebot", "raw-qq-123456")
        self.assertEqual([fact.value for fact in facts], ["徐家汇", "静安寺", "张江高科"])
        self.assertEqual(facts[0].use_count, 2)
        database_bytes = self.path.read_bytes()
        self.assertNotIn(b"raw-qq-123456", database_bytes)
        self.assertNotIn(b"qq-group", database_bytes)

    def test_explicit_delete_uses_visible_owned_memory(self) -> None:
        initial = self.store.enrich(self.context("m1", "我不吃花生"))
        self.store.apply(
            initial,
            self.upsert("m1", "花生", category="dietary_restriction"),
        )
        delete_context = self.store.enrich(
            self.context("m2", "请删掉之前记住的花生忌口", minutes=1)
        )
        memory_id = delete_context.participant_memories[0].facts[0].memory_id
        decision = AgentDecision(
            AgentAction.RESPOND,
            response_text="已经删除这条忌口记忆。",
            memory_operations=(
                {
                    "operation": "DELETE",
                    "participant_id": "raw-qq-123456",
                    "memory_id": memory_id,
                    "category": None,
                    "value": None,
                    "source": "explicit_management",
                    "evidence_message_ids": ["m2"],
                },
            ),
        )
        result = self.store.apply(delete_context, decision)
        self.assertEqual(result.changed, 1)
        self.assertEqual(self.store.list_for_identity("qq_onebot", "raw-qq-123456"), ())

    def test_other_people_cannot_mutate_an_owner_memory(self) -> None:
        context = self.store.enrich(self.context("m1", "他说他住徐家汇"))
        forged = AgentDecision(
            AgentAction.RESPOND,
            response_text="完成。",
            memory_operations=(
                {
                    "operation": "UPSERT",
                    "participant_id": "another-qq",
                    "memory_id": None,
                    "category": "location",
                    "value": "徐家汇",
                    "source": "meal_context",
                    "evidence_message_ids": ["m1"],
                },
            ),
        )
        with self.assertRaises(MemoryOperationRejected):
            self.store.apply(context, forged)


if __name__ == "__main__":
    unittest.main()
