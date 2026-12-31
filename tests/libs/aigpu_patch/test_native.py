# SPDX-License-Identifier: Apache-2.0
"""Explicit incidence matrix and weighted overlap-add reference."""

import ctypes as c
from math import prod
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, U32, case, close
from reference_spatial import CIRCULAR, REFLECT, Planes, Window, offset, uniform

X, WEIGHT = range(2)
FOLD, LAST, TAP_LAST, ENABLED, PER_CHANNEL, INDEX = (1 << i for i in range(6))
SUM, MEAN, ENERGY = range(3)


class Shape(c.Structure):
    _fields_ = [("window", Window)] + [(key, U32) for key in (
        "batches", "channels", "optional", "gradients", "controls", "normalization",
    )] + [("epsilon", F32)]

    def counts(self):
        return self.batches*self.channels*prod(self.window.image), (
            self.batches*self.channels*prod(self.window.result(False))*prod(self.window.taps))


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("output", U32 * 3), ("indexed", U32), ("elements", c.c_uint64 * 2)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "index_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
        )
    ]


def incidences(s, mask):
    sites = prod(s.window.result(False))
    taps = prod(s.window.taps)
    edges = tuple(s.window.samples(False))
    for b in range(s.batches):
        for channel in range(s.channels):
            for source, target, tap in edges:
                if mask is not None and not mask[b*sites + target]:
                    continue
                i = offset(b, channel, source, s.channels, s.window.image, s.controls & LAST)
                base = (b*s.channels + channel)*taps*sites
                j = base + (target*taps + tap if s.controls & TAP_LAST else tap*sites + target)
                w = channel*taps + tap if s.controls & PER_CHANNEL else tap
                yield i, j, w


def reference(s, sources):
    folded = s.controls & FOLD
    n, m = s.counts()
    x = sources[X]
    weights = sources.get(WEIGHT)
    edges = list(incidences(s, sources.get("enabled")))
    y = [0.]*(n if folded else m)
    dx = [0.]*len(x)
    dw = [0.]*len(weights or [])
    dy = sources.get("upstream")
    mass = [s.epsilon]*n
    for i, j, q in edges:
        w = weights[q] if weights else 1.
        if folded:
            y[i] += x[j]*w
            mass[i] += w*w if s.normalization == ENERGY else 1.
        else:
            y[j] += x[i]*w
    if s.normalization != SUM:
        y = [a/b if b else 0. for a, b in zip(y, mass)]
    for i, j, q in edges:
        if not dy:
            break
        w = weights[q] if weights else 1.
        if folded:
            scale = mass[i] if s.normalization != SUM else 1.
            gradient = dy[i]/scale if scale else 0.
            dx[j] = w*gradient
            if weights:
                correction = 2*w*y[i] if s.normalization == ENERGY else 0.
                dw[q] += gradient*(x[j] - correction)
        else:
            dx[i] += w * dy[j]
            if weights:
                dw[q] += x[i] * dy[j]
    return {"result": y, X: dx, WEIGHT: dw}


def verify(api, s, seed):
    generator = random.Random(seed)
    n, m = s.counts()
    folded = s.controls & FOLD
    info = api.plan(s)
    dims = s.window.result(False)
    case.assertEqual(tuple(info.output), dims + (0,)*(3-len(dims)))
    sizes = n if folded else m
    inputs = {X: uniform(generator, m if folded else n)}
    if s.optional:
        depth = s.channels if s.controls & PER_CHANNEL else 1
        inputs[WEIGHT] = uniform(generator, prod(s.window.taps)*depth)
    if s.gradients:
        inputs["upstream"] = uniform(generator, sizes)
    if s.controls & ENABLED:
        inputs["enabled"] = [int(i % 3 != 1) for i in range(s.batches*prod(dims))]
    expected = reference(s, inputs)
    result = api.evaluate(s, inputs, {"result": sizes}, workers=1 + seed % 19)
    for key in result:
        close(result[key], expected[key], (seed, s.normalization, key))


def identity(api):
    generator = random.Random(20)
    w = Window.make((4, 5), (3, 2), before=(1, 1), after=(1, 1), mode=REFLECT)
    s = Shape(w, 2, 3, 2, 0, LAST | TAP_LAST | PER_CHANNEL, SUM, 0)
    n, m = s.counts()
    weights = uniform(generator, 18)
    x = uniform(generator, n)
    extracted = api.evaluate(s, {X: x, WEIGHT: weights}, {"result": m})
    s.controls |= FOLD
    s.normalization = ENERGY
    folded = api.evaluate(s, {X: extracted["result"], WEIGHT: weights}, {"result": n})
    close(folded["result"], x, "weighted overlap-add reconstruction")


def main(path, image=None):
    with Planes(path, "aigpu_patch", Shape, 2, Sizes, image) as api:
        w = Window.make((3,), (3,), before=(1,), after=(1,), mode=CIRCULAR)
        s = Shape(w, 1, 2, 2, 3, LAST | TAP_LAST | ENABLED | PER_CHANNEL, SUM, 0)
        verify(api, s, 37)
        s.controls |= FOLD
        s.normalization = ENERGY
        s.epsilon = .125
        verify(api, s, 127)
        w = Window.make((2, 3), (2, 2))
        verify(api, Shape(w, 1, 1, 0, 1, FOLD, MEAN, 0), 225)
        if not image:
            identity(api)
            for i in range(256):
                flags = i % 64
                w = Window.make((4, 3), (3, 2), before=(1, 2), after=(0, 1), dilation=(1, 2),
                                stride=(2, 1), mode=i//64)
                optional = 2 if flags & PER_CHANNEL or i % 5 else 0
                norm = (i // 2) % 3 if flags & FOLD else SUM
                s = Shape(w, 2, 2, optional, (i//3) & (1 | optional), flags, norm,
                          .125 if norm == ENERGY and i % 5 else 0)
                verify(api, s, i + 1)
        print("Extraction and synthesis, overlap divisors and shared window gradients passed",
              "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
