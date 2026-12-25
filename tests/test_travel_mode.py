from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from fairmeet.amap import (
    AmapConfig,
    AmapDriving,
    AmapGeocoder,
    AmapTransit,
    ShanghaiTaxiFarePolicy,
)
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.extraction import FixtureChatExtractor
from fairmeet.models import (
    AreaCandidate,
    AreaProfile,
    Participant,
    PlanningRequest,
    ResolvedOrigin,
    RouteEstimate,
    TravelPreference,
    Weather,
)
from fairmeet.planner import MixedAreaAnchor, rank_mixed_with_l1
from fairmeet.providers import GeoPoint, ProviderResponse
from fairmeet.qq import QQContext, QQMessage
from fairmeet.ranker import rank_areas
from fairmeet.routing.metro_graph import MetroGraph
from fairmeet.routing.mixed import MixedModeRouter
from fairmeet.shadow import QQShadowRuntime


ROOT = Path(__file__).resolve().parents[1]
MEETING = datetime.fromisoformat("2026-08-24T18:30:00+08:00")


def _context(lines: list[tuple[str, str]]) -> QQContext:
    messages = tuple(
        QQMessage(
            str(index),
            sender,
            text,
            datetime.fromisoformat(f"2026-08-21T10:{index:02d}:00+08:00"),
        )
        for index, (sender, text) in enumerate(lines, 1)
    )
    return QQContext("taxi-test", messages)


