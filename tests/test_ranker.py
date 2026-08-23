from __future__ import annotations

import unittest
from datetime import datetime

from fairmeet.catalog import PLANNING_CENTERS, get_area
from fairmeet.models import AreaCandidate, Participant, PlanningRequest, RouteEstimate, Weather
from fairmeet.ranker import rank_areas
from fairmeet.fixtures import FIXTURE_TIME, FixtureTransit, FixtureWeather, sample_providers


PARTICIPANTS = tuple(
    Participant(name, origin, max_travel_minutes=60)
    for name, origin in (("a", "west"), ("b", "east"), ("c", "north"))
)


def candidate(area: str, values: tuple[tuple[int, int, int], ...]) -> AreaCandidate:
    routes = {
        participant.name: RouteEstimate(minutes, transfers, outdoor)
        for participant, (minutes, transfers, outdoor) in zip(PARTICIPANTS, values, strict=True)
    }
    return AreaCandidate(get_area(area), routes)


class RankAreasTests(unittest.TestCase):
    def test_planning_registry_has_all_29_municipal_centers(self) -> None:
        self.assertEqual(len(PLANNING_CENTERS), 29)
        self.assertEqual(
            sum(area.planning_phase == "long_term" for area in PLANNING_CENTERS),
            10,
        )
        self.assertEqual(get_area("Lingang New Area").name, "临港新片区")
        self.assertEqual(get_area("Lujiazui").name, "小陆家嘴-张杨路")

    def request(self, weather: Weather | None = None, budget: int = 120) -> PlanningRequest:
        return PlanningRequest(
            participants=PARTICIPANTS,
            meeting_at=datetime.fromisoformat("2026-08-22T18:30:00+08:00"),
            budget_per_person=budget,
            weather=weather or Weather("clear", 26, 0.1),
            preferred_cuisines=("chinese", "hotpot"),
        )

    def test_balanced_commute_beats_same_average_with_large_spread(self) -> None:
        balanced = candidate("People's Square", ((30, 0, 80), (32, 1, 80), (34, 1, 80)))
        uneven = candidate("Zhongshan Park", ((12, 0, 50), (32, 1, 50), (52, 1, 50)))

        result = rank_areas((uneven, balanced), self.request())

        self.assertEqual([item.area for item in result.ranked], ["People's Square", "中山公园"])

    def test_adverse_weather_rejects_excessive_outdoor_walk(self) -> None:
        exposed = candidate("Xintiandi", ((30, 0, 300), (30, 0, 300), (30, 0, 300)))
        rainy = Weather("heavy rain", 29, 0.9)

        result = rank_areas((exposed,), self.request(weather=rainy))

        self.assertFalse(result.ranked)
        self.assertIn("outdoor walk", result.rejected[0].reasons[0])

    def test_budget_is_a_hard_constraint(self) -> None:
        expensive = candidate("Xintiandi", ((30, 0, 50), (30, 0, 50), (30, 0, 50)))

        result = rank_areas((expensive,), self.request(budget=70))

        self.assertFalse(result.ranked)
        self.assertIn("price floor", result.rejected[0].reasons[0])

    def test_missing_route_is_reported(self) -> None:
        incomplete = AreaCandidate(
            get_area("People's Square"),
            {"a": RouteEstimate(20, 0, 50), "b": RouteEstimate(20, 0, 50)},
        )

        result = rank_areas((incomplete,), self.request())

        self.assertEqual(result.rejected[0].reasons, ("missing route for c",))

    def test_ranker_can_consume_fixture_transit_without_network(self) -> None:
        _, transit, _, _ = sample_providers()
        response = transit.route_matrix(
            tuple(participant.origin for participant in PARTICIPANTS),
            ("People's Square",),
        )
        self.assertTrue(response.usable)
        routes = {
            participant.name: response.data[(participant.origin, "People's Square")]
            for participant in PARTICIPANTS
        }
        result = rank_areas((AreaCandidate(get_area("People's Square"), routes),), self.request())
        self.assertEqual(len(result.ranked), 1)

    def test_provider_failure_states_are_explicit(self) -> None:
        _, transit, _, poi = sample_providers()
        timeout = type(poi)(poi.records, "timeout").search("People's Square")
        self.assertEqual(timeout.status, "timeout")
        self.assertFalse(timeout.usable)

        unavailable = FixtureTransit(transit.matrix, "unavailable").route_matrix(
            ("west",), ("People's Square",)
        )
        self.assertEqual(unavailable.status, "unavailable")
        self.assertFalse(unavailable.usable)

        stale = FixtureWeather(Weather("clear", 27, 0.1), "stale").forecast(
            location=sample_providers()[0].records["west"], at=FIXTURE_TIME
        )
        self.assertEqual(stale.status, "stale")
        self.assertFalse(stale.usable)
        self.assertIsNotNone(stale.data)


if __name__ == "__main__":
    unittest.main()
