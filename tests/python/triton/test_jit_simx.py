# SPDX-License-Identifier: Apache-2.0
"""Compile specialized block kernels and require real RV64 SimX readback."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_triton as gpu
from aigpu_cc import TensorType, rv64, simt
from test_examples import counts, grid, histogram, matmul, probabilities, product, saxpy, vector_copy


def show(case, report):
    case.assertEqual(report.target, "simx-rv64")
    case.assertTrue(report.comparisons)
    case.assertTrue(all(check.passed for check in report.comparisons))
    case.assertEqual(report.result.progress.failures, 0)
    metrics = report.describe()["metrics"]
    profile = report.profile.describe()
    case.assertEqual(profile["simx_total_instructions"], metrics["sum_minstret"])
    print(json.dumps({
        "kernel": report.compilation.graph.name,
        "programs": report.compilation.grid.size,
        "effects": len(report.compilation.effects),
        "encoded_dxa": len(report.compilation.transfers),
        "dxa_sites": sum(len(v.dxa_sites) for v in report.executable.module.inventories),
        "wmma_sites": sum(len(v.matrix_sites) for v in report.executable.module.inventories),
        "max_abs": max(check.max_absolute_finite for check in report.comparisons),
        "threads": report.result.progress.threads,
        "max_mcycle": metrics["max_core_mcycle"],
        "sum_minstret": metrics["sum_minstret"],
    }), flush=True)


def products(case, device, root):
    options = rv64.Options(block=16, max_blocks=2, wmma=simt.WarpPolicy(staging="both", producers=1))
    for kind in ("i1", "f2"):
        args, expected = product(kind=kind)
        destination = root / f"wmma-{kind}"
        launch = device.launch(options, compare=rv64.Tolerance(), writeback=True, destination=destination)
        report = matmul[grid](*args, launch=launch)
        np.testing.assert_array_equal(args[3], expected)
        case.assertTrue(all(item.exact for item in report.comparisons))
        show(case, report)
        compiled = report.compilation
        case.assertFalse(report.executable.cache_hit)
        module = report.executable.module
        case.assertEqual(sum(stage.wmma is not None for stage in module.plan.stages), 2)
        case.assertGreaterEqual(sum(len(v.matrix_sites) for v in module.inventories), 2)
        case.assertEqual(len(compiled.transfers), 4)
        issues = [stage.dxa for stage in module.plan.stages if stage.dxa is not None]
        case.assertEqual(len(issues), 4)
        case.assertEqual(sum(len(issue.words) for issue in issues), 20)
        case.assertGreaterEqual(sum(len(v.dxa_sites) for v in module.inventories), 4)
        inputs = compiled.inputs({"a": args[0], "b": args[1], "bias": args[2]})
        verified = rv64.verify_run(module, inputs, destination, expected_sha256=report.result.digest())
        case.assertEqual(compiled.outputs(verified.result.outputs), report.outputs)
        hit = device.compile(compiled, options, expected_module=module.digest())
        case.assertTrue(hit.cache_hit)
        case.assertEqual(hit.cache_key, report.executable.cache_key)
        replay = device.run(hit, inputs, compare=rv64.Tolerance(), require_cached=True)
        case.assertEqual(replay.outputs, report.outputs)
        archived = gpu.Archive.decode(gpu.Archive(compiled).encode()).variant
        path = root / f"capture-{kind}"
        launch = device.launch(options, compare=rv64.Tolerance(), require_cached=True)
        saved = gpu.capture(archived, inputs, path, launch=launch)
        checked = gpu.verify(archived, inputs, path, target="simx-rv64",
                             expected_sha256=saved.digest())
        case.assertEqual(checked.describe(), saved.describe())
        case.assertEqual(checked.outputs, report.outputs)
        case.assertEqual(checked.profile.describe(), saved.profile.describe())
        with case.assertRaisesRegex(gpu.LanguageError, "expected a reference"):
            gpu.verify(archived, inputs, path, target="reference")


def vectors(case, device):
    x = np.arange(27, dtype="f4") - 12
    y = np.linspace(-3, 5, 27, dtype="f4")
    output = np.zeros_like(y)
    launch = device.launch(compare=rv64.Tolerance(), writeback=True)
    report = saxpy[2](x, y, output, 2, 27, 16, launch=launch)
    np.testing.assert_array_equal(output, x*2+y)
    show(case, report)
    again = device.run(report.executable, {"x": y, "y": x, "alpha": -0.5}, compare=rv64.Tolerance())
    np.testing.assert_array_equal(again.outputs["result"].array(), x-y*0.5)
    copy_result = vector_copy[1](output, TensorType(output.shape, "fp32"), 27,
                                 launch=device.launch(compare=rv64.Tolerance()))
    np.testing.assert_array_equal(copy_result.outputs["result"].array(), output)
    show(case, copy_result)


def reductions(case, device):
    x = np.array([[1.0, 9.0, 4.0, 5.5, 3.0], [-8.0, -3.5, -5.0, -11.0, -7.0]], dtype="f4")
    output = np.empty_like(x)
    indices = np.empty(2, "i4")
    launch = device.launch(compare=rv64.Tolerance(2e-5, 1e-6), writeback=True)
    report = probabilities[2](x, output, indices, 5, 8, launch=launch)
    np.testing.assert_array_equal(indices, x.argmax(axis=1))
    scores = np.exp(x-x.max(axis=1, keepdims=True))
    np.testing.assert_allclose(output, scores/scores.sum(axis=1, keepdims=True), rtol=2e-5, atol=1e-6)
    show(case, report)
    args, (total, old) = counts(123, 5, 14)
    report = histogram[2](*args, width=8, count=14, bins=5, launch=launch)
    np.testing.assert_array_equal(args[0], total)
    np.testing.assert_array_equal(args[2], old)
    show(case, report)


def recovery(case, device):
    kernel = gpu.from_source("""
        def increment(x, y, width: tl.constexpr):
            offsets = tl.arange(0, width)
            tl.store(y + offsets, tl.load(x + offsets) + 1)
    """)
    x = np.array([0, 1, 2, 2**31-1], dtype="i4")
    y = np.full_like(x, -99)
    target = device.launch(compare=rv64.Tolerance(), writeback=True)
    with case.assertRaises(rv64.DeviceError) as error:
        kernel[1](x, y, 4, launch=target)
    case.assertEqual(error.exception.progress.first_fault.code, rv64.Fault.INTEGER_OVERFLOW)
    np.testing.assert_array_equal(y, [-99]*4)
    x[-1] = -2
    report = kernel[1](x, y, 4, launch=target)
    np.testing.assert_array_equal(y, x+1)
    case.assertTrue(report.executable.cache_hit)
    show(case, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp:
        root = Path(tmp)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=240) as device:
            for copier in (copy.copy, copy.deepcopy):
                with case.assertRaises(TypeError):
                    copier(device)
            products(case, device, root)
            vectors(case, device)
            reductions(case, device)
            recovery(case, device)
            case.assertEqual(len(device.cache.inventory().entries), 7)
        with case.assertRaisesRegex(gpu.LanguageError, "with block"):
            vectors(case, device)


if __name__ == "__main__":
    main()
