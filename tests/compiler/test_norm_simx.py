# SPDX-License-Identifier: Apache-2.0
"""Opt-in RV64 normalization and packed plane tests on the eight-lane SimX tile."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, Tensor, lowp, norm, rv64
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from test_mx_simx import command
from test_norm import add, arguments, example


def grouped():
    b = Builder("mixed_precision")
    outputs = []
    for i, spec in enumerate((
        dict(shape=(3, 37), kind="fp16", order="column", output="dynamic", fmt="mxfp6_e2m3"),
        dict(shape=(5, 2, 17), axis=-2, kind="bf16", order="column", output="fixed"),
        dict(shape=(2, 19), mode="rms_norm", output="dynamic", fmt="nvfp4"),
        dict(shape=(3, 9), kind="fp16", order="column", output="i8", residual=False),
        dict(shape=(3, 11), kind="fp16", order="column", output="float"),
        dict(shape=(3, 17), order="column", output="float", residual=False),
    )):
        outputs.extend(add(b, "m"+str(i), **spec))
    graph = b.finish(*outputs)
    return graph, arguments(graph)


def packed():
    b = Builder("packing")
    outputs = []
    for i, fmt in enumerate(lowp.Format):
        outputs.extend(add(b, f"case{i}", shape=(2, 2, 3+i*4), fmt=fmt.value,
                           mode="rms_norm" if i%2 else "layer_norm", output="dynamic", axis=1))
    graph = b.finish(*outputs)
    return graph, arguments(graph)


def ordered():
    b = Builder("warp_totals")
    outputs = []
    for i, size in enumerate((5, 64, 67)):
        outputs.extend(add(b, f"o{i}", shape=(3, size), residual=False, affine=0,
                           output=("u8", "float", "dynamic")[i], mode="rms_norm"))
    graph = b.finish(*outputs)
    return graph, arguments(graph)


def run(case, env, session, root, name, fixture, options):
    directory = root / name
    directory.mkdir()
    graph, args = fixture()
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    module.write(directory / "module")
    checked = rv64.Module.read(directory / "module", expected_sha256=module.digest(), timeout_s=120)
    sites = fences = 0
    for stage, entry in zip(module.plan.stages, checked.inventories):
        case.assertIsNotNone(stage.norm)
        program = stage.norm
        barriers = sum(e.phase is norm.Phase.SYNC for e in program.candidate.events)
        case.assertEqual(dict(entry.mix).get("barrier", 0), barriers)
        sites += len(entry.butterfly_sites)
        fences += barriers
    capture = directory / "run"
    actual = session.run(checked, args, capture, timeout_s=240)
    verified = rv64.verify_scheduled_run(checked, args, capture, expected_sha256=actual.digest())
    case.assertEqual(verified.result, actual)
    case.assertTrue(all(c.exact for c in verified.comparisons))
    summary = verified.reference.normalization
    case.assertEqual(len(summary), len(module.plan.stages))
    profile = rv64.Profile(module, actual).describe()
    records = [item["static_normalization"] for batch in profile["batches"] for item in batch["entries"]]
    case.assertEqual(sum(len(s["butterfly_sites"]) for s in records), sites)
    for item, stage in zip(records, module.plan.stages):
        case.assertEqual(item["predicted_traffic"], stage.norm.cost.traffic.describe())
    ordinary = rv64.compare_graph(graph, args, actual.outputs, tolerance=rv64.Tolerance(2e-5, 1e-6))
    case.assertTrue(all(c.passed for c in ordinary))
    if fixture is grouped:
        inputs = directory / "inputs"
        inputs.mkdir()
        for key, tensor in args.items():
            (inputs / (key+".bin")).write_bytes(tensor.data)
        paths = directory / "module", "--sha256", module.digest()
        listing = command(case, "inspect", *paths, "--format", "norm-ir")
        case.assertIn("pack.mxfp6_e2m3", listing)
        cli = command(case, "verify-scheduled", *paths, "--inputs", inputs, "--run", capture,
                      "--run-sha256", actual.digest())
        case.assertEqual(json.loads(cli), json.loads(json.dumps(verified.describe())))
    print(json.dumps({
        "case": name,
        "stages": len(summary),
        "outputs_bit_exact": len(verified.comparisons),
        "normalized_features": sum(s.width*s.rows for s in summary),
        "butterfly_sites": sites,
        "fence_sites": fences,
        "source_max_absolute": max(c.max_absolute_finite for c in ordinary),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)


def failures(case, env, session, root):
    b = Builder("faults")
    outputs = []
    for label, output in (("integer", "i8"), ("packed", "fixed"), ("computed", "dynamic")):
        outputs.extend(add(b, label, shape=(1, 3), output=output, affine=0, residual=False))
    outputs.extend(add(b, "unit", shape=(1, 1), output="fixed", mode="rms_norm", residual=False))
    graph = b.finish(*outputs)
    args = arguments(graph)
    options = rv64.Options(block=16, norm=norm.Policy("tree", 2, "input"))
    module = rv64.compile_native(graph, env, options, timeout_s=240)
    for i, (key, value, fault) in enumerate((
        ("integerquant", 0., rv64.Fault.INVALID_SCALE),
        ("integerx", np.inf, rv64.Fault.NONFINITE_CAST),
        ("packedfixed", 255, rv64.Fault.INVALID_SCALE),
        ("computedx", np.nan, rv64.Fault.NONFINITE_CAST),
    )):
        feeds = {**args, key: Tensor.splat(graph.types[key], value)}
        target = root / f"failed-{i}"
        with case.assertRaises(ArithmeticFault):
            rv64.replay_scheduled(module.plan, feeds)
        with case.assertRaises(rv64.DeviceError) as caught:
            session.run(module, feeds, target, timeout_s=180)
        error = caught.exception.progress.first_fault
        case.assertEqual(error.code, fault)
        task = error.cooperative_item(module.plan)
        case.assertEqual(task.row, 0)
        data = json.loads((target / "failure.json").read_bytes())
        case.assertEqual(data["first_fault_item"], task.describe())
        case.assertFalse((target / "outputs").exists())
        case.assertFalse((target / "run.json").exists())
    result = session.run(module, args, timeout_s=180)
    case.assertEqual(result.outputs, rv64.replay_scheduled(module.plan, args).outputs)
    print("Four normalization fault reports, withheld outputs and subsequent recovery passed", flush=True)


def measure(case, env, session, root):
    graph, inputs = example(shape=(3, 7), output="float")
    configs = sweep(rv64.Options(block=16, norm=norm.Policy("tree", 2)), caches=("input", "stream"))
    design = Design(graph, configs, Budget(compile_count=2), tolerance=rv64.Tolerance(2e-5, 1e-6))
    directory = root / "measure"
    cache = rv64.Cache(root / "cache", env)
    study = tune(design, inputs, cache, session, directory, timeout_s=240)
    case.assertEqual({item.index for item in study.ordered}, {0, 1})
    checked = verify_measurement(design, inputs, directory, expected_sha256=study.digest(), timeout_s=180)
    case.assertEqual(checked, study)
    case.assertIsNotNone(checked.load(timeout_s=120).plan.stages[0].norm)
    print(json.dumps(study.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("wide", "tree", "ordered", "faults", "measure"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=240) as session:
        root = Path(tmp)
        for tag, fixture, warps, cache, width in (
            ("wide", grouped, 2, "input", 32),
            ("tree", packed, 4, "both", 64),
            ("ordered", ordered, 8, "stream", 64),
        ):
            if args.case in (None, tag):
                opts = rv64.Options(block=width, max_blocks=2, norm=norm.Policy(tag, warps, cache))
                run(case, env, session, root, tag, fixture, opts)
        if args.case in (None, "faults"):
            failures(case, env, session, root)
        if args.case in (None, "measure"):
            measure(case, env, session, root)


if __name__ == "__main__":
    main()
