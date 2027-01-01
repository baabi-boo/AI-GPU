# SPDX-License-Identifier: Apache-2.0
"""Reconcile socket, cluster, core and device data using the runtime's aggregation rules."""

from __future__ import annotations

from dataclasses import dataclass
from math import isclose

from .pmu_decode import CLASSES, Configuration, Row, Sample
from .records import ProfileError, check, same, uint


def _printed(value: int | float, expected: float, places: int, field: str) -> None:
    # The source rounds percentages with lround and floats with printf. At
    # exactly half a unit the two conventions can select different sides.
    tolerance = 0.5 * 10 ** -places + 1e-10
    check(isclose(value, expected, rel_tol=2e-15, abs_tol=tolerance),
          f"{field} inconsistent with counts ({value} vs {expected:g})")


def _fraction(value: int | float, part: int, whole: int, field: str) -> None:
    check(0 <= part <= whole, f"impossible {field} numerator")
    _printed(value, 100 * (part / whole) if whole else 0.0, 0, field)


def _check_summary(fields: dict) -> None:
    cycles = fields["cycles"]
    instructions = fields["instructions"]
    check(cycles or instructions == 0, "nonzero retirement on a zero-cycle core")
    _printed(fields["ipc"], instructions / cycles if cycles else 0.0, 3, "IPC")


def _check_scheduler(fields: dict, config: Configuration) -> None:
    for key, width in (("occupancy", config.warps), ("simt", config.threads)):
        average = fields[key]
        percent = fields[key + "_pct"]
        check(average <= width and percent <= 100, f"{key} exceeds execution width")
        # Independently rounded values may differ by one half thread-tenth
        # and one half percentage point.
        check(abs(percent * width / 100 - average) <= 0.05 + 0.005 * width + 1e-10,
              f"scheduler {key} inconsistent with configured width")
    # SCHED_IDLE counts ticks even before the first CTA and after the last
    # warp, but MCYCLE advances only while the core has work. Their ratio
    # can legitimately exceed 100. Never derive utilization by complement.


def _check_local(row: Row, config: Configuration) -> None:
    f = row.fields
    if row.core is not None:
        check(row.core < config.cores, f"core {row.core} outside configured device")
    if row.group == "summary":
        _check_summary(f)
    elif row.group == "scheduler":
        _check_scheduler(f, config)
    elif row.group == "branches":
        _fraction(f["rate"], f["divergent"], f["total"], "divergence")
    elif row.group == "dram":
        same(f["requests"], f["reads"] + f["writes"], "off-chip requests")
        check(f["reads"] or f["latency"] == 0, "off-chip latency without a read")
    elif row.group == "icache":
        reads = f["reads"]
        _fraction(f["hit"], reads - f["misses"], reads, "instruction hit rate")
        _fraction(f["utility"], f["misses"], f["misses"] + f["stalls"], "MSHR utility")
    elif row.group in ("dcache", "l2cache", "l3cache"):
        check(f["read_misses"] + f["write_misses"] <= f["requests"], "cache misses exceed requests")
        check(f["read_hit"] <= 100 and f["write_hit"] <= 100, "invalid cache hit rate")
    elif row.group == "dxa":
        _fraction(f["rate"], f["deduplicated"], f["global_reads"] + f["deduplicated"], "DXA deduplication")
        check(f["transfers"] or f["latency"] == 0, "DXA average latency without transfers")
    elif row.group == "vm":
        check(f["hit"] <= 100, "invalid TLB hit rate")
        check(f["walks"] or f["walk_latency"] == 0, "walk latency without a walk")
    elif row.group == "frontend":
        check(f["loads"] or f["load_latency"] == 0, "load latency without a load")
    if "bank_stalls" in f:
        _fraction(f["utility"], f["requests"], f["requests"] + f["bank_stalls"], "bank utility")


def _reconcile_totals(group: str, rows: dict, fields: tuple[str, ...]) -> None:
    aggregate = rows[None]
    for key in fields:
        total = sum(value[key] for core, value in rows.items() if core is not None)
        same(aggregate[key], total, f"{group}.{key}")


def _weighted(rows: dict, key: str, weights: dict, places: int) -> None:
    total = sum(weights.values())
    average = sum(rows[core][key] * w for core, w in weights.items()) / total if total else 0.0
    # Both the published value and its components were rounded by the reporter.
    check(isclose(average, rows[None][key], rel_tol=2e-15, abs_tol=10 ** -places + 1e-9),
          f"aggregate {key} inconsistent with weighted per-core values")


