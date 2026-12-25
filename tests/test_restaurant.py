from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fairmeet.providers import GeoPoint, POI, ProviderResponse
from fairmeet.restaurant import (
    AreaApprovalRequired,
    RestaurantRequest,
    SelectedAreasRestaurantRequest,
    select_restaurants,
    select_restaurants_for_areas,
)


class RestaurantStageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.response = ProviderResponse(
            "success",
            (
                POI("Within", "徐家汇", 31.1, 121.4, ("中餐",), 80, rating=4.5),
                POI("Expensive", "徐家汇", 31.1, 121.4, ("中餐",), 180),
                POI("Hotpot", "徐家汇", 31.1, 121.4, ("重庆火锅",), 90),
                POI("Elsewhere", "静安寺", 31.2, 121.4, ("中餐",), 70),
            ),
            "fixture",
            datetime(2026, 8, 21, tzinfo=timezone.utc),
        )

    def test_capacity_shortfall_is_always_excluded_but_unknown_can_be_confirmed(self):
        response = ProviderResponse("success", (POI("small", "A", 31, 121, capacity=2),
            POI("unknown", "A", 31, 121), POI("ok", "A", 31, 121, capacity=6)), "fixture", self.response.fetched_at)
        for strict, names in [(False, ["ok", "unknown"]), (True, ["ok"])]:
            result = select_restaurants(response, RestaurantRequest("A", True, 150, 6,
                                         require_capacity_confirmation=strict))
            self.assertEqual([r.poi.name for r in result.recommendations], names)

    def test_requires_explicit_area_approval(self) -> None:
        with self.assertRaises(AreaApprovalRequired):
            select_restaurants(
                self.response,
                RestaurantRequest("徐家汇", False, 100, 3),
            )

    def test_filters_area_budget_and_excluded_cuisine_with_source_time(self) -> None:
        result = select_restaurants(
            self.response,
            RestaurantRequest("徐家汇", True, 100, 3, excluded_cuisines=("hotpot",)),
        )
        self.assertEqual([item.poi.name for item in result.recommendations], ["Within"])
        self.assertEqual(result.recommendations[0].source, "fixture")
        self.assertEqual(result.recommendations[0].fetched_at.tzinfo, timezone.utc)
        self.assertEqual({reason for _, reason in result.rejected}, {
            "known price exceeds budget", "excluded cuisine", "outside approved area"
        })

    def test_excludes_known_dessert_or_drink_poi_from_group_dining(self) -> None:
        response = ProviderResponse(
            "success",
            (
                POI(
                    "Dessert",
                    "徐家汇",
                    31.1,
                    121.4,
                    ("餐饮服务;甜品店;甜品店",),
                    30,
                    type_name="餐饮服务;甜品店;甜品店",
                ),
                POI("Dinner", "徐家汇", 31.1, 121.4, ("中餐",), 80),
            ),
            "fixture",
            datetime(2026, 8, 23, tzinfo=timezone.utc),
        )
        result = select_restaurants(
            response,
            RestaurantRequest("徐家汇", True, 100, 3),
        )
        self.assertEqual([item.poi.name for item in result.recommendations], ["Dinner"])
        self.assertIn(("Dessert", "not a group-dining restaurant"), result.rejected)

    def test_explicit_cafe_preference_overrides_dinner_default_but_never_exclusions(self):
        from unittest.mock import Mock
        provider = Mock()
        provider.search_around.return_value = ProviderResponse("success",
            (POI("coffee", "A", 31, 121, ("咖啡厅",), 50),), "fixture", self.response.fetched_at)
        for excluded in ((), ("咖啡厅",)):
            result = select_restaurants_for_areas(provider, {"A": GeoPoint(31, 121)},
                SelectedAreasRestaurantRequest(("A",), True, 100, 2, ("咖啡厅",), excluded))
            self.assertEqual(bool(result.areas[0].recommendations), not excluded)
            self.assertEqual(provider.search_around.call_args.args[2], "餐厅" if excluded else "咖啡厅")

    def test_multi_area_stage_checks_approval_before_any_provider_call(self) -> None:
        class RecordingProvider:
            calls: list[tuple[str, str, int]] = []

            def search_around(self, area, location, query="restaurant", *, radius_meters=1500):
                self.calls.append((area, query, radius_meters))
                return self.response

        provider = RecordingProvider()
        provider.response = self.response
        with self.assertRaises(AreaApprovalRequired):
            select_restaurants_for_areas(
                provider,
                {},
                SelectedAreasRestaurantRequest(("徐家汇",), False, 100, 3),
            )
        self.assertEqual(provider.calls, [])

    def test_multi_area_stage_returns_one_group_per_selected_area(self) -> None:
        responses = {
            "徐家汇": self.response,
            "静安寺": ProviderResponse(
                "success",
                (POI("Jingan", "静安寺", 31.2, 121.4, ("本帮菜",), 95, rating=4.7),),
                "fixture",
                datetime(2026, 8, 21, tzinfo=timezone.utc),
            ),
        }

        class RecordingProvider:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, int]] = []

            def search_around(self, area, location, query="restaurant", *, radius_meters=1500):
                self.calls.append((area, query, radius_meters))
                return responses[area]

        provider = RecordingProvider()
        result = select_restaurants_for_areas(
            provider,
            {
                "徐家汇": GeoPoint(31.18, 121.44),
                "静安寺": GeoPoint(31.22, 121.45),
            },
            SelectedAreasRestaurantRequest(
                ("徐家汇", "静安寺"),
                True,
                100,
                3,
                excluded_cuisines=("hotpot",),
                limit_per_area=2,
            ),
        )
        self.assertEqual(
            provider.calls,
            [("徐家汇", "餐厅", 1500), ("静安寺", "餐厅", 1500)],
        )
        self.assertEqual([group.area for group in result.areas], ["徐家汇", "静安寺"])
        self.assertEqual(
            [[item.poi.name for item in group.recommendations] for group in result.areas],
            [["Within"], ["Jingan"]],
        )


if __name__ == "__main__":
    unittest.main()
