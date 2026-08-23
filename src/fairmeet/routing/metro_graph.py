"""Small Dijkstra router for heuristic L1 metro estimates."""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from ..cache.l1_metro import MetroL1Cache


@dataclass(frozen=True, slots=True)
class MetroRoute:
    estimated_minutes: int
    transfers: int
    station_ids: tuple[str, ...]
    lines: tuple[str, ...]


class MetroGraph:
    def __init__(self, snapshot: dict) -> None:
        self.snapshot = snapshot
        self.cache = MetroL1Cache(snapshot)
        self.transfer_minutes = float(snapshot.get("routing_model", {}).get("transfer_minutes", 7.0))
        self._adj: dict[str, list[tuple[str, float, str]]] = {}
        for edge in snapshot.get("edges", ()):
            a, b = str(edge["a"]), str(edge["b"])
            minutes, line = float(edge.get("estimated_minutes", 1)), str(edge["line_id"])
            self._adj.setdefault(a, []).append((b, minutes, line))
            self._adj.setdefault(b, []).append((a, minutes, line))

    @classmethod
    def from_cache(cls, cache: MetroL1Cache) -> "MetroGraph":
        return cls(cache.snapshot)

    def shortest_path(self, origin: str, destination: str) -> MetroRoute:
        start, target = self.cache.resolve_station(origin), self.cache.resolve_station(destination)
        if start.station_id == target.station_id:
            return MetroRoute(0, 0, (start.station_id,), ())
        queue: list[tuple[float, str, str | None, int, tuple[str, ...], tuple[str, ...]]] = []
        for line in start.lines:
            heapq.heappush(queue, (0.0, start.station_id, line, 0, (start.station_id,), (line,)))
        best: dict[tuple[str, str], float] = {}
        while queue:
            cost, station, line, transfers, station_ids, lines = heapq.heappop(queue)
            key = (station, line or "")
            if cost > best.get(key, float("inf")):
                continue
            best[key] = cost
            if station == target.station_id:
                return MetroRoute(round(cost), transfers, station_ids, lines)
            for next_station, ride_minutes, next_line in self._adj.get(station, ()):
                changed = line is not None and next_line != line
                next_cost = cost + ride_minutes + (self.transfer_minutes if changed else 0)
                next_transfers = transfers + int(changed)
                next_key = (next_station, next_line)
                if next_cost < best.get(next_key, float("inf")):
                    heapq.heappush(queue, (next_cost, next_station, next_line, next_transfers, station_ids + (next_station,), lines + ((next_line,) if changed else ())))
        raise LookupError(f"no metro route from {start.name} to {target.name}")
