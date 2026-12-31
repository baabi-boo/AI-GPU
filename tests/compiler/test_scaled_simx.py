# SPDX-License-Identifier: Apache-2.0
"""Opt-in native byte, scale, fault and result equivalence on the RV64 B2 tile."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, Tensor, lowp, rv64
from aigpu_cc.reference import evaluate


def inventory(seed=2644):
    rng = np.random.default_rng(seed)
    b = Builder("microscaling")
    inputs = {}
    outputs = []

    def source(name, values, dtype, *, column=False):
        tensor = Tensor.from_array(values, dtype=dtype, layout="column" if column else "row")
        inputs[name] = tensor
        return b.input(name, tensor.type)

    def op(kind, *args, **attrs):
        result = b.op(kind, *args, **attrs)
        outputs.append(result)
        return result

    def compress(value, kind, axis):
        common = {"axis": axis, "format": kind.value}
        code = op("block_scale", value, **common)
        data = op("block_quantize", value, code, **common)
        op("block_dequantize", data, code, **common, length=b.type(value).shape[axis])
        return data, code

    left = rng.normal(size=(2, 2, 35))
    left[0, 0, :6] = [0., -0., .25, .75, 1.25, 1.75]
    left[0, 0, 32:] = [2.**-127, -2.**-129, -2.**-149]
    left[1, 1, 32:] = [-0., 0., -0.]
    x = source("x", left, "fp32", column=True)
    y = source("y", rng.normal(size=(35, 3)), "bf16", column=True)
    modes = tuple(lowp.Format)
    for i, kind in enumerate(modes):
        other = modes[(i+1) % len(modes)]
        a, sa = compress(x, kind, -1)
        c, sc = compress(y, other, -2)
        op("dot_scaled", a, sa, c, sc, lhs_format=kind.value, rhs_format=other.value, length=35)
        op("dot_scaled", c, sc, a, sa, lhs_format=other.value, rhs_format=kind.value,
           length=35, transpose_a=True, transpose_b=True)

    edges = source("edges", [np.finfo("f4").max, -np.finfo("f4").max], "fp32")
    compress(edges, lowp.Format.MXFP8, -1)
    compress(edges, lowp.Format.NVFP4, -1)
    zeros = source("zeros", [-0., 0., -0.], "fp32")
    zero_scale = source("zero_scale", [0], "u8")
    op("block_quantize", zeros, zero_scale, format="nvfp4")
    # Direct, noncontiguous descriptors are independent of device quantization.
    weight = lowp.pack(Tensor.from_array(rng.normal(size=(2, 33)), dtype="fp16"), "mxfp6_e2m3")
    raw = source("raw", weight.values.array(), "u8", column=True)
    sf = source("sf", weight.scales.array(), "u8", column=True)
    op("block_dequantize", raw, sf, format="mxfp6_e2m3", length=33)
    return b.finish(*outputs), inputs


def validation():
    b = Builder("scales")
    inputs = {}
    results = []
    for name, kind, neutral in (("mx", "mxfp8", 127), ("nv", "nvfp4", 56)):
        inputs[name] = Tensor.from_array([1, 2], dtype="u8")
        inputs[name + "_scale"] = Tensor.from_array([neutral], dtype="u8")
        data = b.input(name, inputs[name].type)
        scales = b.input(name+"_scale", inputs[name+"_scale"].type)
        length = 2 if name == "mx" else 3
        results.append(b.op("block_dequantize", data, scales, format=kind, length=length))
        inputs[name + "_src"] = Tensor.from_array([1.] * length, dtype="fp32")
        source = b.input(name+"_src", inputs[name+"_src"].type)
        results.append(b.op("block_quantize", source, scales, format=kind))
    return b.finish(*results), inputs


def faults(case, device, environment, root):
    graph, valid = validation()
    module = rv64.compile_native(graph, environment, rv64.Options(block=8, max_blocks=1), timeout_s=180)
    for number, (name, data, expected) in enumerate((
        ("mx", [127, 2], rv64.Fault.NONFINITE_CAST),
        ("mx_scale", [255], rv64.Fault.INVALID_SCALE),
        ("nv_scale", [128], rv64.Fault.INVALID_SCALE),
        ("nv_scale", [0], rv64.Fault.INVALID_SCALE),
        ("nv", [1, 0x12], rv64.Fault.INVALID_PACKING),
        ("mx_src", [1., np.nan], rv64.Fault.NONFINITE_CAST),
    )):
        args = {**valid, name: Tensor.from_array(data, valid[name].type)}
        with case.assertRaises(ArithmeticFault):
            evaluate(graph, args)
        path = root / f"bad-{number}"
        with case.assertRaises(rv64.DeviceError) as error:
            device.run(module, args, path)
        detail = error.exception.progress.first_fault
        case.assertEqual(detail.code, expected)
        case.assertFalse((path / "outputs").exists())
        case.assertFalse((path / "run.json").exists())
        case.assertEqual(json.loads((path/"failure.json").read_bytes())["progress"]["first_fault"],
                         detail.describe())
    case.assertEqual(device.run(module, valid).outputs, evaluate(graph, valid))
    print("six malformed packed cases failed before publication, follow-up passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=180) as device:
        root = Path(tmp)
        graph, inputs = inventory()
        module = rv64.compile_native(graph, env, rv64.Options(block=16, max_blocks=2), timeout_s=300)
        result = device.run(module, inputs, root / "checks", timeout_s=240)
        replay = rv64.verify_run(module, inputs, root / "checks", expected_sha256=result.digest())
        case.assertEqual(len(replay.comparisons), len(graph.outputs))
        case.assertTrue(all(i.exact for i in replay.comparisons))
        case.assertFalse(any(i.matrix_sites for i in module.inventories))
        print(json.dumps({
            "exact": len(graph.outputs),
            "stages": len(module.plan.stages),
            "active_threads": result.progress.active,
            "instructions": result.metrics.describe()["sum_minstret"],
            "formats": [f.value for f in lowp.Format],
        }), flush=True)
        faults(case, device, env, root)


if __name__ == "__main__":
    main()
