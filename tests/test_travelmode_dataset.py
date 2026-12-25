from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from fairmeet.evaluation.sim_adapter import FORBIDDEN_VISIBLE_FIELDS, load_sim_dataset, visible_context_record


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "sim" / "fairmeet-travelmode-50-v0"
GENERATOR = ROOT / "scripts" / "generate_travelmode_50.py"
EXPECTED_CATEGORIES = {
    "all_metro": 30,
    "explicit_taxi": 10,
    "conditional_taxi": 5,
    "metro_to_taxi_correction": 3,
    "taxi_to_metro_correction": 2,
}
EXPECTED_SPLITS = {"dev": 30, "validation": 10, "test": 10}
EXPECTED_SPLIT_CATEGORIES = {
    "dev": {"all_metro": 20, "explicit_taxi": 4, "conditional_taxi": 3, "metro_to_taxi_correction": 2, "taxi_to_metro_correction": 1},
    "validation": {"all_metro": 5, "explicit_taxi": 3, "conditional_taxi": 1, "metro_to_taxi_correction": 1},
    "test": {"all_metro": 5, "explicit_taxi": 3, "conditional_taxi": 1, "taxi_to_metro_correction": 1},
}


def _raw_rows(directory: Path = DATASET) -> list[dict]:
    rows = []
    for split in ("dev", "validation", "test"):
        rows.extend(json.loads(line) for line in (directory / f"{split}.jsonl").read_text(encoding="utf-8").splitlines())
    return rows


