# SPDX-License-Identifier: Apache-2.0
"""Profile paired INT8 model launches and account for pad, reduction and failed work."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .dxa_audit import Audit, audit, check_output
from .dxa_job import Job, Launch
from .dxa_schedule import timeline
from .profile import Capture, Measures, Timeline, concurrency
from .records import check


def launch_timeline(launch: Launch) -> Timeline:
    return timeline(launch, f"Pair {launch.number}", {
        "run_id": launch.run_id,
        "outcome": "device_failure" if launch.failed else "complete",
        "useful_ops": launch.useful_ops,
        "submitted_bytes": launch.submitted,
        "host_elapsed_ns": launch.elapsed_ns,
    })


def _usage(job: Job, metrics: Measures) -> None:
    planned = 2 * job.shape.m * job.shape.k * job.shape.n
    accepted = sum(p.useful_ops for p in job.accepted)
    capacity = 1024 * len(job.accepted)
    dummy = 512 * sum(s.tile is None for p in job.accepted for s in p.slots)
    edge = capacity - accepted - dummy
    metrics.add("planned_ops", planned, "ops", "Work", "Requested multiply and add operations")
    metrics.add("accepted_ops", accepted, "ops", "Work", "Logical operations in checked frames")
    metrics.add("committed_ops", 0 if job.failed else planned, "ops", "Work",
                "Logical operations in the completed matrix")
    metrics.add("edge_padding_ops", edge, "ops", "Work", "Unused cells and depth lanes in useful tiles")
    metrics.add("dummy_ops", dummy, "ops", "Work", "Wholly unused tile slots in checked frames")
    metrics.add("planned_pairs", job.shape.pairs, "pairs", "Work", "Fresh processes required for the shape")
    metrics.add("launched", len(job.launches), "pairs", "Work", "Processes started")
    metrics.add("accepted", len(job.accepted), "pairs", "Work", "Fully checked pairs")
    metrics.add("failed", int(job.failed), "pairs", "Work", "Quarantined pairs")
    metrics.add("unlaunched", job.shape.pairs - len(job.launches), "pairs", "Work",
                "Planned pairs never started")
    metrics.ratio("packing_efficiency", accepted, capacity, "%", "Work",
                  "Useful fraction of the accepted tile capacity", scale=100)
    metrics.ratio("coverage", accepted, planned, "%", "Work",
                  "Fraction of requested operations with checked frames", scale=100)
    if not job.failed:
        depths = (job.shape.k + 15) // 16
        metrics.add("host_reduction", job.shape.m * job.shape.n * (depths - 1), "adds", "Work",
                    "Useful additions joining multiple depth slices per output")


def _transport(job: Job, metrics: Measures) -> None:
    slots = [s for p in job.launches for s in p.slots]
    submitted = sum(s.size for s in slots)
    live = sum(s.live_bytes for s in slots)
    decoded = 128 * len(slots)
    queries = sum(s.reads for s in slots)
    reads = sum(p.events["SIM"]["phy_reads"] for p in job.launches)
    writes = sum(p.events["SIM"]["phy_writes"] for p in job.launches)
    logical = 64 * (reads + writes)
    physical = 72 * (reads + writes)
    frames = sum(p.received for p in job.launches)
    delivered = sum(s.partial_bytes for p in job.accepted for s in p.slots)
    cycles = sum(p.cycles for p in job.launches)
    input_size = (job.shape.m + job.shape.n) * job.shape.k
    output_size = 0 if job.failed else 4 * job.shape.m * job.shape.n
    for key, value, description in (
        ("dense_input", input_size, "Dense A and B byte count"),
        ("expanded_input", live, "Operand bytes replicated across tile origins"),
        ("input_padding", decoded - live, "Zero fill including unused slots"),
        ("submitted", submitted, "Compressed bytes across all launches"),
        ("decoded", decoded, "Bytes decoded into input rows"),
        ("frame_bytes", frames, "Framed host bytes received"),
        ("partial_bytes", delivered, "Useful INT32 contributions including depth splits"),
        ("payload_padding", 128 * len(job.accepted) - delivered, "Checked output padding"),
        ("frame_headers", 72 * len(job.accepted), "Framing and identity fields"),
        ("dense_output", output_size, "Reported final output bytes"),
        ("logical_traffic", logical, "Nominal 64-byte data transfers including errors"),
        ("physical_traffic", physical, "Nominal 72-byte transfers including ECC and errors"),
        ("ecc_traffic", physical - logical, "Protection bytes in nominal transfers"),
    ):
        metrics.add(key, value, "B", "Traffic", description)
    metrics.add("phy_reads", reads, "beats", "Traffic", "All modeled reads including setup and verification")
    metrics.add("phy_writes", writes, "beats", "Traffic", "All modeled writes including setup")
    metrics.add("source_reads", queries, "beats", "Traffic", "Reads for aligned compressed fragments")
    metrics.add("other_reads", reads - queries, "beats", "Traffic", "Boot and verification reads")
    metrics.ratio("bytes_per_cycle", logical, cycles, "B/cycle", "Traffic",
                  "Nominal data bytes per modeled cycle")
    metrics.ratio("compression", decoded, submitted, "×", "Traffic", "Decoded bytes per submitted byte")
    metrics.ratio("fragment_fill", submitted, 8 * queries, "%", "Traffic",
                  "Average use of each eight-byte fragment slot", scale=100)
    metrics.ratio("source_byte_share", submitted, 64 * queries, "%", "Traffic",
                  "Compressed source bytes per data beat", scale=100)
    if not job.failed:
        metrics.ratio("replication", live, input_size, "×", "Traffic", "Tiled operand replication")
        metrics.ratio("io_amplification", physical, input_size + output_size, "×", "Traffic",
                      "Nominal wire bytes per dense input and output byte")
        metrics.ratio("intensity", 2 * job.shape.m * job.shape.k * job.shape.n, logical,
                      "ops/B", "Traffic", "Useful operations per nominal data byte")
    for i in range(2):
        half = slots[i::2]
        label = "first" if i == 0 else "second"
        metrics.add(f"{label}_reads", sum(s.reads for s in half), "beats", "Transport",
                    f"Reads for {label} members")
        metrics.add(f"{label}_stored", sum(s.deflate_type == 0 for s in half), "members", "Transport",
                    f"Stored initial blocks in {label} members")
        metrics.distribution(f"{label}_size", (s.size for s in half), "B", "Transport",
                             f"{label} member size")


def _timing(job: Job, metrics: Measures) -> None:
    all_cycles = sum(p.cycles for p in job.launches)
    child_ns = sum(p.elapsed_ns for p in job.launches)
    checked = sum(p.cycles for p in job.accepted)
    ops = sum(p.useful_ops for p in job.accepted)
    metrics.add("cycles", all_cycles, "cycles", "Model", "Sum of separate reset-local cycle counts")
    metrics.add("accepted_cycles", checked, "cycles", "Model", "Modeled cycles in complete pairs")
    metrics.add("discarded_cycles", all_cycles - checked, "cycles", "Model", "Cycles in a failed pair")
    metrics.ratio("pair_rate", ops, checked, "ops/cycle", "Model",
                  "Useful operations per cycle across checked pairs")
    if not job.failed:
        metrics.ratio("output_rate", job.shape.m * job.shape.n, all_cycles, "cells/cycle", "Model",
                      "Final INT32 cells per modeled cycle")
    metrics.distribution("pair_cycles", (p.cycles for p in job.accepted), "cycles", "Model",
                         "complete pair duration")
    metrics.add("host_elapsed", job.elapsed_ns, "ns", "Host", "Client elapsed time as recorded")
    metrics.add("children", child_ns, "ns", "Host", "Total child supervision time")
    metrics.add("outside_children", job.elapsed_ns - child_ns, "ns", "Host",
                "Client processing outside child execution")
    metrics.ratio("child_share", child_ns, job.elapsed_ns, "%", "Host",
                  "Host time in child supervision", scale=100)
    metrics.distribution("child_duration", (p.elapsed_ns for p in job.launches), "ns", "Host",
                         "child process duration")


def stages(timelines: tuple[Timeline, ...], metrics: Measures) -> None:
    phases = Counter()
    guard_cycles = Counter()
    latencies = []
    for track in timelines:
        durations = Counter()
        for event in track.intervals:
            if event.lane == "Pair phases":
                durations[event.category] += event.duration
        check(sum(durations.values()) == track.duration, "phase durations do not cover pair")
        phases.update(durations)
        reads = [e for e in track.intervals if e.category == "guard"]
        if reads:
            occupancy = concurrency(reads, track.duration)
            busy = sum(t for n, t in occupancy.items() if n)
            check(busy <= durations["source"], "guard transactions outside the feed")
            guard_cycles.update({1: occupancy.get(1, 0), 2: occupancy.get(2, 0)})
            latencies.extend(e.duration for e in reads)
    for category, ticks in sorted(phases.items()):
        metrics.add(f"phase.{category}", ticks, "cycles", "Phases",
                    f"Time between observed {category} boundaries across pairs")
    if latencies:
        active = sum(guard_cycles.values())
        metrics.add("guard_busy", active, "cycles", "Source guard",
                    "At least one outstanding second-source request")
        metrics.add("guard_overlap", guard_cycles[2], "cycles", "Source guard",
                    "Two outstanding second-source requests")
        metrics.add("source_without_guard", phases["source"] - active, "cycles", "Source guard",
                    "Source phase duration outside read intervals")
        metrics.ratio("guard_occupancy", sum(latencies), phases["source"], "reads", "Source guard",
                      "Time-weighted outstanding reads during the source phase")
        metrics.ratio("guard_overlap_share", guard_cycles[2], active, "%", "Source guard",
                      "Share of active guard cycles with two reads", scale=100)
        metrics.distribution("guard_latency", latencies, "cycles", "Source guard",
                             "guard request to payment latency")


def _audit_metrics(result: Audit, metrics: Measures) -> None:
    metrics.add("checked_members", result.members, "members", "Replay", "Hashed and decompressed members")
    metrics.add("checked_frame_cells", result.frame_cells, "cells", "Replay",
                "INT32 frame cells checked against reconstructed operands")
    metrics.add("diagnostic_cells", result.diagnostic_cells, "cells", "Replay",
                "Failed write cells checked only for diagnosis")
    metrics.add("checked_a", result.unique_a_bytes, "B", "Replay", "Distinct A bytes reconstructed")
    metrics.add("checked_b", result.unique_b_bytes, "B", "Replay", "Distinct B bytes reconstructed")
    metrics.add("checked_output", result.output_cells, "cells", "Replay", "Dense cells independently checked")


def capture(job: Job, *, traces: Path | None = None, output: Path | None = None) -> Capture:
    metrics = Measures()
    notes = [
        "Each pair starts a fresh model. Cycle zero is local to that pair.",
        "Intervals span named observations. The first payment includes boot and first-tile work.",
        "Host elapsed time excludes the model build. It is independent of modeled cycles.",
    ]
    if traces is not None:
        result = audit(job, traces, output)
        _audit_metrics(result, metrics)
        notes.append("Replayed the retained member, frame and diagnostic streams against this report.")
    else:
        if output is not None:
            check_output(job, output)
        notes.append("Report counters only. No retained model streams were checked.")
    if job.failed:
        notes.append("The final pair failed. Checked earlier pairs contribute no committed output.")
        if job.flags.error_revoke:
            notes.append("Both source permissions were revoked. TMEM and the write grant remain fenced.")
        if job.flags.failure:
            notes.append("The diagnostic requires reset before reuse.")
    elif output is None:
        notes.append("The published output file was not checked.")
    if job.flags.windows:
        notes.append("Final serializer markers are earliest bounds. Other loads are inferred from reissue.")
    tracks = tuple(launch_timeline(launch) for launch in job.launches)
    _usage(job, metrics)
    _transport(job, metrics)
    _timing(job, metrics)
    stages(tracks, metrics)
    attributes = {
        "m": job.shape.m, "k": job.shape.k, "n": job.shape.n,
        "encoding": job.encoding, "model_revision": job.model_revision,
        "elf_sha256": job.elf_sha256, "tool_sha256": job.tool_sha256,
        "a_sha256": job.a_sha256, "b_sha256": job.b_sha256,
        "replayed": traces is not None, "output_checked": output is not None,
    }
    if job.output_sha256:
        attributes["output_sha256"] = job.output_sha256
    return Capture("dxa", job.name, job.sha256,
                   "Signed INT8 paired file model with host tiling and depth reduction",
                   "device_failure" if job.failed else "complete",
                   attributes, metrics.finish(), tracks, tuple(notes))
