# SPDX-License-Identifier: Apache-2.0
"""Portable exports for profiles with disjoint model clocks."""

from __future__ import annotations

import csv
from io import StringIO
from itertools import groupby

from .compare import Comparison
from .profile import Capture
from .records import check, json_bytes, uint


def _number(value) -> str:
    if value is None:
        return "—"
    if type(value) is int:
        return f"{value:,}"
    return f"{value:,.6g}"


def text_report(capture: Capture) -> str:
    output = [capture.name, capture.scope, f"Outcome  {capture.outcome}"]
    grouped = sorted(capture.measures, key=lambda item: item.group)
    for group, measures in groupby(grouped, key=lambda item: item.group):
        output += ["", group]
        for item in measures:
            output.append(f"  {item.key:30s} {_number(item.value):>16s}  {item.unit}")
    output += ["", *capture.notes]
    return "\n".join(output) + "\n"


def text_comparison(comparison: Comparison) -> str:
    output = [f"{comparison.baseline} → {comparison.candidate}",
              f"{comparison.count} matched repetition(s)",
              "Changed inputs  " + (", ".join(comparison.differences) or "none"),
              "Columns show sample medians, then median paired changes.",
              "", f"{'Metric':31s} {'Before':>14s} {'After':>14s} {'Change':>14s} {'%':>10s}   Unit"]
    for item in comparison.changes:
        output.append(f"{item.key:31s} {_number(item.baseline):>14s} "
                      f"{_number(item.candidate):>14s} {_number(item.delta):>14s} "
                      f"{_number(item.percent):>10s}   {item.unit}")
    if comparison.unmatched:
        output += ["", "Unmatched metrics  " + ", ".join(comparison.unmatched)]
    return "\n".join(output) + "\n"


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def measures_csv(capture: Capture) -> bytes:
    result = StringIO(newline="")
    writer = csv.writer(result)
    writer.writerow(("capture", "source_sha256", "outcome", "group", "key", "value", "unit", "description"))
    for item in capture.measures:
        writer.writerow(map(_csv_cell, (capture.name, capture.source_sha256, capture.outcome, item.group,
                                        item.key, item.value, item.unit, item.description)))
    return result.getvalue().encode("utf-8")


def intervals_csv(capture: Capture) -> bytes:
    result = StringIO(newline="")
    writer = csv.writer(result)
    writer.writerow(("timeline", "unit", "lane", "category", "name", "start", "end", "duration", "attributes"))
    for track in capture.timelines:
        for event in sorted(track.intervals, key=lambda e: (e.start, e.lane, -e.duration)):
            writer.writerow(map(_csv_cell, (track.name, track.unit, event.lane, event.category, event.name,
                                            event.start, event.end, event.duration,
                                            json_bytes(event.attributes).decode("ascii").strip())))
    return result.getvalue().encode("utf-8")


def chrome_trace(capture: Capture, *, clock_hz: int | None = None) -> dict:
    """Each independent timeline is a separate trace process with its own origin."""
    check(capture.timelines, "this capture has no timeline")
    cycles = any(t.unit == "cycles" for t in capture.timelines)
    if cycles:
        check(clock_hz is not None, "specify --clock-hz for the cycle to time projection")
        uint(clock_hz, "clock_hz", positive=True, maximum=10**12)
    else:
        check(clock_hz is None, "a clock rate is not applicable to this capture")
    events = []
    metadata = {
        "capture": capture.name,
        "scope": capture.scope,
        "source_sha256": capture.source_sha256,
        "outcome": capture.outcome,
        "independent_time_origins": True,
    }
    if cycles:
        metadata["assumed_clock_hz"] = clock_hz
        metadata["projection"] = "A requested scale for display only. Model processes do not share a clock."
    for pid, track in enumerate(capture.timelines, 1):
        hz = clock_hz if track.unit == "cycles" else 10**9
        process = f"{track.name} · local {track.unit}"
        events.append(dict(name="process_name", ph="M", pid=pid, tid=0, args={"name": process}))
        for tid, (lane, spans) in enumerate(track.lanes().items(), 1):
            events.append(dict(name="thread_name", ph="M", pid=pid, tid=tid, args={"name": lane}))
            for span in spans:
                args = {**span.attributes, "start_tick": span.start, "end_tick": span.end,
                        "tick_unit": track.unit}
                entry = dict(name=span.name, cat=span.category, pid=pid, tid=tid,
                             ts=span.start * 1_000_000 / hz, args=args)
                if span.duration:
                    entry.update(ph="X", dur=span.duration * 1_000_000 / hz)
                else:
                    entry.update(ph="i", s="t")
                events.append(entry)
    return {"traceEvents": events, "displayTimeUnit": "ns", "otherData": metadata}
