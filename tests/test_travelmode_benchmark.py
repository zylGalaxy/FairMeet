from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fairmeet.evaluation.sim_adapter import export_visible_cases, load_request_token_mapping, load_sim_dataset
from fairmeet.evaluation.travelmode_benchmark import score_travelmode_predictions


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "sim" / "fairmeet-travelmode-50-v0"


def _gold_prediction(case, token: str) -> dict:
    participants = []
    for raw in case.gold.constraints["participants"]:
        participants.append(
            {
                "participant_id": raw["participant_id"],
                "origin": raw["origin"]["raw_text"],
                "travel": raw["travel"],
                "needs": raw["needs"],
            }
        )
    return {
        "request_token": token,
        "action": case.gold.expected_action,
        "missing_fields": [],
        "constraints": {"group_constraints": {}, "participants": participants},
        "hard_conflicts": [],
    }


class TravelModeBenchmarkTests(unittest.TestCase):
    def _files(self, directory: Path, mutate=None) -> tuple[Path, Path]:
        cases = load_sim_dataset(DATASET, ("test",))
        visible = directory / "visible.jsonl"
        mapping_path = directory / "mapping.jsonl"
        export_visible_cases(cases, visible, mapping_path, run_salt="travelmode-test-salt")
        mapping = load_request_token_mapping(mapping_path).conversation_to_token
        rows = [_gold_prediction(case, mapping[case.sample_id]) for case in cases]
        if mutate:
            mutate(rows, cases, mapping)
        predictions = directory / "predictions.jsonl"
        predictions.write_text(
            "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
            encoding="utf-8",
        )
        return predictions, mapping_path

    def test_exact_predictions_score_every_travel_dimension(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            predictions, mapping = self._files(Path(temp))
            result = score_travelmode_predictions(DATASET, predictions, mapping, splits=("test",))
        self.assertEqual(result["protocol"], {"complete_predictions": 10, "expected": 10})
        self.assertEqual(result["cases"]["case_exact"], 10)
        for field in ("origin_exact", "mode_exact", "evidence_exact", "travel_exact", "needs_exact", "provider_exact"):
            self.assertEqual(result["participants"][field], 30)
        self.assertEqual(result["taxi_safety"]["unnecessary_taxi_assumptions"], 0)
        self.assertEqual(result["failures"], [])

    def test_unnecessary_taxi_switch_is_counted_and_fails_case(self) -> None:
        def mutate(rows, cases, mapping) -> None:
            case = next(case for case in cases if case.metadata.category == "all_metro")
            row = next(row for row in rows if row["request_token"] == mapping[case.sample_id])
            participant = row["constraints"]["participants"][0]
            participant["travel"].update({"primary_mode": "taxi", "mode_policy": "fixed"})
            participant["needs"].update({"max_taxi_cost_yuan": 80, "max_taxi_distance_km": 25})

        with tempfile.TemporaryDirectory() as temp:
            predictions, mapping = self._files(Path(temp), mutate)
            result = score_travelmode_predictions(DATASET, predictions, mapping, splits=("test",))
        self.assertEqual(result["cases"]["case_exact"], 9)
        self.assertEqual(result["participants"]["mode_exact"], 29)
        self.assertEqual(result["participants"]["provider_exact"], 29)
        self.assertEqual(result["taxi_safety"]["unnecessary_taxi_assumptions"], 1)
        self.assertEqual(len(result["failures"]), 1)


if __name__ == "__main__":
    unittest.main()
