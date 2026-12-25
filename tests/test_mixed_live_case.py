from __future__ import annotations

import json
import unittest
from pathlib import Path
from urllib.parse import urlparse

from fairmeet.amap import (
    AmapConfig,
    AmapDriving,
    AmapGeocoder,
    AmapPOI,
    AmapTransit,
    AmapUsageMeter,
)
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.evaluation.mixed_live_case import run_mixed_live_case
from fairmeet.models import AreaProfile, Weather
from fairmeet.planner import MixedAreaAnchor
from fairmeet.providers import GeoPoint
from fairmeet.qq import QQAdapter
from fairmeet.routing.mixed import MixedModeRouter


ROOT = Path(__file__).resolve().parents[1]


def _payload() -> dict:
    return {
        "group_id": "mixed-fixture",
        "messages": [
            {
                "message_id": "m1",
                "sender": "metro-a",
                "text": "我在A出发，最多75分钟",
                "sent_at": "2026-08-23T10:00:00+08:00",
            },
            {
                "message_id": "m2",
                "sender": "metro-b",
                "text": "我在B出发，最多75分钟",
                "sent_at": "2026-08-23T10:00:10+08:00",
            },
            {
                "message_id": "m3",
                "sender": "taxi-c",
                "text": "我在PublicPark出发，我会打车过去，最多90分钟",
                "sent_at": "2026-08-23T10:00:20+08:00",
            },
            {
                "message_id": "m4",
                "sender": "metro-a",
                "text": "2026-08-25 18:30，预算150，想吃中餐",
                "sent_at": "2026-08-23T10:01:00+08:00",
            },
            {
                "message_id": "m5",
                "sender": "metro-b",
                "text": "@FairMeet 帮我们规划",
                "sent_at": "2026-08-23T10:02:00+08:00",
            },
        ],
    }


class MixedLiveCaseTests(unittest.TestCase):
    @staticmethod
    def _requester(url: str, timeout: float) -> dict[str, object]:
        del timeout
        path = urlparse(url).path
        if path.endswith("geocode/geo"):
            return {"status": "1", "geocodes": [{"location": "121.50,31.30"}]}
        if path.endswith("transit/integrated"):
            return {
                "status": "1",
                "route": {
                    "transits": [
                        {
                            "duration": "1200",
                            "distance": "8000",
                            "walking_distance": "400",
                            "segments": [
                                {
                                    "bus": {
                                        "buslines": [
                                            {"type": "地铁", "name": "地铁测试线"}
                                        ]
                                    }
                                }
                            ],
                        }
                    ]
                },
            }
        if path.endswith("direction/driving"):
            return {
                "status": "1",
                "route": {"paths": [{"duration": "1500", "distance": "6000"}]},
            }
        if path.endswith("place/around"):
            return {
                "status": "1",
                "pois": [
                    {
                        "id": "fixture-id",
                        "name": "Fixture Restaurant",
                        "location": "121.41,31.20",
                        "type": "餐饮服务;中餐厅",
                        "typecode": "050100",
                        "address": "fixture address",
                        "tel": "000-0000",
                        "distance": "200",
                        "biz_ext": {"cost": "80", "rating": "4.6"},
                    }
                ],
            }
        raise AssertionError(path)

    def test_full_sanitized_mixed_chain_and_secret_free_report(self) -> None:
        cache = MetroL1Cache.from_file(ROOT / "tests/fixtures/metro_small.json")
        usage = AmapUsageMeter(requester=self._requester)
        config = AmapConfig("secret-test-key")
        geocoder = AmapGeocoder(config, requester=usage)
        router = MixedModeRouter(
            AmapTransit(config, geocoder=geocoder, requester=usage),
            AmapDriving(config, requester=usage),
        )
        areas = (
            MixedAreaAnchor(
                AreaProfile("AreaOne", "test", "B", 30, 200, 0.8, 0.8, 100),
                "B",
                GeoPoint(31.20, 121.41),
            ),
            MixedAreaAnchor(
                AreaProfile("AreaTwo", "test", "D", 30, 200, 0.8, 0.8, 100),
                "D",
                GeoPoint(31.20, 121.43),
            ),
        )
        report = run_mixed_live_case(
            QQAdapter.from_payload(_payload()),
            cache=cache,
            geocoder=geocoder,
            router=router,
            poi_provider=AmapPOI(config, requester=usage),
            usage=usage,
            areas=areas,
            weather=Weather("fixture clear", 26),
            top_k=2,
        )

        self.assertEqual(report["status"], "completed")
        self.assertFalse(report["scope"]["automatic_qq_send"])
        self.assertTrue(report["route_matrix"]["mode_integrity"])
        taxi = next(item for item in report["participants"] if item["participant_id"] == "taxi-c")
        self.assertEqual(taxi["travel"]["primary_mode"], "taxi")
        taxi_origin = next(
            item for item in report["origin_resolution"] if item["participant_id"] == "taxi-c"
        )
        self.assertFalse(taxi_origin["metro_access"]["usable"])
        self.assertEqual(report["restaurants"][0]["recommendations"][0]["name"], "Fixture Restaurant")
        calls = report["amap_usage"]["by_endpoint"]
        self.assertEqual(calls["/v3/geocode/geo"]["calls"], 1)
        self.assertEqual(calls["/v3/direction/driving"]["calls"], 2)
        self.assertEqual(calls["/v3/place/around"]["calls"], 1)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("secret-test-key", serialized)
        self.assertNotIn("fixture address", serialized)
        self.assertNotIn("000-0000", serialized)
        self.assertNotIn("fixture-id", serialized)
        self.assertNotIn("longitude", serialized)
        self.assertNotIn("latitude", serialized)


if __name__ == "__main__":
    unittest.main()
