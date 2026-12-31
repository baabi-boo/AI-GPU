# SPDX-License-Identifier: Apache-2.0
"""Opt-in online attention launches, physical replay and measurement on the RV64 tile."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, Tensor, flash, rv64, tile, wgmma
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from test_flash import arguments, chain, example
from test_flash_compact import short
from test_mx_simx import command


def suite():
    b = Builder("mixed_heads")
    outputs = []
    for i, (kind, order, q, k, d, v, mask, attrs) in enumerate((
        ("fp32", "column", 3, 11, 17, 13, "bool", dict(causal=True, window_left=3)),
        ("fp16", "row", 5, 3, 6, 9, "fp32", dict(window_right=0, window_left=1)),
        ("bf16", "column", 2, 4, 7, 5, None, {}),
    )):
        query = b.input(f"q{i}", (1, 6, q, d), kind, order)
        key = b.input(f"k{i}", (1, 2, k, d), kind, order)
        value = b.input(f"v{i}", (1, 2, k, v), kind, order)
        args = (query, key, value)
        if mask:
            args += (b.input(f"mask{i}", (q, k), mask, order),)
        outputs.append(b.op("attention", *args, name=f"out{i}", **attrs))
    graph = b.finish(*outputs)
    args = arguments(graph)
    for name, blocked in (("mask0", False), ("mask1", -np.inf)):
        mask = args[name].array().copy()
        mask[-1] = blocked
        args[name] = Tensor.from_array(mask, args[name].type)
    return graph, args


def projected():
    b = Builder("tfr_query")
    x = b.input("activations", (1, 2, 2, 8), "fp16")
    w = b.input("weights", (8, 7), "fp16")
    q = b.op("matmul", x, w)
    k = b.input("key", (1, 1, 5, 7))
    v = b.input("value", (1, 1, 5, 4))
    out = b.op("attention", q, k, v, name="result")
    graph = b.finish(out)
    return graph, arguments(graph)


def extreme():
    graph, args = example(heads=1, kv=1, queries=2, keys=4, width=1, values=2, mask=None)
    args["query"] = Tensor.splat(graph.types["query"], 1.)
    args["key"] = Tensor.from_array(np.array([-800., 0., 800., 800.]).reshape(1, 1, 4, 1),
                                    graph.types["key"])
    args["value"] = Tensor.from_array(np.array([[1., 2.], [-2., .5], [3.e38, 7.], [3.e38, 3.]])
                                      .reshape(1, 1, 4, 2), graph.types["value"])
    return graph, args


def run(case, env, session, root, tag, fixture, options):
    graph, inputs = fixture()
    area = root / tag
    area.mkdir()
    module = rv64.compile_native(graph, env, options, timeout_s=240)
    module.write(area / "module")
    loaded = rv64.Module.read(area / "module", expected_sha256=module.digest(), timeout_s=120)
    case.assertEqual(module.plan, loaded.plan)
    plan = loaded.plan
    programs = [stage.flash for stage in plan.stages if stage.flash]
    case.assertTrue(programs)
    sites = 0
    for stage, inventory in zip(plan.stages, loaded.inventories, strict=True):
        if stage.flash:
            inventory.check_attention()
            sites += len(inventory.butterfly_sites)
    transcript = area / "run"
    report = session.run(loaded, inputs, transcript, timeout_s=240)
    case.assertEqual(report.progress.failures, 0)
    case.assertEqual(report.progress.items, sum(s.items for s in plan.stages))
    tolerance = rv64.Tolerance(1e-5, 3e-7, True)
    # TFR projections can differ from a sequential scalar dot. The
    # combined replay uses the actual grouping in the projected case.
    if fixture is not projected:
        cpu = rv64.compare_graph(graph, inputs, report.outputs, tolerance=tolerance)
        case.assertTrue(all(item.passed for item in cpu))
    else:
        cpu = ()
        case.assertTrue(any(stage.wgmma for stage in plan.stages))
    verified = rv64.verify_flash_run(loaded, inputs, transcript, expected_sha256=report.digest(),
                                     tolerance=tolerance if fixture is chain else rv64.Tolerance())
    case.assertEqual(verified.result, report)
    summaries = verified.reference.attention
    case.assertEqual(len(summaries), len(programs))
    if fixture is suite:
        for item in summaries[:2]:
            case.assertGreater(item.receipt.empties, 0)
    elif fixture is chain:
        case.assertEqual(len(plan.stages), 1)
        case.assertTrue(np.isnan(report.outputs["result"].array()[:, :, 0, :]).all())
    elif fixture is short:
        case.assertTrue(any(stage.operation.kind == "reshape" for stage in plan.stages))
        case.assertTrue(all(t.type.shape == (2, 3, 7) for t in report.outputs.values()))
    elif fixture is extreme:
        output = report.outputs["context"].array()
        case.assertTrue(np.isfinite(output).all())
        np.testing.assert_array_equal(output[0, 0, :, 1], [5., 5.])
        case.assertGreater(summaries[0].receipt.underflows, 0)
    profile = rv64.Profile(loaded, report).describe()
    records = [entry["static_attention"] for batch in profile["batches"] for entry in batch["entries"]
               if "static_attention" in entry]
    case.assertEqual(sum(len(record["butterfly_sites"]) for record in records), sites)
    for prof, program in zip(records, programs, strict=True):
        case.assertEqual(prof["balance"], flash.balance(program).describe())
    if tag == "single":
        source = area / "inputs"
        source.mkdir()
        for name, value in inputs.items():
            (source / (name+".bin")).write_bytes(value.data)
        args = area / "module", "--sha256", loaded.digest()
        listing = command(case, "inspect", *args, "--format", "flash-ir")
        case.assertIn("online.rescale.f64", listing)
        cli = command(case, "verify-flash", *args, "--run", transcript, "--inputs", source,
                      "--run-sha256", report.digest())
        case.assertEqual(json.loads(cli), json.loads(json.dumps(verified.describe())))
    print(json.dumps({
        "case": tag,
        "linked_butterflies": sites,
        "output_elements": sum(item.elements for item in verified.comparisons),
        "online_replay_exact": [item.name for item in verified.comparisons if item.exact],
        "masked_scores": sum(item.receipt.masked for item in summaries),
        "empty_row_passes": sum(item.receipt.empties for item in summaries),
        "cpu_max_absolute": max((item.max_absolute_finite for item in cpu), default=None),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)


def measure(case, env, session, root):
    graph, inputs = example(heads=2, kv=1, queries=2, keys=5, width=8, values=4)
    settings = sweep(rv64.Options(block=16, flash=flash.Policy(2, 1)), slots=(1, 2))
    schedule = Design(graph, settings, Budget(compile_count=2), tolerance=rv64.Tolerance(2e-5, 1e-6))
    directory = root / "measure"
    cache = rv64.Cache(root / "cache", env)
    study = tune(schedule, inputs, cache, session, directory, timeout_s=240)
    case.assertEqual({item.index for item in study.ordered}, {0, 1})
    checked = verify_measurement(schedule, inputs, directory, expected_sha256=study.digest(), timeout_s=180)
    case.assertEqual(checked, study)
    module = checked.load(timeout_s=120)
    case.assertIsNotNone(module.plan.stages[0].flash)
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
        base = rv64.Options(block=32, max_blocks=2, flash=flash.Policy(8, 1, 2))
        run(case, env, session, root, "single", suite, base)
        triple = flash.Policy(2, 2, 2, slots=3, producers=2, traversal=tile.Traversal("grouped", 2))
        run(case, env, session, root, "producer", suite, replace(base, flash=triple))
        run(case, env, session, root, "fused", chain, replace(base, flash=flash.Policy(4, 2, 1, 2)))
        run(case, env, session, root, "promoted", short, replace(base, flash=flash.Policy(2, 1, 1)))
        run(case, env, session, root, "extreme", extreme,
            replace(base, block=8, flash=flash.Policy(1, 1, slots=3)))
        mixed = rv64.Options(block=16, mode="serial", max_blocks=1, flash=flash.Policy(2),
                             wgmma=wgmma.Policy(8, "block", "linear"))
        run(case, env, session, root, "projected", projected, mixed)
        measure(case, env, session, root)


if __name__ == "__main__":
    main()
