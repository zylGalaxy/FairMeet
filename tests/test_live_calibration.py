from __future__ import annotations

import unittest
from pathlib import Path
from urllib.parse import urlparse

from fairmeet.amap import AmapConfig, AmapGeocoder, AmapPOI, AmapTransit, AmapUsageMeter
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.evaluation.live_calibration import run_live_calibration, select_calibration_cases
from fairmeet.evaluation.sim_adapter import load_sim_split


ROOT = Path(__file__).resolve().parents[1]


class LiveCalibrationTests(unittest.TestCase):
    def test_selection_is_plan_only_three_people_and_category_diverse(self) -> None:
        cases = select_calibration_cases(
            load_sim_split(ROOT / "data/sim/fairmeet-sim-1k-v0", "test"), count=10
        )
        self.assertEqual(len(cases), 10)
        self.assertTrue(all(case.gold.expected_action == "PLAN" for case in cases))
        self.assertTrue(all(len(case.hidden_space["participants"]) == 3 for case in cases))
        self.assertGreaterEqual(len({case.metadata.category for case in cases}), 8)

    def test_full_calibration_boundary_with_fake_amap(self) -> None:
        def requester(url: str, timeout: float) -> dict[str, object]:
            path = urlparse(url).path
            if path.endswith("transit/integrated"):
                return {
                    "status": "1",
                    "route": {"transits": [{
                        "duration": "1800", "walking_distance": "180",
                        "segments": [{"bus": {"buslines": [{"type": "地铁", "name": "地铁测试线"}]}}],
                    }]},
                }
            if path.endswith("place/around"):
                return {
                    "status": "1",
                    "pois": [{
                        "id": "fixture", "name": "Fixture Restaurant",
                        "location": "121.47,31.23", "type": "餐饮服务;中餐厅",
                        "typecode": "050100", "distance": "100",
                        "biz_ext": {"cost": "80", "rating": "4.5"},
                    }],
                }
            raise AssertionError(path)

        meter = AmapUsageMeter(requester=requester)
        config = AmapConfig("test")
        geocoder = AmapGeocoder(config, requester=meter)
        transit = AmapTransit(config, geocoder=geocoder, requester=meter)
        cases = select_calibration_cases(
            load_sim_split(ROOT / "data/sim/fairmeet-sim-1k-v0", "test"), count=1
        )
        report = run_live_calibration(
            cases,
            cache=MetroL1Cache.from_file(ROOT / "data/l1/metro/metro_snapshot.json"),
            transit=transit,
            poi_provider=AmapPOI(config, requester=meter),
            usage=meter,
            top_k=2,
        )
        self.assertEqual(report["metrics"]["completed_samples"], 1)
        self.assertEqual(report["metrics"]["route_matrix_lookups"], 6)
        self.assertEqual(report["metrics"]["local_proximity_routes"], 1)
        self.assertEqual(report["amap_usage"]["total_calls"], 6)
        self.assertEqual(len(report["samples"][0]["restaurants"]), 1)


if __name__ == "__main__":
    unittest.main()