class TravelModeExtractionTests(unittest.TestCase):
    def test_taxi_requires_explicit_first_person_intent(self) -> None:
        context = _context([
            ("alice", "我在张江高科出发，我会打车过去"),
            ("bob", "我在人民广场出发，打车太贵了"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        modes = {item.name: (item.primary_mode, item.mode_policy) for item in result.participants}
        self.assertEqual(modes["alice"], ("taxi", "fixed"))
        self.assertEqual(modes["bob"], ("metro", "default"))
        self.assertEqual(modes["carol"], ("metro", "default"))

    def test_latest_explicit_mode_correction_wins(self) -> None:
        context = _context([
            ("alice", "我在张江高科出发，我会打车过去"),
            ("alice", "我还是坐地铁过去"),
            ("bob", "我在人民广场出发"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        alice = next(item for item in result.participants if item.name == "alice")
        self.assertEqual((alice.primary_mode, alice.mode_policy), ("metro", "fixed"))
        self.assertEqual(alice.travel_evidence_message_ids, ("1", "2"))

    def test_unrelated_ride_before_dining_context_is_not_reused(self) -> None:
        context = _context([
            ("alice", "我会打车过去看电影"),
            ("alice", "我在张江高科出发"),
            ("bob", "我在人民广场出发"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        alice = next(item for item in result.participants if item.name == "alice")
        self.assertEqual((alice.primary_mode, alice.mode_policy), ("metro", "default"))
        self.assertEqual(alice.travel_evidence_message_ids, ())

    def test_question_and_third_party_mention_do_not_change_speaker_mode(self) -> None:
        context = _context([
            ("alice", "我在张江高科出发，我朋友会打车过去"),
            ("bob", "我在人民广场出发，我会打车过去吗？"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        self.assertTrue(all(item.primary_mode == "metro" for item in result.participants))

    def test_other_trip_inside_meal_window_does_not_set_meal_transport(self) -> None:
        context = _context([
            ("alice", "今晚聚餐，我在张江高科出发"),
            ("alice", "散场后我会打车过去看电影"),
            ("bob", "我在人民广场出发"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        alice = next(item for item in result.participants if item.name == "alice")
        self.assertEqual((alice.primary_mode, alice.mode_policy), ("metro", "default"))

    def test_negated_metro_with_taxi_commitment_resolves_to_taxi(self) -> None:
        context = _context([
            ("alice", "我在张江高科出发，我不坐地铁，我会打车过去"),
            ("bob", "我在人民广场出发"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        alice = next(item for item in result.participants if item.name == "alice")
        self.assertEqual((alice.primary_mode, alice.mode_policy), ("taxi", "fixed"))

    def test_conditional_taxi_is_a_fallback_not_a_fixed_switch(self) -> None:
        context = _context([
            ("alice", "我在张江高科出发，如果下雨我就打车过去"),
            ("bob", "我在人民广场出发"),
            ("carol", "我在徐家汇出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result = FixtureChatExtractor().extract(context.to_conversation_context())
        alice = next(item for item in result.participants if item.name == "alice")
        self.assertEqual(
            (alice.primary_mode, alice.fallback_mode, alice.mode_policy),
            ("metro", "taxi", "conditional"),
        )


class TaxiRouteTests(unittest.TestCase):
    def test_official_fare_policy_is_upper_bound_and_time_aware(self) -> None:
        policy = ShanghaiTaxiFarePolicy()
        peak = datetime.fromisoformat("2026-08-24T18:30:00+08:00")
        night = datetime.fromisoformat("2026-08-24T23:30:00+08:00")
        self.assertEqual(policy.estimate(3_000, peak), 16.8)
        self.assertEqual(policy.estimate(10_000, peak), 36.65)
        self.assertEqual(policy.estimate(3_000, night), 20.8)

    def test_amap_driving_normalizes_taxi_route_and_cost(self) -> None:
        calls: list[str] = []

        def requester(url: str, timeout: float) -> dict[str, object]:
            calls.append(urlparse(url).path)
            return {
                "status": "1",
                "route": {"paths": [{"duration": "1800", "distance": "10000"}]},
            }

        result = AmapDriving(AmapConfig("test"), requester=requester).route_matrix_points(
            {"alice": GeoPoint(31.20, 121.40)},
            {"area": GeoPoint(31.23, 121.47)},
            departure_at=MEETING,
        )
        route = result.data[("alice", "area")]
        self.assertEqual(calls, ["/v3/direction/driving"])
        self.assertEqual(route.mode, "taxi")
        self.assertEqual(route.travel_minutes, 30)
        self.assertEqual(route.distance_meters, 10_000)
        self.assertEqual(route.estimated_cost_yuan, 36.65)

    def test_total_metro_walking_is_not_invented_as_outdoor_exposure(self) -> None:
        participants = tuple(Participant(name, name) for name in ("a", "b", "c"))
        request = PlanningRequest(
            participants,
            MEETING,
            150,
            Weather("clear", 26),
        )
        profile = AreaProfile("Area", "test", "B", 30, 200, 0.8, 0.8, 120)
        routes = {
            item.name: RouteEstimate(
                30, 1, None, walking_distance_meters=1_400
            )
            for item in participants
        }
        result = rank_areas((AreaCandidate(profile, routes),), request)
        self.assertEqual(len(result.ranked), 1)
        self.assertEqual(result.ranked[0].max_outdoor_walk_meters, 120)
        self.assertEqual(result.ranked[0].max_total_walk_meters, 1_520)
        self.assertEqual(
            [item.participant_id for item in result.ranked[0].participant_routes],
            ["a", "b", "c"],
        )
        self.assertTrue(
            all(item.distance_meters is None for item in result.ranked[0].participant_routes)
        )

    def test_unstated_taxi_caps_do_not_exclude_long_trip(self):
        from dataclasses import replace
        taxi = Participant("taxi", "A", travel=TravelPreference("taxi"))
        request = PlanningRequest((taxi, Participant("other", "B")), MEETING, 150, None)
        area = AreaCandidate(AreaProfile("A", "test", "B", 30, 200, 0.8, 0.8, 100), {
            "taxi": RouteEstimate(90, 0, 0, mode="taxi", distance_meters=45000, estimated_cost_yuan=140),
            "other": RouteEstimate(30, 0, 0)})
        self.assertTrue(rank_areas((area,), request).ranked)
        for cap in ({"max_taxi_cost_yuan": 120}, {"max_taxi_distance_km": 40}):
            constrained = replace(taxi, travel=TravelPreference("taxi", **cap))
            limited = replace(request, participants=(constrained, request.participants[1]))
            self.assertFalse(rank_areas((area,), limited).ranked)

    def test_taxi_mode_and_cost_limit_are_hard_constraints(self) -> None:
        taxi = Participant(
            "taxi",
            "园区",
            travel=TravelPreference("taxi", mode_policy="fixed", max_taxi_cost_yuan=80),
        )
        others = (Participant("b", "B"), Participant("c", "C"))
        request = PlanningRequest((taxi, *others), MEETING, 150, Weather("clear", 26))
        profile = AreaProfile("Area", "test", "B", 30, 200, 0.8, 0.8, 100)
        routes = {
            "taxi": RouteEstimate(
                25, 0, 0, mode="taxi", distance_meters=10_000, estimated_cost_yuan=95
            ),
            "b": RouteEstimate(20, 0, 50),
            "c": RouteEstimate(30, 1, 50),
        }
        result = rank_areas((AreaCandidate(profile, routes),), request)
        self.assertFalse(result.ranked)
        self.assertTrue(
            any("taxi cost 95 exceeds 80 yuan" in reason for reason in result.rejected[0].reasons)
        )


class MixedPlannerTests(unittest.TestCase):
    @staticmethod
    def _requester(url: str, timeout: float) -> dict[str, object]:
        path = urlparse(url).path
        if path.endswith("transit/integrated"):
            return {
                "status": "1",
                "route": {"transits": [{
                    "duration": "1200",
                    "walking_distance": "900",
                    "segments": [{"bus": {"buslines": [{"type": "地铁", "name": "地铁测试线"}]}}],
                }]},
            }
        if path.endswith("direction/driving"):
            return {
                "status": "1",
                "route": {"paths": [{"duration": "1500", "distance": "8000"}]},
            }
        raise AssertionError(path)

    def test_taxi_participant_stays_in_mixed_fairness_matrix_without_station(self) -> None:
        cache = MetroL1Cache.from_file(ROOT / "tests/fixtures/metro_small.json")
        graph = MetroGraph.from_cache(cache)
        config = AmapConfig("test")
        geocoder = AmapGeocoder(config, requester=self._requester)
        router = MixedModeRouter(
            AmapTransit(config, geocoder=geocoder, requester=self._requester),
            AmapDriving(config, requester=self._requester),
        )
        participants = (
            Participant("metro-a", "A"),
            Participant("metro-b", "B"),
            Participant(
                "taxi-c",
                "测试园区",
                resolved_origin=ResolvedOrigin("测试园区", 31.21, 121.42),
                travel=TravelPreference("taxi", mode_policy="fixed"),
            ),
        )
        request = PlanningRequest(participants, MEETING, 150, Weather("clear", 26))
        areas = (
            MixedAreaAnchor(
                AreaProfile("Near", "test", "B", 30, 200, 0.8, 0.8, 100),
                "B",
                GeoPoint(31.2, 121.41),
            ),
            MixedAreaAnchor(
                AreaProfile("Far", "test", "D", 30, 200, 0.8, 0.8, 100),
                "D",
                GeoPoint(31.2, 121.44),
            ),
        )
        result = rank_mixed_with_l1(
            request,
            graph,
            cache,
            {"metro-a": "A", "metro-b": "B"},
            {
                "metro-a": GeoPoint(31.2, 121.40),
                "metro-b": GeoPoint(31.2, 121.41),
            },
            areas,
            router,
            top_k=2,
        )
        self.assertEqual(len(result.ranked), 2)
        self.assertTrue(all(item.taxi_rider_count == 1 for item in result.ranked))
        self.assertTrue(all(item.max_taxi_cost_yuan > 0 for item in result.ranked))

    def test_qq_shadow_does_not_substitute_metro_for_explicit_taxi(self) -> None:
        cache = MetroL1Cache.from_file(ROOT / "examples/qq_demo_metro.json")
        runtime = QQShadowRuntime(cache, FixtureChatExtractor(), ())
        context = _context([
            ("alice", "我在虹桥火车站出发，我会打车过去"),
            ("bob", "我在张江高科出发"),
            ("carol", "我在五角场出发"),
            ("alice", "2026-08-24 18:30，预算150"),
            ("carol", "@FairMeet 帮我们规划"),
        ])
        result, constraints = runtime.process(context, Weather("clear", 26), run_id="taxi")
        self.assertEqual(result.status, "needs_live_routing")
        self.assertIn("明确选择打车", result.draft_reply or "")
        self.assertEqual(constraints.participants[0].primary_mode, "taxi")

    def test_conditional_fallback_is_explicit_and_default_metro_stays_metro(self) -> None:
        class MetroUnavailable:
            def route_matrix_points(self, origins, destinations):
                return ProviderResponse(
                    "success",
                    {
                        (origin, destination): RouteEstimate(
                            0, 0, None, available=False, source="fixture"
                        )
                        for origin in origins
                        for destination in destinations
                    },
                    "fixture-metro",
                    datetime.now(timezone.utc),
                )

        class TaxiFallback:
            calls = 0

            def route_matrix_points(self, origins, destinations, *, departure_at):
                self.calls += 1
                return ProviderResponse(
                    "success",
                    {
                        (origin, destination): RouteEstimate(
                            20,
                            0,
                            0,
                            source="fixture",
                            mode="taxi",
                            distance_meters=5_000,
                            estimated_cost_yuan=25,
                        )
                        for origin in origins
                        for destination in destinations
                    },
                    "fixture-taxi",
                    datetime.now(timezone.utc),
                )

        taxi = TaxiFallback()
        router = MixedModeRouter(MetroUnavailable(), taxi)
        participants = (
            Participant(
                "conditional",
                "A",
                travel=TravelPreference("metro", "taxi", "conditional"),
            ),
            Participant("default", "B"),
        )
        result = router.route_matrix(
            participants,
            {
                "conditional": GeoPoint(31.2, 121.4),
                "default": GeoPoint(31.21, 121.41),
            },
            {"area": GeoPoint(31.23, 121.47)},
            departure_at=MEETING,
        )
        self.assertEqual(result.data[("conditional", "area")].mode, "taxi")
        self.assertFalse(result.data[("default", "area")].available)
        self.assertEqual(taxi.calls, 1)


if __name__ == "__main__":
    unittest.main()
