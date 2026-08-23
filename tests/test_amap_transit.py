from __future__ import annotations

import unittest
from urllib.parse import urlparse

from fairmeet.amap import AmapConfig, AmapGeocoder, AmapTransit
from fairmeet.providers import GeoPoint


class AmapTransitFilteringTests(unittest.TestCase):
    def test_prefers_metro_and_rejects_routes_with_bus_segments(self) -> None:
        def requester(url: str, timeout: float) -> dict[str, object]:
            if urlparse(url).path.endswith("geocode/geo"):
                return {"status": "1", "geocodes": [{"location": "121.47,31.23"}]}
            return {
                "status": "1",
                "route": {
                    "transits": [
                        {"duration": "1200", "walking_distance": "300", "segments": [{"bus": {"buslines": [{"type": "公交", "name": "123路"}]}}]},
                        {"duration": "1800", "distance": "16400", "walking_distance": "900", "segments": [{"bus": {"buslines": [{"type": "地铁", "name": "地铁2号线"}]}}]},
                    ]
                },
            }

        config = AmapConfig("test")
        transit = AmapTransit(config, geocoder=AmapGeocoder(config, requester=requester), requester=requester)
        result = transit.route_matrix(("origin",), ("destination",))
        self.assertTrue(result.usable)
        route = result.data[("origin", "destination")]
        self.assertEqual(route.travel_minutes, 30)
        self.assertEqual(route.distance_meters, 16_400)
        self.assertEqual(route.transit_modes, ("metro",))

    def test_returns_unavailable_when_every_candidate_uses_bus(self) -> None:
        def requester(url: str, timeout: float) -> dict[str, object]:
            if urlparse(url).path.endswith("geocode/geo"):
                return {"status": "1", "geocodes": [{"location": "121.47,31.23"}]}
            return {"status": "1", "route": {"transits": [{"duration": "600", "segments": [{"bus": {"buslines": [{"type": "公交"}]}}]}]}}

        config = AmapConfig("test")
        transit = AmapTransit(config, geocoder=AmapGeocoder(config, requester=requester), requester=requester)
        result = transit.route_matrix(("origin",), ("destination",))
        self.assertTrue(result.usable)
        self.assertFalse(result.data[("origin", "destination")].available)

    def test_point_matrix_reuses_routes_and_ignores_empty_walking_bus_blocks(self) -> None:
        route_calls = 0

        def requester(url: str, timeout: float) -> dict[str, object]:
            nonlocal route_calls
            if urlparse(url).path.endswith("geocode/geo"):
                return {"status": "1", "geocodes": [{"location": "121.47,31.23"}]}
            route_calls += 1
            return {
                "status": "1",
                "route": {"transits": [{
                    "duration": "900", "walking_distance": "100",
                    "segments": [
                        {"bus": {"buslines": []}},
                        {"bus": {"buslines": [{"type": "地铁", "name": "地铁1号线"}]}},
                    ],
                }]},
            }

        config = AmapConfig("test")
        transit = AmapTransit(config, geocoder=AmapGeocoder(config, requester=requester), requester=requester)
        origins = {"a": GeoPoint(31.2, 121.4)}
        destinations = {"b": GeoPoint(31.3, 121.5)}
        first = transit.route_matrix_points(origins, destinations)
        second = transit.route_matrix_points(origins, destinations)
        self.assertTrue(first.data[("a", "b")].available)
        self.assertEqual(second.data[("a", "b")].transit_modes, ("metro",))
        self.assertEqual(route_calls, 1)
        self.assertEqual(transit.route_cache_hits, 1)


if __name__ == "__main__":
    unittest.main()
