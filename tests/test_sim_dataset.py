from __future__ import annotations

import json
import re
import tempfile
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from scripts.generate_fairmeet_sim_1k import (
    ACTION_COUNTS,
    CATEGORY_COUNTS,
    NOISE_LEVEL_COUNTS,
    SPLIT_COUNTS,
    write_dataset,
)


class FairMeetSimDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._generated = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls._generated.name)
        write_dataset(cls.output_dir, 20260820)
        cls.samples = []
        for split in SPLIT_COUNTS:
            path = cls.output_dir / f"{split}.jsonl"
            cls.samples.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())

    @classmethod
    def tearDownClass(cls) -> None:
        cls._generated.cleanup()

    @staticmethod
    def _role(sample: dict, message_id: str) -> str:
        return sample["gold"]["message_roles"][message_id]

    @classmethod
    def _irrelevant_ratio(cls, sample: dict) -> float:
        irrelevant = sum(
            cls._role(sample, message["message_id"]) == "irrelevant"
            for message in sample["messages"]
        )
        return irrelevant / len(sample["messages"])

    @staticmethod
    def _is_empty(value: object) -> bool:
        if value is None or value == "unknown":
            return True
        if isinstance(value, (dict, list, tuple, set, str)):
            return not value
        return False

    def test_generator_is_deterministic_and_meets_all_quotas(self) -> None:
        with tempfile.TemporaryDirectory() as left, tempfile.TemporaryDirectory() as right:
            write_dataset(Path(left), 20260820)
            write_dataset(Path(right), 20260820)
            left_manifest = json.loads((Path(left) / "manifest.json").read_text(encoding="utf-8"))
            right_manifest = json.loads((Path(right) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(left_manifest, right_manifest)
            self.assertEqual(left_manifest["summary"]["splits"], SPLIT_COUNTS)
            self.assertEqual(left_manifest["summary"]["categories"], CATEGORY_COUNTS)
            self.assertEqual(
                {int(key): value for key, value in left_manifest["summary"]["noise_levels"].items()},
                NOISE_LEVEL_COUNTS,
            )
            self.assertEqual(left_manifest["summary"]["actions"], ACTION_COUNTS)
            for file_name in ("dev.jsonl", "validation.jsonl", "test.jsonl"):
                self.assertEqual((Path(left) / file_name).read_bytes(), (Path(right) / file_name).read_bytes())

    def test_custom_seed_is_preserved_in_every_trace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            write_dataset(Path(directory), 7)
            for split in SPLIT_COUNTS:
                path = Path(directory) / f"{split}.jsonl"
                for line in path.read_text(encoding="utf-8").splitlines():
                    self.assertEqual(json.loads(line)["generation_trace"]["seed"], 7)

    def test_time_window_trigger_participants_and_action_state(self) -> None:
        for sample in self.samples:
            with self.subTest(sample=sample["sample_id"]):
                reference = datetime.fromisoformat(sample["reference_time"])
                messages = sample["messages"]
                timestamps = [datetime.fromisoformat(message["timestamp"]) for message in messages]
                self.assertTrue(all(reference - timedelta(days=7) <= stamp <= reference for stamp in timestamps))
                self.assertEqual(timestamps, sorted(timestamps))
                self.assertEqual(messages[-1]["message_id"], sample["trigger_message_id"])
                self.assertEqual(timestamps[-1], reference)
                self.assertTrue(3 <= len(sample["hidden_space"]["participants"]) <= 8)

                action = sample["gold"]["expected_action"]
                active = sample["gold"]["active_meal_plan"]
                status = sample["hidden_space"]["meal_session"]["status"]
                current = sample["gold"]["current_session_id"]
                if action in {"PLAN", "ASK_CLARIFICATION"}:
                    self.assertTrue(active)
                    self.assertEqual(status, "active")
                    self.assertIsNotNone(current)
                else:
                    self.assertEqual(action, "IGNORE")
                    self.assertFalse(active)
                    self.assertNotEqual(status, "active")
                    self.assertIsNone(current)
                self.assertEqual(action, sample["hidden_space"]["expected_action"])

    def test_noise_levels_and_noise_categories_match_actual_roles(self) -> None:
        level_ranges = {0: (0.0, 0.10), 1: (0.10, 0.30), 2: (0.30, 0.50), 3: (0.50, 0.70)}
        category_ranges = {
            "A_clean_dining": (0.0, 0.10),
            "B_normal_noise": (0.20, 0.40),
            "C_high_noise": (0.40, 0.70),
        }
        violations = []
        for sample in self.samples:
            ratio = self._irrelevant_ratio(sample)
            low, high = level_ranges[sample["noise_level"]]
            if not low <= ratio <= high:
                violations.append(f"{sample['sample_id']}: level {sample['noise_level']} has {ratio:.1%}")
            if sample["category"] in category_ranges:
                low, high = category_ranges[sample["category"]]
                if not low <= ratio <= high:
                    violations.append(f"{sample['sample_id']}: {sample['category']} has {ratio:.1%}")
        if violations:
            self.fail("noise ratio violations:\n" + "\n".join(violations[:20]))

    def test_every_mixed_message_has_a_valid_relevant_span(self) -> None:
        violations = []
        for sample in self.samples:
            messages = {message["message_id"]: message for message in sample["messages"]}
            spans_by_message: dict[str, list[dict]] = {}
            for span in sample["gold"]["relevant_spans"]:
                spans_by_message.setdefault(span["message_id"], []).append(span)
            for message_id, role in sample["gold"]["message_roles"].items():
                if role != "mixed":
                    continue
                if message_id not in spans_by_message:
                    violations.append(f"{sample['sample_id']}/{message_id}: missing span")
                    continue
                for span in spans_by_message[message_id]:
                    if not span.get("field") or not span.get("text") or span["text"] not in messages[message_id]["content"]:
                        violations.append(f"{sample['sample_id']}/{message_id}: invalid span {span!r}")
        if violations:
            self.fail("mixed-span violations:\n" + "\n".join(violations[:20]))

    def test_corrections_cover_required_fields_and_are_chronological(self) -> None:
        corrections = [sample for sample in self.samples if sample["category"] == "E_correction_supersession"]
        required = {"origin", "time", "budget", "participation", "cuisine", "availability"}
        counts: Counter[str] = Counter()
        for sample in corrections:
            messages = {message["message_id"]: message for message in sample["messages"]}
            self.assertTrue(sample["gold"]["superseded_evidence"], sample["sample_id"])
            for correction in sample["gold"]["superseded_evidence"]:
                field = correction["field"].lower()
                matches = [name for name in required if name in field]
                self.assertEqual(len(matches), 1, (sample["sample_id"], field))
                counts[matches[0]] += 1
                old_stamp = datetime.fromisoformat(messages[correction["old_message_id"]]["timestamp"])
                new_stamp = datetime.fromisoformat(messages[correction["new_message_id"]]["timestamp"])
                self.assertLess(old_stamp, new_stamp, sample["sample_id"])
                self.assertNotEqual(correction["old_value"], correction["new_value"])
        self.assertEqual(set(counts), required)
        self.assertEqual(counts["origin"] + counts["time"], 55)
        self.assertEqual(counts["budget"] + counts["cuisine"], 33)
        self.assertEqual(counts["participation"] + counts["availability"], 22)

    def test_missing_conflict_category_contains_both_scenario_types(self) -> None:
        samples = [sample for sample in self.samples if sample["category"] == "L_missing_conflict"]
        missing = [sample for sample in samples if sample["gold"]["missing_required_fields"]]

        def has_hard_conflict(sample: dict) -> bool:
            containers = (sample["gold"], sample["hidden_space"])
            if any(container.get("hard_conflicts") for container in containers):
                return True
            acts = sample["generation_trace"]["conversation_acts"]
            return any("conflict" in act.lower() for act in acts)

        conflicts = [sample for sample in samples if has_hard_conflict(sample)]
        self.assertTrue(missing, "L must contain missing-information scenarios")
        self.assertTrue(conflicts, "L must contain explicit hard-conflict scenarios")
        for sample in samples:
            self.assertEqual(sample["gold"]["expected_action"], "ASK_CLARIFICATION")
            self.assertTrue(sample["gold"]["missing_required_fields"] or has_hard_conflict(sample))
            if has_hard_conflict(sample):
                self.assertFalse(sample["gold"]["missing_required_fields"])
                self.assertEqual(sample["gold"]["hard_conflicts"], sample["hidden_space"]["hard_conflicts"])

    def test_nonempty_participant_constraints_are_supported_by_dialogue_evidence(self) -> None:
        act_names_by_field = {
            "participation": {"accept", "tentative", "decline"},
            "origin": {"state_origin", "correct_origin"},
            "availability": {"state_availability", "correct_availability"},
            "commute_constraints": {"state_commute_constraint", "correct_commute_constraint"},
            "budget": {"propose_budget", "correct_budget", "propose_time_and_budget"},
            "food_constraints": {"exclude_cuisine"},
            "preferences": {"prefer_cuisine"},
        }
        violations = []
        for sample in self.samples:
            message_ids = {message["message_id"] for message in sample["messages"]}
            acts = sample["generation_trace"]["conversation_acts"]
            for participant in sample["hidden_space"]["participants"]:
                participant_id = participant["participant_id"]
                evidence = participant.get("evidence", [])
                for item in evidence:
                    self.assertIn(item["message_id"], message_ids)
                    message = next(message for message in sample["messages"] if message["message_id"] == item["message_id"])
                    self.assertEqual(item["timestamp"], message["timestamp"])
                evidenced_fields = {
                    parts[2]
                    for item in evidence
                    if len(parts := item["field"].split(".")) >= 3 and parts[0] == "participants"
                }
                for field in act_names_by_field:
                    value = participant.get(field)
                    if self._is_empty(value):
                        continue
                    if field not in evidenced_fields:
                        violations.append(f"{sample['sample_id']}/{participant_id}/{field}")
        if violations:
            self.fail(
                "populated participant constraints lack recoverable dialogue evidence:\n"
                + "\n".join(violations[:20])
            )

    def test_every_synthetic_place_resolves_offline_to_a_station(self) -> None:
        for sample in self.samples:
            for participant in sample["hidden_space"]["participants"]:
                origin = participant["origin"]
                if not origin or origin.get("location_type") != "synthetic_place":
                    continue
                with self.subTest(sample=sample["sample_id"], participant=participant["participant_id"]):
                    self.assertEqual(origin["resolution_source"], "offline_geocode_fixture")
                    self.assertTrue(origin.get("coordinates"))
                    station = origin.get("canonical_station")
                    self.assertTrue(station and station.get("station_id") and station.get("name"))

    def test_active_evidence_age_distribution_matches_rules(self) -> None:
        bins = Counter()
        total = 0
        for sample in self.samples:
            reference = datetime.fromisoformat(sample["reference_time"])
            superseded_ids = {
                item["old_message_id"] for item in sample["gold"]["superseded_evidence"]
            }
            stale_ids = {item["message_id"] for item in sample["gold"]["stale_evidence"]}
            seen: set[tuple[str, str]] = set()
            for participant in sample["hidden_space"]["participants"]:
                for evidence in participant.get("evidence", []):
                    message_id = evidence["message_id"]
                    if message_id in superseded_ids or message_id in stale_ids:
                        continue
                    key = (sample["sample_id"], message_id)
                    if key in seen:
                        continue
                    seen.add(key)
                    age_hours = (reference - datetime.fromisoformat(evidence["timestamp"])).total_seconds() / 3600
                    self.assertGreaterEqual(age_hours, 0)
                    self.assertLessEqual(age_hours, 168)
                    bucket = 0 if age_hours <= 6 else 1 if age_hours <= 24 else 2 if age_hours <= 48 else 3 if age_hours <= 96 else 4
                    bins[bucket] += 1
                    total += 1
        self.assertGreater(total, 0)
        expected = (0.30, 0.30, 0.25, 0.10, 0.05)
        for bucket, target in enumerate(expected):
            self.assertAlmostEqual(bins[bucket] / total, target, delta=0.04, msg=f"evidence age bucket {bucket}")

    def test_semantic_act_templates_do_not_leak_across_splits(self) -> None:
        signatures: dict[str, set[tuple[str, ...]]] = {split: set() for split in SPLIT_COUNTS}
        for sample in self.samples:
            signature = tuple(
                re.sub(r"_(?:dev|validation|test)$", "", re.sub(r"\(.*\)$", "", act))
                for act in sample["generation_trace"]["conversation_acts"]
                if act not in {"insert_noise", "insert_meme"}
            )
            signatures[sample["split"]].add(signature)
        splits = list(SPLIT_COUNTS)
        for index, left in enumerate(splits):
            for right in splits[index + 1:]:
                leaked = signatures[left] & signatures[right]
                if leaked:
                    self.fail(f"semantic act template leakage: {left}/{right}; {len(leaked)} shared signatures")

    def test_session_timestamps_reference_state_changing_messages(self) -> None:
        for sample in self.samples:
            roles = sample["gold"]["message_roles"]
            timestamps = {
                message["timestamp"]: roles[message["message_id"]]
                for message in sample["messages"]
            }
            session = sample["hidden_space"]["meal_session"]
            self.assertIn(timestamps[session["created_at"]], {"relevant", "mixed", "contextual"})
            self.assertIn(timestamps[session["last_updated_at"]], {"relevant", "mixed", "contextual"})

    def test_false_positive_does_not_state_the_ignore_instruction(self) -> None:
        forbidden = re.compile(r"不用规划|不要规划|无需规划|别规划")
        violations = []
        for sample in self.samples:
            if sample["category"] != "K_false_positive":
                continue
            text = "\n".join(message["content"] for message in sample["messages"])
            if forbidden.search(text):
                violations.append(sample["sample_id"])
        if violations:
            self.fail("false positives reveal IGNORE directly: " + ", ".join(violations))


if __name__ == "__main__":
    unittest.main()
