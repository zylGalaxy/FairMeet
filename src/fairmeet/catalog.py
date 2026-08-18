"""Development seed catalog. Values are heuristic and not live POI facts."""

from __future__ import annotations

from .models import AreaProfile


SEED_AREAS: tuple[AreaProfile, ...] = (
    AreaProfile("People's Square", "Huangpu", "People's Square", 45, 260, 0.95, 0.88, 120, ("chinese", "hotpot", "japanese", "western"), "Nanjing West Road"),
    AreaProfile("Nanjing West Road", "Jing'an", "Nanjing West Road", 65, 360, 0.94, 0.92, 100, ("chinese", "japanese", "korean", "western"), "Jing'an Temple"),
    AreaProfile("Jing'an Temple", "Jing'an", "Jing'an Temple", 60, 340, 0.92, 0.90, 110, ("chinese", "hotpot", "japanese", "western"), "Nanjing West Road"),
    AreaProfile("Xujiahui", "Xuhui", "Xujiahui", 45, 280, 0.94, 0.94, 80, ("chinese", "hotpot", "japanese", "korean"), "Zhongshan Park"),
    AreaProfile("Xintiandi", "Huangpu", "South Huangpi Road", 90, 450, 0.82, 0.72, 260, ("chinese", "western", "southeast asian"), "People's Square"),
    AreaProfile("Lujiazui", "Pudong", "Lujiazui", 75, 420, 0.88, 0.90, 130, ("chinese", "japanese", "western"), "Century Avenue"),
    AreaProfile("Century Avenue", "Pudong", "Century Avenue", 45, 260, 0.84, 0.82, 160, ("chinese", "hotpot", "japanese"), "Lujiazui"),
    AreaProfile("Wujiaochang", "Yangpu", "Wujiaochang", 35, 220, 0.91, 0.86, 140, ("chinese", "hotpot", "korean", "barbecue"), "Daxue Road"),
    AreaProfile("Zhongshan Park", "Changning", "Zhongshan Park", 40, 250, 0.89, 0.93, 70, ("chinese", "hotpot", "japanese", "korean"), "Xujiahui"),
    AreaProfile("Hongqiao Hub", "Minhang", "Hongqiao Railway Station", 55, 300, 0.79, 0.91, 100, ("chinese", "hotpot", "western"), "Hongqiao Tiandi"),
    AreaProfile("North Sichuan Road", "Hongkou", "North Sichuan Road", 35, 210, 0.80, 0.74, 220, ("chinese", "hotpot", "barbecue"), "People's Square"),
    AreaProfile("Dapuqiao", "Huangpu", "Dapuqiao", 40, 240, 0.87, 0.89, 90, ("chinese", "hotpot", "japanese"), "Xintiandi"),
)

AREA_BY_NAME = {area.name: area for area in SEED_AREAS}


def get_area(name: str) -> AreaProfile:
    try:
        return AREA_BY_NAME[name]
    except KeyError as exc:
        raise KeyError(f"unknown seed area: {name}") from exc

