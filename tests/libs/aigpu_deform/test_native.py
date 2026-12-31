# SPDX-License-Identifier: Apache-2.0
"""Explicit output edges, multilinear factors and reverse accumulation."""

import ctypes as c
from itertools import product
import math
from math import prod
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, U32, case, close
from reference_spatial import CIRCULAR, EDGE, REFLECT, ZERO, Planes, Window
from reference_spatial import coords, flatten, mapped, offset, uniform
from aigpu_conv import test_native as conv

X, WEIGHTS, OFFSET, MASK, BIAS = range(5)
RAW, SIGMOID, SOFTMAX = range(3)
LAST, ENABLED, SHARED, INDEX, LOWER = (1 << i for i in range(5))


class Shape(c.Structure):
    _fields_ = [("window", Window)] + [(key, U32) for key in (
        "batches", "input", "output", "groups", "offset_groups", "optional",
        "gradients", "controls", "modulation",
    )] + [("scale", F32)]

    @property
    def shape(self):
        return self.window.result(False)

    @property
    def points(self):
        count = 1 if self.controls & SHARED else self.batches
        return count*self.offset_groups*prod(self.shape)

    def sources(self, seed):
        generator = random.Random(seed)
        n = self.batches*self.output*prod(self.shape)
        taps = prod(self.window.taps)
        dims = (self.batches*self.input*prod(self.window.image),
                self.output*(self.input//self.groups)*taps,
                self.points*taps*self.window.rank, self.points*taps, self.output)
        values = {i: uniform(generator, extent) for i, extent in enumerate(dims)
                  if (7 | self.optional) >> i & 1}
        if self.controls & ENABLED:
            values["enabled"] = [int(i % 3 != 1) for i in range(n//self.output)]
        if self.gradients:
            values["upstream"] = uniform(generator, n)
        return values


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("output", U32 * 3), ("rank", U32), ("elements", c.c_uint64 * 5)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "stencil_bytes", "lowered_bytes", "scatter_bytes",
            "modulation_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
        )
    ]


def edges(w, point):
    lower = tuple(math.floor(value) for value in point)
    for side in product(range(2), repeat=w.rank):
        indices = []
        weights = []
        for axis, upper in enumerate(side):
            i, length = lower[axis] + upper, w.image[axis]
            j = 0 if length == 1 and w.boundary == REFLECT else mapped(i, length, w.boundary)
            indices.append(j)
            weights.append(1 - abs(i - point[axis]))
        if None not in indices:
            slopes = [prod(weights[:d] + weights[d+1:])*(1 if side[d] else -1)
                      for d in range(w.rank)]
            yield flatten(w.image, indices), prod(weights), slopes


def modulation(mode, logits):
    if mode == RAW:
        return logits
    if mode == SIGMOID:
        return [1/(1 + math.exp(-x)) for x in logits]
    exponents = [math.exp(x - max(logits)) for x in logits]
    return [x/sum(exponents) for x in exponents]


def reference(s, values):
    w = s.window
    width = prod(s.shape)
    taps = prod(w.taps)
    last = s.controls & LAST
    outputs = s.batches*s.output*width
    y = [0.] * outputs
    dy = values.get("upstream", [0.] * outputs)
    d = {i: [0.] * len(values[i]) for i in range(5) if i in values}
    ig, og = s.input // s.groups, s.output // s.groups
    for b in range(s.batches):
        f = 0 if s.controls & SHARED else b
        for r, site in enumerate(coords(s.shape)):
            if "enabled" in values and not values["enabled"][b*width + r]:
                continue
            for o in range(s.output):
                a = offset(b, o, r, s.output, s.shape, last)
                if BIAS in d:
                    y[a] += values[BIAS][o]
                    d[BIAS][o] += dy[a]
                for j in range(ig):
                    i = o//og*ig + j
                    group = i // (s.input // s.offset_groups)
                    first = (f*s.offset_groups + group)*taps
                    masks = [(first+k)*width + r for k in range(taps)]
                    weights = modulation(s.modulation, [values[MASK][p] for p in masks]) \
                        if MASK in values else [1.]*taps
                    dm = [0.] * taps
                    for k, tap in enumerate(coords(w.taps)):
                        wi = (o*ig + j)*taps + k
                        offsets, point = [], []
                        for axis in range(w.rank):
                            index = ((first+k)*w.rank + axis)*width + r
                            offsets.append(index)
                            origin = site[axis]*w.stride[axis] - w.before[axis]
                            point.append(origin + tap[axis]*w.dilation[axis] + s.scale*values[OFFSET][index])
                        coefficient = values[WEIGHTS][wi]
                        scale = coefficient*weights[k]
                        for t, mass, slopes in edges(w, point):
                            z = offset(b, i, t, s.input, w.image, last)
                            x = values[X][z]
                            y[a] += mass*x*scale
                            d[X][z] += dy[a]*mass*scale
                            d[WEIGHTS][wi] += dy[a]*mass*x*weights[k]
                            dm[k] += dy[a]*mass*x*coefficient
                            for axis, index in enumerate(offsets):
                                d[OFFSET][index] += dy[a]*slopes[axis]*x*scale*s.scale
                    if MASK in d:
                        for k, index in enumerate(masks):
                            if s.modulation == SOFTMAX:
                                for l, term in enumerate(dm):
                                    d[MASK][index] += term*weights[l]*((k == l) - weights[k])
                            elif s.modulation == SIGMOID:
                                d[MASK][index] += dm[k]*weights[k]*(1 - weights[k])
                            else:
                                d[MASK][index] += dm[k]
    d["result"] = y
    return d


def verify(api, s, seed):
    a = s.sources(seed)
    info = api.plan(s)
    case.assertEqual(tuple(info.output[:info.rank]), s.shape)
    case.assertEqual(info.stencil_bytes, 32*len(a[OFFSET]) if s.controls & INDEX else 0)
    total = s.batches*s.input*prod(s.window.taps)*prod(s.shape)
    case.assertEqual(info.lowered_bytes, 8*total if s.controls & LOWER else 0)
    case.assertEqual(info.scatter_bytes, 16*len(a[X]) if s.gradients & 1 else 0)
    mask = 0 if s.modulation != SOFTMAX else 2*s.points + (len(a[MASK]) if s.gradients & 8 else 0)
    case.assertEqual(info.modulation_bytes, 8*mask)
    case.assertEqual(info.workspace_bytes, info.stencil_bytes + info.lowered_bytes
                     + info.scatter_bytes + info.modulation_bytes)
    expected = reference(s, a)
    size = {"result": len(expected["result"])}
    result = api.evaluate(s, a, size, 1 + seed % 11)
    for key in result:
        close(result[key], expected[key], (seed, key))
    if not api.image:
        s.controls ^= INDEX | LOWER
        case.assertEqual(result, api.evaluate(s, a, size, 1))
        s.controls ^= INDEX | LOWER
    return a, size


def parity(path, api):
    with Planes(path, "aigpu_conv", conv.Shape, 5, conv.Sizes) as other:
        for boundary in (ZERO, EDGE, REFLECT, CIRCULAR):
            w = Window.make((4, 3), (2, 3), before=(1, 1), after=(1, 0), mode=boundary)
            s = Shape(w, 2, 4, 2, 2, 4, 16, 19, LOWER | LAST | ENABLED, RAW, .25)
            a = s.sources(65)
            a[OFFSET] = [0.] * len(a[OFFSET])
            n = {"result": len(a["upstream"])}
            actual = api.evaluate(s, a, n)
            ref = conv.Shape(w, 2, 4, 2, 2, 4, 7, conv.LAST | conv.ENABLED, 0, 1, 0)
            del a[OFFSET]
            a[conv.BIAS] = a.pop(BIAS)
            actual[conv.BIAS] = actual.pop(BIAS)
            case.assertEqual(actual, other.evaluate(ref, a, n))


def sweep(api):
    generator = random.Random(381)
    for index in range(88):
        rank = 1 + index % 3
        n = (4, 3, 2)[:rank]
        taps = (2, 2, 1)[:rank]
        w = Window.make(n, taps, stride=(2, 1, 2)[:rank], before=(1, 0, 1)[:rank],
                        after=(0, 1, 0)[:rank], dilation=(2, 1, 1)[:rank], mode=index % 4)
        optional = (index % 4) << 3
        mask = 7 | optional
        mode = generator.randrange(3) if optional & 8 else RAW
        s = Shape(w, 2, 6, 2, 2, generator.choice([1, 2, 3, 6]), optional,
                  generator.randrange(32) & mask, index % 32, mode, 1.875)
        verify(api, s, index)


def main(path, image=None):
    with Planes(path, "aigpu_deform", Shape, 5, Sizes, image) as api:
        window = Window.make((2, 2), (2, 1), before=(1, 0), mode=REFLECT)
        s = Shape(window, 2, 2, 2, 2, 1, 24, 31, 31, SOFTMAX, 2.)
        inputs, size = verify(api, s, 2)
        inputs["enabled"][-1] = 4
        api.evaluate(s, inputs, size, reject=True)
        window = Window.make((3,), (2,), mode=CIRCULAR)
        s = Shape(window, 1, 2, 1, 1, 2, 8, 15, 0, SIGMOID, .5)
        verify(api, s, 7)
        if not image:
            sweep(api)
            parity(path, api)
    print("Deformable convolution and all five derivatives passed", "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
