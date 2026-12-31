# SPDX-License-Identifier: Apache-2.0
"""Opt-in native TFR WMMA, malformed inputs and measured selection on the B2 tile."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, mx, rv64, simt
from aigpu_cc.reference import evaluate
from aigpu_cc.rv64.cli import main as cli
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement
from aigpu_cc.tile import Traversal
from test_mx import add_product, direct, example, inventory, policy
from test_mx_replay import chained, corrupt, sensitive


def command(case, *argv):
    with redirect_stdout(StringIO()) as output:
        status = cli(list(map(str, argv)))
    case.assertEqual(status, 0)
    return output.getvalue()


def execute(case, device, env, root, tag, fixture, options, *, differences=()):
    graph, operands = fixture()
    directory = root / tag
    module_path = directory / "module"
    run = directory / "run"
    inputs = directory / "inputs"
    inputs.mkdir(parents=True)
    for name, tensor in operands.items():
        (inputs / f"{name}.bin").write_bytes(tensor.data)
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    module.write(module_path)
    checked = rv64.Module.read(module_path, expected_sha256=module.digest(), timeout_s=120)
    case.assertEqual(checked.plan, module.plan)
    cases = []
    for stage, entry in zip(checked.plan.stages, checked.inventories, strict=True):
        if stage.mx is None:
            case.assertFalse(entry.scale_sites)
            continue
        cases.append(stage)
        case.assertTrue(entry.matrix_sites)
        case.assertEqual(len(entry.matrix_sites)*2, len(entry.scale_sites))
        for index, site in enumerate(entry.matrix_sites):
            a, b = entry.scale_sites[2*index:2*index+2]
            case.assertEqual((a.pc+8, b.pc+4), (site.pc, site.pc))
            words = a.instruction.word, b.instruction.word, site.instruction.word
            case.assertEqual(mx.Sequence.decode(*words).matrix, stage.mx.instruction)
    case.assertTrue(cases)
    actual = device.run(checked, operands, run, timeout_s=300)
    verification = rv64.verify_mx_run(checked, operands, run, expected_sha256=actual.digest())
    case.assertEqual(actual, verification.result)
    case.assertTrue(all(check.exact for check in verification.comparisons))
    case.assertEqual(verification.reference.issued, sum(s.mx.grid.issued for s in cases))
    case.assertEqual(actual.progress.threads, checked.plan.completions)
    case.assertEqual(actual.progress.items, sum(s.items for s in checked.plan.stages))
    case.assertEqual(actual.progress.failures, 0)
    with case.assertRaises(InvalidIR):
        rv64.verify_mx_run(checked, operands, run, expected_sha256="0"*64)
    if differences:
        with case.assertRaises(rv64.Mismatch) as caught:
            rv64.verify_run(checked, operands, run)
        checks = caught.exception.comparisons
        case.assertEqual(sum(c.different_bits for c in checks), len(differences))
        for name, point, tfr, scalar in differences:
            comparison = next(c for c in checks if c.name == name)
            case.assertEqual(comparison.first_mismatch, point)
            case.assertEqual(float(actual.outputs[name].array()[point]), tfr)
            stage = next(s for s in cases if s.operation.name == name)
            values = rv64.mx_operands(checked.plan, operands, stage).outputs
            dot = mx.inspect_dot(stage.mx, values, point)
            case.assertEqual((dot.result, dot.scalar_fp32), (tfr, scalar))
            case.assertEqual(comparison.max_absolute_finite, abs(tfr-scalar))
    else:
        case.assertTrue(all(c.exact for c in rv64.verify_run(checked, operands, run).comparisons))
    profile = rv64.Profile(checked, actual).describe()
    records = [entry["static_mx"] for batch in profile["batches"] for entry in batch["entries"]
               if "static_mx" in entry]
    case.assertEqual(len(records), len(cases))
    for record, stage in zip(records, cases, strict=True):
        case.assertEqual(record["dynamic_warp_instructions_predicted"], stage.mx.grid.issued)
        case.assertEqual(record["balance"]["distribution"]["useful_products"]["total"],
                         stage.mx.product.products)
    if tag == "rounding":
        common = (module_path, "--sha256", checked.digest())
        listing = command(case, "inspect", *common, "--format", "mx-ir")
        case.assertEqual(listing.count("simt.dot_scaled"), len(cases))
        report = json.loads(command(case, "verify-mx", *common, "--inputs", inputs, "--run", run,
                                    "--run-sha256", actual.digest()))
        case.assertEqual(report, json.loads(json.dumps(verification.describe())))
    print(json.dumps({
        "case": tag,
        "outputs": len(verification.comparisons),
        "exact_mx": len(verification.comparisons),
        "different_from_scalar": len(differences),
        "compiled_load_sites": sum(len(i.scale_sites) for i in checked.inventories),
        "compiled_wmma_sites": sum(len(i.matrix_sites) for i in checked.inventories),
        "planned_wmma": verification.reference.issued,
        "launches": len(checked.plan.stages),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)


def validate(case, session, env, root):
    builder = Builder("faults")
    valid = {}
    a = add_product(builder, valid, "eight", "mxfp8", 1, 1, 8, transpose_b=True)
    b = add_product(builder, valid, "four", "nvfp4", 1, 1, 15, transpose_b=True)
    graph = builder.finish(a, b)
    launch = policy("both", 1, 1, 2, 2)
    module = rv64.compile_native(graph, env, launch, timeout_s=180)
    extreme = dict(valid)
    for key in ("a", "b"):
        extreme["eight_"+key] = Tensor(valid["eight_"+key].type, b"\x38"*8)
        extreme = corrupt(extreme, "eight_s"+key, 191)
    trials = (
        (corrupt(valid, "eight_a", 127), rv64.Fault.NONFINITE_CAST, False),
        (corrupt(valid, "eight_sb", 255), rv64.Fault.INVALID_SCALE, False),
        (corrupt(valid, "four_sa", 1), rv64.Fault.INVALID_SCALE, False),
        (corrupt(valid, "four_sb", 128), rv64.Fault.INVALID_SCALE, False),
        (corrupt(valid, "four_b", 0x11, offset=-1), rv64.Fault.INVALID_PACKING, False),
        (extreme, rv64.Fault.NONFINITE_CAST, True),
    )
    for index, (arguments, code, consumer) in enumerate(trials):
        with case.assertRaises(ArithmeticFault):
            rv64.replay_mx(module.plan, arguments)
        directory = root / f"bad-{index}"
        with case.assertRaises(rv64.DeviceError) as failure:
            session.run(module, arguments, directory, timeout_s=120)
        fault = failure.exception.progress.first_fault
        case.assertEqual(fault.code, code)
        item = fault.cooperative_item(module.plan)
        case.assertEqual(item.consumer, consumer)
        case.assertEqual(item.grid_thread, fault.thread)
        report = json.loads((directory / "failure.json").read_bytes())
        case.assertEqual(report["first_fault_item"], json.loads(json.dumps(item.describe())))
        case.assertFalse((directory / "run.json").exists())
        case.assertFalse((directory / "outputs").exists())
    good = corrupt(valid, "four_sa", 0)
    result = session.run(module, good, timeout_s=120)
    case.assertEqual(result.outputs, evaluate(graph, good))
    case.assertEqual(result.outputs["four"].data, bytes(4))
    print(f"{len(trials)} MX faults with producer/consumer attribution and zero-scale recovery passed", flush=True)


def compare_schedules(case, session, env, root):
    graph, inputs = example("mxfp4", 8, 12, 64, transpose_b=True)
    options = rv64.Options(mx=simt.WarpPolicy(), block=16, max_blocks=2)
    design = Design(graph, sweep(options, staging=("direct", "both")), Budget(compile_count=2))
    location = root / "tuning"
    study = tune(design, inputs, rv64.Cache(root / "cache", env), session, location, timeout_s=240)
    case.assertEqual({item.index for item in study.ordered}, {0, 1})
    reopened = verify_measurement(design, inputs, location, expected_sha256=study.digest(), timeout_s=240)
    case.assertEqual(reopened, study)
    fastest = reopened.load(timeout_s=120)
    case.assertTrue(fastest.inventories[0].scale_sites)
    outputs = session.run(fastest, inputs, timeout_s=120).outputs
    case.assertEqual(outputs, evaluate(graph, inputs))
    print(json.dumps(study.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=180) as session:
        root = Path(tmp)
        execute(case, session, env, root, "all", inventory,
                replace(policy(traversal=Traversal("grouped", 2)), max_blocks=2),
                differences=(("mxbf8", (2, 2), -14.536555290222168, -14.536556243896484),))
        execute(case, session, env, root, "rounding", sensitive, replace(direct(), mode="serial"),
                differences=(("mxfp8", (0, 0), 1533.5308837890625, 1533.531005859375),
                             ("mxbf8", (0, 0), 245744.546875, 245744.5625)))
        execute(case, session, env, root, "chain", chained, policy("right", 1, 1, 1, 1))
        validate(case, session, env, root)
        compare_schedules(case, session, env, root)


if __name__ == "__main__":
    main()
