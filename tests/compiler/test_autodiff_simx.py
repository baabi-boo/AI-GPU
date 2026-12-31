# SPDX-License-Identifier: Apache-2.0
"""Opt-in real RV64 native checks of generated forward/backward graphs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, DType, Tensor, autodiff as ad, conv, rv64, simt


def classifier():
    b = Builder("grouped_classifier")
    x = b.input("images", (2, 2, 3, 3), "fp16")
    kernels = b.input("kernels", (2, 1, 2, 2), "fp16")
    bias = b.input("offsets", (2,))
    dense = b.input("classifier", (3, 8), "fp16", "column")
    logits = b.input("bias", (3,))
    image = b.op("conv2d", x, kernels, bias, groups=2)
    flat = b.op("reshape", b.op("cast", image, dtype="fp16"), shape=(2, 8))
    pred = b.op("matmul", flat, dense, logits, transpose_b=True)
    program = ad.vjp(b.finish(pred), [x, kernels, bias, dense, logits],
                     policy=ad.Policy(low_precision_products=True))
    warp = simt.WarpPolicy(staging="both", slots=2)
    return program, rv64.Options(block=8, max_blocks=1, conv=conv.Policy(warp), wmma=warp)


def decoder():
    b = Builder("attention_loss")
    q = b.input("queries", (1, 2, 2, 4))
    k = b.input("keys", (1, 1, 3, 4))
    v = b.input("values", (1, 1, 3, 3))
    mask = b.input("mask", (2, 3), "bool")
    gamma = b.input("scale", (4,))
    gain = b.input("cosine", (2, 2))
    shift = b.input("sine", (2, 2))
    x = b.op("layer_norm", q, gamma, epsilon=.0625)
    rotated = b.op("rope", x, gain, shift, interleaved=True)
    ctx = b.op("attention", rotated, k, v, mask, causal=True)
    loss = b.op("sum", b.op("square", ctx))
    program = ad.grad(b.finish(loss, ctx), (q, k, v, gamma, gain, shift), loss)
    return program, rv64.Options(block=8, max_blocks=1)


def sample(program):
    rng = np.random.default_rng(16)

    def data(t):
        if t.dtype == DType.BOOL:
            return Tensor.from_array([[True, True, False], [False, False, False]], t)
        return Tensor.from_array(rng.integers(-3, 4, size=t.shape)/4., t)

    args = {item.name: data(item.type) for item in program.source.inputs}
    seeds = {name: data(spec) for name, spec in program.seed_types.items()}
    return args, seeds


def run(t, root, env, session, case):
    program, options = case()
    inputs, seeds = sample(program)
    feed = program.feed(inputs, seeds)
    module = rv64.compile_native(program.graph, env, options, timeout_s=360)
    folder = root / case.__name__
    result = session.run(module, feed, folder, timeout_s=360)
    tolerance = rv64.Tolerance(1.e-5, 3.e-6) if case == decoder else rv64.Tolerance(0., 1.e-30)
    audit = rv64.verify_run(module, feed, folder, expected_sha256=result.digest(), tolerance=tolerance)
    outputs = program.split(result.outputs)
    t.assertEqual(set(outputs.gradients), set(program.request.wrt))
    t.assertEqual(set(outputs.forward), set(program.retained))
    t.assertTrue(all(np.isfinite(tensor.array()).all() for tensor in outputs.gradients.values()))
    if case == decoder:
        t.assertEqual(np.count_nonzero(outputs.gradients["queries"].array()[:, :, 1]), 0)
    tc = sum(bool(stage.conv or stage.wmma) for stage in module.plan.stages)
    t.assertEqual(tc, 6 if case == classifier else 0)
    profile = rv64.Profile(module, result).describe()
    print(json.dumps({
        "case": case.__name__, "manifest_sha256": program.digest,
        "stages": len(module.plan.stages), "wmma_stages": tc,
        "outputs": len(audit.comparisons), "gradients": len(outputs.gradients),
        "exact": sum(c.exact for c in audit.comparisons),
        "max_error": max(c.max_absolute_finite for c in audit.comparisons),
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("classifier", "decoder"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    t = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as root, rv64.Session(env, build_timeout_s=300) as session:
        for case in classifier, decoder:
            if args.case is None or args.case == case.__name__:
                run(t, Path(root), env, session, case)


if __name__ == "__main__":
    main()
