from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fairmeet.decision import AgentAction, AgentDecision
from fairmeet.evaluation import (
    FileDecisionBackend,
    PredictionSchemaError,
    evaluate_cases,
    export_visible_contexts,
    load_request_token_mapping,
    load_sim_dataset,
    load_visible_contexts,
    run_sim_benchmark,
)
from scripts.merge_sim_predictions import merge_predictions


ROOT = Path(__file__).parents[1]
SIM_ROOT = ROOT / "data" / "sim" / "fairmeet-sim-1k-v0"


def _prediction(request_token: str, action: str = "PLAN") -> dict:
    return {
        "request_token": request_token,
        "action": action,
        "missing_fields": [],
        "constraints": {
            "group_constraints": {"budget_max": 100},
            "participants": [{"participant_id": "u01", "origin": "人民广场"}],
        },
        "hard_conflicts": [],
    }


class LunaPredictionBackendTests(unittest.TestCase):
    def test_prediction_merge_drops_only_unmapped_rows_and_requires_complete_set(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mapping = root / "mapping.jsonl"
            mapping.write_text(
                "\n".join(
                    json.dumps({"request_token": token, "conversation_id": f"case-{index}"})
                    for index, token in enumerate(("token-a", "token-b"), 1)
                )
                + "\n",
                encoding="utf-8",
            )
            first = root / "first.jsonl"
            first.write_text(
                "\n".join(
                    json.dumps(row)
                    for row in (_prediction("token-a"), _prediction("copied-badly"))
                )
                + "\n",
                encoding="utf-8",
            )
            retry = root / "retry.jsonl"
            retry.write_text(json.dumps(_prediction("token-b")) + "\n", encoding="utf-8")
            output = root / "merged.jsonl"
            audit_path = root / "audit.json"

            audit = merge_predictions(
                mapping_path=mapping,
                input_paths=[first, retry],
                output_path=output,
                audit_path=audit_path,
            )

            self.assertEqual(audit["written_rows"], 2)
            self.assertEqual(len(audit["dropped_rows"]), 1)
            self.assertEqual(audit["dropped_rows"][0]["request_token"], "copied-badly")
            self.assertEqual(
                set(FileDecisionBackend(output).request_tokens),
                {"token-a", "token-b"},
            )
            self.assertEqual(json.loads(audit_path.read_text(encoding="utf-8"))["expected_rows"], 2)

            with self.assertRaisesRegex(ValueError, "duplicate expected request_token"):
                merge_predictions(
                    mapping_path=mapping,
                    input_paths=[first, retry, retry],
                    output_path=output,
                    audit_path=audit_path,
                )

    def test_visible_export_roundtrips_without_label_fields(self) -> None:
        cases = load_sim_dataset(SIM_ROOT, splits=("dev",))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "visible.jsonl"
            mapping_path = Path(directory) / "mapping.jsonl"
            self.assertEqual(
                export_visible_contexts(
                    SIM_ROOT,
                    path,
                    mapping=mapping_path,
                    splits=("dev",),
                    run_salt="test-salt",
                ),
                600,
            )
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            forbidden = {
                "gold",
                "hidden_space",
                "generation_trace",
                "category",
                "noise_level",
                "template_family",
                "sample_id",
                "split",
                "schema_version",
                "source",
                "conversation_id",
            }

            def walk(value: object) -> list[str]:
                found: list[str] = []
                if isinstance(value, dict):
                    for key, child in value.items():
                        if key in forbidden:
                            found.append(key)
                        found.extend(walk(child))
                elif isinstance(value, list):
                    for child in value:
                        found.extend(walk(child))
                return found

            self.assertEqual(walk(rows[0]), [])
            self.assertTrue(all(set(row) == {"request_token", "reference_time", "trigger_message_id", "messages"} for row in rows))
            visible_text = path.read_text(encoding="utf-8")
            self.assertNotIn("fm_", visible_text)
            tokens = [row["request_token"] for row in rows]
            self.assertEqual(len(tokens), len(set(tokens)))
            token_map = load_request_token_mapping(mapping_path)
            ordered_conversations = [token_map.token_to_conversation_id[token] for token in tokens]
            self.assertNotEqual(ordered_conversations, [case.sample_id for case in cases])
            contexts = load_visible_contexts(path)
            self.assertEqual(contexts[0].conversation_id, tokens[0])
            expected_case = next(
                case for case in cases
                if case.sample_id == token_map.token_to_conversation_id[tokens[0]]
            )
            self.assertEqual(contexts[0].messages, expected_case.context.messages)

            same_path = Path(directory) / "visible-same.jsonl"
            same_mapping = Path(directory) / "mapping-same.jsonl"
            export_visible_contexts(SIM_ROOT, same_path, mapping=same_mapping, splits=("dev",), run_salt="test-salt")
            self.assertEqual(path.read_bytes(), same_path.read_bytes())
            different_path = Path(directory) / "visible-different.jsonl"
            different_mapping = Path(directory) / "mapping-different.jsonl"
            export_visible_contexts(SIM_ROOT, different_path, mapping=different_mapping, splits=("dev",), run_salt="other-salt")
            self.assertNotEqual(path.read_bytes(), different_path.read_bytes())

    def test_file_backend_returns_normalized_decision(self) -> None:
        cases = load_sim_dataset(SIM_ROOT, splits=("dev",))[:2]
        with tempfile.TemporaryDirectory() as directory:
            visible_path = Path(directory) / "visible.jsonl"
            mapping_path = Path(directory) / "mapping.jsonl"
            export_visible_contexts(SIM_ROOT, visible_path, mapping=mapping_path, splits=("dev",), run_salt="test-salt")
            token_map = load_request_token_mapping(mapping_path)
            tokens = [token_map.conversation_to_token[case.sample_id] for case in cases]
            path = Path(directory) / "predictions.jsonl"
            path.write_text(
                "\n".join(json.dumps(_prediction(token), ensure_ascii=False) for token in tokens) + "\n",
                encoding="utf-8",
            )
            backend = FileDecisionBackend(path, expected_request_tokens=tokens)
            visible_context = next(
                context for context in load_visible_contexts(visible_path)
                if context.conversation_id == tokens[0]
            )
            decision = backend.predict(visible_context)
            self.assertEqual(decision.action, AgentAction.PLAN)
            self.assertEqual(decision.group_constraints["budget_max"], 100)
            self.assertEqual(decision.participants[0]["origin"], "人民广场")
            self.assertEqual(decision.hard_conflicts, ())

    def test_file_backend_accepts_structured_travel_and_needs(self) -> None:
        row = _prediction("token-a")
        row["constraints"]["participants"][0].update(
            {
                "travel": {
                    "primary_mode": "metro",
                    "fallback_mode": "taxi",
                    "mode_policy": "conditional",
                    "evidence_message_ids": ["m3"],
                },
                "needs": {
                    "max_travel_minutes": 60,
                    "max_taxi_cost_yuan": 100,
                    "max_taxi_distance_km": 30,
                },
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "predictions.jsonl"
            path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
            participant = FileDecisionBackend(path).predict(
                type("Context", (), {"conversation_id": "token-a"})()
            ).participants[0]
        self.assertEqual(participant["travel"]["fallback_mode"], "taxi")
        self.assertEqual(participant["needs"]["max_travel_minutes"], 60)

    def test_file_backend_rejects_bad_rows_and_sample_sets(self) -> None:
        cases = load_sim_dataset(SIM_ROOT, splits=("dev",))[:2]
        expected = [f"token-{index}" for index in range(2)]
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)

            def check(rows: list[object], message: str) -> None:
                path = directory_path / (message.replace(" ", "_") + ".jsonl")
                path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
                with self.assertRaises(PredictionSchemaError, msg=message):
                    FileDecisionBackend(path, expected_request_tokens=expected)

            check([_prediction(expected[0])], "missing sample")
            check([_prediction(expected[0]), _prediction(expected[0])], "duplicate sample")
            extra = _prediction(expected[1])
            extra["request_token"] = "extra"
            check([_prediction(expected[0]), extra], "extra sample")
            illegal = _prediction(expected[0], "BAD")
            check([illegal, _prediction(expected[1])], "illegal action")
            unknown = _prediction(expected[0])
            unknown["gold"] = {}
            check([unknown, _prediction(expected[1])], "unknown field")
            wrong_type = _prediction(expected[0])
            wrong_type["missing_fields"] = "none"
            check([wrong_type, _prediction(expected[1])], "wrong type")

    def test_scorer_exposes_simple_and_complex_groups(self) -> None:
        cases = load_sim_dataset(SIM_ROOT)

        class IgnoreBackend:
            def predict(self, context):
                return AgentDecision(AgentAction.IGNORE)

        result = evaluate_cases(cases, IgnoreBackend())
        self.assertEqual(result["by_difficulty"]["simple"]["total"], 130)
        self.assertEqual(result["by_difficulty"]["complex"]["total"], 870)
        self.assertEqual(result["simple_gate"]["total"], 130)
        self.assertEqual(result["complex_gate"]["total"], 870)
        self.assertIn("state", result["by_category"]["A_clean_dining"])
        self.assertIn("core_state_exact_accuracy", result["by_difficulty"]["complex"]["state"])

    def test_ignore_case_scores_an_empty_active_state(self) -> None:
        case = next(
            case
            for case in load_sim_dataset(SIM_ROOT)
            if case.metadata.category == "K_false_positive"
        )

        class IgnoreBackend:
            def predict(self, context):
                return AgentDecision(
                    AgentAction.IGNORE,
                    constraints={"group_constraints": {}, "participants": []},
                )

        result = evaluate_cases([case], IgnoreBackend())
        self.assertEqual(result["correct"], 1)
        self.assertEqual(result["state"]["group_constraints"]["exact_match_cases"], 1)
        self.assertEqual(result["state"]["participants_origins_exact_match_cases"], 1)
        self.assertEqual(result["state"]["core_state_exact_match_cases"], 1)

    def test_runner_uses_private_mapping_to_score_token_predictions(self) -> None:
        source_rows = (SIM_ROOT / "dev.jsonl").read_text(encoding="utf-8").splitlines()[:2]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "dev.jsonl"
            dataset.write_text("\n".join(source_rows) + "\n", encoding="utf-8")
            visible = root / "visible.jsonl"
            mapping = root / "mapping.jsonl"
            export_visible_contexts(dataset, visible, mapping=mapping, splits=("dev",), run_salt="runner-salt")
            token_map = load_request_token_mapping(mapping)
            cases = load_sim_dataset(dataset, splits=("dev",))
            predictions = root / "predictions.jsonl"
            predictions.write_text(
                "\n".join(
                    json.dumps(_prediction(token_map.conversation_to_token[case.sample_id]))
                    for case in cases
                ) + "\n",
                encoding="utf-8",
            )
            result = run_sim_benchmark(dataset, predictions=predictions, mapping=mapping, splits=("dev",))
            self.assertEqual(result["total"], 2)
            self.assertEqual(result["backend"], "FileDecisionBackend")


if __name__ == "__main__":
    unittest.main()
