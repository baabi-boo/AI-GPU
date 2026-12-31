# SPDX-License-Identifier: Apache-2.0
"""Clock-local intervals and measurements with explicit units and provenance."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from itertools import groupby
from math import ceil
from typing import Iterable

from .records import check, hex_id, mapping, real, sequence, string, uint

Scalar = str | float | int | bool
MAX_INTERVALS = 500_000
FORMAT = "aigpu-prof-v1"


def _attributes(attributes: dict) -> None:
    check(type(attributes) is dict and len(attributes) <= 128, "invalid attributes")
    for key, value in attributes.items():
        string(key, "attribute name")
        if type(value) is bool:
            continue
        if type(value) is str:
            string(value, key, limit=4096)
        else:
            real(value, key)


@dataclass(frozen=True)
class Measure:
    key: str
    value: int | float
    unit: str
    group: str
    description: str

    def __post_init__(self) -> None:
        string(self.key, "measure key")
        real(self.value, self.key)
        string(self.unit, "measurement unit")
        string(self.group, "measurement group")
        string(self.description, "measurement description", limit=1024)


@dataclass(frozen=True)
class Interval:
    """Half-open interval. Equal endpoints indicate a single observed edge."""

    lane: str
    category: str
    name: str
    start: int
    end: int
    attributes: dict[str, Scalar] = field(default_factory=dict)

    def __post_init__(self) -> None:
        string(self.lane, "lane")
        string(self.category, "category")
        string(self.name, "interval name")
        uint(self.start, "interval start")
        uint(self.end, "interval end")
        check(self.start <= self.end, f"negative duration on {self.lane}: {self.name}")
        _attributes(self.attributes)

    @property
    def duration(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Timeline:
    name: str
    unit: str
    duration: int
    intervals: tuple[Interval, ...]
    attributes: dict[str, Scalar] = field(default_factory=dict)

    def __post_init__(self) -> None:
        string(self.name, "timeline name")
        check(self.unit in ("cycles", "ns"), "unsupported time unit")
        uint(self.duration, "timeline duration", positive=True)
        check(0 < len(self.intervals) <= MAX_INTERVALS, "invalid interval count")
        for event in self.intervals:
            check(event.end <= self.duration, f"interval outside {self.name}: {event.name}")
        _attributes(self.attributes)

    def lanes(self) -> dict[str, list[Interval]]:
        result = defaultdict(list)
        for event in self.intervals:
            result[event.lane].append(event)
        for events in result.values():
            events.sort(key=lambda e: (e.start, -e.end))
        return dict(result)

    def window(self, start: int, end: int) -> Timeline:
        """Clip spans against [start,end) while retaining the final boundary marker."""
        uint(start, "window start")
        uint(end, "window end")
        check(start < end <= self.duration, "invalid timeline window")
        result = []
        for event in self.intervals:
            if event.duration == 0:
                if not (start <= event.start < end or event.start == end == self.duration):
                    continue
            elif event.end <= start or event.start >= end:
                continue
            attrs = dict(event.attributes)
            if event.start < start or event.end > end:
                attrs["clipped"] = True
            result.append(Interval(event.lane, event.category, event.name,
                                   max(0, event.start - start),
                                   min(event.end, end) - start, attrs))
        check(result, "no events in requested window")
        attributes = dict(self.attributes)
        offset = uint(attributes.get("offset", 0), "window offset")
        attributes["offset"] = uint(start + offset, "absolute window offset")
        return Timeline(self.name, self.unit, end - start, tuple(result), attributes)


@dataclass(frozen=True)
class Capture:
    kind: str
    name: str
    source_sha256: str
    scope: str
    outcome: str
    attributes: dict[str, Scalar]
    measures: tuple[Measure, ...]
    timelines: tuple[Timeline, ...] = ()
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        string(self.kind, "profile kind")
        string(self.name, "capture name")
        hex_id(self.source_sha256, "source SHA-256")
        string(self.scope, "scope", limit=4096)
        string(self.outcome, "outcome")
        _attributes(self.attributes)
        check(len(self.notes) <= 256, "too many capture notes")
        for note in self.notes:
            string(note, "capture note", limit=4096)
        check(0 < len(self.measures) <= 8192, "invalid number of measures")
        check(len(self.index()) == len(self.measures), "duplicate measurement key")
        check(len(set(t.name for t in self.timelines)) == len(self.timelines),
              "duplicate timeline name")
        check(sum(len(t.intervals) for t in self.timelines) <= MAX_INTERVALS,
              "too many intervals")

    def index(self) -> dict[str, Measure]:
        return {m.key: m for m in self.measures}

    def as_record(self) -> dict:
        return {"format": FORMAT, **asdict(self)}

    @classmethod
    def from_record(cls, record: dict) -> Capture:
        fields = ("format", "kind", "name", "source_sha256", "scope",
                  "outcome", "attributes", "measures", "timelines", "notes")
        mapping(record, "capture", required=fields, exact=True)
        check(record["format"] == FORMAT, "unsupported profile format")
        measures = []
        for m in sequence(record["measures"], "measures", 8192):
            mapping(m, "measure", required=Measure.__dataclass_fields__, exact=True)
            measures.append(Measure(**m))
        timelines = []
        remaining = MAX_INTERVALS
        for t in sequence(record["timelines"], "timelines", 4096):
            mapping(t, "timeline", required=Timeline.__dataclass_fields__, exact=True)
            intervals = []
            for item in sequence(t["intervals"], "intervals", remaining):
                mapping(item, "interval", required=Interval.__dataclass_fields__, exact=True)
                intervals.append(Interval(**item))
            remaining -= len(intervals)
            timelines.append(Timeline(**{**t, "intervals": tuple(intervals)}))
        return cls(record["kind"], record["name"], record["source_sha256"], record["scope"],
                   record["outcome"], record["attributes"], tuple(measures), tuple(timelines),
                   tuple(sequence(record["notes"], "notes", 256)))


class Measures:
    def __init__(self) -> None:
        self._items: dict[str, Measure] = {}

    def add(self, key: str, value: int | float, unit: str, group: str, description: str) -> None:
        check(key not in self._items, f"duplicate measurement {key}")
        self._items[key] = Measure(key, value, unit, group, description)

    def ratio(self, key: str, numerator: int | float, denominator: int | float, unit: str,
              group: str, description: str, *, scale: float = 1) -> None:
        if denominator:
            self.add(key, numerator * scale / denominator, unit, group, description)

    def distribution(self, key: str, values: Iterable[int | float], unit: str,
                     group: str, description: str) -> None:
        ordered = sorted(values)
        count = len(ordered)
        if not count:
            return
        self.add(f"{key}.min", ordered[0], unit, group, f"Minimum {description}")
        self.add(f"{key}.mean", sum(ordered) / count, unit, group, f"Mean {description}")
        for q in (50, 95):
            self.add(f"{key}.p{q}", ordered[ceil(q * count / 100) - 1], unit, group,
                     f"Nearest-rank {q}th percentile {description}")
        self.add(f"{key}.max", ordered[-1], unit, group, f"Maximum {description}")

    def finish(self) -> tuple[Measure, ...]:
        return tuple(self._items.values())


def concurrency(events: Iterable[Interval], duration: int) -> dict[int, int]:
    """Time spent at each occupancy, including idle time and excluding markers."""
    uint(duration, "duration")
    edges = []
    for item in events:
        check(item.end <= duration, "interval beyond occupancy horizon")
        if item.duration:
            edges.extend(((item.start, 1), (item.end, -1)))
    result = defaultdict(int)
    depth = previous = 0
    for time, group in groupby(sorted(edges), key=lambda pair: pair[0]):
        if time > previous:
            result[depth] += time - previous
        depth += sum(delta for _, delta in group)
        previous = time
    if previous < duration:
        result[0] += duration - previous
    return dict(result)
