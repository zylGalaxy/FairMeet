from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.extraction import FixtureChatExtractor
from fairmeet.fixtures import FixturePOI
from fairmeet.models import Weather
from fairmeet.providers import POI
from fairmeet.qq import QQContext, QQMessage
from fairmeet.restaurant import AreaApprovalRequired
from fairmeet.shadow import QQShadowRuntime, write_run_record


ROOT = Path(__file__).parents[1]


def demo_context() -> QQContext:
    payload = json.loads((ROOT / "examples" / "qq_shadow_messages.json").read_text(encoding="utf-8"))
    return QQContext(
        payload["group_id"],
        tuple(
            QQMessage(item["message_id"], item["sender"], item["text"], datetime.fromisoformat(item["sent_at"]))
            for item in payload["messages"]
        ),
    )


class QQShadowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cache = MetroL1Cache.from_file(ROOT / "examples" / "qq_demo_metro.json")
        cls.runtime = QQShadowRuntime(cache, FixtureChatExtractor(), SEED_AREAS)
        cls.weather = Weather("clear", 30, 0.1)

    def test_simulated_chat_produces_unsent_draft(self) -> None:
        result, constraints = self.runtime.process(demo_context(), self.weather, run_id="demo-run")
        self.assertEqual(result.status, "draft_ready")
        self.assertFalse(result.sent)
        self.assertIn("People's Square", result.draft_reply or "")
        self.assertIn("用户交通需求：", result.draft_reply or "")
        self.assertIn("推荐商圈", result.draft_reply or "")
        self.assertIn("小林 地铁/距离待实时校准/", result.draft_reply or "")
        self.assertEqual(result.participant_needs[0]["participant_id"], "小林")
        self.assertEqual(result.participant_needs[0]["travel"]["primary_mode"], "metro")
        self.assertEqual(result.participant_needs[0]["needs"]["max_travel_minutes"], 55)
        self.assertEqual(len(constraints.participants), 3)
        self.assertEqual(constraints.budget_per_person, 120)
        self.assertEqual(constraints.excluded_cuisines, ("japanese",))

    def test_missing_fields_returns_clarification(self) -> None:
        context = QQContext(
            "group",
            (QQMessage("1", "alice", "@FairMeet 帮我们看看去哪吃", datetime.fromisoformat("2026-08-20T10:00:00+08:00")),),
        )
        result, _ = self.runtime.process(context, self.weather, run_id="clarify-run")
        self.assertEqual(result.status, "needs_clarification")
        self.assertIn("至少两位参与者", result.draft_reply or "")

    def test_two_people_produce_an_unsent_draft(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-27T18:00:00+08:00")
        context = QQContext(
            "two-person-group",
            (
                QQMessage("1", "alice", "我在虹桥火车站出发", timestamp),
                QQMessage("2", "bob", "我在张江高科出发", timestamp),
                QQMessage("3", "alice", "2026-08-28 18:30，预算120", timestamp),
                QQMessage("4", "bob", "@FairMeet 开始规划", timestamp),
            ),
        )

        result, constraints = self.runtime.process(
            context,
            self.weather,
            run_id="two-person-run",
        )

        self.assertEqual(result.status, "draft_ready")
        self.assertFalse(result.sent)
        self.assertEqual(len(constraints.participants), 2)

    def test_untriggered_context_is_ignored(self) -> None:
        context = QQContext(
            "group",
            (QQMessage("1", "alice", "今晚吃什么", datetime.fromisoformat("2026-08-20T10:00:00+08:00")),),
        )
        result, constraints = self.runtime.process(context, self.weather, run_id="ignored-run")
        self.assertEqual(result.status, "ignored")
        self.assertIsNone(constraints)

    def test_run_record_defaults_to_minimized_audit(self) -> None:
        context = demo_context()
        result, constraints = self.runtime.process(context, self.weather, run_id="record-run")
        with tempfile.TemporaryDirectory() as directory:
            run_dir = write_run_record(directory, context, constraints, result)
            self.assertEqual({path.name for path in run_dir.iterdir()}, {"audit.json"})
            audit_text = (run_dir / "audit.json").read_text(encoding="utf-8")
            audit = json.loads(audit_text)
            self.assertEqual(audit["message_count"], len(context.messages))
            self.assertEqual(audit["retention"], "audit")
            self.assertFalse(audit["sent"])
            self.assertNotIn("小林", audit_text)
            self.assertNotIn("虹桥火车站", audit_text)

    def test_replayable_run_record_requires_explicit_retention(self) -> None:
        context = demo_context()
        result, constraints = self.runtime.process(context, self.weather, run_id="replayable-run")
        with tempfile.TemporaryDirectory() as directory:
            run_dir = write_run_record(
                directory,
                context,
                constraints,
                result,
                retention="replayable",
            )
            self.assertEqual(
                {path.name for path in run_dir.iterdir()},
                {
                    "audit.json",
                    "messages.json",
                    "parsed_constraints.json",
                    "ranking.json",
                    "final_response.txt",
                },
            )
            self.assertEqual(json.loads((run_dir / "messages.json").read_text(encoding="utf-8"))[0]["sender"], "小林")
            self.assertFalse(result.sent)

    def test_run_record_rejects_unknown_retention(self) -> None:
        result, constraints = self.runtime.process(demo_context(), self.weather, run_id="bad-retention")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "retention"):
                write_run_record(directory, demo_context(), constraints, result, retention="raw")

    def test_selected_areas_produce_grouped_restaurant_draft(self) -> None:
        area_result, constraints = self.runtime.process(
            demo_context(), self.weather, run_id="restaurant-run"
        )
        assert constraints is not None
        provider = FixturePOI(
            (
                POI(
                    "人民广场火锅",
                    "People's Square",
                    31.23,
                    121.47,
                    ("hotpot",),
                    90,
                    rating=4.6,
                    distance_meters=320,
                ),
                POI(
                    "中山公园小馆",
                    "中山公园",
                    31.22,
                    121.41,
                    ("chinese",),
                    70,
                    rating=4.5,
                    distance_meters=180,
                ),
            )
        )
        result = self.runtime.process_area_selection(
            area_result,
            ("People's Square", "中山公园"),
            provider,
            constraints,
        )
        self.assertEqual(result.status, "restaurant_draft_ready")
        self.assertFalse(result.sent)
        self.assertEqual(
            [group["area"] for group in result.restaurant_groups],
            ["People's Square", "中山公园"],
        )
        self.assertIn("已选商圈餐厅推荐", result.draft_reply or "")
        self.assertIn("人民广场火锅", result.draft_reply or "")
        self.assertIn("中山公园小馆", result.draft_reply or "")
        self.assertIn("来源 fixture-poi@", result.draft_reply or "")

    def test_restaurants_reject_area_not_in_previous_ranking(self) -> None:
        area_result, constraints = self.runtime.process(
            demo_context(), self.weather, run_id="bad-selection"
        )
        assert constraints is not None
        with self.assertRaises(AreaApprovalRequired):
            self.runtime.process_area_selection(
                area_result,
                ("不存在的商圈",),
                FixturePOI(()),
                constraints,
            )


if __name__ == "__main__":
    unittest.main()
