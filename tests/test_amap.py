from __future__ import annotations

import json
import os
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fairmeet.amap import AmapConfig, AmapGeocoder, AmapPOI, AmapUsageMeter, AmapWeather
from fairmeet.providers import GeoPoint


class AmapAdapterTests(unittest.TestCase):
    def test_config_reads_key_from_environment_only(self) -> None:
        old = os.environ.pop("AMAP_API_KEY", None)
        old_web = os.environ.pop("AMAP_WEB_KEY", None)
        try:
            with self.assertRaises(ValueError):
                AmapConfig.from_env()
        finally:
            if old is not None:
                os.environ["AMAP_API_KEY"] = old
            if old_web is not None:
                os.environ["AMAP_WEB_KEY"] = old_web

    def test_config_prefers_web_key_name(self) -> None:
        old_api = os.environ.get("AMAP_API_KEY")
        old_web = os.environ.get("AMAP_WEB_KEY")
        try:
            os.environ["AMAP_API_KEY"] = "old-key"
            os.environ["AMAP_WEB_KEY"] = "web-key"
            self.assertEqual(AmapConfig.from_env().api_key, "web-key")
        finally:
            if old_api is None:
                os.environ.pop("AMAP_API_KEY", None)
            else:
                os.environ["AMAP_API_KEY"] = old_api
            if old_web is None:
                os.environ.pop("AMAP_WEB_KEY", None)
            else:
                os.environ["AMAP_WEB_KEY"] = old_web

    def test_geocoder_normalizes_payload_without_logging_key(self) -> None:
        calls: list[str] = []

        def requester(url: str, timeout: float) -> dict[str, object]:
            calls.append(url)
            self.assertEqual(timeout, 2.0)
            return {"status": "1", "geocodes": [{"location": "121.475,31.231"}]}

        adapter = AmapGeocoder(AmapConfig("secret-key", timeout_seconds=2), requester=requester)
        response = adapter.geocode("上海市人民广场")
        self.assertTrue(response.usable)
        self.assertEqual((response.data.latitude, response.data.longitude), (31.231, 121.475))
        query = parse_qs(urlparse(calls[0]).query)
        self.assertEqual(query["key"], ["secret-key"])

    def test_timeout_is_explicit_and_key_is_not_in_error(self) -> None:
        def requester(url: str, timeout: float) -> dict[str, object]:
            raise TimeoutError("secret-key should not leak")

        response = AmapWeather(AmapConfig("secret-key"), requester=requester).forecast(None, None)
        self.assertEqual(response.status, "timeout")
        self.assertNotIn("secret-key", response.error or "")

    def test_poi_and_weather_normalize_success_payloads(self) -> None:
        def requester(url: str, timeout: float) -> dict[str, object]:
            path = urlparse(url).path
            if path.endswith("weatherInfo"):
                return {"status": "1", "forecasts": [{
                    "reporttime": "2026-10-26 08:00:00", "casts": [{
                        "date": "2026-10-26", "dayweather": "晴", "nightweather": "阴",
                        "daytemp": "28", "nighttemp": "20",
                    }],
                }]}
            return {"status": "1", "pois": [{"name": "Test", "location": "121.4,31.2", "type": "餐饮服务"}]}

        reference = datetime.fromisoformat("2026-10-26T12:00:00+08:00")
        with patch("fairmeet.amap._now", return_value=reference):
            weather = AmapWeather(AmapConfig("key"), requester=requester).forecast(None, reference)
        poi = AmapPOI(AmapConfig("key"), requester=requester).search("人民广场")
        self.assertEqual(weather.data.temperature_c, 28)
        self.assertEqual(poi.data[0].name, "Test")

    def test_bad_poi_rows_do_not_erase_valid_results(self):
        rows = [None, {"name": "bad", "location": "bad"}, {"name": "nan", "location": "nan,31"}]
        client = AmapPOI(AmapConfig("key"), requester=lambda *_: {"status": "1", "pois": rows})
        self.assertFalse(client.search("A").usable)
        rows.append({"name": "good", "location": "121,31"})
        response = client.search("A")
        self.assertEqual([p.name for p in response.data], ["good"])
        self.assertEqual(response.error, "partial_poi")
        rows.clear()
        self.assertEqual(client.search("A").data, ())

    def test_around_poi_normalizes_business_fields(self) -> None:
        calls: list[str] = []

        def requester(url: str, timeout: float) -> dict[str, object]:
            calls.append(url)
            return {
                "status": "1",
                "pois": [{
                    "id": "p1", "name": "店", "location": "121.4,31.2",
                    "type": "餐饮服务;中餐厅", "typecode": "050100",
                    "address": "测试路", "distance": "120",
                    "biz_ext": {"cost": "88", "rating": "4.6", "open_time": "11:00-22:00"},
                }],
            }

        poi = AmapPOI(AmapConfig("key"), requester=requester).search_around(
            "徐家汇", GeoPoint(31.2, 121.4)
        )
        self.assertEqual(poi.data[0].price_per_person, 88)
        self.assertEqual(poi.data[0].rating, 4.6)
        query = parse_qs(urlparse(calls[0]).query)
        self.assertEqual(query["types"], ["050000"])
        self.assertEqual(query["radius"], ["1500"])

    def test_usage_meter_retains_endpoint_but_not_url_or_key(self) -> None:
        meter = AmapUsageMeter(requester=lambda url, timeout: {"status": "1"})
        meter("https://restapi.amap.com/v3/test?key=secret-key", 1)
        summary = meter.summary()
        self.assertEqual(summary["total_calls"], 1)
        self.assertIn("/v3/test", summary["by_endpoint"])
        self.assertNotIn("secret-key", repr(meter.calls))

    def test_usage_meter_retries_qps_errors_and_counts_every_attempt(self) -> None:
        payloads = iter([
            {"status": "0", "info": "CUQPS_HAS_EXCEEDED_THE_LIMIT"},
            {"status": "1"},
        ])
        meter = AmapUsageMeter(
            requester=lambda url, timeout: next(payloads),
            max_qps_retries=1,
            retry_backoff_seconds=0,
        )
        self.assertEqual(meter("https://restapi.amap.com/v3/test?key=x", 1)["status"], "1")
        self.assertEqual(meter.summary()["total_calls"], 2)
        self.assertEqual(meter.summary()["provider_error_info"], {"CUQPS_HAS_EXCEEDED_THE_LIMIT": 1})


if __name__ == "__main__":
    unittest.main()
