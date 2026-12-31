# SPDX-License-Identifier: Apache-2.0
"""Opt-in two-of-four SimX images, register audits, arithmetic and fault checks."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, InvalidIR, Tensor, rv64, simt, sparse
from test_mx_simx import command
from test_sparse import example, network
from test_sparse_convert import trainable


def run(t, root, session, module, inputs):
    result = session.run(module, inputs, root, timeout_s=300)
    checked = rv64.verify_scheduled_run(module, inputs, root, expected_sha256=result.digest())
    t.assertEqual(checked.result, result)
    t.assertTrue(all(c.exact for c in checked.comparisons))
    profile = rv64.Profile(module, result).describe()
    entries = [s["static_sparse"] for batch in profile["batches"] for s in batch["entries"]
               if "static_sparse" in s]
    matrices = checked.reference.matrices
    t.assertEqual(len(entries), len(matrices))
    for item, receipt in zip(entries, matrices, strict=True):
        t.assertEqual(item["dynamic_warp_instructions_predicted"], receipt.issued)
        t.assertEqual(len(item["selector_loads"]), len(item["sites"]))
        t.assertEqual(receipt.traffic.metadata_loads, receipt.issued)
    print(json.dumps({
        "case": root.name, "outputs": len(checked.comparisons),
        "physical_replay_exact": all(c.exact for c in checked.comparisons),
        "issued": checked.reference.issued, "stored": checked.reference.stored,
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)
    return checked


def failure(t, session, directory, module, data, code):
    with t.assertRaises(ArithmeticFault):
        rv64.replay_tfr(module.plan, data)
    with t.assertRaises(rv64.DeviceError) as caught:
        session.run(module, data, directory, timeout_s=300)
    fault = caught.exception.progress.first_fault
    t.assertEqual(fault.code, code)
    task = fault.cooperative_item(module.plan)
    t.assertEqual(task.consumer, code == rv64.Fault.INTEGER_OVERFLOW)
    detail = json.loads((directory / "failure.json").read_bytes())
    t.assertEqual(detail["first_fault_item"], json.loads(json.dumps(task.describe())))
    for name in ("outputs", "run.json", "returned.bin"):
        t.assertFalse((directory / name).exists())
    print(f"rejected {code.name} at stage {fault.stage}, item {task.item}", flush=True)


def mixed(t, root, env, session):
    graph, data = network()
    options = rv64.Options(block=24, max_blocks=1,
                           sparse=simt.WarpPolicy(simt.Rectangle(1, 2), staging="both", producers=1, slots=2))
    built = rv64.compile_native(graph, env, options, timeout_s=300)
    built.write(root / "mixed")
    module = rv64.Module.read(root / "mixed", expected_sha256=built.digest(), timeout_s=240)
    report = run(t, root / "valid", session, module, data)
    t.assertEqual(report.reference.issued, 36)
    t.assertTrue(all(c.exact for c in rv64.compare_graph(graph, data, report.result.outputs)))
    for stage, inventory in zip(module.plan.stages, module.inventories, strict=True):
        instructions = stage.sparse.instruction
        t.assertEqual(dict(inventory.mix)["barrier"], 2)
        t.assertEqual(dict(inventory.mix)["selector_load"], 1)
        site, = inventory.selector_sites
        t.assertEqual(site.instruction.matrix, instructions)
        t.assertEqual(inventory.matrix_sites[0].pc, site.pc+4)
        bad = replace(inventory, selector_sites=(replace(site, pc=site.pc-4),))
        with t.assertRaisesRegex(InvalidIR, "metadata bundle"):
            bad.check_matrix(instructions)
    listing = command(t, "inspect", root / "mixed", "--format", "sparse-ir")
    t.assertEqual(listing.count("wmma_sp"), 4)
    folder = root / "inputs"
    folder.mkdir()
    for name, tensor in data.items():
        (folder / (name+".bin")).write_bytes(tensor.data)
    replay = command(t, "verify-tfr", root / "mixed", "--run", root / "valid", "--inputs", folder)
    t.assertEqual(json.loads(replay)["sparse_elements"], 560)
    mutable = data["imasks"].array().copy()
    mutable[-1, -1] = 9  # two-hot but outside the final K=3 group
    bad = {**data, "imasks": Tensor.from_array(mutable, data["imasks"].type)}
    failure(t, session, root / "mask", module, bad, rv64.Fault.INVALID_PACKING)
    bad = dict(data)
    for name in ("ia", "ib"):
        bad[name] = Tensor.splat(data[name].type, 1)
    bad["ibias"] = Tensor.splat(data["ibias"].type, 2147483647)
    failure(t, session, root / "overflow", module, bad, rv64.Fault.INTEGER_OVERFLOW)


def direct(t, root, env, session):
    p, samples = trainable()
    options = rv64.Options(block=8, sparse=simt.WarpPolicy(staging="direct"))
    choice = rv64.select_sparse(p, samples[:1], validation=samples[1:], fit=sparse.FitPolicy(True),
                                policy=rv64.SparsePolicy(require_saving=True), options=options)
    module = rv64.compile_native(choice.checked_graph(), env, options, timeout_s=300)
    t.assertEqual(module.plan.digest(), choice.plan.digest())
    for i, feed in enumerate(samples):
        report = run(t, root / f"calibrated-{i}", session, module, feed)
        checks = rv64.compare_graph(p.graph, feed, report.result.outputs)
        t.assertTrue(all(c.exact for c in checks))
    print(f"retained {choice.conversion.bytes_saved} fewer constant bytes", flush=True)


def poison(t, root, env, session):
    graph, data = example(dtype="fp16", k=4, m=2, n=1, bias=False)
    data["a"] = Tensor.from_array([[1., 2.], [2., 1.]], dtype="fp16")
    data["b"] = Tensor.from_array([[4.], [7.], [np.inf], [np.nan]], dtype="fp16")
    data["masks"] = Tensor.splat(data["masks"].type, 3)
    options = rv64.Options(block=8, sparse=simt.WarpPolicy(staging="right"))
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    observed = run(t, root / "unselected-nonfinite", session, module, data)
    np.testing.assert_array_equal(observed.result.outputs["result"].array(), [[18.], [15.]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("mixed", "direct", "poison"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    t = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as folder, rv64.Session(env, build_timeout_s=240) as session:
        for fn in (mixed, direct, poison):
            if args.case is None or args.case == fn.__name__:
                fn(t, Path(folder), env, session)


if __name__ == "__main__":
    main()
