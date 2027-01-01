# SPDX-License-Identifier: Apache-2.0
"""Six ragged workloads and a multi-tile measurement run on a live RV64 SimX tile."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Tensor, rv64
import aigpu_triton as gpu
from aigpu_triton import ragged as r, tuning as t

TOLERANCE = rv64.Tolerance(rtol=3.e-5, atol=2.e-6)
SHAPE = r.Shape([3, 0, 1, 7, 4, 2])
OPERATIONS = (
    (r.Operation("moments"), "fp16"),
    (r.Operation("ranking", k=4), "bf16"),
    (r.Operation("softmax"), "fp32"),
    (r.Operation("derivative"), "bf16"),
    (r.Operation("prefix", reverse=True), "i8"),
    (r.Operation("inverse_cdf"), "i32"),
)


def fixture(op, dtype, shape=SHAPE, *, limits=r.Limits(), penalty=128, step=0):
    program = r.Program(shape, op, dtype, limits=limits, penalty=penalty)
    ports = program.inputs
    x = (np.arange(shape.elements, dtype="i4")+step) % 5
    fields = {}
    if op.kind is r.Kind.INVERSE_CDF:
        tickets = [x[shape.row(i)].sum()-1 for i in range(shape.rows)]
        fields["tickets"] = np.array(tickets, dtype="i4")
    elif op.kind is r.Kind.PREFIX:
        fields["resets"] = x == 0
        fields["seeds"] = Tensor.from_array(np.arange(shape.rows), ports["seeds"])
        x = x-3
    elif op.kind is r.Kind.DERIVATIVE:
        fields["gradients"] = np.arange(shape.elements, dtype="f4")/7
    return program.bind(Tensor.from_array(x, ports["data"]), **fields)


def modes(case, sim):
    for op, dtype in OPERATIONS:
        call = fixture(op, dtype)
        p = call.program
        config = p.config(fold_warps=2) if op.backend != "scan" else p.config(scan_chunk=2)
        options = config.options(p.specialize(0))
        run = r.execute(call, launch=sim.launch(options, compare=TOLERANCE, timeout_s=420))
        receipt = run.receipts[0]
        case.assertEqual(len(run.receipts), 1)
        check = r.check(call, run, tolerance=TOLERANCE)
        check.raise_for_error()
        replay = r.simulate(call, config=config)
        case.assertEqual(receipt.plan_sha256, replay.receipts[0].plan_sha256)
        case.assertGreater(run.instructions, 0)
        case.assertGreater(run.peak_tile_cycles, 0)
        case.assertTrue(receipt.native.compared)
        case.assertFalse(receipt.native.cache_hit)
        case.assertFalse(run.decisions)
        for key, value in run.outputs.items():
            case.assertTrue(rv64.compare_tensor(key, replay.outputs[key], value, TOLERANCE).passed)
        print(json.dumps({
            "operation": op.kind.value, "exact_oracle": check.exact, "elements": p.shape.elements,
            "outputs": len(run.outputs), "stages": len(receipt.rows.stages),
            "instructions": run.instructions, "cycles": run.peak_tile_cycles,
        }), flush=True)


def measured(case, sim, root):
    op, dtype = OPERATIONS[-1]
    limits = r.Limits(programs=2)
    first = fixture(op, dtype, limits=limits)
    second = fixture(op, dtype, limits=limits, step=2)
    config = first.program.config()
    tweaked = replace(config, scan_chunk=2, fold_chunk=2, fold_warps=2)
    policy = t.Policy(t.Budget(repetitions=1, builds=2))
    search = r.Search(t.Space([config, tweaked], policy=policy), representatives=2)
    backend = t.Tune(sim, t.Store(root/"records"), reuse="signature", timeout_s=420)
    for cached, call in enumerate((first, second)):
        launch = replace(backend, require_cached=bool(cached), require_measured=bool(cached))
        run = r.execute(call, launch=launch, search=search)
        case.assertTrue(r.check(call, run).exact)
        case.assertEqual(run.target, "tuned-simx-rv64")
        case.assertEqual(len(run.receipts), 3)
        case.assertEqual(len(run.decisions), 1)
        decision = run.decisions[0]
        case.assertEqual(decision.geometry, (2, 8))
        case.assertEqual(decision.hit, bool(cached))
        case.assertEqual(decision.same_cases, not cached)
        case.assertEqual(len(decision.selected), 2)
        case.assertEqual(decision.measurements, 4)
        case.assertTrue(all(x.native.compared and x.native.cache_hit for x in run.receipts))
        if cached:
            case.assertEqual(decision.key, before.key)
            case.assertEqual(before.study_sha256, decision.study_sha256)
        before = decision
        print(json.dumps({
            "calibration": decision.study_sha256, "hit": decision.hit,
            "winner": decision.winning_index, "trials": decision.measurements,
            "application_runs": len(run.receipts), "instructions": run.instructions,
        }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("all", "modes", "measured"), default="all")
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp:
        root = Path(tmp)
        with gpu.SimX(env, cache=root/"cache", build_timeout_s=420) as sim:
            if args.case != "measured":
                modes(case, sim)
            if args.case != "modes":
                measured(case, sim, root)


if __name__ == "__main__":
    main()
