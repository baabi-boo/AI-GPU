# SPDX-License-Identifier: Apache-2.0
"""Dense interpolation matrices, their tensor products, and their adjoints."""

import ctypes as c
from fractions import Fraction
from math import ceil, floor, fsum, pi, prod, sin
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import U32, case, close
from reference_sampling import Pair
from reference_spatial import Planes, coords, uniform

X, GAIN, BIAS = range(3)
NEAREST, EXACT, LINEAR, CUBIC, LANCZOS = range(5)
LAST, ENABLED, ALIGN, AA = 1, 2, 4, 8


class Shape(c.Structure):
    _fields_ = [("shape", Pair)] + [(key, U32) for key in (
        "optional", "gradients", "controls", "mode",
    )]


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("order", U32*3), ("reserved", U32), ("elements", c.c_uint64*3)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "filter_bytes", "inverse_bytes", "intermediate_bytes",
            "workspace_bytes", "staging_bytes", "device_bytes",
        )
    ]


def weight(mode, x, aa):
    if mode == LINEAR:
        return max(0, 1-x)
    if mode == CUBIC:
        a = -.5 if aa else -.75
        if x < 1:
            return (a+2)*x**3 - (a+3)*x**2 + 1
        if x < 2:
            return a*x**3 - 5*a*x**2 + 8*a*x - 4*a
        return 0.
    case.assertEqual(mode, LANCZOS)
    if x == 0:
        return 1.
    if x >= 3 or x == int(x):
        return 0.
    t = pi*x
    return 3*sin(t)*sin(t/3)/(t*t)


def row(mode, source, target, index, options):
    if mode in (NEAREST, EXACT):
        selected = int((index + .5*(mode == EXACT))*source/target)
        return [float(i == selected) for i in range(source)]
    if options & ALIGN:
        x = (source - 1)*index / max(1, target - 1)
    else:
        x = (index+.5)*source/target - .5
    aa = bool(options & AA)
    scale = max(1., source/target) if aa else 1.
    result = [0.]*source
    # Enumerate virtual samples beyond the edges even for support
    # wider than the source. Replication folds these onto the end sites.
    for i in range(floor(x - 3*scale), ceil(x + 3*scale) + 1):
        if not aa or 0 <= i < source:
            result[min(source-1, max(0, i))] += weight(mode, abs(i-x)/scale, aa)
    return [w/fsum(result) for w in result]


def matrix(s):
    pair = s.shape
    for site in coords(pair.target):
        filters = [row(s.mode, n, m, j, s.controls) for n, m, j in zip(pair.source, pair.target, site)]
        yield [prod(w[index] for w, index in zip(filters, p)) for p in coords(pair.source)]


def reference(s, arrays):
    pair = s.shape
    x = arrays[X]
    gains = arrays.get(GAIN, [1.]*pair.channels)
    bias = arrays.get(BIAS, [0.]*pair.channels)
    dy = arrays.get("upstream", [0.]*pair.ny)
    enabled = arrays.get("enabled")
    last = s.controls & LAST
    y = [0.]*pair.ny
    dx = [0.]*pair.nx
    dg, db = [0.]*pair.channels, [0.]*pair.channels
    for target, taps in enumerate(matrix(s)):
        case.assertAlmostEqual(sum(taps), 1)
        for b in range(pair.batches):
            if enabled and not enabled[b*prod(pair.target) + target]:
                continue
            for ch in range(pair.channels):
                j = pair.output_index(b, ch, target, last)
                positions = [pair.input_index(b, ch, i, last) for i in range(len(taps))]
                value = fsum(x[i]*w for i, w in zip(positions, taps))
                y[j] = gains[ch]*value + bias[ch]
                db[ch] += dy[j]
                dg[ch] += dy[j]*value
                for i, w in zip(positions, taps):
                    dx[i] += gains[ch]*w*dy[j]
    return {"result": y, X: dx, GAIN: dg, BIAS: db}


def verify(api, s, seed):
    rng = random.Random(seed)
    p = s.shape
    opts = s.controls
    order = sorted(range(p.rank), key=lambda d: Fraction(p.output[d], p.input[d]))
    info = api.plan(s)
    case.assertEqual(list(info.order), order + [2**32 - 1]*(3-p.rank))
    case.assertEqual(info.inverse_bytes, 16*sum(p.source) if s.gradients & 1 else 0)
    sizes = list(p.source)
    storage = 0
    for d in order[:-1]:
        sizes[d] = p.output[d]
        storage += 8*p.channels*p.batches*prod(sizes)
    case.assertEqual(info.intermediate_bytes, storage)
    case.assertEqual(info.workspace_bytes, storage + info.filter_bytes + info.inverse_bytes
                     + (8*p.ny if s.gradients & 2 else 0))
    inputs = {X: uniform(rng, p.nx)}
    for i in (GAIN, BIAS):
        if s.optional & (1 << i):
            inputs[i] = uniform(rng, p.channels)
    if s.gradients:
        inputs["upstream"] = uniform(rng, p.ny)
    if opts & ENABLED:
        inputs["enabled"] = [int(i % 5 != 2) for i in range(p.batches*prod(p.target))]
    expected = reference(s, inputs)
    actual = api.evaluate(s, inputs, {"result": p.ny}, workers=1 + seed % 13)
    for key in actual:
        close(actual[key], expected[key], (seed, s.mode, opts, key))


def main(path, module=None):
    with Planes(path, "aigpu_resize", Shape, 3, Sizes, module) as api:
        verify(api, Shape(Pair.make((2, 3), (3, 2), 1, 2), 6, 7, AA | LAST | ENABLED, CUBIC), 440)
        verify(api, Shape(Pair.make((3,), (5,)), 0, 1, ALIGN, LANCZOS), 447)
        s = Shape(Pair.make((1,), (2,)), 2, 2, 0, EXACT)
        api.evaluate(s, {X: [1e38], GAIN: [1.], "upstream": [8., 1.]}, {"result": 2}, reject=True)
        if not module:
            for seed in range(175):
                rng = random.Random(seed)
                rank = seed % 3 + 1
                dims = [tuple(rng.randint(1, 5) for _ in range(rank)) for _ in range(2)]
                mode = seed % 5
                opts = seed % 4
                if mode >= LINEAR:
                    opts |= (0, ALIGN, AA)[(seed//5) % 3]
                optional = 2*((seed//3) % 4)
                grads = (1 | optional) & (seed//2)
                verify(api, Shape(Pair.make(*dims, 2, 3), optional, grads, opts, mode), seed)
            for mode in (LINEAR, CUBIC, LANCZOS):
                verify(api, Shape(Pair.make((91, 1), (2, 6)), 6, 7, AA, mode), 731 + mode)
        print("Separable resize, transpose gathers, channel derivatives and rollback passed",
              "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
