# SPDX-License-Identifier: Apache-2.0
"""Independent grouped convolution by explicit incidence pairs and their adjoints."""

import ctypes as c
from math import prod
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, U32, case, close
from reference_spatial import CIRCULAR, EDGE, REFLECT, ZERO, Planes, Window, offset, uniform
from aigpu_causal.test_native import activate

X, FILTER, BIAS, GAIN, RESIDUAL = range(5)
TRANSPOSE, LAST, ENABLED, INDEX, LOWER = (1 << i for i in range(5))
ALL = (1 << 5) - 1
OPTIONAL = ALL ^ 3


class Shape(c.Structure):
    _fields_ = [("window", Window)] + [(name, U32) for name in (
        "batches", "input", "output", "groups", "optional", "gradients", "controls", "activation",
    )] + [("alpha", F32), ("beta", F32)]

    @property
    def transposed(self):
        return bool(self.controls & TRANSPOSE)

    @property
    def extents(self):
        return self.window.result(self.transposed)

    def sources(self, generator):
        nx = self.batches*self.input*prod(self.window.image)
        nw = self.output*(self.input//self.groups)*prod(self.window.taps)
        ny = self.batches*self.output*prod(self.extents)
        dims = nx, nw, self.output, self.output, ny
        result = {i: uniform(generator, n) for i, n in enumerate(dims) if (self.optional | 3) >> i & 1}
        if self.gradients:
            result["upstream"] = uniform(generator, ny)
        if self.controls & ENABLED:
            result["enabled"] = [int(i % 4 != 1) for i in range(ny // self.output)]
        return result


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("output", U32 * 3), ("indexed", U32), ("elements", c.c_uint64 * 5)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "index_bytes", "lowered_bytes",
            "workspace_bytes", "staging_bytes", "device_bytes",
        )
    ]


def reference(s, values):
    image = s.window.image
    shape = s.extents
    taps = prod(s.window.taps)
    last = s.controls & LAST
    nx, ny = s.input, s.output
    ig, og = nx // s.groups, ny // s.groups
    result = [0.] * (s.batches*ny*prod(shape))
    derivatives = {i: [0.] * len(values[i]) for i in range(5) if i in values}
    links = tuple(s.window.samples(s.transposed))
    for b in range(s.batches):
        edges = []
        for group in range(s.groups):
            for local in range(ig):
                i = group*ig + local
                for feature in range(og):
                    j = group*og + feature
                    row = (i*og + feature if s.transposed else j*ig + local)*taps
                    for source, target, tap in links:
                        a = offset(b, i, source, nx, image, last)
                        z = offset(b, j, target, ny, shape, last)
                        edges.append((a, z, row + tap))
                        result[z] += values[X][a] * values[FILTER][row + tap]
        delta = {}
        for j in range(ny):
            for t in range(prod(shape)):
                z = offset(b, j, t, ny, shape, last)
                if "enabled" in values and not values["enabled"][b*prod(shape) + t]:
                    result[z] = delta[z] = 0.
                    continue
                bias = values[BIAS][j] if BIAS in values else 0.
                gain = values[GAIN][j] if GAIN in values else 1.
                value, slope = activate(s.activation, s.alpha * result[z] + bias)
                dy = values["upstream"][z] if "upstream" in values else 0.
                result[z] = gain * value
                delta[z] = dy * gain * slope
                if BIAS in values:
                    derivatives[BIAS][j] += delta[z]
                if GAIN in values:
                    derivatives[GAIN][j] += dy * value
                if RESIDUAL in values:
                    derivatives[RESIDUAL][z] = s.beta * dy
                    result[z] += s.beta * values[RESIDUAL][z]
        for a, z, w in edges:
            derivatives[X][a] += delta[z] * s.alpha * values[FILTER][w]
            derivatives[FILTER][w] += delta[z] * s.alpha * values[X][a]
    derivatives["result"] = result
    return derivatives


def verify(api, s, seed):
    info = api.plan(s)
    inputs = s.sources(random.Random(seed))
    expected = reference(s, inputs)
    actual = api.evaluate(s, inputs, {"result": len(expected["result"])}, workers=seed % 13 + 1)
    for key in actual:
        close(actual[key], expected[key], (seed, key))
    w = s.window
    case.assertEqual(tuple(info.output), s.extents + (0,)*(3 - w.rank))
    reverse = s.transposed or s.gradients & 1
    indexed = bool(s.controls & INDEX or reverse and w.boundary)
    case.assertEqual(info.indexed, int(indexed))
    left, right = (s.extents, w.image) if s.transposed else (w.image, s.extents)
    edges = sum(n*k for n, k in zip(right, w.taps))
    index = edges + (edges + sum(left) + w.rank if reverse else 0)
    case.assertEqual(info.index_bytes, 8 * index if indexed else 0)
    columns = s.batches*s.input*prod(w.taps)*prod(right)
    case.assertEqual(info.lowered_bytes, 8 * columns if s.controls & LOWER else 0)
    if not api.image:
        s.controls ^= INDEX
        if not s.transposed:
            s.controls ^= LOWER
        alternative = api.evaluate(s, inputs, {"result": len(expected["result"])}, workers=1)
        case.assertEqual(actual, alternative)
    return actual


def main(path, image=None):
    with Planes(path, "aigpu_conv", Shape, 5, Sizes, image) as api:
        cases = [
            (Window.make((3, 3), (2, 2), before=(1, 0), stride=(2, 1), mode=REFLECT),
             2, 4, 2, LOWER | ENABLED | LAST, 2),
            (Window.make((2,), (3,), before=(1,), after=(1,), stride=(2,), extra=(1,), mode=CIRCULAR),
             4, 2, 2, TRANSPOSE | ENABLED, 4),
            (Window.make((2, 2, 2), (2, 1, 2)), 1, 2, 1, 0, 3),
            (Window.make((2,), (2,), before=(1,), dilation=(2,)),
             2, 2, 1, TRANSPOSE | LAST, 5),
        ]
        for seed, (w, ni, no, groups, flags, activation) in enumerate(cases):
            s = Shape(w, 1, ni, no, groups, OPTIONAL, ALL, flags, activation, -.75, .25)
            verify(api, s, seed + 40)
        if not image:
            modes = ZERO, EDGE, REFLECT, CIRCULAR
            for seed in range(224):
                t = seed & TRANSPOSE
                w = Window.make((3, 4), (2, 2), before=(1, 2), after=(0, 1), stride=(1, 2),
                                dilation=(1, 2), extra=(0, t), mode=modes[seed // 2 % 4])
                opt = (seed << 2) & OPTIONAL
                gradients = (seed // 7) & (opt | 3)
                s = Shape(w, 2, 4, 6, 2, opt, gradients, seed & 15, seed % 7,
                          .625, -.25 if opt & 16 else 0)
                verify(api, s, seed + 91)
        w = Window.make((1,), (1,))
        s = Shape(w, 1, 1, 1, 1, 0, 3, 0, 0, 1, 0)
        bad = {X: [1e35], FILTER: [1e20], "upstream": [1.]}
        api.evaluate(s, bad, {"result": 1}, reject=True)
        bad[X] = [1.]
        bad[FILTER] = [1e-20]
        recovered = api.evaluate(s, bad, {"result": 1})
        case.assertEqual(recovered["result"], [F32(1e-20).value])
        case.assertEqual(recovered[X], recovered["result"])
        case.assertEqual(recovered[FILTER], [1.])
    print("Grouped and transposed convolution, boundaries, lowering and rollback passed",
          "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
