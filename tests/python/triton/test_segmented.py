# SPDX-License-Identifier: Apache-2.0
"""Resettable sums with implicit program dimensions and optional linked GPU execution."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import rv64, scan
import aigpu_triton as gpu
import aigpu_triton.language as tl


@gpu.jit
def channels(x, starts, init, out, cumulative, N: tl.constexpr, C: tl.constexpr,
             REVERSE: tl.constexpr, EXCLUSIVE: tl.constexpr):
    group = tl.program_id(0)
    sample = tl.arange(0, N)
    ch = tl.arange(0, C)
    indices = (group*N+sample[:, None])*C+ch[None, :]
    data = tl.load(x+indices)
    initial = tl.load(init+group*C+ch)
    mask = tl.load(starts+group*N+sample)[:, None]
    result = tl.segmented_sum(data, mask, 0, initial=initial, reverse=REVERSE, exclusive=EXCLUSIVE)
    tl.store(out+indices, result)
    tl.store(cumulative+indices, tl.segmented_sum(data, mask, 0))


@gpu.jit
def rows(x, starts, seeds, out, N: tl.constexpr, C: tl.constexpr):
    row = tl.program_id(0)
    indices = row*N*C+tl.arange(0, N)[:, None]*C+tl.arange(0, C)[None, :]
    head = tl.load(starts+row*C+tl.arange(0, C))
    total = tl.load(seeds+row)
    tl.store(out+indices, tl.segmented_sum(tl.load(x+indices), head, axis=-1, initial=total))


def generate(batch=3, n=23, c=2):
    rng = np.random.default_rng(39)
    x = rng.integers(-6, 5, (batch, n, c)).astype("f2")
    flags = rng.random((batch, n)) < .2
    initial = rng.integers(4, 12, size=(batch, c), dtype="i4").astype("f4")
    return x, flags, initial


def expected(x, flags, seeds, reverse=False, exclusive=False):
    result = np.empty_like(x, dtype="f4")
    current = seeds.copy()
    for j in (reversed(range(x.shape[1])) if reverse else range(x.shape[1])):
        current[flags[:, j]] = 0
        previous = current
        current = current+x[:, j]
        result[:, j] = previous if exclusive else current
    return result


def check(launch, reverse, exclusive):
    x, flags, initial = generate()
    n, t, d = x.shape
    buffers = (np.zeros(x.shape, "f4"), np.zeros(x.shape, "f4"))
    result = channels[n](x, flags, initial, *buffers, t, d, reverse, exclusive, launch=launch)
    np.testing.assert_array_equal(result.outputs["out"].array(), expected(x, flags, initial, reverse, exclusive))
    np.testing.assert_array_equal(result.outputs["cumulative"].array(), expected(x, flags, initial*0))
    return result


class Channels(unittest.TestCase):
    def test_channels(self):
        for reverse in (True, False):
            for exclusive in (True, False):
                report = check(gpu.Reference(), reverse, exclusive)
                self.assertEqual(sum(n.kind == "segmented_sum" for n in report.compilation.graph.nodes), 2)

    def test_leading_broadcast(self):
        x, _, _ = generate(4, 5, 11)
        flags = np.arange(44).reshape(4, 11) % 4 == 0
        initial = np.arange(4, dtype="f4")
        r = rows[4](x, flags, initial, np.zeros(x.shape, "f4"), 5, 11, launch=gpu.Reference())
        wanted = expected(x.transpose(0, 2, 1), flags, np.repeat(initial[:, None], 5, axis=1))
        np.testing.assert_array_equal(r.outputs["out"].array(), wanted.transpose(0, 2, 1))

    def test_rejections(self):
        x, flags, initial = generate()
        buffers = [np.zeros(x.shape, "f4") for i in range(2)]
        for issue, f, s in (("boolean", flags.astype("i4"), initial),
                            ("accumulator", flags, initial.astype("f2"))):
            with self.assertRaisesRegex(gpu.Diagnostic, issue):
                channels[3](x, f, s, *buffers, 23, 2, False, False, launch=gpu.Reference())
        with self.assertRaisesRegex(gpu.Diagnostic, "boolean"):
            channels[3](x, flags, initial, *buffers, 23, 2, True, 1, launch=gpu.Reference())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    cfg = rv64.Options(scan=scan.Policy(chunk=2), block=24)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, gpu.SimX(env, cache=tmp, build_timeout_s=420) as sim:
        for cached in (False, True):
            request = sim.launch(cfg, compare=rv64.Tolerance(), require_cached=cached, timeout_s=420)
            report = check(request, True, True)
            case.assertEqual(report.executable.cache_hit, cached)
            plan = report.executable.module.plan
            case.assertEqual(sum(s.scan is not None for s in plan.stages), 2)
            case.assertTrue(all(c.exact for c in report.comparisons))
            print(f"Two segmented prefix networks, {len(plan.stages)} launches, cache hit {cached}, exact")


if __name__ == "__main__":
    main()
