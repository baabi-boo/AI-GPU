# SPDX-License-Identifier: Apache-2.0
"""Opt-in SimX checks of routed expert images, partial tiles and missing-expert faults."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Tensor, moe, rv64
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from test_moe import compile_layer, example, mixed
from test_moe_bank import bank_example, miss
from test_mx_simx import command


def check_run(test, root, session, module, inputs):
    observed = session.run(module, inputs, root, timeout_s=240)
    report = rv64.verify_scheduled_run(module, inputs, root, expected_sha256=observed.digest())
    test.assertEqual(observed, report.result)
    test.assertTrue(all(c.exact for c in report.comparisons))
    check = rv64.compare_graph(module.plan.source, inputs, observed.outputs,
                               tolerance=rv64.Tolerance(3e-5, 1e-6))
    test.assertTrue(all(x.passed for x in check))
    profile = rv64.Profile(module, observed).describe()
    records = [entry["static_experts"] for batch in profile["batches"] for entry in batch["entries"]]
    test.assertEqual(records, [s.moe.cost.describe() for s in module.plan.stages])
    receipts = report.reference.experts
    test.assertEqual(len(receipts), len(records))
    for item, stage, inventory in zip(receipts, module.plan.stages, module.inventories, strict=True):
        item.receipt.check(stage.moe)
        test.assertEqual(dict(inventory.mix)["barrier"], 3)
    print(json.dumps({
        "case": root.name, "exact_scheduled": len(receipts),
        "selects": sum(row.receipt.route_visits for row in receipts),
        "stores": sum(row.receipt.stores for row in receipts),
        "products": sum(row.receipt.products for row in receipts),
        "barriers": sum(row.receipt.barriers for row in receipts),
        "max_source_error": max(c.max_absolute_finite for c in check),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)
    return report


def fault(test, target, session, module, inputs, expected):
    with test.assertRaises(ArithmeticFault):
        rv64.replay_scheduled(module.plan, inputs)
    with test.assertRaises(rv64.DeviceError) as caught:
        session.run(module, inputs, target, timeout_s=240)
    problem = caught.exception.progress.first_fault
    test.assertEqual(problem.code, expected)
    task = problem.cooperative_item(module.plan)
    test.assertTrue(task.selects)
    data = json.loads((target / "failure.json").read_bytes())
    test.assertEqual(data["first_fault_item"], json.loads(json.dumps(task.describe())))
    test.assertFalse((target / "outputs").exists())
    test.assertFalse((target / "run.json").exists())


def layers(test, root, env, session):
    graph, data = mixed()
    opts = compile_layer(graph).options
    original = rv64.compile_native(graph, env, opts, timeout_s=300)
    original.write(root / "mixed")
    module = rv64.Module.read(root / "mixed", expected_sha256=original.digest(), timeout_s=240)
    first = check_run(test, root / "network", session, module, data)
    inputs = root / "inputs"
    inputs.mkdir()
    for name, tensor in data.items():
        (inputs / (name+".bin")).write_bytes(tensor.data)
    listing = command(test, "inspect", root / "mixed", "--format", "expert-ir")
    test.assertIn("route.selected", listing)
    test.assertIn("route.full", listing)
    test.assertIn("route.external", listing)
    cli = command(test, "verify-scheduled", root / "mixed", "--inputs", inputs, "--run", root / "network")
    test.assertEqual(json.loads(cli), json.loads(json.dumps(first.describe())))
    for key, value, reason in (("alogits", np.nan, rv64.Fault.UNORDERED),
                               ("cids", -1, rv64.Fault.INDEX_BOUNDS)):
        changed = {**data, key: Tensor.splat(graph.types[key], value)}
        fault(test, root / key, session, module, changed, reason)
    result = session.run(module, data, timeout_s=240)
    test.assertEqual(result.outputs, first.result.outputs)
    print("Unordered logits, external ID fault and repeated session execution passed", flush=True)


def guarded(test, root, env, session):
    for router in ("full", "external"):
        graph, samples = bank_example(router)
        plan = compile_layer(graph, block=8, columns=1, hidden_tile=4, cache_tokens=False)
        selection = rv64.select_experts(plan, plan.stages[0], samples, policy=rv64.ExpertPolicy(1024))
        module = rv64.compile_native(selection.graph, env, selection.selected.options, timeout_s=300)
        test.assertEqual(module.plan.digest(), selection.selected.digest())
        fault(test, root / (router+"-absent"), session, module,
              miss(graph, samples[0]), rv64.Fault.INDEX_BOUNDS)
        for index, sample in enumerate(samples):
            target = root / (router+str(index))
            report = check_run(test, target, session, module, sample)
            actual = report.reference.experts[0]
            expected = selection.confirmations[index]
            test.assertEqual(actual.receipt.route_sha256, expected.route_sha256)
            test.assertEqual(actual.result_sha256, expected.result_sha256)
        print(f"{router} compacted {selection.reduction.saved_bytes} bytes, omitted expert rejected",
              flush=True)


def measure(test, root, env, session):
    graph, data = example(width=3, tokens=2, hidden=7, outputs=17, activation="relu")
    options = rv64.Options(block=8, moe=moe.Policy(hidden_tile=4, columns=2))
    variants = sweep(options, expert_columns=(1, 3))
    design = Design(graph, variants, Budget(compile_count=2), tolerance=rv64.Tolerance(3e-5, 1e-6))
    cache = rv64.Cache(root / "cache", env)
    directory = root / "study"
    report = tune(design, data, cache, session, directory, timeout_s=240)
    test.assertEqual({r.index for r in report.ordered}, {0, 1})
    checked = verify_measurement(design, data, directory, expected_sha256=report.digest(), timeout_s=240)
    test.assertEqual(checked, report)
    test.assertIsNotNone(checked.load(timeout_s=240).plan.stages[0].moe)
    print(json.dumps(report.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("network", "guarded", "measure"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    test = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as directory, rv64.Session(env, build_timeout_s=240) as session:
        root = Path(directory)
        for name, check in (("network", layers), ("guarded", guarded), ("measure", measure)):
            if args.case in (name, None):
                check(test, root, env, session)


if __name__ == "__main__":
    main()
