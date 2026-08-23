from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fairmeet.conversation import ConversationContext
from fairmeet.decision import AgentAction, AgentDecision
from fairmeet.evaluation import (
    SimDatasetError,
    evaluate_cases,
    load_sim_dataset,
    load_sim_split,
    run_sim_benchmark,
)
from fairmeet.qq import QQAdapter


ROOT = Path(__file__).parents[1]
SIM_ROOT = ROOT / "data" / "sim" / "fairmeet-sim-1k-v0"


class SimInterfaceTests(unittest.TestCase):
    def test_qq_wire_schema_maps_to_generic_context(self) -> None:
        payload = {
            "group_id": "g1",
            "messages": [
                {
                    "message_id": "m1",
                    "sender": "alice",
                    "text": "@FairMeet 看看",
                    "sent_at": "2026-08-20T10:00:00+08:00",
                }
            ],
            "simulation_facts": {"weather": {"condition": "clear"}},
        }
        qq = QQAdapter.from_payload(payload)
        context = qq.to_conversation_context()
        self.assertEqual(context.conversation_id, "g1")
        self.assertEqual(context.source, "qq")
        self.assertEqual(context.messages[0].sender_id, "alice")
        self.assertEqual(context.messages[0].content, "@FairMeet 看看")
        self.assertEqual(context.trigger_message_id, "m1")

    def test_sim_loader_keeps_labels_outside_visible_context(self) -> None:
        case = load_sim_split(SIM_ROOT / "dev.jsonl")[0]
        self.assertEqual(case.context.source, "sim")
        self.assertFalse(hasattr(case.context, "gold"))
        self.assertFalse(hasattr(case.context, "hidden_space"))
        self.assertFalse(hasattr(case.context, "generation_trace"))
        self.assertEqual(case.gold.expected_action, case.gold.raw["expected_action"])
        self.assertIn("participants", case.hidden_space)
        self.assertIn("seed", case.generation_trace)

    def test_runner_never_passes_evaluation_case_to_backend(self) -> None:
        case = load_sim_split(SIM_ROOT / "dev.jsonl")[0]

        class Backend:
            def __init__(self) -> None:
                self.contexts: list[ConversationContext] = []

            def predict(self, context: ConversationContext) -> AgentDecision:
                self.contexts.append(context)
                self.assert_no_labels(context)
                return AgentDecision(AgentAction.IGNORE)

            @staticmethod
            def assert_no_labels(context: ConversationContext) -> None:
                assert not hasattr(context, "gold")
                assert not hasattr(context, "hidden_space")
                assert not hasattr(context, "generation_trace")

        backend = Backend()
        result = evaluate_cases([case], backend)
        self.assertEqual(len(backend.contexts), 1)
        self.assertEqual(result["total"], 1)

    def test_fixture_baseline_is_deterministic_and_reports_splits(self) -> None:
        first = run_sim_benchmark(str(SIM_ROOT))
        second = run_sim_benchmark(str(SIM_ROOT))
        self.assertEqual(first, second)
        self.assertEqual(first["total"], 1000)
        self.assertEqual(first["by_split"]["dev"]["total"], 600)
        self.assertEqual(first["by_split"]["validation"]["total"], 200)
        self.assertEqual(first["by_split"]["test"]["total"], 200)
        self.assertEqual(first["correct"], 55)
        self.assertEqual(first["action_accuracy"], 0.055)
        self.assertEqual(sum(first["confusion"]["PLAN"].values()), 945)
        self.assertEqual(first["confusion"]["PLAN"]["ASK_CLARIFICATION"], 945)
        self.assertEqual(first["confusion"]["ASK_CLARIFICATION"]["ASK_CLARIFICATION"], 25)
        self.assertEqual(first["confusion"]["IGNORE"]["IGNORE"], 30)
        self.assertIn("gold_field_counts", first["missing_fields"])
        self.assertIn("predicted_field_counts", first["missing_fields"])
        self.assertIn("gold_positive_exact_match_cases", first["missing_fields"])
        self.assertIn(
            "participants.*.origin",
            first["missing_fields"]["predicted_field_counts"],
        )

    def test_invalid_jsonl_has_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dev.jsonl"
            path.write_text("not json\n", encoding="utf-8")
            with self.assertRaisesRegex(SimDatasetError, "invalid JSON"):
                load_sim_split(path)

    def test_invalid_message_content_reports_file_and_line(self) -> None:
        sample = json.loads((SIM_ROOT / "dev.jsonl").read_text(encoding="utf-8").splitlines()[0])
        sample["messages"][0]["content"] = ""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dev.jsonl"
            path.write_text(json.dumps(sample, ensure_ascii=False) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(SimDatasetError, r"dev\.jsonl:1:.*messages\[1\].*content is required"):
                load_sim_split(path)

    def test_sim_split_mismatch_is_rejected(self) -> None:
        with self.assertRaisesRegex(SimDatasetError, "does not match requested"):
            load_sim_split(SIM_ROOT / "dev.jsonl", "test")


if __name__ == "__main__":
    unittest.main()