class TravelModeDatasetTests(unittest.TestCase):
    def test_manifest_counts_and_hashes(self) -> None:
        manifest = json.loads((DATASET / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["sample_count"], 50)
        self.assertEqual(manifest["split_counts"], EXPECTED_SPLITS)
        self.assertEqual(manifest["category_counts"], EXPECTED_CATEGORIES)
        for filename, expected_hash in manifest["sha256"].items():
            actual = hashlib.sha256((DATASET / filename).read_bytes()).hexdigest()
            self.assertEqual(actual, expected_hash)

    def test_exact_quotas_unique_ids_and_adapter_compatibility(self) -> None:
        rows = _raw_rows()
        self.assertEqual(len(rows), 50)
        self.assertEqual(len({row["sample_id"] for row in rows}), 50)
        self.assertEqual(Counter(row["category"] for row in rows), EXPECTED_CATEGORIES)
        self.assertEqual(Counter(row["split"] for row in rows), EXPECTED_SPLITS)
        for split, expected in EXPECTED_SPLIT_CATEGORIES.items():
            self.assertEqual(
                Counter(row["category"] for row in rows if row["split"] == split),
                expected,
            )
        for row in rows:
            participants = row["gold"]["constraints"]["participants"]
            target = next(item for item in participants if item["participant_id"] == "u02")
            other_modes = {
                item["travel"]["primary_mode"]
                for item in participants
                if item["participant_id"] != "u02"
            }
            self.assertEqual(other_modes, {"metro"})
            expected_target = {
                "all_metro": ("metro", None, "fixed"),
                "explicit_taxi": ("taxi", None, "fixed"),
                "conditional_taxi": ("metro", "taxi", "conditional"),
                "metro_to_taxi_correction": ("taxi", None, "fixed"),
                "taxi_to_metro_correction": ("metro", None, "fixed"),
            }[row["category"]]
            self.assertEqual(
                (
                    target["travel"]["primary_mode"],
                    target["travel"]["fallback_mode"],
                    target["travel"]["mode_policy"],
                ),
                expected_target,
            )
        cases = load_sim_dataset(DATASET)
        self.assertEqual(len(cases), 50)
        self.assertTrue(all(case.gold.expected_action == "PLAN" for case in cases))

    def test_contextual_distractors_never_own_taxi_state(self) -> None:
        required_roles = {
            "distractor_negated_taxi",
            "distractor_question",
            "distractor_third_person",
            "distractor_other_trip",
        }
        for row in _raw_rows():
            roles = row["gold"]["message_roles"]
            self.assertTrue(required_roles.issubset(set(roles.values())))
            distractor_ids = {message_id for message_id, role in roles.items() if role.startswith("distractor_")}
            evidence_ids = {
                message_id
                for participant in row["gold"]["constraints"]["participants"]
                for message_id in participant["travel"]["evidence_message_ids"]
            }
            self.assertTrue(distractor_ids.isdisjoint(evidence_ids), row["sample_id"])

    def test_evidence_ownership_policy_provider_and_fairness(self) -> None:
        for row in _raw_rows():
            messages = {message["message_id"]: message for message in row["messages"]}
            providers = {item["participant_id"]: item for item in row["hidden_space"]["provider_routing"]}
            fairness = {
                item["participant_id"]: item
                for item in row["hidden_space"]["mixed_fairness"]["participants"]
            }
            participants = row["gold"]["constraints"]["participants"]
            self.assertEqual({p["participant_id"] for p in participants}, set(fairness))
            for participant in participants:
                participant_id = participant["participant_id"]
                travel = participant["travel"]
                for evidence_id in travel["evidence_message_ids"]:
                    self.assertIn(evidence_id, messages)
                    self.assertEqual(messages[evidence_id]["sender_id"], participant_id)
                expected_provider = "driving" if travel["primary_mode"] == "taxi" else "transit"
                self.assertEqual(providers[participant_id]["primary_provider"], expected_provider)
                if travel["mode_policy"] == "conditional":
                    self.assertEqual(travel["primary_mode"], "metro")
                    self.assertEqual(travel["fallback_mode"], "taxi")
                    self.assertEqual(providers[participant_id]["fallback_provider"], "driving")
                if travel["primary_mode"] == "taxi" or travel["fallback_mode"] == "taxi":
                    self.assertIn("taxi_cost_yuan", fairness[participant_id]["burdens"])
                    self.assertIn("taxi_distance_km", fairness[participant_id]["burdens"])

    def test_corrections_are_chronological_and_superseded(self) -> None:
        for row in _raw_rows():
            corrections = row["gold"]["superseded_evidence"]
            expects_correction = row["category"].endswith("_correction")
            self.assertEqual(bool(corrections), expects_correction)
            messages = {message["message_id"]: message for message in row["messages"]}
            for correction in corrections:
                old = messages[correction["old_message_id"]]
                new = messages[correction["new_message_id"]]
                self.assertEqual(old["sender_id"], correction["participant_id"])
                self.assertEqual(new["sender_id"], correction["participant_id"])
                self.assertLess(datetime.fromisoformat(old["timestamp"]), datetime.fromisoformat(new["timestamp"]))
                participant = next(
                    item
                    for item in row["gold"]["constraints"]["participants"]
                    if item["participant_id"] == correction["participant_id"]
                )
                self.assertEqual(participant["travel"]["evidence_message_ids"], [new["message_id"]])

    def test_timeline_trigger_and_split_template_isolation(self) -> None:
        families: dict[str, set[str]] = defaultdict(set)
        acts: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        for row in _raw_rows():
            timestamps = [datetime.fromisoformat(message["timestamp"]) for message in row["messages"]]
            self.assertEqual(timestamps, sorted(timestamps))
            self.assertEqual(row["trigger_message_id"], row["messages"][-1]["message_id"])
            self.assertLessEqual(timestamps[-1], datetime.fromisoformat(row["reference_time"]))
            families[row["split"]].add(row["template_family"])
            acts[row["split"]].add(tuple(row["generation_trace"]["conversation_acts"]))
        splits = tuple(EXPECTED_SPLITS)
        for index, left in enumerate(splits):
            for right in splits[index + 1 :]:
                self.assertTrue(families[left].isdisjoint(families[right]))
                self.assertTrue(acts[left].isdisjoint(acts[right]))

    def test_visible_projection_is_label_isolated(self) -> None:
        for case in load_sim_dataset(DATASET):
            visible = visible_context_record(case, request_token="opaque-token")
            self.assertEqual(set(visible), {"request_token", "reference_time", "trigger_message_id", "messages"})
            serialized = json.dumps(visible, ensure_ascii=False)
            for forbidden in FORBIDDEN_VISIBLE_FIELDS:
                self.assertNotIn(f'"{forbidden}"', serialized)

    def test_regeneration_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "dataset"
            subprocess.run(
                [str(ROOT / ".venv" / "Scripts" / "python.exe"), str(GENERATOR), "--output-dir", str(destination)],
                cwd=ROOT,
                check=True,
            )
            for filename in ("dev.jsonl", "validation.jsonl", "test.jsonl", "manifest.json"):
                self.assertEqual((DATASET / filename).read_bytes(), (destination / filename).read_bytes())


if __name__ == "__main__":
    unittest.main()
