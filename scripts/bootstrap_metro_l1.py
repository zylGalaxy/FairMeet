#!/usr/bin/env python3
"""Build FairMeet's L1 Shanghai metro snapshot from a public static source.

Normal FairMeet requests NEVER run this script. Run it manually when bootstrapping
or refreshing the network snapshot, commit/review the resulting JSON, and let the
runtime read only the local file.

Default source:
  jrchen2026/shanghai-subway-3d (MIT), whose README states the network data is
  based on Amap + official line material and is current through end-2025.

The parser intentionally depends only on Python's standard library.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import urllib.request

DEFAULT_SOURCE_URL = (
    "https://raw.githubusercontent.com/jrchen2026/"
    "shanghai-subway-3d/master/index.html"
)
EXCLUDED_DEFAULT = {"磁浮线", "市域机场线"}


def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def read_source(source_file: Path | None, source_url: str) -> str:
    if source_file:
        return source_file.read_text(encoding="utf-8")
    request = urllib.request.Request(source_url, headers={"User-Agent": "FairMeet/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def extract_balanced(text: str, start: int, opener: str, closer: str) -> tuple[str, int]:
    if text[start] != opener:
        raise ValueError(f"Expected {opener!r} at offset {start}")
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return text[start : i + 1], i + 1
    raise ValueError(f"Unbalanced {opener}{closer} block")


def extract_data_array(text: str) -> str:
    match = re.search(r"\bDATA\s*=\s*", text)
    if not match:
        raise ValueError("Cannot find DATA assignment in source")
    pos = text.find("[", match.end())
    if pos < 0:
        raise ValueError("Cannot find DATA array after assignment")
    block, _ = extract_balanced(text, pos, "[", "]")
    return block


def split_top_level_objects(array_text: str) -> list[str]:
    objects = []
    i = 1
    while i < len(array_text) - 1:
        if array_text[i] == "{":
            obj, end = extract_balanced(array_text, i, "{", "}")
            objects.append(obj)
            i = end
        else:
            i += 1
    return objects


def parse_js_string(value: str) -> str:
    return json.loads('"' + value.replace('"', '\\"') + '"') if "\\" in value else value


def parse_line_block(block: str) -> dict:
    # The upstream has used both JavaScript object keys (name:) and strict JSON
    # keys ("name":). Accept both while keeping the station-array parser strict.
    name_match = re.search(r'(?:\bname|"name")\s*:\s*"([^"]+)"', block)
    color_match = re.search(r'(?:\bcolor|"color")\s*:\s*"([^"]+)"', block)
    st_match = re.search(r'(?:\bst|"st")\s*:\s*', block)
    if not (name_match and st_match):
        raise ValueError(f"Unexpected DATA line object: {block[:120]!r}")
    st_start = block.find("[", st_match.end())
    station_array, _ = extract_balanced(block, st_start, "[", "]")

    station_re = re.compile(
        r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,"
        r"\s*[^,\]]+\s*,\s*\"((?:\\.|[^\"])*)\"\s*\]"
    )
    stations = []
    for match in station_re.finditer(station_array):
        name = bytes(match.group(3), "utf-8").decode("unicode_escape") if "\\u" in match.group(3) else match.group(3)
        stations.append(
            {
                "lon": float(match.group(1)),
                "lat": float(match.group(2)),
                "name": name,
            }
        )
    if len(stations) < 2:
        raise ValueError(f"Could not parse stations for {name_match.group(1)}")
    return {
        "name": name_match.group(1),
        "color": color_match.group(1) if color_match else None,
        "stations": stations,
    }


def line_id_for(name: str) -> str:
    match = re.fullmatch(r"(\d+)号线", name)
    if match:
        return match.group(1)
    return {
        "浦江线": "pujiang",
        "磁浮线": "maglev",
        "市域机场线": "airport_link",
    }.get(name, "line_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8])


def line_kind(name: str) -> str:
    if name == "浦江线":
        return "automated_metro"
    if name == "磁浮线":
        return "maglev"
    if name == "市域机场线":
        return "regional_rail"
    return "metro"


def speed_kmh(name: str) -> float:
    if name == "磁浮线":
        return 200.0
    if name == "市域机场线":
        return 110.0
    return 38.0


def station_id_for(name: str) -> str:
    return "shmetro_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def build_snapshot(source: str, *, source_url: str, include_non_metro: bool) -> dict:
    array = extract_data_array(source)
    parsed_lines = [parse_line_block(obj) for obj in split_top_level_objects(array)]
    if not include_non_metro:
        parsed_lines = [line for line in parsed_lines if line["name"] not in EXCLUDED_DEFAULT]

    station_map: dict[str, dict] = {}
    output_lines = []
    edges = []
    dwell_min = 1.0

    for line in parsed_lines:
        line_id = line_id_for(line["name"])
        station_ids = []
        for s in line["stations"]:
            sid = station_id_for(s["name"])
            station_ids.append(sid)
            existing = station_map.get(sid)
            if existing is None:
                station_map[sid] = {
                    "station_id": sid,
                    "name": s["name"],
                    "lon": s["lon"],
                    "lat": s["lat"],
                    "lines": [line_id],
                    "aliases": [],
                }
            elif line_id not in existing["lines"]:
                existing["lines"].append(line_id)

        ring = line["name"] == "4号线"
        output_lines.append(
            {
                "line_id": line_id,
                "name": line["name"],
                "kind": line_kind(line["name"]),
                "ring": ring,
                "color": line["color"],
                "stations": station_ids,
            }
        )

        pairs = list(zip(line["stations"], line["stations"][1:]))
        if ring:
            pairs.append((line["stations"][-1], line["stations"][0]))
        for a, b in pairs:
            km = haversine_km(a["lon"], a["lat"], b["lon"], b["lat"])
            ride_min = km / speed_kmh(line["name"]) * 60.0 + dwell_min
            edges.append(
                {
                    "a": station_id_for(a["name"]),
                    "b": station_id_for(b["name"]),
                    "line_id": line_id,
                    "distance_km": round(km, 4),
                    "estimated_minutes": round(ride_min, 3),
                }
            )

    stations = sorted(station_map.values(), key=lambda s: s["name"])
    for station in stations:
        station["lines"].sort()

    # Fail closed: a broken upstream parser must never overwrite a good cache.
    min_lines = 18 if not include_non_metro else 20
    if len(output_lines) < min_lines or len(stations) < 350 or len(edges) < 350:
        raise ValueError(
            f"Parsed network looks incomplete: lines={len(output_lines)}, "
            f"stations={len(stations)}, edges={len(edges)}"
        )

    return {
        "schema_version": 1,
        "status": "ready",
        "metadata": {
            "city": "上海",
            "purpose": "FairMeet L1 static metro cache for candidate generation and coarse routing",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "source_name": "jrchen2026/shanghai-subway-3d",
            "source_url": source_url,
            "source_license": "MIT",
            "source_data_as_of": "2025-12",
            "runtime_network_calls": 0,
            "scope": "metro+pujiang" if not include_non_metro else "metro+pujiang+maglev+airport_link",
            "warning": (
                "This is a static heuristic snapshot. It is not a live statement of service, "
                "closures, exact travel time, exits, or transfer accessibility. Final FairMeet "
                "candidates should be verified with Amap."
            ),
        },
        "routing_model": {
            "metro_run_speed_kmh": 38.0,
            "dwell_minutes": 1.0,
            "transfer_minutes": 7.0,
            "transfer_overrides": [
                {"station": "上海火车站", "a": ["1"], "b": ["3", "4"], "minutes": 12.0},
                {"station": "南京西路", "a": ["2"], "b": ["12", "13"], "minutes": 10.0},
                {"station": "长清路", "a": ["7"], "b": ["13"], "minutes": 9.0},
                {"station": "虹桥2号航站楼", "a": ["2"], "b": ["10"], "minutes": 8.0},
            ],
            "note": "Heuristic values only; Amap is the final-route source of truth.",
        },
        "lines": output_lines,
        "stations": stations,
        "edges": edges,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/l1/metro/metro_snapshot.json"),
    )
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--source-file", type=Path)
    parser.add_argument(
        "--include-non-metro",
        action="store_true",
        help="Also include maglev and the regional airport link.",
    )
    args = parser.parse_args()

    source = read_source(args.source_file, args.source_url)
    snapshot = build_snapshot(
        source,
        source_url=args.source_url,
        include_non_metro=args.include_non_metro,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=args.output.parent, delete=False, suffix=".tmp"
    ) as f:
        f.write(text)
        tmp = Path(f.name)
    tmp.replace(args.output)

    print(
        f"Wrote {args.output}: "
        f"{len(snapshot['lines'])} lines, {len(snapshot['stations'])} stations, "
        f"{len(snapshot['edges'])} physical edges"
    )


if __name__ == "__main__":
    main()
