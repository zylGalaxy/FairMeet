"""Dated forecasts kept separate from an undated dining-area shortlist."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .models import Weather


SHANGHAI_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Shanghai")


def provider_display_name(source: str) -> str:
    return {"amap-web-service": "高德地图", "amap-poi": "高德地图"}.get(source, source)


@dataclass(frozen=True, slots=True)
class DailyForecast:
    date: date
    day_condition: str
    night_condition: str
    day_temperature_c: float
    night_temperature_c: float

    def __post_init__(self) -> None:
        if not self.day_condition.strip() or not self.night_condition.strip():
            raise ValueError("forecast requires day and night conditions")
        if not all(math.isfinite(value) for value in (self.day_temperature_c, self.night_temperature_c)):
            raise ValueError("forecast temperatures must be finite")

    def weather(self, at: datetime | None = None) -> Weather:
        if at is None:
            return Weather(
                f"白天{self.day_condition}，夜间{self.night_condition}",
                max(self.day_temperature_c, self.night_temperature_c),
            )
        hour = at.astimezone(SHANGHAI_TIMEZONE).hour
        if 6 <= hour < 18:
            return Weather(self.day_condition, self.day_temperature_c)
        return Weather(self.night_condition, self.night_temperature_c)


@dataclass(frozen=True, slots=True)
class WeatherOutlook:
    days: tuple[DailyForecast, ...]
    source: str
    published_at: datetime
    fetched_at: datetime

    def __post_init__(self) -> None:
        dates = [item.date for item in self.days]
        if not dates or len(dates) > 4 or dates != sorted(set(dates)):
            raise ValueError("outlook requires up to four unique ordered dates")
        if not self.source.strip() or self.published_at.tzinfo is None or self.fetched_at.tzinfo is None:
            raise ValueError("outlook requires source and aware publication/fetch times")

    def for_date(self, target: date | None, at: datetime | None = None) -> Weather | None:
        if target is None:
            return None
        return next((item.weather(at) for item in self.days if item.date == target), None)

    def meal_advisory(self, target: date | None, at: datetime | None = None) -> str:
        """Only surface adverse weather for the meal's date/time."""
        weather = self.for_date(target, at)
        if weather is None or not weather.is_adverse:
            return ""
        return f"{target.month}月{target.day}日预报：{weather.condition}，尽量选少走露天路的地方（{provider_display_name(self.source)}）。"

    def summary(self, target: date | None = None) -> str:
        lines = ["近期天气预报（仅列出已返回日期）："]
        for item in self.days:
            wet = []
            if any(token in item.day_condition for token in ("雨", "雪", "rain", "snow", "storm")):
                wet.append("白天有雨雪")
            if any(token in item.night_condition for token in ("雨", "雪", "rain", "snow", "storm")):
                wet.append("夜间有雨雪")
            detail = "，".join(wet) if wet else "白天、夜间均未预报雨雪"
            lines.append(
                f"- {item.date.isoformat()}：白天{item.day_condition}，夜间{item.night_condition}；{detail}。"
            )
        if target is not None and not any(item.date == target for item in self.days):
            lines.append(f"{target.isoformat()} 不在本次已返回的预报日期内，天气待临近再确认。")
        lines.append("有雨雪的日期建议少走露天路；预报可能变化，出发前再确认。")
        published = self.published_at.astimezone(SHANGHAI_TIMEZONE).strftime("%m-%d %H:%M")
        lines.append(f"来源：{provider_display_name(self.source)}；预报发布于 {published}（上海时间）。")
        return "\n".join(lines)
