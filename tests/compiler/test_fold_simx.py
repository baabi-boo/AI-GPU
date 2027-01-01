# SPDX-License-Identifier: Apache-2.0
"""Native cooperative reductions, machine audit, fault recovery and measured design search."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, fold, reference, rv64, Tensor
from aigpu_cc.rv64.cli import main as command
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement


def mixed():
    b = Builder("fold_all")
    outputs = []
    values = {}
    rng = np.random.default_rng(3100)
    for dtype in ("fp32", "fp16", "bf16", "i32", "i8", "u8", "bool"):
        shape = (5, 37, 3)
        x = b.input(dtype, shape, dtype, layout="column")
        data = rng.integers(0, 5, shape)
        if dtype == "bool":
            data[0, :, 0] = 0
            data[0, :, 1] = 1
            data = data != 0
        elif dtype != "u8":
            data -= 2
        values[x] = Tensor.from_array(data, b.type(x))
        for kind in sorted(fold.SUPPORTED):
            if (kind in fold.LOGICAL) != (dtype == "bool"):
                continue
            if kind in ("mean", "variance") and b.type(x).dtype.integral:
                continue
            if kind in fold.INDEXED:
                attrs = {"axis": 1}
                if kind == "topk_indices":
                    attrs.update(k=4, largest=dtype in ("i8", "u8", "fp32"))
            else:
                attrs = {"axes": (0, 2), "keepdims": True}
                if kind == "variance":
                    attrs["correction"] = 3
            outputs.append(b.op(kind, x, name=f"{dtype}_{kind}", **attrs))
    return b.finish(*outputs), values


def statistics():
    b = Builder("statistics")
    x = b.input("x", (7, 137))
    v = b.op("variance", x, axes=(1,), correction=1)
    y = b.op("sum", x, axes=(1,), keepdims=True)
    z = b.op("mean", x, axes=(0, 1))
    one = b.op("argmin", y, axis=1)
    top = b.op("topk_indices", x, k=2, axis=1)
    rng = np.random.default_rng(114)
    data = rng.normal(100, 20, size=b.type(x).shape).astype("f4")
    data[0, :4] = [1.e+12, 1, -1.e+12, 1]
    return b.finish(v, y, z, top, one), {x: Tensor.from_array(data, b.type(x))}


def specials():
    b = Builder("raw")
    outputs, values = [], {}
    for dtype, nan, sign in (("bf16", 0x7fc1, 0x8000), ("fp16", 0x7e02, 0x8000),
                             ("fp32", 0x7fc00017, 0x80000000)):
        x = b.input(dtype, (5, 19), dtype)
        data = np.zeros((5, 19), dtype="<u2" if sign == 32768 else "<u4")
        data[0, 8] = nan
        data[0, 9] = (nan+1) | sign
        data[1, 18] = sign
        data[2, :18] = sign
        data[3, 3] = nan-7
        data[4, 4] = (nan+2) | sign
        values[x] = Tensor(b.type(x), data.tobytes())
        for kind in ("min", "max", "argmin", "argmax", "sum"):
            attrs = {"axis": -1} if kind in fold.INDEXED else {"axes": (-1,)}
            outputs.append(b.op(kind, x, **attrs))
    return b.finish(*outputs), values


def verify(case, root, env, session, tag, fixture, options):
    graph, inputs = fixture()
    module = rv64.compile_native(graph, env, options, timeout_s=420)
    directory = root/tag
    directory.mkdir()
    module.write(directory/"module")
    module = rv64.Module.read(directory/"module", expected_sha256=module.digest(), timeout_s=420)
    result = session.run(module, inputs, directory/"run", timeout_s=420)
    audit = rv64.verify_scheduled_run(module, inputs, directory/"run", expected_sha256=result.digest())
    case.assertTrue(all(item.exact for item in audit.comparisons))
    case.assertEqual(audit.result, result)
    case.assertEqual(audit.reference.describe()["reference"], "scheduled-fold-replay")
    case.assertEqual(len(module.plan.stages), len(audit.reference.reductions))
    if tag == "mixed":
        # The sums are small exact integers. Variance order is checked
        # above against the explicit butterfly replay.
        baseline = reference.evaluate(graph, inputs)
        for key in graph.outputs:
            if key.endswith("_variance"):
                np.testing.assert_allclose(result.outputs[key].array(), baseline[key].array(), rtol=3e-6)
            else:
                case.assertEqual(result.outputs[key], baseline[key])
    profile = rv64.Profile(module, result).describe()
    records = [entry["static_fold"] for batch in profile["batches"] for entry in batch["entries"]]
    case.assertEqual(len(records), len(module.plan.stages))
    for s, link, record in zip(module.plan.stages, module.inventories, records, strict=True):
        case.assertEqual(s.fold.butterfly_sites, len(link.butterfly_sites))
        case.assertEqual(dict(link.mix).get("barrier", 0), s.fold.fence_sites)
        case.assertEqual(s.fold.cost.work, record["estimate"]["work"])
        case.assertEqual(s.fold.butterfly_sites, len(record["butterfly_sites"]))
    if tag == "wide":
        printed = StringIO()
        with redirect_stdout(printed):
            status = command(["inspect", str(directory/"module"), "--sha256", module.digest(),
                              "--format", "fold-ir"])
        case.assertEqual(status, 0)
        case.assertIn("precision=fp64", printed.getvalue())
    print(json.dumps({
        "case": tag, "stages": len(module.plan.stages), "exact": len(audit.comparisons),
        "shuffle_sites": sum(len(i.butterfly_sites) for i in module.inventories),
        "instructions": profile["simx_total_instructions"], "cycles": profile["simx_max_final_cycles"],
    }), flush=True)


def faults(case, root, env, session):
    b = Builder("failures")
    x = b.input("x", (5, 37), "i32")
    y = b.input("y", (5, 37))
    graph = b.finish(b.op("sum", x, axes=(1,)), b.op("topk_indices", y, axis=1, k=3))
    inputs = {k.name: Tensor.splat(k.type, 2) for k in graph.inputs}
    opts = rv64.Options(fold=fold.Policy(warps=2, chunk=2), block=32, max_blocks=1)
    module = rv64.compile_native(graph, env, opts, timeout_s=420)
    for name, code in ((x, rv64.Fault.INTEGER_OVERFLOW), (y, rv64.Fault.UNORDERED)):
        array = inputs[name].array().copy()
        if name == x:
            array[4, 0] = 2**31-1
        else:
            array[4, 31] = np.nan
        target = root/("bad-"+name)
        supplied = {**inputs, name: Tensor.from_array(array, b.type(name))}
        with case.assertRaises(ArithmeticFault):
            rv64.replay_scheduled(module.plan, supplied)
        with case.assertRaises(rv64.DeviceError) as caught:
            session.run(module, supplied, target, timeout_s=420)
        error = caught.exception.progress.first_fault
        case.assertEqual(error.code, code)
        task = error.cooperative_item(module.plan)
        case.assertEqual(task.row, 4)
        case.assertEqual(task.worker, 0 if name == x else 15)
        report = json.loads((target/"failure.json").read_bytes())
        case.assertEqual(report["first_fault_item"], task.describe())
        case.assertFalse((target/"run.json").exists())
        case.assertFalse((target/"outputs").exists())
    result = session.run(module, inputs, timeout_s=420)
    case.assertEqual(result.outputs, reference.evaluate(graph, inputs))
    print("SUM overflow, unordered top-k, withheld outputs and recovery passed", flush=True)


def measure(case, root, env, session):
    b = Builder("tune")
    x = b.input("x", (5, 37))
    graph = b.finish(b.op("sum", x, axes=(1,)))
    inputs = {x: Tensor.splat(b.type(x), .25)}
    configs = sweep(rv64.Options(fold=fold.Policy()), fold_warps=(1, 2), chunks=(2,))
    design = Design(graph, configs, Budget(compile_count=2))
    path = root/"comparison"
    selected = tune(design, inputs, rv64.Cache(root/"cache", env), session, path, timeout_s=420)
    checked = verify_measurement(design, inputs, path, expected_sha256=selected.digest(), timeout_s=420)
    case.assertEqual(checked, selected)
    case.assertEqual({m.index for m in checked.ordered}, {0, 1})
    case.assertIn(checked.load(timeout_s=420).plan.stages[0].fold.grid.warps, (1, 2))
    print(json.dumps(checked.summary()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("mixed", "wide", "specials", "narrow", "faults", "measure"))
    args = parser.parse_args()
    case = unittest.TestCase()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=420) as session:
        root = Path(tmp)
        for tag, fixture, block, warps, chunk, wide in (
            ("mixed", mixed, 32, 2, 2, False),
            ("wide", statistics, 64, 8, 1, True),
            ("narrow", statistics, 24, 1, 4, False),
            ("specials", specials, 64, 4, 1, False),
        ):
            if args.case in (None, tag):
                options = rv64.Options(block=block, max_blocks=2, fold=fold.Policy(warps, chunk, wide))
                verify(case, root, env, session, tag, fixture, options)
        if args.case in (None, "faults"):
            faults(case, root, env, session)
        if args.case in (None, "measure"):
            measure(case, root, env, session)


if __name__ == "__main__":
    main()
