# SPDX-License-Identifier: Apache-2.0
"""Opt-in dense WGMMA issue, recovery, replay and actual timing on the RV64 tile."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import InvalidIR, Tensor, rv64, simt, tile, wgmma as wg
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from test_mx_simx import command
from test_rv64 import projection
from test_tile import overflow
from test_wgmma import policy
from test_wgmma_replay import mixed, rounding
from test_wmma import suite


def execute(case, env, session, root, tag, fixture, options):
    graph, inputs = fixture()
    path = root / tag
    path.mkdir()
    module = rv64.compile_native(graph, env, options, timeout_s=240)
    module.write(path / "module")
    loaded = rv64.Module.read(path / "module", expected_sha256=module.digest(), timeout_s=120)
    case.assertEqual(module.plan, loaded.plan)
    plan = loaded.plan
    programs = []
    words = []
    for stage, inventory in zip(plan.stages, loaded.inventories, strict=True):
        if stage.wgmma is None:
            case.assertNotIn("wgmma", dict(inventory.mix))
            continue
        p = stage.wgmma
        programs.append(p)
        case.assertTrue(inventory.matrix_sites)
        case.assertFalse(inventory.scale_sites)
        case.assertEqual(len(inventory.matrix_sites), dict(inventory.mix)["wgmma"])
        case.assertIn("barrier", dict(inventory.mix))
        for site in inventory.matrix_sites:
            case.assertEqual(site.instruction, p.instruction)
            words.append(f"0x{site.instruction.word:08x}")
        wrong = replace(p.instruction, accumulators=8 if p.grid.width != 8 else 16)
        with case.assertRaisesRegex(InvalidIR, "unexpected"):
            inventory.check_matrix(wrong)
        with case.assertRaises(InvalidIR):
            replace(inventory, matrix_sites=()).check_matrix(p.instruction)
    case.assertTrue(programs)
    result = session.run(loaded, inputs, path / "run", timeout_s=240)
    case.assertEqual(result.progress.threads, plan.completions)
    case.assertEqual(result.progress.items, sum(s.items for s in plan.stages))
    case.assertEqual(result.progress.failures, 0)
    # The inventory fixture contains SiLU and GELU epilogues evaluated by
    # different math libraries. Compare the remaining outputs bit for bit.
    tolerance = rv64.Tolerance(2e-5, 1e-6) if fixture is suite else rv64.Tolerance()
    verified = rv64.verify_tfr_run(loaded, inputs, path / "run", expected_sha256=result.digest(),
                                   tolerance=tolerance)
    case.assertEqual(verified.result, result)
    for comparison in verified.comparisons:
        if fixture is not suite or comparison.name not in ("out4", "out5"):
            case.assertTrue(comparison.exact)
    issues = sum(p.grid.issues for p in programs)
    profile = rv64.Profile(loaded, result).describe()
    records = [entry["static_wgmma"] for batch in profile["batches"] for entry in batch["entries"]
               if "static_wgmma" in entry]
    case.assertEqual(len(records), len(programs))
    case.assertEqual(sum(x["dynamic_warp_instructions_predicted"] for x in records), issues)
    for record, program in zip(records, programs, strict=True):
        case.assertEqual(record["descriptor_reads"], program.cost.refills.describe())
        case.assertEqual(record["balance"]["spread"]["destinations"]["total"],
                         program.product.operation.type.numel)
    if tag == "rounding":
        info = wg.inspect_dot(programs[0], inputs, {"m": 0, "n": 0})
        case.assertNotEqual(info.scalar_result, info.result)
        case.assertEqual(info.last.issued.word, 0x3ea28337)
        case.assertEqual(info.result, result.outputs["y"].array().item())
        common = path / "module", "--sha256", loaded.digest()
        asm = command(case, "inspect", *common, "--format", "wgmma-ir")
        case.assertIn("wgmma_sync", asm)
        source = path / "inputs"
        source.mkdir()
        for name, tensor in inputs.items():
            (source / f"{name}.bin").write_bytes(tensor.data)
        document = command(case, "verify-tfr", *common, "--inputs", source, "--run", path / "run",
                           "--run-sha256", result.digest())
        case.assertEqual(json.loads(document), json.loads(json.dumps(verified.describe())))
    if tag == "mixed":
        case.assertEqual(sum(bool(s.mx) for s in plan.stages), 1)
        case.assertEqual(verified, rv64.verify_mx_run(loaded, inputs, path / "run"))
    print(json.dumps({
        "case": tag,
        "wgmma_sites": words,
        "wgmma_issues_planned": issues,
        "wgmma_outputs": sum(p.product.operation.type.numel for p in programs),
        "exact_tensors": [c.name for c in verified.comparisons if c.exact],
        "max_finite_difference": max(c.max_absolute_finite for c in verified.comparisons),
        "local_bytes": max(p.storage.local_bytes for p in programs),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)


def recovery(case, env, session, root):
    graph, inputs = overflow()
    launch = policy(16, "register", "block", 1, 3)
    module = rv64.compile_native(graph, env, launch, timeout_s=180)
    path = root / "failure"
    with case.assertRaises(rv64.DeviceError) as failure:
        session.run(module, inputs, path, timeout_s=120)
    progress = failure.exception.progress
    case.assertEqual(progress.failures, 1)
    fault = progress.first_fault
    case.assertEqual(fault.code, rv64.Fault.INTEGER_OVERFLOW)
    task = fault.cooperative_item(module.plan)
    matrix = module.plan.stages[0].wgmma
    store = matrix.grid.owner({"m": 4, "n": 2})
    case.assertIn(store, task.destinations)
    case.assertEqual(task.grid_thread, fault.thread)
    case.assertFalse((path / "outputs").exists())
    case.assertFalse((path / "run.json").exists())
    report = json.loads((path / "failure.json").read_text())
    case.assertEqual(report["first_fault_item"], json.loads(json.dumps(task.describe())))
    inputs["bias"] = Tensor.splat(inputs["bias"].type, 3)
    result = session.run(module, inputs, timeout_s=120)
    case.assertEqual(result.outputs["y"], Tensor.splat(graph.types["y"], 1))
    print("WGMMA I32 overflow, store ownership, no output publication and recovery passed", flush=True)


def measurement(case, env, session, root):
    graph, inputs = projection()
    settings = sweep(policy(), a_sources=("register", "block"))
    design = Design(graph, settings, Budget(compile_count=2))
    path = root / "measurement"
    cache = rv64.Cache(root / "cache", env)
    study = tune(design, inputs, cache, session, path, timeout_s=240)
    case.assertEqual({item.index for item in study.ordered}, {0, 1})
    saved = verify_measurement(design, inputs, path, expected_sha256=study.digest(), timeout_s=120)
    case.assertEqual(saved, study)
    module = saved.load(timeout_s=120)
    case.assertTrue(any(s.wgmma for s in module.plan.stages))
    result = session.run(module, inputs, timeout_s=120)
    case.assertEqual(result.outputs["out"].data, bytes([7, 8, 8, 8] * 3))
    print(json.dumps(study.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=210) as session:
        root = Path(tmp)
        execute(case, env, session, root, "ss8", suite, policy(8, "block", "block", 0, 1))
        execute(case, env, session, root, "rs16", suite,
                policy(16, "register", "linear", 1, 4, tile.Traversal("grouped", 2)))
        execute(case, env, session, root, "ss32", suite,
                policy(32, "linear", "block", 2, 3, tile.Traversal("column")))
        execute(case, env, session, root, "rounding", rounding,
                replace(policy(8, "register", "block", 1, 2), mode="serial"))
        execute(case, env, session, root, "mixed", mixed,
                replace(policy(), mx=simt.WarpPolicy(producers=1, staging="both")))
        recovery(case, env, session, root)
        measurement(case, env, session, root)


if __name__ == "__main__":
    main()
