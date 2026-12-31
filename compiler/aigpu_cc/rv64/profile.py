# SPDX-License-Identifier: Apache-2.0
"""Correlate host event timestamps, simulator counters and static code inventories."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from ..flash import balance as flash_balance
from ..ir import InvalidIR
from ..mx import balance as mx_balance
from ..simt.balance import balance
from ..wgmma.balance import balance as group_balance
from .artifact import Module
from .metrics import Batch
from .result import Result


@dataclass(frozen=True, slots=True)
class Profile:
    module: Module
    result: Result

    def __post_init__(self):
        if type(self.module) is not Module or type(self.result) is not Result:
            raise InvalidIR("profiling requires a checked module and result")
        content = self.result.describe()["content"]
        if content["module_sha256"] != self.module.digest():
            raise InvalidIR("result uses another native module")

    def _entries(self, batch: Batch) -> list[dict]:
        records = []
        plan = self.module.plan
        for index in range(batch.first - 1, batch.first - 1 + batch.count):
            stage = plan.stages[index]
            entry = self.module.image.entries[index]
            slot = plan.scheduled.plan.storage[stage.operation.name]
            stats = self.module.inventories[index]
            records.append({
                **stage.describe(),
                "pc": entry.pc,
                "code_bytes": entry.size,
                "static_instructions": stats.instructions,
                "arena_offset": slot.offset,
                "output_bytes": slot.lifetime.size,
                "input_bytes": sum(plan.graph.types[n].nbytes for n in stage.operation.inputs),
                "lane_items_min": stage.items // stage.threads,
                "lane_items_max": stage.thread_work(0),
            })
            if stage.wmma is not None:
                records[-1]["static_wmma"] = {
                    "sites": [site.describe() for site in stats.matrix_sites],
                    "balance": balance(stage.wmma).describe(),
                }
            if stage.scan is not None:
                records[-1]["static_scan"] = {
                    "grid": stage.scan.grid.describe(), "precision": stage.scan.precision,
                    "estimate": stage.scan.cost.describe(),
                    "sites": [{"pc": pc, "word": word} for pc, word in stats.scan_sites],
                }
            if stage.fold is not None:
                records[-1]["static_fold"] = {
                    "grid": stage.fold.grid.describe(),
                    "precision": stage.fold.precision,
                    "estimate": stage.fold.cost.describe(),
                    "butterfly_sites": [{"pc": pc, "word": word} for pc, word in stats.butterfly_sites],
                }
            if stage.maps is not None:
                offset = 16 + entry.pc - self.module.image.entry_pc
                sites = stage.maps.verify(self.module.vxbin[offset:offset+entry.size], pc=entry.pc)
                records[-1]["static_map"] = {
                    "sites": [site.describe() for site in sites],
                    "physical_registers": stage.maps.used_registers,
                    "predicted_active_lane_instructions": stage.maps.work,
                    "predicted_spill_bytes": stage.maps.local_traffic,
                }
            if stage.mx is not None:
                records[-1]["static_mx"] = {
                    "sites": [site.describe() for site in stats.matrix_sites],
                    "scale_loads": [site.describe() for site in stats.scale_sites],
                    "dynamic_warp_instructions_predicted": stage.mx.grid.issued,
                    "balance": mx_balance(stage.mx).describe(),
                }
            if stage.conv is not None:
                records[-1]["static_convolution"] = {
                    "dynamic_warp_instructions_predicted": stage.conv.grid.matrix_ops,
                    "implicit": stage.conv.mapping.describe(),
                    "estimated_cost": stage.conv.cost.describe(),
                    "valid_products": stage.conv.problem.valid_products,
                }
            if stage.sparse is not None:
                records[-1]["static_sparse"] = {
                    "sites": [site.describe() for site in stats.matrix_sites],
                    "selector_loads": [site.describe() for site in stats.selector_sites],
                    "dynamic_warp_instructions_predicted": stage.sparse.grid.matrix_ops,
                    "scheduled": stage.sparse.grid.describe(),
                    "estimated_cost": stage.sparse.cost.describe(),
                }
            if stage.wgmma is not None:
                records[-1]["static_wgmma"] = {
                    "sites": [site.describe() for site in stats.matrix_sites],
                    "dynamic_warp_instructions_predicted": stage.wgmma.grid.issues,
                    "balance": group_balance(stage.wgmma).describe(),
                    "descriptor_reads": stage.wgmma.cost.refills.describe(),
                }
            if stage.flash is not None:
                records[-1]["static_attention"] = {
                    "butterfly_sites": [{"pc": pc, "word": word} for pc, word in stats.butterfly_sites],
                    "predicted_warp_shuffles": stage.flash.cost.shuffles,
                    "balance": flash_balance(stage.flash).describe(),
                }
            if stage.moe is not None:
                records[-1]["static_experts"] = stage.moe.cost.describe()
            if stage.norm is not None:
                records[-1]["static_normalization"] = {
                    "butterfly_sites": [{"pc": pc, "word": word} for pc, word in stats.butterfly_sites],
                    "predicted_lane_shuffles": stage.norm.cost.lane_shuffles,
                    "predicted_barriers": stage.norm.cost.barriers,
                    "predicted_traffic": stage.norm.cost.traffic.describe(),
                }
            if stage.dxa is not None:
                records[-1]["static_dxa"] = [
                    {"pc": pc, "word": word} for pc, word in stats.dxa_sites
                ]
        return records

    def batches(self) -> Iterator[dict]:
        """Attribute one counter delta to a fenced batch, never divide it among kernels."""
        for index, batch in enumerate(self.result.metrics.batches):
            entries = self._entries(batch)
            event = batch.event
            yield {
                "batch": index,
                "first": batch.first,
                "launches": batch.count,
                "entries": entries,
                "estimated_work": sum(e["estimated_work"] for e in entries),
                "queued_ns": event.queued_ns,
                "wait_ns": event.submit_ns - event.queued_ns,
                "prepare_ns": event.start_ns - event.submit_ns,
                "running_ns": event.end_ns - event.start_ns,
                "simx_max_mcycle_delta": batch.max_cycles,
                "simx_sum_minstret_delta": batch.instructions,
                "simx_active_cores": sum(d.minstret > 0 for d in batch.delta),
                "simx_core_cycles": [d.mcycle for d in batch.delta],
                "simx_core_instructions": [d.minstret for d in batch.delta],
            }

    def describe(self) -> dict:
        batches = list(self.batches())
        events = self.result.metrics.batches
        return {
            "format": "aigpu.simx-rv64.profile.v1",
            "module_sha256": self.module.digest(),
            "run_sha256": self.result.digest(),
            "mode": self.module.plan.options.mode.value,
            "counters": "cumulative per-core SimX base counters sampled at submission fences",
            "timestamps": "host profiling clock in nanoseconds",
            "first_queue_to_last_end_ns": events[-1].event.end_ns - events[0].event.queued_ns,
            "simx_total_instructions": sum(b.instructions for b in events),
            "simx_max_final_cycles": max(c.mcycle for c in events[-1].cumulative),
            "batches": batches,
        }

    def trace(self) -> dict:
        """Chrome/Perfetto trace. The time axis is the host clock, independent of MCYCLE."""
        events = [
            {"ph": "M", "name": "process_name", "pid": 1, "tid": 0,
             "args": {"name": "Vortex SimX host"}},
            {"ph": "M", "name": "thread_name", "pid": 1, "tid": 1,
             "args": {"name": "Native submissions"}},
        ]
        origin = self.result.metrics.batches[0].event.queued_ns
        for batch in self.batches():
            entries = batch["entries"]
            if len(entries) == 1:
                label = f"{entries[0]['node']} ({entries[0]['op']})"
            else:
                label = f"{batch['launches']} kernels"
            intervals = (
                ("wait", "queue dependencies", batch["wait_ns"]),
                ("prepare", "prepare command", batch["prepare_ns"]),
                ("running", label, batch["running_ns"]),
            )
            cursor = batch["queued_ns"] - origin
            for category, name, elapsed in intervals:
                args = batch if category == "running" else {"batch": batch["batch"]}
                events.append({
                    "name": name,
                    "cat": f"simx.host.{category}",
                    "ph": "X",
                    "pid": 1,
                    "tid": 1,
                    "ts": cursor / 1000,
                    "dur": elapsed / 1000,
                    "args": args,
                })
                cursor += elapsed
        return {
            "traceEvents": events,
            "displayTimeUnit": "ns",
            "otherData": {
                "origin_ns": origin,
                "module_sha256": self.module.digest(),
                "run_sha256": self.result.digest(),
            },
        }
