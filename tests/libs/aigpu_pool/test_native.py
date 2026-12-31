# SPDX-License-Identifier: Apache-2.0
"""Compare direct and adaptive pooling against independent scalar windows."""

import ctypes as c
from itertools import product
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Handle, U32, case, close, ok
from reference_spatial import CIRCULAR, EDGE, REFLECT, ZERO, Planes, Window, coords, flatten
from reference_spatial import mapped, offset, uniform

X, TEMPERATURE = range(2)
MAX, MIN, SUM, MEAN, RMS, LP, LOGMEANEXP, SOFTMAX = range(8)
LAST, ENABLED, ADAPTIVE, CEIL, INCLUDE_PAD, INDEX, INDICES = (1 << i for i in range(7))


class Shape(c.Structure):
    _fields_ = [("window", Window)] + [(key, U32) for key in (
        "batches", "channels", "optional", "gradients", "controls", "mode",
    )] + [("target", U32 * 3), ("divisor", U32), ("power", F32), ("temperature", F32)]

    @property
    def output(self):
        w = self.window
        if self.controls & ADAPTIVE:
            return tuple(self.target[:w.rank])
        dims = []
        for d, n in enumerate(w.image):
            end = n + w.before[d]
            stop = end + w.after[d] - (w.kernel[d] - 1)*w.dilation[d]
            if self.controls & CEIL:
                stop = min(end, stop + w.stride[d] - 1)
            dims.append(len(range(0, stop, w.stride[d])))
        return tuple(dims)

    def neighbors(self, position):
        w = self.window
        if self.controls & ADAPTIVE:
            axes = []
            for i, j in enumerate(position):
                axes.append([x for x in range(w.input[i])
                             if (x+1)*self.target[i] > j*w.input[i]
                             and x*self.target[i] < (j+1)*w.input[i]])
            indices = [flatten(w.image, x) for x in product(*axes)]
            return indices, len(indices)
        result = []
        count = 0
        for tap in coords(w.taps):
            raw = [j*w.stride[i] + tap[i]*w.dilation[i] - w.before[i] for i, j in enumerate(position)]
            mapped_site = [mapped(x, w.input[i], w.boundary) for i, x in enumerate(raw)]
            if all(-w.before[i] <= x < w.input[i] + w.after[i] for i, x in enumerate(raw)):
                count += 1
            if None not in mapped_site:
                result.append(flatten(w.image, mapped_site))
        return result, count


class Sizes(c.Structure):
    _fields_ = [("output", U32 * 3), ("indexed", U32), ("elements", c.c_uint64 * 2)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "index_bytes", "indices_bytes", "workspace_bytes", "staging_bytes",
            "device_bytes",
        )
    ]


class Buffers(c.Structure):
    _fields_ = [("inputs", Handle * 2), ("upstream", Handle), ("enabled", Handle),
                ("result", Handle), ("indices", Handle), ("derivatives", Handle * 2)]


class Pool(Planes):
    def __init__(self, path, image):
        super().__init__(path, "aigpu_pool", Shape, 2, Sizes, image)
        args = [c.POINTER(Shape), c.POINTER(Buffers)]
        self.host.argtypes = [*args, U32]
        self.device.argtypes = [Handle, *args]

    def check(self, s, seed, bad=False):
        info = self.plan(s)
        case.assertEqual(tuple(info.output[:s.window.rank]), s.output)
        nx = s.batches*s.channels*math.prod(s.window.image)
        ny = s.batches*s.channels*math.prod(s.output)
        has_indices = bool(s.controls & INDICES)
        case.assertEqual(info.result_elements, ny)
        case.assertEqual(info.indices_bytes, 8*ny if has_indices else 0)
        case.assertEqual(list(info.elements), [nx, s.channels if s.optional else 0])
        generator = random.Random(seed)
        x = (F32 * nx)(*uniform(generator, nx))
        if bad:
            x[:] = [2e38]*nx
        t = (F32 * s.channels)(*(.75 + i*.5 for i in range(s.channels))) if s.optional else None
        dy = (F32 * ny)(*uniform(generator, ny)) if s.gradients else None
        count = ny // s.channels
        enabled = (c.c_uint8 * count)(*(int(i % 5 != 1) for i in range(count))) if s.controls & ENABLED else None
        tag = (c.c_int64 * ny)(*([-23]*ny)) if has_indices else None
        y = (F32 * ny)(*([42.5]*ny))
        dx = (F32 * nx)(*([42.5]*nx)) if s.gradients & 1 else None
        dt = (F32 * s.channels)(*([42.5]*s.channels)) if s.gradients & 2 else None

        def ptr(tensor):
            return c.addressof(tensor) if tensor is not None else None

        args = Buffers((Handle*2)(ptr(x), ptr(t)), ptr(dy), ptr(enabled), ptr(y), ptr(tag),
                       (Handle*2)(ptr(dx), ptr(dt)))
        results = sum(c.sizeof(a) for a in (y, tag, dx, dt) if a is not None)
        sources = sum(c.sizeof(a) for a in (x, t, dy, enabled) if a is not None)
        case.assertEqual(info.staging_bytes, results)
        case.assertEqual(info.device_bytes, info.workspace_bytes + results + sources)
        if self.handle:
            rc = self.device(self.handle, s, args)
        else:
            rc = self.host(s, args, 1 + seed % 13)
        if bad:
            case.assertNotEqual(rc, 0)
            case.assertTrue(all(a == 42.5 for a in y))
            case.assertTrue(all(a == 42.5 for a in dx))
            return
        ok(self.lib, rc)
        ey, edx, edt, indices = reference(s, x, t, dy, enabled, ny)
        close(y, ey, (seed, "forward"))
        if dx is not None:
            close(dx, edx, (seed, "dx"))
        if dt is not None:
            close(dt, edt, (seed, "dt"))
        if tag is not None:
            case.assertEqual(list(tag), indices)