def _reconcile_core(sample: Sample, config: Configuration) -> None:
    if config.cores == 1:
        return
    summary = sample.subset("summary")
    _reconcile_totals("summary", summary, ("instructions",))
    cycles = {i: summary[i]["cycles"] for i in range(config.cores)}
    same(summary[None]["cycles"], max(cycles.values()), "longest running core")
    branches = sample.subset("branches")
    _reconcile_totals("branches", branches, ("total", "divergent"))
    frontend = sample.subset("frontend")
    _reconcile_totals("frontend", frontend, ("loads", "stores"))
    _weighted(frontend, "load_latency", {i: frontend[i]["loads"] for i in cycles}, 2)
    scheduler = sample.subset("scheduler")
    if all(cycles.values()):
        _weighted(scheduler, "idle", cycles, 0)
    else:
        # A zero-cycle core prints zero but can contribute idle ticks to
        # the global numerator. Only a rounded lower bound is recoverable.
        minimum = 0
        for core, ticks in cycles.items():
            idle = scheduler[core]["idle"]
            if ticks == 0:
                same(idle, 0, "zero-cycle idle rate")
            minimum += ticks * max(0, 2 * idle - 1)
        if not any(cycles.values()):
            same(scheduler[None]["idle"], 0, "zero-cycle device idle rate")
        check((2 * scheduler[None]["idle"] + 1) * sum(cycles.values()) >= minimum,
              "aggregate idle rate below active-core lower bound")
    _weighted(scheduler, "occupancy", cycles, 1)
    _weighted(scheduler, "occupancy_pct", cycles, 0)
    for name in ("stalls", "inst_mix"):
        rows = sample.subset(name)
        weights = cycles if name == "stalls" else {i: summary[i]["instructions"] for i in cycles}
        for core in cycles:
            same(list(rows[core]), list(rows[None]), f"{name} fields")
        for key in rows[None]:
            _weighted(rows, key, weights, 0)


def _schema(profile: str, config: Configuration, present: set[str]) -> dict[str, set]:
    device = {None}
    cores = set(range(config.cores))
    per_cluster = set(config.cluster_heads)
    schema = {"summary": device}
    if profile == "base":
        return schema
    if "disabled." + profile in present and profile in ("icache", "dcache", "l2cache", "l3cache", "tcu"):
        schema["disabled." + profile] = device
    elif profile == "core":
        for group in ("summary", "scheduler", "stalls", "inst_mix", "branches", "frontend"):
            schema[group] = device | cores if config.cores > 1 else device
    elif profile in ("icache", "dcache"):
        schema[profile] = set(config.sockets)
    elif profile == "l2cache":
        schema[profile] = per_cluster
    elif profile == "l3cache":
        schema[profile] = device
    elif profile == "mem":
        schema["coalescer"] = cores
        schema["dram"] = device
        for optional in ("vm", "lmem"):
            if optional in present:
                schema[optional] = cores
    elif profile == "dxa":
        schema["dxa"] = device | per_cluster
    elif profile == "tcu":
        schema["tcu"] = device | cores
    return schema


@dataclass(frozen=True)
class Report:
    mode: str
    sample: Sample
    config: Configuration
    disabled: bool

    @property
    def totals(self) -> dict:
        return self.sample.subset("summary")[None]

    def units(self, group: str) -> dict[int, dict]:
        return {k: v for k, v in self.sample.subset(group).items() if k is not None}

    def device(self, group: str) -> dict:
        return self.sample.subset(group)[None]


def validate(sample: Sample, config: Configuration, counter_class: int) -> Report:
    uint(counter_class, "counter class")
    check(counter_class in CLASSES, f"unsupported PMU class {counter_class}")
    mode = CLASSES[counter_class]
    if mode != "base":
        check(config.perf_enabled, "extended counter sample requires a PERF_ENABLE runtime stamp")
    groups = set()
    seen = set()
    for row in sample.rows:
        check((row.group, row.core) not in seen, f"duplicate {row.group} record")
        seen.add((row.group, row.core))
        groups.add(row.group)
        try:
            _check_local(row, config)
        except ProfileError as error:
            raise ProfileError(f"line {row.line} {row.group}: {error}") from error
    required = _schema(mode, config, groups)
    absent = required.keys() - groups
    extra = groups - required.keys()
    check(not absent and not extra,
          f"class {mode} requires different groups, missing {sorted(absent)}, unexpected {sorted(extra)}")
    for group, expected in required.items():
        rows = sample.subset(group)
        check(rows.keys() == expected, f"incorrect set of {group} representatives")
    disabled = "disabled." + mode in groups
    if mode == "core":
        _reconcile_core(sample, config)
    elif mode == "dxa":
        dxa = sample.subset("dxa")
        _reconcile_totals("dxa", dxa, ("transfers", "global_reads", "deduplicated", "local_writes", "slot_stalls"))
        _weighted(dxa, "latency", {i: dxa[i]["transfers"] for i in config.cluster_heads}, 1)
    elif mode == "tcu" and not disabled:
        _reconcile_totals("tcu", sample.subset("tcu"), ("stalls", "cache_hits", "local_reads"))
    return Report(mode, sample, config, disabled)
