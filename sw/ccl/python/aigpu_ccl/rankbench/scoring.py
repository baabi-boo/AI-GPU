# SPDX-License-Identifier: Apache-2.0
"""Owner receipts, reciprocal checks against the collective and analytical admission."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..retrieval import Counters, Profile
from .delivery import Installation
from .input import encode


def _require(condition, what):
    if not condition:
        raise ValueError(f"inconsistent scoring observation: {what}")


def _add(previous, current):
    return current if previous is None else previous + current


def _shared(profile, exclusions):
    return {
        "profile": asdict(profile),
        "compared": profile.compared,
        "exclusions": exclusions,
    }


@dataclass(slots=True)
class _Series:
    """Combine owner scan samples without retaining individual batches."""

    local: Profile | None = None
    collective: Profile | None = None
    exclusions: int = 0
    adapted: int = 0
    attempts: int = 0
    tile_peak: int = 0
    arrays_peak: int = 0

    def add(self, work):
        execution = work.execution
        forecast = execution.forecast
        self.local = _add(self.local, execution.local)
        self.collective = _add(self.collective, execution.group)
        self.exclusions += forecast.shape.exclusions
        self.adapted += int(forecast.adapted)
        self.attempts += forecast.attempts
        self.tile_peak = max(self.tile_peak, forecast.plan.maximum_tile)
        self.arrays_peak = max(self.arrays_peak, work.arrays)

    def export(self):
        return {
            "profile": asdict(self.local),
            "adapted": self.adapted,
            "attempts": self.attempts,
            "tile_peak": self.tile_peak,
            "arrays_peak": self.arrays_peak,
        }


class Recorder:
    """Collect both local work and group reports received from the collective."""

    def __init__(self, installation):
        self._installation = installation
        self._stages = {}

    def add(self, name, work):
        _require((work.execution is None) == (self._installation is None), "engine selection")
        if self._installation is not None:
            if name not in self._stages:
                self._stages[name] = _Series()
            self._stages[name].add(work)

    def publish(self, local, shared):
        if self._installation is None:
            return
        stages = {}
        records = {}
        for name, item in self._stages.items():
            records[name] = item.export()
            stages[name] = _shared(item.collective, item.exclusions)
        local["scans"] = records
        shared["scoring"] = {"installation": asdict(self._installation), "stages": stages}


def _integer(value):
    return type(value) is int and value >= 0


def _keys(record, cls, name):
    expected = {field.name for field in fields(cls)}
    _require(type(record) is dict and record.keys() == expected, name)


def _read_profile(data, policy):
    _keys(data, Profile, "profile layout")
    values = data.copy()
    _require(values.pop("backend") == policy.backend, "backend")
    _require(values.pop("verified") is policy.verify, "verification request")
    counters = values.pop("counters")
    _keys(counters, Counters, "counter layout")
    _require(all(map(_integer, values.values())), "unsigned profile values")
    _require(all(map(_integer, counters.values())), "unsigned counters")
    return Profile(policy.backend, policy.verify, counters=Counters(**counters), **values)


def _memory(policy, demand, record, profile, arrays):
    data = {key: value for key, value in record.items() if key != "profile"}
    _require(data.keys() == {"adapted", "attempts", "tile_peak", "arrays_peak"}, "peak layout")
    _require(all(map(_integer, data.values())), "unsigned peaks")
    _require(demand.host_peak.contains(profile.host_peak) and profile.host_peak <= policy.limits.host_bytes,
             "host storage")
    _require(demand.device_peak.contains(profile.device_peak)
             and profile.device_peak <= policy.limits.device_bytes, "device storage")
    _require(profile.host_peak <= data["arrays_peak"] <= arrays, "reserved arrays")
    adapted = data["adapted"]
    _require(adapted <= demand.active and (policy.fit or not adapted), "adaptation count")
    # Each scan tries the full height once. Adapting probes height 1
    # then performs a monotone integer search over the remaining gap.
    attempts = data["attempts"] - demand.samples
    _require(adapted <= attempts <= adapted * (1 + demand.maximum_tile.bit_length()),
             "tile search attempts")
    peak = data["tile_peak"]
    if not demand.active or adapted < demand.active:
        _require(peak == demand.maximum_tile, "requested tile peak")
    else:
        _require(0 < peak < demand.maximum_tile, "adapted tile peak")
    if demand.active:
        _require(profile.counters.pushes >= demand.active * ((demand.rows + peak - 1) // peak),
                 "pushes for observed tile height")
        maximum = demand.pushes.low + adapted * (demand.rows - demand.pushes.low // demand.active)
        _require(profile.counters.pushes <= maximum, "pushes without tile adaptation")


def _computation(demand, profile, exclusions):
    counters = profile.counters
    _require((profile.samples, profile.active) == (demand.samples, demand.active), "sample count")
    _require(profile.longest_ns <= counters.execution_ns <= demand.active * profile.longest_ns,
             "elapsed scan time")
    _require(demand.possible_filters.contains(counters.filtered), "filtered positions")
    _require(counters.considered + counters.filtered == demand.positions, "candidate population")
    _require(counters.products == counters.considered * demand.width and not counters.norm_products,
             "dot products")
    _require(counters.selected + counters.sentinels == demand.pairs, "reply slots")
    _require(counters.selected + counters.replacements <= counters.considered, "selection activity")
    _require(counters.sentinels <= counters.filtered - demand.queries * demand.padding, "sentinels")
    if demand.capacity:
        # Concentrating eligible items in as few queries as possible
        # minimizes the total selected from this rank.
        full, rest = divmod(counters.considered, demand.rows - demand.padding)
        _require(counters.selected >= full * demand.capacity + min(rest, demand.capacity),
                 "minimum eligible selections")
    _require(demand.pushes.contains(counters.pushes), "tile pushes")
    _require(demand.launches.contains(counters.launches), "native launch count")
    _require(demand.issued_threads.contains(counters.issued_threads), "issued threads")
    _require(demand.upload_bytes.contains(counters.upload_bytes)
             and demand.upload(exclusions) == counters.upload_bytes, "upload traffic")
    _require(counters.download_bytes == demand.download_bytes, "download traffic")


def _owner(policy, demand, record, exclusions, arrays):
    _require(type(record) is dict and "profile" in record, "owner profile")
    profile = _read_profile(record["profile"], policy)
    _memory(policy, demand, record, profile, arrays)
    _computation(demand, profile, exclusions)
    counters = profile.counters
    if policy.backend == "simx":
        _require(counters.launches == counters.pushes, "kernel launch per push")
        _require(counters.issued_threads % policy.block_threads == 0
                 and counters.issued_threads >= policy.block_threads * counters.launches,
                 "thread block rounding")
    return profile


def _operation(study, plan, stage, name, demands, members):
    _require(type(stage) is dict, "stage layout")
    excluded = stage.get("exclusions")
    _require(_integer(excluded) and demands[0].exclusions.contains(excluded),
             "canonical exclusions")
    total = None
    routing = "activity" if name == "train" else name
    for demand, member in zip(demands, members, strict=True):
        report = member["scans"][name]
        profile = _owner(plan.policy, demand, report, excluded, study.limits.arrays)
        _require(member[routing]["candidates_sent"] == demand.pairs, "owner reply slots")
        operation = name if name == "train" else name + "_evaluate"
        wall = member["operations"][operation]["wall"]
        _require(profile.counters.execution_ns <= wall["total_ns"]
                 and profile.longest_ns <= wall["max_ns"], "nested scan duration")
        total = _add(total, profile)
    # Any excluded ID is owned by exactly one rank. Padding is
    # filtered independently, including an owner with no heap.
    padding = int(study.model.padding is not None) * demands[0].queries
    _require(total.counters.filtered == padding + excluded, "global filtering")
    _require(encode(stage) == encode(_shared(total, excluded)), "collective profile")
    return total


def validate(study, plan, members, result):
    """Reconcile each worker's counters with forecasts and peer observations.

    Used identically on live results and by the offline experiment
    verifier. No machine-specific backend is needed for this step.
    """
    if plan.scoring is None:
        _require("scoring" not in result and all("scans" not in row for row in members),
                 "unexpected native scan record")
        return None
    scoring = result.get("scoring")
    _require(type(scoring) is dict and scoring.keys() == {"installation", "stages"},
             "missing installation or stages")
    data = scoring["installation"]
    _keys(data, Installation, "installation layout")
    installation = Installation(**data)
    schedule = plan.scoring
    _require(installation.backend == schedule.policy.backend, "installation backend")
    stages = dict(schedule.stages())
    reports = scoring["stages"]
    _require(type(reports) is dict and reports.keys() == stages.keys(), "collective stages")
    for row in members:
        _require(type(row.get("scans")) is dict and row["scans"].keys() == stages.keys(),
                 "owner stages")
    for name, demands in stages.items():
        _operation(study, schedule, reports[name], name, demands, members)
    return installation


def summarize(phases):
    """By-backend totals, avoiding comparisons between unrelated wall clocks."""
    totals = {}
    for phase in phases:
        if "scoring" not in phase:
            continue
        scoring = phase["scoring"]
        installation = Installation(**scoring["installation"])
        values = totals.setdefault(installation.backend, {
            "installation": asdict(installation),
            "phases": 0, "samples": 0, "active": 0, "compared": 0,
            "host_peak": 0, "device_peak": 0, "longest_ns": 0,
            "counters": asdict(Counters()),
        })
        _require(values["installation"] == scoring["installation"], "deployment changed across phases")
        values["phases"] += 1
        for stage in scoring["stages"].values():
            raw = stage["profile"]
            values["compared"] += stage["compared"]
            for key in ("samples", "active"):
                values[key] += raw[key]
            for key in ("host_peak", "device_peak", "longest_ns"):
                values[key] = max(values[key], raw[key])
            for key, value in raw["counters"].items():
                values["counters"][key] += value
    return totals
