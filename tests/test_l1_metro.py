from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.models import AreaProfile, Participant, PlanningRequest, Weather
from fairmeet.planner import rank_with_l1
from fairmeet.routing.metro_graph import MetroGraph
from fairmeet.routing.shortlist import AreaAnchor, shortlist_areas


class L1MetroTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = Path(__file__).parent / "fixtures" / "metro_small.json"
        cls.cache = MetroL1Cache(json.loads(path.read_text(encoding="utf-8")))
        cls.graph = MetroGraph.from_cache(cls.cache)

    def test_resolve_and_nearest_station(self) -> None:
        self.assertEqual(self.cache.resolve_station("B").station_id, "b")
        station, distance = self.cache.nearest_station(lon=121.401, lat=31.2)
        self.assertEqual(station.station_id, "a")
        self.assertLess(distance, 0.2)

    def test_explicit_station_suffixes_resolve_without_guessing_roads(self) -> None:
        cache = MetroL1Cache.from_file(Path(__file__).parents[1] / "data/l1/metro/metro_snapshot.json")
        for base in ("民雷路", "永德路", "虹口足球场"):
            for suffix in ("站", "地铁站"):
                self.assertEqual(cache.resolve_station(base + suffix), cache.resolve_station(base))
        for place in ("民雷路附近", "交大闵行校区", "不存在地铁站"):
            with self.assertRaises(KeyError):
                cache.resolve_station(place)
        # An exact registered name ending in 站 must not be stripped first.
        station = next(s for s in cache.stations if s.name.endswith("站"))
        self.assertEqual(cache.resolve_station(station.name), station)

    def test_dijkstra_includes_transfer_penalty(self) -> None:
        route = self.graph.shortest_path("A", "D")
        self.assertEqual(route.transfers, 1)
        self.assertEqual(route.estimated_minutes, 22)

    def test_shortlist_orders_by_worst_then_average(self) -> None:
        result = shortlist_areas(self.graph, self.cache, ("A", "B"), (AreaAnchor("near", "Near", ("B",)), AreaAnchor("far", "Far", ("D",))), top_k=2)
        self.assertEqual([item.area_id for item in result], ["near", "far"])

    def test_freshness(self) -> None:
        now = datetime(2026, 8, 20, tzinfo=timezone.utc)
        self.assertTrue(self.cache.is_fresh(max_age_days=2, now=now))

    def test_rank_with_l1_feeds_existing_ranker(self) -> None:
        request = PlanningRequest(
            participants=(
                Participant("alice", "office"),
                Participant("bob", "office"),
                Participant("carol", "office"),
            ),
            meeting_at=datetime(2026, 8, 22, 18, 30, tzinfo=timezone.utc),
            budget_per_person=100,
            weather=Weather("clear", 26),
        )
        areas = (
            AreaProfile("Near", "test", "B", 30, 200, 0.8, 0.8, 100),
            AreaProfile("Far", "test", "D", 30, 200, 0.8, 0.8, 100),
        )
        result = rank_with_l1(
            request,
            self.graph,
            self.cache,
            {"alice": "A", "bob": "A", "carol": "B"},
            areas,
            top_k=2,
        )
        self.assertEqual([item.area for item in result.ranked], ["Near", "Far"])
        self.assertTrue(all(item.breakdown["base"] == 100.0 for item in result.ranked))

    def test_production_catalog_anchors_resolve_and_two_person_case_shortlists(self) -> None:
        snapshot = Path(__file__).parents[1] / "data" / "l1" / "metro" / "metro_snapshot.json"
        cache = MetroL1Cache.from_file(snapshot)
        graph = MetroGraph.from_cache(cache)
        for area in SEED_AREAS:
            with self.subTest(area=area.name):
                cache.resolve_station(area.nearest_station)
        request = PlanningRequest(
            participants=(
                Participant("a", "徐家汇"),
                Participant("b", "张江高科"),
            ),
            meeting_at=datetime.fromisoformat("2026-08-28T18:30:00+08:00"),
            budget_per_person=120,
            weather=Weather("clear", 28),
        )

        result = rank_with_l1(
            request,
            graph,
            cache,
            {"a": "徐家汇", "b": "张江高科"},
            SEED_AREAS,
        )

        self.assertTrue(result.ranked)


if __name__ == "__main__":
    unittest.main()
