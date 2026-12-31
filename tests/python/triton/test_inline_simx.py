# SPDX-License-Identifier: Apache-2.0
"""Opt-in native tests of device helpers, map tuning, segmented scans and both derivatives."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import rv64
import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import sequence, tuning


@gpu.inline(effects="pure")
def score(a: tl.float32, b: tl.float32, c: tl.float32):
    first = a*b
    second = a+c
    third = a-b
    left = tl.square(first)
    right = tl.abs(second)
    return left*right-third


@gpu.inline(effects="read")
def project(a, b, scale, offsets):
    x, y = tl.load(a+offsets), tl.load(b+offsets)
    return score(x, y, scale)


@gpu.jit
def row_scores(a, b, out, scale: tl.float32, N: tl.constexpr):
    offsets = tl.program_id(0) * N + tl.arange(0, N)
    tl.store(out+offsets, project(a, b, scale, offsets))


def values(rows=5, width=39):
    rng = np.random.default_rng(481)
    x = rng.integers(-12, 12, size=(rows, width)).astype("f4") * .25
    y = rng.integers(-9, 9, size=x.shape).astype("f4") * .125
    return (x, y, np.zeros_like(x), .5, width), np.square(x*y)*np.abs(x+.5)-(x-y)


def corpus():
    args, expected = values()
    choices = tuning.expand(base=gpu.Config(backend="map", map_order="source",
                                             map_allocator="linear"), map_registers=(2, 8))
    policy = tuning.Policy(tuning.Budget(builds=2, repetitions=1))
    kernel = gpu.autotune(choices, key=["N"], policy=policy)(row_scores)
    app = kernel.bind(5, *args)
    sample = tuning.Case.snapshot(app.design, app.arguments, expected={"out": expected})
    return tuning.Corpus(app.design, [sample])


def measure(root, session, case):
    work = corpus()
    folder = root/"registers"
    study = tuning.measure(session, work, folder, timeout_s=420)
    checked = tuning.verify(work, folder, expected_sha256=study.digest(), timeout_s=420)
    case.assertEqual(tuning.reopen(folder).digest(), work.design.digest())
    case.assertEqual(set(checked.board.order), {0, 1})
    values = []
    for i, observation in enumerate(checked.board.observations):
        profile = checked.profile(i, work.cases[0], timeout_s=420)
        plan = profile.module.plan
        estimate = tuning.RegisterEstimate.inspect(plan)
        case.assertEqual(bool(estimate.max_frame), observation.trial.index == 0)
        case.assertEqual(rv64.replay_scheduled(plan, work.cases[0].inputs).outputs, profile.result.outputs)
        values.append({
            "index": observation.trial.index, "instructions": observation.instructions,
            "max_mcycle": observation.cycles, "registers": estimate.registers,
            "max_frame": estimate.max_frame, "local_bytes": estimate.local_bytes,
        })
    case.assertTrue(tuning.load_winner(session, checked).cache_hit)
    print(json.dumps({"winner": checked.winner, "measurements": values}), flush=True)


def sequence_products(root, session, case):
    plan = sequence.Plan(2, 5, 3, 3, "doubling")
    rng = np.random.default_rng(115)

    def samples(spec):
        return rng.integers(-2, 3, size=spec.shape).astype("f4")*.5

    def target(name, *, replay=False):
        config = gpu.Config(backend="map", num_warps=1, map_registers=3)
        variant = plan.compile(name)
        return session.launch(config.options(variant), destination=None if replay else root/name,
                              timeout_s=420, require_cached=replay,
                              compare=rv64.Tolerance())

    gates = samples(plan.series)
    offsets = samples(plan.series)
    initial = samples(plan.edge)
    flags = np.asarray([[False, False, True, False, False], [True, True, False, True, False]])
    primal = plan.forward(gates, offsets, initial, flags, launch=target("forward"))
    tangent = primal.tape.jvp(samples(plan.series), samples(plan.series), samples(plan.edge),
                              launch=target("jvp"))
    gradient = primal.tape.vjp(samples(plan.series), samples(plan.edge), launch=target("vjp"))
    check = sequence.check(tangent, gradient)
    case.assertFalse(check.failures(rtol=0., atol=0.))
    carry = initial
    for i in range(plan.steps):
        effective = np.where(flags[:, i, None], 0., carry)
        carry = gates[:, i]*effective + offsets[:, i]
        np.testing.assert_array_equal(primal.states.array()[:, i], carry)
    np.testing.assert_array_equal(primal.final.array(), carry)
    print(json.dumps(check.describe()), flush=True)
    for name, value in zip(("forward", "jvp", "vjp"), (primal, tangent, gradient), strict=True):
        report = value.report
        case.assertEqual(report.target, "simx-rv64")
        case.assertTrue(report.comparisons)
        case.assertTrue(all(item.exact for item in report.comparisons))
        module = report.executable.module
        checkpoint = gpu.Archive(report.compilation)
        variant = gpu.Archive.decode(checkpoint.encode(), expected_sha256=checkpoint.digest()).variant
        case.assertEqual(variant.calls.describe(), report.compilation.calls.describe())
        case.assertGreater(len(variant.calls.networks), 1)
        case.assertTrue(any(stage.maps for stage in module.plan.stages))
        profile = report.profile.describe()
        print(json.dumps({
            "operation": name, "stages": len(module.plan.stages), "merges": plan.merges,
            "calls": len(variant.calls.calls), "maps": sum(bool(s.maps) for s in module.plan.stages),
            "instructions": profile["simx_total_instructions"], "cycles": profile["simx_max_final_cycles"],
        }), flush=True)
    recording = sequence.Recording(initial, tile=plan.tile, strategy=plan.strategy)
    for _ in range(2):
        item = recording.append(gates, offsets, flags, launch=target("forward", replay=True))
        case.assertTrue(item.report.executable.cache_hit)
        recording = item.recording
    seeds = [samples(plan.series), samples(plan.series)]
    derivatives = recording.jvp(seeds, seeds[::-1], initial, launch=target("jvp", replay=True))
    gradients = recording.vjp(seeds, initial, launch=target("vjp", replay=True))
    for run in (*derivatives, *gradients):
        case.assertTrue(run.report.executable.cache_hit)
        case.assertTrue(all(item.exact for item in run.report.comparisons))
    verified = sequence.check_recording(derivatives, gradients)
    case.assertFalse(verified.failures(rtol=0., atol=0.))
    print(json.dumps({"recording": recording.describe(), "duality": verified.describe()}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as folder:
        root = Path(folder)
        with gpu.SimX(env, cache=root/"cache", build_timeout_s=420) as session:
            case = unittest.TestCase()
            measure(root, session, case)
            sequence_products(root, session, case)


if __name__ == "__main__":
    main()
