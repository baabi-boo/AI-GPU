# SPDX-License-Identifier: Apache-2.0
"""Compare supported gzip modes on identical signed inputs and decoded tile images."""

from dataclasses import replace
import json
import os
import platform
import resource
from statistics import median
import zlib

from dxa_int8_cases import Case, need, seeded, sha
from dxa_int8_rtl import _workload
from dxa_gemm.model import open_model

WARM_ROUNDS = 8
MODES = ("stored", "fixed")


def _cases():
    full = seeded("dense", 4, 16, 8, 0x597A)
    yield full
    for keep in (2, 1):
        # Shift the nonzero lanes at different rates across the two operands.
        a = bytes(full.a[16*r+t] if (t-r-t//4) % 4 < keep else 0
                  for r in range(4) for t in range(16))
        b = bytes(full.b[8*t+c] if (t-c-2*(t//4)) % 4 < keep else 0
                  for t in range(16) for c in range(8))
        need(sum(map(bool, a)) == 16*keep and sum(map(bool, b)) == 32*keep, "sparse mask lost nonzero data")
        yield Case(f"keep-{keep}-of-4", 4, 16, 8, a, b)
    yield seeded("depth-tail", 4, 19, 8, 0xA179)


def _distribution(values):
    return dict(min=min(values), median=median(values), max=max(values))


def _paired(samples, quantity):
    def series(mode):
        rows = [row for row in samples if row["encoding"] == mode]
        need([row["round"] for row in rows] == list(range(1, WARM_ROUNDS+1)), "missing warm trial")
        return [r[quantity] if quantity in r else r["observed"][quantity] for r in rows]

    stored, fixed = map(series, MODES)
    return dict(stored=_distribution(stored), fixed=_distribution(fixed),
                fixed_minus_stored=_distribution([b-a for a, b in zip(stored, fixed, strict=True)]))


def _sample(args, evidence, model, identities, base, index, order, encoding, *, tail_suite=False):
    fault = index == (4 if tail_suite else WARM_ROUNDS+1)
    phase = "failure" if fault else "warm" if index else "first"
    case = replace(base, encoding=encoding, name=f"{base.name}-{index:02d}-{encoding}")
    pair = len(base.positions())//2 if fault else None
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    trace = _workload(args, evidence, case, model, identities, pair)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    sample = evidence["workloads"][-1]
    cpu_s = after.ru_utime-before.ru_utime + after.ru_stime-before.ru_stime
    raw = (trace.parent / "report.json").read_bytes()
    need(sha(raw) == sample["report_sha256"], "comparison report changed")
    report = json.loads(raw)
    slots = [slot for run in report["runs"] for slot in run["slots"]]
    accepted = [slot for slot in slots if "payload_sha256" in slot]
    useful_output = sum(4*s["logical"]["m"]*s["logical"]["n"] for s in accepted)
    observed = sample["observed"]
    need(len(accepted) == 2*observed["complete_pairs"]
         and report["output_bytes"] == (0 if fault else 4*base.m*base.n), "payload accounting")
    sample.update(case=base.name, phase=phase, round=index, order=order,
                  children_cpu_us=round(cpu_s*1e6), children_peak_kib_so_far=after.ru_maxrss,
                  deflate_types=[s["deflate_type"] for s in slots],
                  accepted_payload_bytes=64*len(accepted), useful_partial_bytes=useful_output,
                  dense_output_bytes=report["output_bytes"])
    if encoding == "tail":
        sample["deflate_blocks"] = [s["deflate_blocks"] for s in slots]
    if tail_suite:
        sample["encoded_sha256"] = [s["gzip_sha256"] for s in slots]
    # Compare every decoded input and accepted partial, including the error boundary.
    return (sample["output_sha256"], tuple(s["input_sha256"] for s in slots),
            tuple(s["payload_sha256"] for s in accepted), observed["read_errors"],
            observed["useful_ops"], observed["padding_ops"])


def compare_encodings(args, evidence):
    cases = list(_cases())
    affinity = sorted(os.sched_getaffinity(0))
    evidence.update(workload="gzip modes on identical decoded data", affinity=affinity,
                    platform=platform.platform(), zlib=zlib.ZLIB_RUNTIME_VERSION,
                    warm_rounds=WARM_ROUNDS, workloads=[], inputs={}, warm_summary={})
    for case in cases:
        evidence["inputs"][case.name] = dict(
            shape=case.dims, construction_seed=case.seed if case.seed is not None else 0x597A,
            a_sha256=sha(case.a), b_sha256=sha(case.b), operand_bytes=len(case.a)+len(case.b),
            nonzero_a=sum(map(bool, case.a)), nonzero_b=sum(map(bool, case.b)))
    identities, references = set(), {}
    with open_model(args.model) as model:
        evidence["model"] = model.identity
        for index in range(WARM_ROUNDS+2):
            for j, case in enumerate(cases):
                modes = MODES if (index+j) % 2 == 0 else MODES[::-1]
                for order, mode in enumerate(modes, 1):
                    need(sorted(os.sched_getaffinity(0)) == affinity, "driver affinity changed")
                    result = _sample(args, evidence, model, identities, case, index, order, mode)
                    key = case.name, index == WARM_ROUNDS+1
                    need(references.setdefault(key, result) == result, f"work or output drifted for {key}")
    need(evidence["model_starts"] == len(identities) == 100, "incorrect comparison launch count")
    metrics = ("call_wall_ns", "elapsed_host_ns", "elapsed_children_ns", "children_cpu_us",
               "cycles", "phy_reads", "phy_writes", "phy_paid", "submitted_bytes", "decoded_bytes",
               "useful_ops", "padding_ops", "accepted_payload_bytes", "useful_partial_bytes", "dense_output_bytes")
    for case in cases:
        warm = [r for r in evidence["workloads"] if r["case"] == case.name and r["phase"] == "warm"]
        evidence["warm_summary"][case.name] = {quantity: _paired(warm, quantity) for quantity in metrics}
        delta = evidence["warm_summary"][case.name]["cycles"]["fixed_minus_stored"]["median"]
        print(f"{case.name} median paired cycle difference (fixed minus stored) {delta:+g}")


TAIL_MODES = (*MODES, "tail")


def _tail_summary(warm, key):
    values = {}
    for mode in TAIL_MODES:
        rows = [r for r in warm if r["encoding"] == mode]
        need([r["round"] for r in rows] == [1, 2, 3] and sorted(r["order"] for r in rows) == [1, 2, 3],
             "incomplete tail comparison or unbalanced order")
        values[mode] = [r[key] if key in r else r["observed"][key] for r in rows]
    result = {mode: _distribution(series) for mode, series in values.items()}
    lower = list(map(min, values["stored"], values["fixed"]))
    delta = [trial-base for trial, base in zip(values["tail"], lower, strict=True)]
    result["tail_minus_lower"] = _distribution(delta)
    if min(lower) > 0:
        result["change_percent"] = _distribution([100*d/base for d, base in zip(delta, lower, strict=True)])
    return result


def compare_tails(args, evidence):
    """Three alternatives per input, one first trial, a balanced rotation and a final-pair failure."""
    cases = (seeded("short", 4, 5, 8, 0x63a8), seeded("edges", 3, 7, 5, 0x7324),
             seeded("two-depths", 4, 19, 8, 0xA179), Case("uniform", 4, 16, 8, b"\x80"*64, b"\x80"*128))
    affinity = sorted(os.sched_getaffinity(0))
    evidence.update(workload="tail, stored and fixed on identical decoded tiles", affinity=affinity,
                    platform=platform.platform(), zlib=zlib.ZLIB_RUNTIME_VERSION,
                    warm_rounds=3, workloads=[], inputs={}, warm_summary={})
    for case in cases:
        evidence["inputs"][case.name] = dict(shape=case.dims, seed=case.seed, a_sha256=sha(case.a),
                                              b_sha256=sha(case.b), operand_bytes=len(case.a)+len(case.b))
    identities, references, encoded, forms = set(), {}, {}, set()
    with open_model(args.model) as model:
        evidence["model"] = model.identity
        for index in range(5):
            for j, case in enumerate(cases):
                rotation = (index+j) % len(TAIL_MODES)
                modes = TAIL_MODES[rotation:] + TAIL_MODES[:rotation]
                for order, mode in enumerate(modes, 1):
                    need(sorted(os.sched_getaffinity(0)) == affinity, "driver affinity changed")
                    result = _sample(args, evidence, model, identities, case, index, order, mode, tail_suite=True)
                    sample = evidence["workloads"][-1]
                    members = sample["encoded_sha256"]
                    need(encoded.setdefault((case.name, mode), members) == members, "gzip members changed")
                    key = case.name, index == 4
                    need(references.setdefault(key, result) == result, f"work or output drifted for {key}")
                    if mode == "tail":
                        arrangement = sample["deflate_blocks"]
                        need(case.name == "uniform" or ["stored", "fixed"] in arrangement,
                             "expected a real zero suffix on this workload")
                        forms.update(map(tuple, arrangement))
    need(evidence["model_starts"] == len(identities) == 75, "incorrect tail comparison launch count")
    need(forms == {("stored",), ("fixed",), ("stored", "fixed")}, "incomplete tail comparison")
    for case in cases:
        warm = [r for r in evidence["workloads"] if r["case"] == case.name and r["phase"] == "warm"]
        metrics = ("cycles", "submitted_bytes", "phy_reads", "phy_paid", "elapsed_children_ns",
                   "children_cpu_us", "call_wall_ns")
        summary = {key: _tail_summary(warm, key) for key in metrics}
        evidence["warm_summary"][case.name] = summary
        percent = summary["cycles"]["change_percent"]["median"]
        print(f"{case.name} median cycle change versus the faster alternative {percent:+.3f}%")
