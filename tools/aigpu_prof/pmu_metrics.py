# SPDX-License-Identifier: Apache-2.0
"""Derive measurements at each counter's actual device scope."""

from __future__ import annotations

from .pmu_validate import Report
from .profile import Measures
from .records import check


def common(report: Report, m: Measures) -> None:
    totals = report.totals
    cycles, retired = totals["cycles"], totals["instructions"]
    m.add("cycles", cycles, "cycles", "Runtime", "Maximum reported active cycle count across cores")
    m.add("instructions", retired, "instructions", "Runtime", "Sum of retired instructions across cores")
    m.ratio("ipc", retired, cycles, "inst/cycle", "Runtime", "Retired instructions per maximum active cycle")
    m.ratio("cycles_per_inst", cycles, retired, "cycles/inst", "Runtime", "Maximum cycles per retired instruction")
    m.ratio("ipc_per_core", retired, cycles * report.config.cores, "inst/cycle", "Runtime",
            "Device IPC divided by configured core count")


def _add_scheduler(m: Measures, prefix: str, group: str, values: dict) -> None:
    m.add(prefix + "scheduler.idle", values["idle"], "events/100 cycles", group,
          "Scheduler idle ticks per 100 counted active cycles, rounded by runtime")
    m.add(prefix + "scheduler.occupancy", values["occupancy"], "warps", group,
          "Runtime average number of active warps")
    m.add(prefix + "scheduler.occupancy_pct", values["occupancy_pct"], "%", group,
          "Active warps relative to configured warp count")
    m.add(prefix + "scheduler.simt", values["simt"], "threads", group,
          "Average participating threads per issued warp")
    m.add(prefix + "scheduler.simt_pct", values["simt_pct"], "%", group,
          "Participating threads relative to warp width")


def _core(report: Report, m: Measures, detail: bool) -> None:
    selected = [None]
    summaries = report.units("summary")
    if detail:
        selected.extend(sorted(summaries))
    groups = {group: report.sample.subset(group) for group in
              ("scheduler", "stalls", "inst_mix", "branches", "frontend")}
    for core in selected:
        prefix = "" if core is None else f"core{core}."
        group = "Scheduler" if core is None else f"Core {core}"
        if core is not None:
            summary = summaries[core]
            m.add(prefix + "cycles", summary["cycles"], "cycles", group, "Core active cycles")
            m.add(prefix + "instructions", summary["instructions"], "instructions", group, "Core retirements")
            m.ratio(prefix + "ipc", summary["instructions"], summary["cycles"], "inst/cycle",
                    group, "Core retirements per active cycle")
        _add_scheduler(m, prefix, group, groups["scheduler"][core])
        for name, percent in groups["stalls"][core].items():
            basis = "cycle" if name in ("fetch", "ibuf") else "issue slot"
            m.add(prefix + "stalls." + name, percent, "%", "Stalls" if core is None else group,
                  f"Reported {name} stalls per {basis}, rounded independently")
        for name, percent in groups["inst_mix"][core].items():
            m.add(prefix + "mix." + name, percent, "%", "Instruction mix" if core is None else group,
                  f"Reported {name} instructions per retirement, rounded independently")
        branches = groups["branches"][core]
        front = groups["frontend"][core]
        group = "Instruction activity" if core is None else group
        m.add(prefix + "branches", branches["total"], "branches", group, "Branch instructions")
        m.add(prefix + "divergent", branches["divergent"], "branches", group, "Divergent branches")
        m.ratio(prefix + "divergence", branches["divergent"], branches["total"], "%", group,
                "Divergent share of branch instructions", scale=100)
        m.add(prefix + "loads", front["loads"], "loads", group, "Reported load count")
        m.add(prefix + "stores", front["stores"], "stores", group, "Reported store count")
        m.add(prefix + "ifetch_latency", front["ifetch_latency"], "cycles", group,
              "Mean instruction-fetch latency reported by runtime")
        if front["loads"]:
            m.add(prefix + "load_latency", front["load_latency"], "cycles", group,
                  "Mean load latency reported by runtime")
    if not summaries:
        return
    cycles = [s["cycles"] for s in summaries.values()]
    work = [s["instructions"] for s in summaries.values()]
    cycles_used = sum(cycles)
    count = len(work)
    active = sum(bool(n) for n in work)
    m.add("cores_with_work", active, "cores", "Balance", "Cores reporting at least one retired instruction")
    m.add("core_cycles", cycles_used, "cycles", "Balance", "Sum of active cycles across cores")
    m.add("cycle_range", max(cycles) - min(cycles), "cycles", "Balance", "Longest minus shortest core duration")
    m.add("instruction_range", max(work) - min(work), "instructions", "Balance",
          "Most minus fewest retired instructions among cores")
    m.ratio("cycle_balance", cycles_used, max(cycles) * count, "%", "Balance",
            "Mean active cycles divided by maximum active cycles", scale=100)
    m.ratio("work_balance", sum(work), max(work) * count, "%", "Balance",
            "Mean retirements divided by most retirements on one core", scale=100)
    m.ratio("retirement_fairness", sum(work) ** 2, count * sum(n * n for n in work), "index", "Balance",
            "Jain fairness index over all configured cores including idle cores")
    m.ratio("weighted_ipc", sum(work), cycles_used, "inst/cycle", "Balance",
            "Total retirements per counted core cycle")
    m.distribution("core_cycles", cycles, "cycles", "Balance", "active cycles per core")
    m.distribution("core_instructions", work, "instructions", "Balance", "instructions per core")


