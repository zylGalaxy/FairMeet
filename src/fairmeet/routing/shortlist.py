"""Use local metro estimates to reduce the live route matrix."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean

from ..cache.l1_metro import MetroL1Cache
from .metro_graph import MetroGraph, MetroRoute


@dataclass(frozen=True, slots=True)
class AreaAnchor:
    area_id: str
    name: str
    stations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MetroShortlistItem:
    area_id: str
    area: str
    routes: dict[str, MetroRoute]
    worst_minutes: int
    average_minutes: float
    spread_minutes: int
    transfers: int


def shortlist_areas(
    graph: MetroGraph,
    cache: MetroL1Cache,
    participant_stations: list[str] | tuple[str, ...],
    areas: list[AreaAnchor] | tuple[AreaAnchor, ...],
    top_k: int = 5,
) -> tuple[MetroShortlistItem, ...]:
    del cache
    items: list[MetroShortlistItem] = []
    for area in areas:
        routes: dict[str, MetroRoute] = {}
        for origin in participant_stations:
            candidates: list[MetroRoute] = []
            for destination in area.stations:
                try:
                    candidates.append(graph.shortest_path(origin, destination))
                except (KeyError, LookupError):
                    continue
            if not candidates:
                break
            routes[origin] = min(candidates, key=lambda route: (route.estimated_minutes, route.transfers))
        if len(routes) != len(set(participant_stations)):
            continue
        minutes = [route.estimated_minutes for route in routes.values()]
        items.append(MetroShortlistItem(area.area_id, area.name, routes, max(minutes), round(fmean(minutes), 2), max(minutes) - min(minutes), sum(route.transfers for route in routes.values())))
    items.sort(key=lambda item: (item.worst_minutes, item.average_minutes, item.spread_minutes, item.transfers, item.area))
    return tuple(items[: max(0, top_k)])
