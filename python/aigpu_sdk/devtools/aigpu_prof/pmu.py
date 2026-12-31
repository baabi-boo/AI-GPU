# SPDX-License-Identifier: Apache-2.0
"""Join counter-class dumps only when runtime configuration, cycles and retirements agree."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .pmu_decode import CLASSES, Configuration, load_sample
from .pmu_metrics import common, specialized
from .pmu_validate import Report, validate
from .profile import Capture, Measures
from .records import check, digest, json_bytes, same, string
from .roofline import Work


@dataclass(frozen=True)
class Source:
    counter_class: int
    log: Path
    stamp: Path
    sample: int | None = None

    def read(self) -> tuple[Report, str]:
        config = Configuration.load(self.stamp)
        dump, log_sha256 = load_sample(self.log, self.sample)
        return validate(dump, config, self.counter_class), log_sha256


def _units(mode: str, report: Report) -> str:
    if report.disabled:
        return f"The runtime reports {mode} disabled. No unit counters were inferred."
    if mode == "core":
        return ("Idle ticks can accumulate outside the MCYCLE interval. The idle rate can exceed 100. "
                "Stall counters have different denominators and may overlap.")
    if mode in ("icache", "dcache"):
        return f"{mode} was sampled once per socket using its representative core."
    if mode == "l2cache":
        return "L2 counters come from one representative core per cluster."
    if mode == "dxa":
        return "DXA traffic is per cluster. The global totals were checked against one sample per cluster."
    if mode == "mem":
        return "Off-chip requests are global. Local memory and coalescer counters are per core."
    if mode == "tcu":
        return "Tensor buffer counters measure local-memory activity and stalls. They do not count matrix operations."
    return ""


def capture(sources: Iterable[Source], *, workload: str, driver: str, work: Work = Work(),
            detail: bool = True) -> Capture:
    name = string(workload, "workload", limit=2048)
    string(driver, "driver", limit=64)
    check(type(detail) is bool, "detail must be boolean")
    inputs = list(sources)
    check(1 <= len(inputs) <= len(CLASSES), "invalid number of counter classes")
    check(len({s.counter_class for s in inputs}) == len(inputs), "duplicate counter class")
    metrics = Measures()
    notes = [
        "The driver and workload are caller labels. Text counters alone do not establish numerical correctness.",
        "Cycles are the maximum active core count reported by the runtime. Host setup and elapsed time are separate.",
    ]
    reports = {}
    provenance = {}
    identity = {}
    reference = None
    requests = None
    for source in sorted(inputs, key=lambda s: s.counter_class):
        report, log_hash = source.read()
        if reference is None:
            reference = report
            common(report, metrics)
        else:
            same(report.config.sha256, reference.config.sha256, "runtime stamp")
            same(report.totals, reference.totals, "counter replay totals")
        mode = report.mode
        reports[mode] = report
        sample = report.sample
        provenance[mode] = (log_hash, sample.index, sample.sha256)
        identity[mode + "_log_sha256"] = log_hash
        identity[mode + "_sample"] = sample.index
        identity[mode + "_start_line"] = sample.start
        identity[mode + "_end_line"] = sample.end
        identity[mode + "_disabled"] = report.disabled
        message = _units(mode, report)
        if message:
            notes.append(message)
        if mode == "mem":
            requests = report.device("dram")["requests"]
        specialized(report, metrics, detail)
    if len(inputs) > 1:
        notes.append("Counter classes come from separate runs with matching stamps, cycles and retirement counts. "
                     "Only the common summary is charged. Matching totals cannot prove identical inputs.")
    cycles = reference.totals["cycles"]
    if not cycles:
        notes.append("The counter dump has no measured execution cycles. Work rates are unavailable.")
    notes.extend(work.apply(metrics, cycles, requests))
    attributes = {
        **reference.config.attributes(), **identity,
        "driver": driver,
        "workload": name,
        "counter_class": ",".join(reports),
        "detail": detail,
        **work.assumptions(),
    }
    label = name if len(name) <= 172 else name[:171] + "…"
    title = f"{label} · {driver}"
    return Capture("pmu", title, digest(json_bytes(provenance)),
                   "Native runtime performance counters from a retained log" +
                   (" set" if len(inputs) > 1 else ""),
                   "complete" if cycles else "empty", attributes, metrics.finish(), notes=tuple(notes))
