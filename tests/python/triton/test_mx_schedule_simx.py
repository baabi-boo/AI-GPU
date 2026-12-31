# SPDX-License-Identifier: Apache-2.0
"""Opt-in compiled DSL race with a measured scaled TFR candidate."""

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
from test_mx_schedule import application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as temp:
        root = Path(temp)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=180) as session:
            bound, inputs, expected, corpus = application()
            directory = root / "projection"
            study = tuning.measure(session, corpus, directory, timeout_s=240)
            reopened = tuning.verify(corpus, directory, expected_sha256=study.digest(), timeout_s=240)
            case.assertEqual(reopened.digest(), study.digest())
            case.assertEqual(set(study.board.order), {0, 1})
            scalar, scaled = (dict(study.image(i).inventory) for i in range(2))
            case.assertNotIn("scale_load", scalar)
            case.assertEqual(scalar["wmma"], 0)
            case.assertEqual(scaled["scale_load"], 2*scaled["wmma"])
            case.assertGreaterEqual(scaled["wmma"], 1)
            contrast = tuning.Contrast.compare(study, 0, 1)
            case.assertEqual(contrast.pairs, 1)
            case.assertEqual(contrast.same_readbacks, 1)
            observations = study.board.observations
            ordinal = next(i for i, item in enumerate(observations) if item.trial.index == 1)
            item = observations[ordinal]
            inputs_case = corpus.cases[0]
            profile = study.profile(ordinal, inputs_case, timeout_s=180)
            run = directory / variant_name(1) / item.trial.location
            physical = rv64.verify_mx_run(profile.module, inputs_case.inputs, run, expected_sha256=item.run_sha256)
            case.assertEqual(profile.result, physical.result)
            variant = bound.design.compile(1)
            values = variant.outputs(physical.result.outputs)
            np.testing.assert_array_equal(values["y"].array(), expected)
            np.testing.assert_array_equal(inputs[4], np.full_like(expected, -11))
            case.assertTrue(tuning.load_winner(session, study).cache_hit)
            print(json.dumps({
                "case": "projection",
                "tfr_sites": scaled,
                "tfr_replayed": physical.reference.issued,
                "winner": study.winner,
                "sum_minstret": [point.instructions for point in observations],
                "max_mcycle": [point.cycles for point in observations],
            }), flush=True)


if __name__ == "__main__":
    main()