def _cache(report: Report, m: Measures, detail: bool) -> None:
    name = report.mode
    if name == "l3cache":
        units = {0: report.device(name)}
        level = "device"
    else:
        units = report.units(name)
        level = "cluster" if name == "l2cache" else "socket"
    values = list(units.values())
    instruction = name == "icache"
    counts = {"reads": "requests", "misses": "misses", "stalls": "stalls"} if instruction else {
        "requests": "requests", "read_misses": "misses", "write_misses": "misses", "evictions": "evictions",
    }
    if name == "dcache":
        counts["bank_stalls"] = "stalls"
    group = name.upper()
    total = {key: sum(v[key] for v in values) for key in counts}
    m.add(name + ".units", len(values), level + "s", group, f"Reporting {level} count")
    for key, unit in counts.items():
        label = key.replace("_", " ")
        m.add(f"{name}.{key}", total[key], unit, group, f"Total {label} from distinct representatives")
    requests = total["reads" if instruction else "requests"]
    misses = total["misses"] if instruction else total["read_misses"] + total["write_misses"]
    m.ratio(name + ".hit_rate", requests - misses, requests, "%", group,
            "Combined hit rate from summed accesses and misses", scale=100)
    m.ratio(name + ".mpki", misses, report.totals["instructions"], "misses/kinst", group,
            "Misses per thousand retired instructions", scale=1000)
    m.ratio(name + ".requests_per_cycle", requests, report.totals["cycles"], "req/cycle", group,
            "Combined requests per maximum active cycle")
    if "bank_stalls" in counts:
        m.ratio(name + ".bank_utility", requests, requests + total["bank_stalls"], "%", group,
                "Requests divided by requests plus bank stalls", scale=100)
    if instruction:
        m.ratio(name + ".mshr_utility", misses, misses + total["stalls"], "%", group,
                "Misses divided by misses plus MSHR stalls", scale=100)
    if not detail:
        return
    for core, fields in sorted(units.items()):
        for key, value in fields.items():
            unit = counts.get(key, "%")
            m.add(f"{name}.rep{core}.{key}", value, unit, f"{group} by {level}",
                  f"Runtime {key.replace('_', ' ')} at {level} represented by core {core}")


