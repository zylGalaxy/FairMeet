from __future__ import annotations

import unittest
from datetime import datetime

from fairmeet.catalog import get_area
from fairmeet.models import AreaCandidate, Participant, PlanningRequest, RouteEstimate, Weather
from fairmeet.ranker import rank_areas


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

        self.assertEqual([item.area for item in result.ranked], ["People's Square", "Zhongshan Park"])

    def test_adverse_weather_rejects_excessive_outdoor_walk(self) -> None:
        exposed = candidate("Xintiandi", ((30, 0, 160), (30, 0, 160), (30, 0, 160)))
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


if __name__ == "__main__":
    unittest.main()

