# SPDX-License-Identifier: Apache-2.0
"""Opt-in out-of-core contraction and RV64 merge checks."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Tensor, TensorType as T, frontend, rv64, simt, streaming as st
from aigpu_cc import autodiff as ad
from aigpu_cc.passes import einsum as es


def cases():
    gemm = es.Equation("ij,jk->ik", [T((2, 4), "fp16"), T((4, 4), "fp16", "column")])
    plan = st.Plan(gemm, {"j": 2, "k": 2}, gradients=True,
                   differentiation=ad.Policy(low_precision_products=True))
    warp = simt.WarpPolicy(staging="both", slots=2)
    yield "gemm", st.Native(plan, rv64.Options(block=8, max_blocks=1, wmma=warp))
    diagonal = es.Equation("ii,j->j", [T((3, 3), "bf16", "column"), T((4,), "fp32")])
    tiles = st.Plan(diagonal, {"i": 2}, gradients=True, export=st.Export(40, 7))
    yield "diagonal", st.Native(tiles, rv64.Options(block=8, max_blocks=1))


def sample(plan):
    rng = np.random.default_rng(113)
    return {
        arg.name: Tensor.from_array(rng.integers(1, 6, arg.type.shape)/4., arg.type)
        for arg in plan.inputs
    }


def run(test, root, cache, session, name, native):
    root.mkdir()
    plan = native.plan
    data = root/"data"
    frontend.write_checkpoint(data, sample(plan))
    expected = st.interpret(plan, data, root/"reference")
    with test.assertRaises(rv64.CacheMiss):
        native.run(data, root/"output", cache, session, timeout_s=420, require_cached=True)
    test.assertFalse((root/"output").exists())
    invocations = []
    receipt = native.run(data, root/"output", cache, session, timeout_s=420,
                         check=rv64.Tolerance(), observer=invocations.append)
    test.assertEqual([r.tile.index for r in invocations], list(range(plan.grid.count)))
    test.assertEqual(receipt.trace_sha256, invocations[-1].trace_sha256)
    test.assertEqual(receipt.trace_sha256, expected.trace_sha256)
    test.assertEqual(receipt.checkpoint.digests, expected.checkpoint.digests)
    receipt.verify(plan)
    check = st.check(plan, data, root/"output", tolerance=rv64.Tolerance(atol=1.e-30)).require()
    test.assertTrue(check.exact)
    total = receipt.total
    test.assertEqual(total.launches, native.launches)
    test.assertEqual(total.checked, total.raw_exact)
    test.assertEqual(total.checked, sum(len(x.graph.outputs)*x.count for x in plan.variants))
    test.assertGreater(total.instructions, 0)
    test.assertGreater(total.sum_peak_cycles, 0)
    test.assertEqual(len(receipt.images), plan.grid.variants)
    test.assertTrue(all(not i.hit for i in receipt.images))
    if name == "gemm":
        test.assertEqual(total.wmma, 3*plan.grid.count)
        test.assertGreaterEqual(receipt.images[0].matrix_sites, 3)
    else:
        test.assertEqual(receipt.tiles_per_variant, (1, 1))
        test.assertEqual(total.wmma, 0)
    repeated = native.run(data, root/"repeated", cache, session, timeout_s=420, require_cached=True)
    test.assertTrue(all(i.hit for i in repeated.images))
    test.assertEqual(repeated.total.checked, 0)
    test.assertEqual(repeated.trace_sha256, receipt.trace_sha256)
    repeated.verify(plan)
    print(json.dumps({
        "case": name,
        "variants": plan.grid.variants,
        "tiles": receipt.tiles_per_variant,
        "total": receipt.describe()["total"],
        "final_exact": len(check.comparisons),
        "cached_launches": repeated.total.launches,
        "trace_sha256": receipt.trace_sha256,
        "payload": plan.traffic.layout.payload,
    }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("gemm", "diagonal"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=420) as session:
        cache = rv64.Cache(Path(tmp)/"modules", env)
        for name, native in cases():
            if args.case is None or args.case == name:
                run(unittest.TestCase(), Path(tmp)/name, cache, session, name, native)


if __name__ == "__main__":
    main()
