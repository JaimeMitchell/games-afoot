"""Nationwide public place discovery without local datasets."""

import math
import time
import warnings


def distance(lat, lon, y, x):
    a = math.radians(y - lat)
    b = math.radians(x - lon)
    h = (
        math.sin(a / 2) ** 2
        + math.cos(math.radians(lat))
        * math.cos(math.radians(y))
        * math.sin(b / 2) ** 2
    )
    return 12742000 * math.asin(math.sqrt(min(1, h)))


def discover(lat, lon, radius=1609.344, budget=15):
    from overturemaps.core import (
        record_batch_reader, StacIndexWarning
    )
    from shapely import from_wkb

    if not (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90 < lat < 90
        and -180 <= lon <= 180
        and 0 < radius <= 20000
    ):
        raise ValueError("Invalid geographic search")

    # Query a coarse public area rather than exact player GPS.
    cy, cx = round(lat, 2), round(lon, 2)
    search_radius = radius + 1000

    dy = search_radius / 110574
    dx = min(180, search_radius / (
        111320 * math.cos(math.radians(cy))
    ))

    west, east = cx-dx, cx+dx
    south, north = max(-90, cy-dy), min(90, cy+dy)

    if west < -180:
        boxes = [
            (west+360, south, 180, north),
            (-180, south, east, north)
        ]
    elif east > 180:
        boxes = [
            (west, south, 180, north),
            (-180, south, east-360, north)
        ]
    else:
        boxes = [(west, south, east, north)]

    end = time.monotonic() + budget
    results = {}

    for bbox in boxes:
        if time.monotonic() >= end:
            break

        # Never fall back to an unbounded global file scan.
        with warnings.catch_warnings():
            warnings.simplefilter("error", StacIndexWarning)

            reader = record_batch_reader(
                "place",
                bbox=bbox,
                connect_timeout=3,
                request_timeout=5,
                stac=True
            )

        if reader is None:
            continue

        try:
            for batch in reader:
                if time.monotonic() >= end:
                    break

                columns = [
                    "id", "geometry", "names", "websites",
                    "addresses", "confidence", "taxonomy",
                    "basic_category", "operating_status",
                    "sources"
                ]

                available = [
                    c for c in columns
                    if c in batch.schema.names
                ]

                for raw in batch.select(available).to_pylist():
                    name = (raw.get("names") or {}).get("primary")
                    identifier = raw.get("id")
                    sources = raw.get("sources") or []

                    if not identifier or not name or not sources:
                        continue

                    if not all(s.get("license") for s in sources):
                        continue

                    try:
                        point = from_wkb(raw["geometry"])
                        if point.geom_type != "Point" or point.is_empty:
                            continue
                        y, x = point.y, point.x
                    except (TypeError, ValueError, AttributeError):
                        continue

                    if not math.isfinite(y) or not math.isfinite(x):
                        continue

                    meters = distance(lat, lon, y, x)
                    if meters > radius:
                        continue

                    category = (
                        (raw.get("taxonomy") or {}).get("primary")
                        or raw.get("basic_category")
                        or ""
                    )

                    raw.pop("geometry", None)
                    raw.pop("names", None)

                    raw.update(
                        name=name,
                        latitude=y,
                        longitude=x,
                        source="overture",
                        public_id="overture/" + identifier,
                        description=category.replace("_", " "),
                        distance=meters
                    )

                    results[identifier] = raw
        finally:
            reader.close()

    return sorted(
        results.values(),
        key=lambda p: p["distance"]
    )


def research_batch(records, theme, count, priority, limit=240):
    """Bound research workload, not geographic eligibility."""
    from collections import defaultdict, deque

    if not records:
        return []

    limit = max(count, limit)
    buckets = defaultdict(list)

    for record in records:
        category = (
            (record.get("taxonomy") or {}).get("primary")
            or record.get("basic_category")
            or "unclassified"
        )
        buckets[category].append(record)

    def rank(record):
        return (
            -priority(record, theme),
            not bool(record.get("website") or record.get("websites")),
            record.get("distance", float("inf"))
        )

    ordered = sorted(records, key=rank)
    selected = ordered[:limit // 2]
    seen = {r["public_id"] for r in selected}

    queues = [
        deque(sorted(group, key=rank))
        for group in buckets.values()
    ]

    queues.sort(key=lambda q: rank(q[0]))

    while queues and len(selected) < limit:
        remaining = []

        for queue in queues:
            while queue and queue[0]["public_id"] in seen:
                queue.popleft()

            if queue and len(selected) < limit:
                record = queue.popleft()
                selected.append(record)
                seen.add(record["public_id"])

            if queue:
                remaining.append(queue)

        queues = remaining

    return selected
