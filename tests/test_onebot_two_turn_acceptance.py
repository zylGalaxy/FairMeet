from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.coordinator import (
    PlanningCoordinator,
    PlanningStateError,
    RankedAreaSelection,
)
from fairmeet.models import (
    AreaProfile,
    MetroAccess,
    Participant,
    PlanningRequest,
    ResolvedOrigin,
    RouteEstimate,
    TravelPreference,
    Weather,
)
from fairmeet.planner import MixedAreaAnchor
from fairmeet.providers import GeoPoint, POI, ProviderResponse
from fairmeet.routing.mixed import MixedModeRouter


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)
MEETING = datetime(2026, 9, 12, 18, 30, tzinfo=timezone(timedelta(hours=8)))


class FakeMetro:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []

    def route_matrix_points(self, origins, destinations):
        self.calls.append((tuple(origins), tuple(destinations)))
        minutes = {"AreaOne": 12, "AreaTwo": 31}
        return ProviderResponse(
            "success",
            {
                (origin, area): RouteEstimate(
                    minutes[area], 0, 80, source="fake-metro", mode="metro"
                )
                for origin in origins
                for area in destinations
            },
            "fake-metro",
            NOW,
        )


class FakeTaxi:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], datetime]] = []

    def route_matrix_points(self, origins, destinations, *, departure_at):
        self.calls.append((tuple(origins), tuple(destinations), departure_at))
        minutes = {"AreaOne": 42, "AreaTwo": 18}
        distance = {"AreaOne": 9_000, "AreaTwo": 4_000}
        return ProviderResponse(
            "success",
            {
                (origin, area): RouteEstimate(
                    minutes[area],
                    0,
                    0,
                    source="fake-taxi",
                    mode="taxi",
                    distance_meters=distance[area],
                    estimated_cost_yuan=32 if area == "AreaOne" else 20,
                    cost_source="fake-fare-policy",
                )
                for origin in origins
                for area in destinations
            },
            "fake-taxi",
            NOW,
        )


class FakePOI:
    def __init__(self, *, status: str = "success") -> None:
        self.status = status
        self.calls: list[tuple[str, GeoPoint, str, int]] = []

    def search_around(self, area, location, query="restaurant", *, radius_meters=1500):
        self.calls.append((area, location, query, radius_meters))
        if self.status != "success":
            return ProviderResponse(
                self.status,
                None,
                "fake-poi",
                NOW,
                error="fixture unavailable",
            )
        return ProviderResponse(
            "success",
            (
                POI(
                    f"{area}餐厅",
                    area,
                    location.latitude,
                    location.longitude,
                    ("中餐",),
                    88,
                    rating=4.6,
                    distance_meters=200,
                ),
            ),
            "fake-poi",
            NOW,
        )


def request() -> PlanningRequest:
    metro_origin = ResolvedOrigin(
        "A站",
        31.20,
        121.40,
        MetroAccess("A", "fixture", 0, True),
    )
    taxi_origin = ResolvedOrigin(
        "园区",
        31.21,
        121.45,
        MetroAccess("D", "outside_walk_threshold", 2_000, False),
    )
    return PlanningRequest(
        (
            Participant("metro-user", "A站", resolved_origin=metro_origin),
            Participant(
                "taxi-user",
                "园区",
                resolved_origin=taxi_origin,
                travel=TravelPreference("taxi", mode_policy="fixed"),
            ),
        ),
        MEETING,
        150,
        Weather("clear", 25),
        preferred_cuisines=("中餐",),
    )


def areas() -> tuple[MixedAreaAnchor, ...]:
    return (
        MixedAreaAnchor(
            AreaProfile("AreaOne", "fixture", "B", 30, 180, 0.8, 0.7, 100),
            "B",
            GeoPoint(31.20, 121.41),
        ),
        MixedAreaAnchor(
            AreaProfile("AreaTwo", "fixture", "D", 30, 180, 0.8, 0.7, 100),
            "D",
            GeoPoint(31.20, 121.43),
        ),
    )


class TwoTurnOneBotAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = MetroL1Cache.from_file(ROOT / "tests/fixtures/metro_small.json")
        self.metro = FakeMetro()
        self.taxi = FakeTaxi()
        self.poi = FakePOI()
        ids = iter(("ranking-1", "draft-1", "ranking-2", "draft-2"))
        self.coordinator = PlanningCoordinator(
            self.cache,
            MixedModeRouter(self.metro, self.taxi),
            self.poi,
            areas(),
            top_k=2,
            ranking_ttl=timedelta(hours=1),
            clock=lambda: NOW,
            id_factory=lambda: next(ids),
        )
        self.request = request()
        self.points = {
            participant.name: GeoPoint(
                participant.resolved_origin.latitude,
                participant.resolved_origin.longitude,
            )
            for participant in self.request.participants
        }

    def first_turn(self):
        return self.coordinator.generate_ranking(
            group_id="group-a",
            planning_context_id="context-1",
            request=self.request,
            participant_stations={"metro-user": "A"},
            participant_points=self.points,
        )

    @staticmethod
    def second_area(ranking, *, approved=True):
        return RankedAreaSelection(
            "context-1",
            ranking.ranking_id,
            ranking.ranking_version,
            2,
            "inbound-selection-2",
            approved,
        )

    def test_two_turn_mixed_plan_requires_ack_then_generates_and_acks_restaurant_draft(self):
        ranking = self.first_turn()

        self.assertTrue(ranking.generated)
        self.assertFalse(ranking.acknowledged)
        self.assertEqual(len(ranking.ranked), 2)
        self.assertEqual(
            {route.mode for area in ranking.ranked for route in area.participant_routes},
            {"metro", "taxi"},
        )
        self.assertEqual(len(self.metro.calls), 1)
        self.assertEqual(len(self.taxi.calls), 1)
        self.assertEqual(self.taxi.calls[0][2], MEETING)

        ranking = self.coordinator.acknowledge_ranking(
            group_id="group-a",
            ranking_id=ranking.ranking_id,
            ranking_version=ranking.ranking_version,
            delivered_message_id="onebot-area-ack-9001",
        )
        draft = self.coordinator.approve_area_and_generate_restaurants(
            group_id="group-a",
            request=self.request,
            selection=self.second_area(ranking),
        )

        self.assertEqual(draft.selected_area, ranking.ranked[1].area)
        self.assertTrue(draft.generated)
        self.assertFalse(draft.acknowledged)
        self.assertEqual([call[0] for call in self.poi.calls], [draft.selected_area])
        self.assertIn(f"{draft.selected_area}餐厅", draft.draft_text)
        delivered = self.coordinator.acknowledge_restaurant_draft(
            group_id="group-a",
            draft_id=draft.draft_id,
            delivered_message_id="onebot-restaurant-ack-9002",
        )
        self.assertTrue(delivered.acknowledged)
        self.assertEqual(delivered.acknowledged_message_id, "onebot-restaurant-ack-9002")

    def test_unapproved_or_unacknowledged_selection_never_calls_poi(self):
        ranking = self.first_turn()
        with self.assertRaisesRegex(PlanningStateError, "not acknowledged") as pending:
            self.coordinator.approve_area_and_generate_restaurants(
                group_id="group-a",
                request=self.request,
                selection=self.second_area(ranking),
            )
        self.assertEqual(pending.exception.code, "ranking_not_acknowledged")
        ranking = self.coordinator.acknowledge_ranking(
            group_id="group-a",
            ranking_id=ranking.ranking_id,
            ranking_version=1,
            delivered_message_id="onebot-area-ack-9001",
        )
        with self.assertRaisesRegex(PlanningStateError, "explicit area approval") as unapproved:
            self.coordinator.approve_area_and_generate_restaurants(
                group_id="group-a",
                request=self.request,
                selection=self.second_area(ranking, approved=False),
            )
        self.assertEqual(unapproved.exception.code, "approval_required")
        self.assertEqual(self.poi.calls, [])

    def test_cross_group_stale_unknown_and_changed_constraints_are_rejected_before_poi(self):
        ranking = self.first_turn()
        ranking = self.coordinator.acknowledge_ranking(
            group_id="group-a",
            ranking_id=ranking.ranking_id,
            ranking_version=1,
            delivered_message_id="onebot-area-ack-9001",
        )

        cases = (
            ("cross_group", {"group_id": "group-b"}),
            ("ranking_stale", {"now": NOW + timedelta(hours=1)}),
            ("constraints_changed", {"request": replace(self.request, max_outdoor_walk_meters=120)}),
        )
        for expected_code, changes in cases:
            kwargs = {
                "group_id": "group-a",
                "request": self.request,
                "selection": self.second_area(ranking),
            }
            kwargs.update(changes)
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(PlanningStateError) as rejected:
                    self.coordinator.approve_area_and_generate_restaurants(**kwargs)
                self.assertEqual(rejected.exception.code, expected_code)

        for expected_code, selection in (
            (
                "context_mismatch",
                replace(self.second_area(ranking), planning_context_id="context-other"),
            ),
            (
                "ranking_version_mismatch",
                replace(self.second_area(ranking), ranking_version=2),
            ),
        ):
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(PlanningStateError) as rejected:
                    self.coordinator.approve_area_and_generate_restaurants(
                        group_id="group-a", request=self.request, selection=selection
                    )
                self.assertEqual(rejected.exception.code, expected_code)

        unknown = replace(self.second_area(ranking), ranking_id="missing")
        with self.assertRaises(PlanningStateError) as rejected:
            self.coordinator.approve_area_and_generate_restaurants(
                group_id="group-a", request=self.request, selection=unknown
            )
        self.assertEqual(rejected.exception.code, "unknown_ranking")
        self.assertEqual(self.poi.calls, [])

    def test_provider_unavailability_is_visible_and_not_filled_with_fake_restaurants(self):
        unavailable = FakePOI(status="unavailable")
        coordinator = PlanningCoordinator(
            self.cache,
            MixedModeRouter(FakeMetro(), FakeTaxi()),
            unavailable,
            areas(),
            top_k=2,
            clock=lambda: NOW,
            id_factory=iter(("ranking-x", "draft-x")).__next__,
        )
        ranking = coordinator.generate_ranking(
            group_id="group-a",
            planning_context_id="context-1",
            request=self.request,
            participant_stations={"metro-user": "A"},
            participant_points=self.points,
        )
        ranking = coordinator.acknowledge_ranking(
            group_id="group-a",
            ranking_id=ranking.ranking_id,
            ranking_version=1,
            delivered_message_id="onebot-area-ack-9001",
        )
        draft = coordinator.approve_area_and_generate_restaurants(
            group_id="group-a",
            request=self.request,
            selection=self.second_area(ranking),
        )

        self.assertEqual(draft.restaurants.areas[0].provider_status, "unavailable")
        self.assertEqual(draft.restaurants.areas[0].recommendations, ())
        self.assertIn("餐厅数据暂不可用", draft.draft_text)


if __name__ == "__main__":
    unittest.main()
