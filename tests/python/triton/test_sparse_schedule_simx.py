# SPDX-License-Identifier: Apache-2.0
"""Measure alternate sparse storage pipelines through the native JIT."""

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
from test_sparse_schedule import application


def compare(t, session, root):
    bound, args, expected, corpus = application()
    path = root / "projection"
    study = tuning.measure(session, corpus, path, timeout_s=300)
    checked = tuning.verify(corpus, path, expected_sha256=study.digest(), timeout_s=240)
    t.assertEqual(checked.digest(), study.digest())
    t.assertEqual(set(study.board.order), {0, 1})
    t.assertEqual(tuning.Contrast.compare(checked, 0, 1).same_readbacks, 1)
    feed = corpus.cases[0]
    observations = []
    for i, point in enumerate(checked.board.observations):
        index = point.trial.index
        image = dict(study.image(index).inventory)
        t.assertGreater(image["selector_load"], 0)
        t.assertEqual(image["wmma"], image["selector_load"])
        profile = study.profile(i, feed, timeout_s=240)
        run = path / variant_name(index) / point.trial.location
        report = rv64.verify_tfr_run(profile.module, feed.inputs, run, expected_sha256=point.run_sha256)
        t.assertEqual(report.result, profile.result)
        stage, = [s for s in profile.module.plan.stages if s.sparse]
        t.assertEqual(stage.sparse.storage.slots, index+1)
        t.assertEqual(stage.sparse.grid.producers, index)
        output = bound.design.compile(index).outputs(report.result.outputs)
        np.testing.assert_array_equal(output["y"].array(), expected)
        observations.append({
            "index": index,
            "storage": stage.sparse.storage.mode.value,
            "slots": stage.sparse.storage.slots,
            "wmma_sp": report.reference.issued,
            "sum_minstret": point.instructions,
            "max_mcycle": point.cycles,
        })
    t.assertTrue(tuning.load_winner(session, study).cache_hit)
    np.testing.assert_array_equal(args[4], np.full_like(expected, -321))
    print(json.dumps({"case": "sparse", "observations": observations, "winner": study.winner}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as folder:
        root = Path(folder)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=240) as session:
            compare(unittest.TestCase(), session, root)


if __name__ == "__main__":
    main()
