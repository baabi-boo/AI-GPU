# SPDX-License-Identifier: Apache-2.0
"""Run and replay causal ragged GQA with beam remapping and conditional prefix acceptance."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, flash, kv, rv64


def proposal(spec, seed, active=None, accept=None):
    rng = np.random.default_rng(seed)
    features = {k: Tensor.from_array(rng.integers(-4, 5, t.shape)*.125, t)
                for k, t in spec.features.items()}
    return kv.Chunk(spec, features, active=active, accept=accept)


def example(low=False):
    opts = (dict(dtype="bf16", layout="column", rotary=kv.Rotary(2, interleaved=True))
            if low else dict(rotary=kv.Rotary(4), slopes=(.125, .25)))
    spec = kv.Spec(2, 2, 1, 4, 3, 3, 4, history=3, **opts)
    plan = kv.Plan(spec)
    state = plan.empty(position=(11, 2))
    turns = [
        proposal(spec, 1, (3, 2), (1, 2)),
        proposal(spec, 2, (3, 0)),
        kv.Turn(proposal(spec, 3, (2, 3), (1, 0)), (0, 0)),
        kv.Turn(proposal(spec, 4, (3, 1)), (1, None)),
    ]
    return kv.Stream(plan, state, turns)


def run(case, root, environment, session, low):
    stream = example(low)
    program = stream.plan
    tolerance = rv64.Tolerance(.01, .004) if low else kv.DEFAULT_TOLERANCE
    host = stream.verify(tolerance=tolerance)
    settings = rv64.Options(block=16, max_blocks=1, flash=flash.Policy(keys=4, registers=1))
    module = rv64.compile_native(program.graph, environment, settings, timeout_s=420)
    case.assertEqual(sum(stage.flash is not None for stage in module.plan.stages), 1)
    path = root/"evidence"
    result = stream.run(module, session, path, tolerance=tolerance, timeout_s=420)
    case.assertEqual(result.final, host.final)
    case.assertEqual(result.final.position, (18, 1))
    case.assertEqual(result.final.valid, (4, 1))
    case.assertTrue(all(c.exact for item in result.steps for c in item.device.schedule))
    case.assertGreater(result.describe()["replayed_empty_passes"], 0)
    verified = stream.replay(module, path, expected_sha256=result.digest, tolerance=tolerance)
    case.assertEqual(result, verified)
    case.assertEqual(result.digest, verified.digest)
    with case.assertRaises(InvalidIR):
        stream.replay(module, path, expected_sha256="0"*64, tolerance=tolerance)
    check = result.steps[2]
    case.assertEqual(check.step.state.position, (15, 15))
    np.testing.assert_array_equal(check.lane(1, accepted_only=True).shape, (2, 0, 3))
    np.testing.assert_array_equal(check.state.view(1, "past_key"), check.step.state.view(1, "past_key"))
    digest = kv.save(result.final, root/"cache")
    case.assertEqual(result.final, kv.load(root/"cache", expected_sha256=digest))
    summary = {**result.describe(), "dtype": program.spec.dtype.value, "stages": len(module.plan.stages),
               "cache_sha256": digest}
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("fp32", "bf16"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with rv64.Session(env, build_timeout_s=420) as session:
        for mode in ("fp32", "bf16"):
            if args.case is None or args.case == mode:
                with TemporaryDirectory(dir=env.build) as folder:
                    run(unittest.TestCase(), Path(folder), env, session, mode == "bf16")
