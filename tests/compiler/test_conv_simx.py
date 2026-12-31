# SPDX-License-Identifier: Apache-2.0
"""Opt-in implicit GEMM, grouped gradient and fault checks on the RV64 tile profile."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Tensor, conv, rv64, simt
from test_conv import build
from test_sparse_simx import failure


def check(t, root, session, module, args, *, source_exact=True):
    result = session.run(module, args, root, timeout_s=300)
    audit = rv64.verify_scheduled_run(module, args, root, expected_sha256=result.digest())
    t.assertEqual(audit.result, result)
    t.assertTrue(all(c.exact for c in audit.comparisons))
    profile = rv64.Profile(module, result).describe()
    entries = [s["static_convolution"] for batch in profile["batches"] for s in batch["entries"]
               if "static_convolution" in s]
    matrices = audit.reference.matrices
    t.assertTrue(matrices)
    for item, receipt in zip(entries, matrices, strict=True):
        t.assertTrue(receipt.spatial)
        t.assertEqual(item["dynamic_warp_instructions_predicted"], receipt.issued)
        t.assertEqual(item["estimated_cost"]["global_bytes"], receipt.traffic.bytes_read)
        t.assertEqual(item["implicit"]["materialized_activations_bytes"], 0)
    for stage, inventory in zip(module.plan.stages, module.inventories, strict=True):
        if stage.conv:
            staged = bool(stage.conv.allocation.staged)
            t.assertEqual(dict(inventory.mix).get("barrier", 0), 2 if staged else 0)
            site, = inventory.matrix_sites
            t.assertEqual(site.instruction, stage.conv.instruction)
    if source_exact:
        t.assertTrue(all(c.exact for c in rv64.compare_graph(module.plan.graph, args, result.outputs)))
    print(json.dumps({
        "case": root.name, "outputs": len(audit.comparisons), "schedule_exact": True,
        "matrices": len(matrices), "issued": audit.reference.issued, "stored": audit.reference.stored,
        "sum_minstret": profile["simx_total_instructions"],
        "max_mcycle": profile["simx_max_final_cycles"],
    }), flush=True)
    return audit


def training(t, root, env, session):
    graph, args = build(shape=(2, 4, 4, 5), kernel=(3, 3), dilation=(1, 1))
    warp = simt.WarpPolicy(simt.Rectangle(1, 2), staging="both", slots=2, producers=1)
    options = rv64.Options(block=24, max_blocks=1, conv=conv.Policy(warp))
    built = rv64.compile_native(graph, env, options, timeout_s=300)
    built.write(root / "module")
    module = rv64.Module.read(root / "module", expected_sha256=built.digest(), timeout_s=240)
    report = check(t, root / "training", session, module, args)
    t.assertEqual(len(report.reference.matrices), 3)
    t.assertEqual(len(report.comparisons), 4)
    bad = {**args, "w": Tensor.splat(args["w"].type, np.inf)}
    failure(t, session, root / "nonfinite", module, bad, rv64.Fault.NONFINITE_CAST)


def outer(t, root, env, session):
    graph, args = build(columns=("x", "w", "dy"), dtype="bf16", kernel=(3, 3), dilation=(1, 1))
    options = rv64.Options(block=8, conv=conv.Policy(simt.WarpPolicy(staging="direct"), "outer"))
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    report = check(t, root / "outer", session, module, args)
    t.assertEqual(len(report.reference.matrices), 3)
    # Generate contributions that lose low bits at each shared exponent reduction.
    rng = np.random.default_rng(417)
    for key in ("x", "w", "dy"):
        spec = args[key].type
        values = rng.uniform(-1., 1., spec.shape)*np.exp2(rng.integers(-21, 21, spec.shape))
        args[key] = Tensor.from_array(values, spec)
    report = check(t, root / "wide-range", session, module, args, source_exact=False)
    t.assertEqual(report.reference.ordered_folds, (graph.outputs[-1],))


def int8(t, root, env, session):
    graph, args = build(dtype="i8", shape=(2, 4, 3, 3), kernel=(3, 2),
                        dilation=(1, 1), activation="relu")
    options = rv64.Options(block=16, conv=conv.Policy(simt.WarpPolicy(staging="left")))
    module = rv64.compile_native(graph, env, options, timeout_s=300)
    result = check(t, root / "int8", session, module, args)
    t.assertEqual(len(result.reference.matrices), 1)
    bad = {k: Tensor.splat(v.type, 2147483647 if k == "bias" else 1) for k, v in args.items()}
    failure(t, session, root / "overflow", module, bad, rv64.Fault.INTEGER_OVERFLOW)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("training", "outer", "int8"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    t = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as folder, rv64.Session(env, build_timeout_s=240) as session:
        for fn in (training, outer, int8):
            if args.case is None or args.case == fn.__name__:
                fn(t, Path(folder), env, session)


if __name__ == "__main__":
    main()
