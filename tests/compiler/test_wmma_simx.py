# SPDX-License-Identifier: Apache-2.0
"""Live dense TCU kernel checks from a configured RV64 build directory."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc import InvalidIR, Tensor, rv64, simt, tile
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from aigpu_cc.rv64x import MatrixInstruction, MatrixType
from aigpu_cc.simt.trace import analyze
from aigpu_cc.tile.trace import Addresses
from test_rv64 import projection
from test_tile import overflow
from test_wmma import suite


def check_module(case, env, session, directory, tag, options, fixture):
    graph, inputs = fixture()
    compiled = rv64.compile_native(graph, env, options, timeout_s=300)
    compiled.write(directory / tag)
    module = rv64.Module.read(directory / tag, expected_sha256=compiled.digest())
    case.assertEqual(compiled.plan, module.plan)
    plan = module.plan
    storage = {name: slot.offset for name, slot in plan.scheduled.plan.storage.items()}
    words = []
    scheduled = 0
    local = 0
    for stage, entry, stats in zip(plan.stages, module.image.entries, module.inventories, strict=True):
        if not stage.wmma:
            case.assertFalse(stats.matrix_sites)
            continue
        matrix = stage.wmma
        case.assertEqual(matrix.grid.producers, options.wmma.producers)
        case.assertTrue(stats.matrix_sites)
        case.assertEqual(len(stats.matrix_sites), dict(stats.mix)["wmma"])
        scheduled += matrix.grid.matrix_ops
        local = max(local, stage.local_bytes)
        if stage.local_bytes:
            case.assertGreaterEqual(dict(stats.mix)["barrier"], 1)
        for site in stats.matrix_sites:
            case.assertTrue(entry.pc <= site.pc < entry.pc + entry.size)
            case.assertEqual(site.instruction, matrix.instruction)
            words.append(site.describe()["word"])
        addresses = Addresses.bind(matrix, storage)
        traffic = analyze(matrix, bases=addresses)
        case.assertTrue(traffic.complete)
        different = next(t for t in MatrixType if t != matrix.grid.kind)
        with case.assertRaisesRegex(InvalidIR, "unexpected WMMA"):
            stats.check_matrix(MatrixInstruction(different))
        with case.assertRaisesRegex(InvalidIR, "missing"):
            replace(stats, matrix_sites=()).check_matrix(matrix.instruction)
    case.assertTrue(words)
    output = directory / f"{tag}-run"
    result = session.run(module, inputs, output, timeout_s=300)
    checked = rv64.verify_run(module, inputs, output, tolerance=rv64.Tolerance(2e-5, 1e-6))
    case.assertEqual(result, checked.result)
    case.assertEqual(result.progress.threads, plan.completions)
    case.assertEqual(result.progress.items, sum(s.items for s in plan.stages))
    case.assertEqual(result.progress.failures, 0)
    case.assertTrue(all(item.passed for item in checked.comparisons))
    for item in checked.comparisons:
        if graph.types[item.name].dtype.integral:
            case.assertTrue(item.exact)
    profile = rv64.Profile(module, result).describe()
    records = [s["static_wmma"] for b in profile["batches"] for s in b["entries"]
               if "static_wmma" in s]
    case.assertEqual(sum(len(entry["sites"]) for entry in records), len(words))
    case.assertEqual(sum(entry["balance"]["spread"]["matrices"]["total"]
                         for entry in records), scheduled)
    print(json.dumps({
        "case": tag,
        "machine_sites": words,
        "planned_wmma": scheduled,
        "output_count": len(checked.comparisons),
        "exact": sum(item.exact for item in checked.comparisons),
        "max_abs_error": max(item.max_absolute_finite for item in checked.comparisons),
        "peak_local_bytes": local,
        "threads": result.progress.threads,
        "items": result.progress.items,
        "max_mcycle": profile["simx_max_final_cycles"],
        "sum_minstret": profile["simx_total_instructions"],
    }), flush=True)


def check_overflow(case, env, session, root):
    graph, inputs = overflow()
    policy = simt.WarpPolicy(staging="right", producers=1)
    options = rv64.Options(block=16, max_blocks=1, wmma=policy)
    module = rv64.compile_native(graph, env, options, timeout_s=180)
    report = root / "overflow"
    with case.assertRaises(rv64.DeviceError) as error:
        session.run(module, inputs, report)
    progress = error.exception.progress
    case.assertEqual(progress.failures, 1)
    fault = progress.first_fault
    case.assertEqual(fault.code, rv64.Fault.INTEGER_OVERFLOW)
    case.assertEqual(fault.stage, 1)
    task = fault.cooperative_item(module.plan)
    expected, _ = module.plan.stages[0].wmma.grid.owner({"m": 4, "n": 2})
    case.assertEqual(task, expected)
    case.assertTrue(task.consumer)
    case.assertEqual(task.grid_thread, fault.thread)
    case.assertTrue(any(store.output_byte == 56 for store in task.destinations))
    receipt = json.loads((report / "failure.json").read_text())
    case.assertEqual(receipt["first_fault_item"]["warp"], task.warp)
    case.assertFalse((report / "outputs").exists())
    inputs["bias"] = Tensor.splat(inputs["bias"].type, 3)
    recovered = session.run(module, inputs, root / "recovery")
    case.assertEqual(recovered.outputs["y"], Tensor.splat(graph.types["y"], 1))
    print("WMMA checked bias before ReLU, fault owner and recovery passed", flush=True)


def check_tuning(case, env, session, root):
    graph, inputs = projection()
    options = rv64.Options(block=16, max_blocks=2, wmma=simt.WarpPolicy(staging="both"))
    design = Design(graph, sweep(options, producers=(0, 1)), Budget(compile_count=2))
    path = root / "tuning"
    cache = rv64.Cache(root / "cache", env)
    trial = tune(design, inputs, cache, session, path, timeout_s=240)
    case.assertEqual({i.index for i in trial.ordered}, {0, 1})
    case.assertEqual(verify_measurement(design, inputs, path, expected_sha256=trial.digest()), trial)
    module = trial.load()
    case.assertEqual(module.plan.options, design.variants[trial.best.index])
    case.assertTrue(any(i.matrix_sites for i in module.inventories))
    case.assertEqual(session.run(module, inputs).outputs["out"].data, bytes([7, 8, 8, 8] * 3))
    print(json.dumps(trial.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    direct = simt.WarpPolicy(staging="direct", traversal=tile.Traversal("snake"))
    split = simt.WarpPolicy(simt.Rectangle(1, 2), tile.Traversal("grouped", 2),
                            staging="both", slots=2, producers=2)
    joint = simt.WarpPolicy(simt.Rectangle(2, 1), tile.Traversal("column"),
                            staging="left", slots=1, producers=1)
    with tempfile.TemporaryDirectory(dir=env.build) as temp:
        root = Path(temp)
        with rv64.Session(env, build_timeout_s=180) as session:
            check_module(case, env, session, root, "direct",
                         rv64.Options(wmma=direct, block=8, max_blocks=2, mode="serial"),
                         lambda: suite(smooth=True))
            check_module(case, env, session, root, "dedicated",
                         rv64.Options(wmma=split, block=32, max_blocks=2), suite)
            check_module(case, env, session, root, "mixed",
                         rv64.Options(wmma=joint, block=24, max_blocks=1), projection)
            check_overflow(case, env, session, root)
            check_tuning(case, env, session, root)


if __name__ == "__main__":
    main()
