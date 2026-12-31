# SPDX-License-Identifier: Apache-2.0
"""Opt-in RV64 CTA application builds and execution from a configured build root."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc import Tensor, rv64, tile
from aigpu_cc.rv64.tile_cli import assembly
from aigpu_cc.tile.locality import analyze
from aigpu_cc.tile.trace import Addresses
from test_rv64 import projection
from test_tile import overflow, suite


def exercise(case, env, session, root, name, source, options):
    graph, inputs = source()
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    module.write(root / name)
    restored = rv64.Module.read(root / name, expected_sha256=module.digest())
    case.assertEqual(restored.plan, module.plan)
    case.assertEqual(restored.files, module.files)
    staged = [stage for stage in module.plan.stages if stage.tile]
    case.assertTrue(staged)
    case.assertEqual(assembly(restored.plan).count("tile.matmul @"), len(staged))
    found = 0
    for stage, entry in zip(restored.plan.stages, restored.inventories):
        case.assertEqual(stage.symbol, entry.name)
        if stage.tile:
            found += dict(entry.mix).get("barrier", 0)
            case.assertEqual(stage.local_bytes, stage.tile.candidate.shared.bytes)
            case.assertGreater(stage.local_bytes, 0)
            storage = module.plan.scheduled.plan.storage
            addresses = Addresses.bind(stage.tile, {n: s.offset for n, s in storage.items()})
            traffic = analyze(stage.tile, bases=addresses)
            case.assertTrue(traffic.complete)
    case.assertGreaterEqual(found, len(staged))
    report = root / f"{name}-run"
    result = session.run(restored, inputs, report, timeout_s=240)
    checked = rv64.verify_run(restored, inputs, report, tolerance=rv64.Tolerance(2e-5, 1e-6))
    case.assertEqual(result, checked.result)
    case.assertEqual(result.progress.failures, 0)
    case.assertEqual(result.progress.items, sum(s.items for s in restored.plan.stages))
    case.assertEqual(result.progress.threads, module.plan.completions)
    case.assertTrue(all(c.passed for c in checked.comparisons))
    case.assertEqual(len(result.metrics.batches), len(restored.plan.batches))
    batches = rv64.Profile(restored, result).describe()["batches"]
    print(json.dumps({
        "name": name,
        "outputs": len(checked.comparisons),
        "bit_exact": sum(c.exact for c in checked.comparisons),
        "max_absolute": max(c.max_absolute_finite for c in checked.comparisons),
        "cooperative_products": len(staged),
        "static_barriers": found,
        "sum_minstret": sum(b["simx_sum_minstret_delta"] for b in batches),
        "max_mcycle": max(b["simx_max_mcycle_delta"] for b in batches),
        "progress": asdict(result.progress),
    }), flush=True)


def fault(case, env, session, root):
    graph, inputs = overflow()
    policy = tile.TilePolicy(shape=tile.Shape(1, 1, 2, 1, 1), traversal=tile.Traversal("column"))
    options = rv64.Options(block=8, max_blocks=1, tiling=policy)
    module = rv64.compile_native(graph, env, options, timeout_s=180)
    report = root / "fault"
    with case.assertRaises(rv64.DeviceError) as error:
        session.run(module, inputs, report)
    observed = error.exception.progress
    case.assertEqual(observed.failures, 1)
    case.assertEqual(observed.first_fault.code, rv64.Fault.INTEGER_OVERFLOW)
    case.assertEqual(observed.first_fault.stage, 1)
    case.assertEqual(observed.first_fault.thread, 2)
    case.assertEqual(observed.first_fault.item, 18)
    stores = observed.first_fault.cooperative_item(module.plan).destinations
    case.assertEqual([value.coordinates for value in stores], [(4, 2)])
    details = json.loads((report / "failure.json").read_text())
    case.assertEqual(details["first_fault_item"]["destinations"][0]["output_byte"], 56)
    case.assertFalse((report / "outputs").exists())
    case.assertFalse((report / "run.json").exists())
    inputs["bias"] = Tensor.splat(inputs["bias"].type, 3)
    result = session.run(module, inputs, root / "recovery")
    case.assertEqual(result.outputs["y"], Tensor.splat(graph.types["y"], 1))
    print("tiled overflow before ReLU and recovery passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", default=Path.cwd(), type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    two = tile.TilePolicy(shape=tile.Shape(2, 1, 2, 1, 3), slots=2,
                          traversal=tile.Traversal("grouped", 2))
    single = tile.TilePolicy(shape=tile.Shape(3, 1, 1, 2, 4), layout="linear",
                             traversal=tile.Traversal("snake"))
    tuned = tile.TilePolicy(layout="conflict_free", shortlist=6)
    with tempfile.TemporaryDirectory(dir=env.build) as directory:
        root = Path(directory)
        with rv64.Session(env, build_timeout_s=180) as session:
            exercise(case, env, session, root, "grouped", suite,
                     rv64.Options(block=16, max_blocks=3, tiling=two))
            exercise(case, env, session, root, "serial", suite,
                     rv64.Options(block=24, max_blocks=8, mode="serial", tiling=single))
            exercise(case, env, session, root, "auto", projection,
                     rv64.Options(block=16, max_blocks=2, tiling=tuned))
            fault(case, env, session, root)


if __name__ == "__main__":
    main()
