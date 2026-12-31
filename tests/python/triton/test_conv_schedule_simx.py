# SPDX-License-Identifier: Apache-2.0
"""Measure direct and staged implicit convolution training kernels on RV64 SimX."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import rv64
import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_triton.tuning.study import variant_name
from test_conv_schedule import application


def measure(t, session, root):
    bound, args, expected, corpus = application()
    path = root / "training"
    study = tuning.measure(session, corpus, path, timeout_s=300)
    checked = tuning.verify(corpus, path, expected_sha256=study.digest(), timeout_s=240)
    t.assertEqual(checked.digest(), study.digest())
    t.assertEqual(set(study.board.order), {0, 1})
    t.assertEqual(tuning.Contrast.compare(checked, 0, 1).same_readbacks, 1)
    observations = []
    feed = corpus.cases[0]
    for i, point in enumerate(checked.board.observations):
        index = point.trial.index
        profile = study.profile(i, feed, timeout_s=240)
        run = path / variant_name(index) / point.trial.location
        report = rv64.verify_tfr_run(profile.module, feed.inputs, run, expected_sha256=point.run_sha256)
        t.assertEqual(report.result, profile.result)
        matrices = [s.conv for s in profile.module.plan.stages if s.conv]
        t.assertEqual(len(matrices), 3)
        t.assertTrue(all(m.grid.producers == index for m in matrices))
        t.assertTrue(all(m.mapping.order.value == ("outer", "spatial")[index] for m in matrices))
        output = bound.design.compile(index).outputs(report.result.outputs)
        t.assertEqual(set(output), set(expected))
        for key, value in expected.items():
            np.testing.assert_array_equal(output[key].array(), value)
        observations.append({
            "index": index, "producer_warps": matrices[0].grid.producers,
            "convolutions": len(matrices), "wmma": report.reference.issued,
            "sum_minstret": point.instructions, "max_mcycle": point.cycles,
        })
    t.assertTrue(tuning.load_winner(session, study).cache_hit)
    t.assertTrue(all((value == -111).all() for value in args[4:7]))
    print(json.dumps({"case": "adjoints", "observations": observations, "winner": study.winner}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as folder:
        root = Path(folder)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=240) as session:
            measure(unittest.TestCase(), session, root)


if __name__ == "__main__":
    main()