def _memory(report: Report, m: Measures, detail: bool) -> None:
    dram = report.device("dram")
    cycles = report.totals["cycles"]
    group = "Off-chip traffic"
    for key in ("reads", "writes", "requests"):
        m.add(f"dram.{key}", dram[key], "requests", group, f"Global off-chip {key}")
        m.ratio(f"dram.{key}_per_cycle", dram[key], cycles, "req/cycle", group,
                f"Global off-chip {key} per maximum active cycle")
    m.ratio("dram.read_share", dram["reads"], dram["requests"], "%", group,
            "Read share of observed memory requests", scale=100)
    m.add("dram.bank_stalls", dram["bank_stalls"], "stalls", group, "Global bank stalls")
    m.ratio("dram.bank_utility", dram["requests"], dram["requests"] + dram["bank_stalls"], "%", group,
            "Requests divided by requests plus bank stalls", scale=100)
    if dram["reads"]:
        m.add("dram.latency", dram["latency"], "cycles", group, "Reported mean global read latency")
    for name, counters in (
        ("lmem", dict(requests="requests", bank_stalls="stalls")),
        ("coalescer", dict(misses="misses")),
        ("vm", dict(reads="lookups", evictions="evictions", walks="walks")),
    ):
        rows = report.units(name)
        if not rows:
            continue
        totals = {}
        group = {"lmem": "Local memory", "coalescer": "Coalescer", "vm": "Virtual memory"}[name]
        for key, unit in counters.items():
            totals[key] = sum(r[key] for r in rows.values())
            m.add(f"{name}.{key}", totals[key], unit, group, f"Total {key.replace('_', ' ')} across cores")
        if name == "lmem":
            m.ratio("lmem.utility", totals["requests"], totals["requests"] + totals["bank_stalls"], "%",
                    group, "Requests divided by requests plus local memory bank stalls", scale=100)
        if name == "coalescer":
            m.ratio("coalescer.mpki", totals["misses"], report.totals["instructions"], "misses/kinst", group,
                    "Coalescer misses per thousand retired instructions", scale=1000)
        if name == "vm":
            m.ratio("vm.walk_latency", sum(r["walk_latency"] * r["walks"] for r in rows.values()),
                    totals["walks"], "cycles", group, "Walk-weighted estimate from rounded core latencies")
        if detail:
            for core, fields in sorted(rows.items()):
                for key, value in fields.items():
                    unit = counters.get(key, "cycles" if key == "walk_latency" else "%")
                    m.add(f"{name}.core{core}.{key}", value, unit, group + " by core",
                          f"Core {core} reported {key.replace('_', ' ')}")


def _transfer(report: Report, m: Measures, detail: bool) -> None:
    mode = report.mode
    group = "Tensor unit" if mode == "tcu" else "Data movement"
    total = report.device(mode)
    if mode == "tcu":
        counts = dict(stalls="stalls", cache_hits="hits", local_reads="reads")
        level = "core"
        m.ratio("tcu.stall_density", total["stalls"], report.totals["cycles"] * report.config.cores,
                "stalls/cycle", group, "Tensor buffer stalls per configured core per maximum cycle")
    else:
        counts = dict(transfers="transfers", global_reads="reads", local_writes="writes",
                      deduplicated="reads", slot_stalls="stalls")
        level = "cluster"
        m.ratio("dxa.dedup_rate", total["deduplicated"], total["deduplicated"] + total["global_reads"],
                "%", group, "Share of global requests eliminated by deduplication", scale=100)
        m.ratio("dxa.read_density", total["global_reads"], total["transfers"], "reads/transfer",
                group, "Global memory reads per completed transfer")
        m.ratio("dxa.write_density", total["local_writes"], total["transfers"], "writes/transfer",
                group, "Local memory writes per completed transfer")
        if total["transfers"]:
            m.add("dxa.latency", total["latency"], "cycles", group,
                  "Runtime global memory latency sum divided by transfers")
    for key, unit in counts.items():
        m.add(f"{mode}.{key}", total[key], unit, group, "Total " + key.replace("_", " "))
        m.ratio(f"{mode}.{key}_per_cycle", total[key], report.totals["cycles"], unit + "/cycle",
                group, f"Device {key.replace('_', ' ')} per maximum cycle")
    if detail:
        for core, fields in sorted(report.units(mode).items()):
            for key, value in fields.items():
                unit = counts.get(key, "cycles" if key == "latency" else "%")
                m.add(f"{mode}.rep{core}.{key}", value, unit, group + " by " + level,
                      f"Reported {key.replace('_', ' ')} from representative core {core}")


def specialized(report: Report, m: Measures, detail: bool) -> None:
    if report.disabled or report.mode == "base":
        return
    if report.mode == "core":
        _core(report, m, detail)
    elif report.mode in ("icache", "dcache", "l2cache", "l3cache"):
        _cache(report, m, detail)
    elif report.mode == "mem":
        _memory(report, m, detail)
    else:
        check(report.mode in ("tcu", "dxa"), "unknown transfer counters")
        _transfer(report, m, detail)