def reduce(s, x, size, t):
    if not x:
        return 0., [], 0., None
    if s.mode in (MAX, MIN):
        extreme = (max if s.mode == MAX else min)(x)
        winner = x.index(extreme)
        return extreme, [int(i == winner) for i in range(len(x))], 0., winner
    if s.mode == SUM:
        return sum(x), [1.]*len(x), 0., None
    divisor = s.divisor or (size if s.controls & INCLUDE_PAD else len(x))
    if s.mode == MEAN:
        return sum(x) / divisor, [1/divisor]*len(x), 0., None
    if s.mode == RMS:
        y = math.sqrt(sum(v*v for v in x) / divisor)
        return y, [v/(divisor*y) if y else 0. for v in x], 0., None
    if s.mode == LP:
        y = sum(abs(v)**s.power for v in x)**(1/s.power)
        return y, [math.copysign((abs(v)/y)**(s.power-1), v) if v else 0. for v in x], 0., None
    weights = [math.exp(v/t) for v in x]
    mass = sum(weights)
    p = [w / mass for w in weights]
    mean = sum(v*w for v, w in zip(x, p))
    if s.mode == LOGMEANEXP:
        logavg = math.log(mass / len(x))
        return t * logavg, p, logavg - mean/t, None
    slope = [w * (1 + (v-mean)/t) for v, w in zip(x, p)]
    dt = -sum((v-mean)**2*w for v, w in zip(x, p)) / (t*t)
    return mean, slope, dt, None


def reference(s, x, t, dy, mask, ny):
    y = [0.]*ny
    dx = [0.]*len(x)
    dt = [0.]*s.channels
    indices = [-1]*ny
    last = s.controls & LAST
    for r, point in enumerate(coords(s.output)):
        sites, count = s.neighbors(point)
        for b in range(s.batches):
            if mask is not None and not mask[b*math.prod(s.output)+r]:
                continue
            for channel in range(s.channels):
                j = offset(b, channel, r, s.channels, s.output, last)
                positions = [offset(b, channel, site, s.channels, s.window.image, last) for site in sites]
                samples = [x[i] for i in positions]
                temp = t[channel] if t is not None else s.temperature
                y[j], slopes, g, winner = reduce(s, samples, count, temp)
                if winner is not None:
                    indices[j] = sites[winner]
                if dy is not None:
                    dt[channel] += dy[j]*g
                    for i, slope in zip(positions, slopes):
                        dx[i] += dy[j]*slope
    return y, dx, dt, indices


def adaptive(image, target, mode):
    w = Window()
    w.rank = len(image)
    w.input = (U32*3)(*image)
    s = Shape(w, 1, 2, 0, 1, ADAPTIVE | LAST, mode)
    s.target = (U32*3)(*target)
    return s


def main(path, image=None):
    with Pool(path, image) as api:
        w = Window.make((3, 3), (2, 2), before=(1, 0), stride=(2, 2), mode=REFLECT)
        api.check(Shape(w, 1, 2, 0, 1, LAST | INDICES, MAX), 502)
        s = adaptive((3,), (4,), SOFTMAX)
        s.optional, s.gradients = 2, 3
        api.check(s, 503)
        w = Window.make((4,), (3,), stride=(2,), after=(0,))
        api.check(Shape(w, 1, 1, 0, 1, CEIL | INCLUDE_PAD, MEAN), 504)
        s = Shape(w, 1, 1, 0, 1, 0, SUM)
        api.check(s, 505, bad=True)
        if not image:
            for seed in range(160):
                mode = seed % 8
                if seed & 8:
                    s = adaptive((3, 2, 2), (2, 3, 1), mode)
                else:
                    boundary = (seed // 16) % 4
                    w = Window.make((4, 3), (3, 2), stride=(2, 2), dilation=(1, 2),
                                    before=(1, 2), after=(0, 1), mode=boundary)
                    s = Shape(w, 2, 3, 0, 1, 0, mode)
                    if boundary == ZERO:
                        s.controls |= CEIL
                        if mode in (MEAN, RMS):
                            s.controls |= INCLUDE_PAD
                    if seed % 5 == 1:
                        s.controls |= INDEX
                s.controls ^= seed % 4
                s.gradients = int(seed % 5 != 0)
                if mode in (MAX, MIN):
                    s.controls |= INDICES
                if mode in (RMS, MEAN) and seed % 3 == 1:
                    s.divisor = 7
                if mode == LP:
                    s.power = 2.25
                if mode in (SOFTMAX, LOGMEANEXP):
                    if seed % 3:
                        s.optional = 2
                        s.gradients |= 2
                    else:
                        s.temperature = .5
                api.check(s, seed)
        print("Adaptive and fixed pooling, thermal gradients, indices and rollback passed",
              "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
