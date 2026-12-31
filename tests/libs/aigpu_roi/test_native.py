# SPDX-License-Identifier: Apache-2.0
"""Build each sampled or clipped bin with an independent scalar derivative tape."""

import ctypes as c
from math import ceil, floor, pi, prod
from itertools import product
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_scalar import Tape
from reference_sequence import F32, U32, case, close
from reference_spatial import CIRCULAR, EDGE, REFLECT, ZERO, Planes, coords, flatten, mapped, offset, uniform

X, BOXES, OFFSET, WEIGHT = range(4)
MEAN, MAX, POOL_MAX, POOL_MEAN = range(4)
LAST, ENABLED, ALIGNED, SENSITIVE, ROTATED, CLOCKWISE, DEGREES, TABLE, SIGMOID = (1 << i for i in range(9))
CLIP = 4


class Shape(c.Structure):
    _fields_ = [("rank", U32), ("input", U32*3), ("pooled", U32*3), ("samples", U32*3)] + [
        (key, U32) for key in ("batches", "channels", "regions", "groups", "optional",
                              "gradients", "controls", "mode", "boundary", "limit")
    ] + [("scale", F32*3), ("offset_scale", F32)]

    @property
    def source(self):
        return tuple(self.input[:self.rank])

    @property
    def target(self):
        return tuple(self.pooled[:self.rank])

    @property
    def features(self):
        return self.channels // prod(self.target) if self.controls & SENSITIVE else self.channels

    @property
    def columns(self):
        return 6 if self.controls & ROTATED else 2*self.rank + 1

    @property
    def fields(self):
        return self.regions*self.groups*prod(self.target)

    @property
    def total(self):
        return self.regions*self.features*prod(self.target)

    def sources(self, seed):
        gen = random.Random(seed)
        boxes = []
        for i in range(self.regions):
            boxes.append((i % self.batches) if i < 2 else 0)
            if self.controls & ROTATED:
                boxes.extend([1.62, 1.25, 2.8, 1.96, 39.5 if self.controls & DEGREES else -.57])
            else:
                starts = [gen.uniform(-1.3, 1.) for _ in range(self.rank)]
                boxes.extend(starts)
                boxes.extend(a + gen.uniform(.52, 3.7) for a in starts)
        args = {X: uniform(gen, self.batches*self.channels*prod(self.source)),
                BOXES: [F32(x).value for x in boxes]}
        if self.optional & 4:
            args[OFFSET] = uniform(gen, self.fields*self.rank)
        if self.optional & 8:
            args[WEIGHT] = uniform(gen, self.fields)
        if self.controls & ENABLED:
            args["enabled"] = [int(i % 3 != 1) for i in range(self.regions)]
            args[BOXES][self.columns:2*self.columns] = [-1.] * self.columns
        if self.gradients:
            args["upstream"] = uniform(gen, self.total)
        return args


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("channels", U32), ("columns", U32), ("elements", c.c_uint64*4)] + [
        (key, c.c_uint64) for key in (
            "result_elements", "table_bytes", "winner_bytes", "scatter_bytes", "reduction_bytes",
            "workspace_bytes", "staging_bytes", "device_bytes",
        )
    ]


def interpolate(s, x, batch, channel, point):
    edges = []
    for t, n in zip(point, s.source):
        policy = s.boundary
        if policy == CLIP:
            if float(t) < -1 or float(t) > n:
                return 0.
            policy = EDGE
        start = floor(float(t))
        endpoints = []
        for j in (start, start+1):
            site = 0 if policy == REFLECT and n == 1 else mapped(j, n, policy)
            if site is not None:
                endpoints.append((site, (start + 1 - t) if j == start else (t - start)))
        edges.append(endpoints)
    value = 0.
    for corner in product(*edges):
        indices, weights = zip(*corner)
        site = flatten(s.source, indices)
        value += x[offset(batch, channel, site, s.channels, s.source, s.controls & LAST)]*prod(weights)
    return value


def away(value):
    return floor(value + .5) if value >= 0 else ceil(value - .5)


def samples(s, x, region, channel, cell, field):
    batch = int(float(region[0]))
    start = [region[s.rank-d]*s.scale[d] for d in range(s.rank)]
    upper = [region[2*s.rank-d]*s.scale[d] for d in range(s.rank)]
    if s.mode >= POOL_MAX:
        intervals = []
        for a, end, n, p, j in zip(start, upper, s.source, s.target, cell):
            low = away(float(a))
            size = 1 + away(float(end)) - low
            first = low + floor(size*j/p)
            stop = low + ceil(size*(j+1)/p)
            intervals.append(range(max(0, first), min(stop, n)))
        for coordinate in product(*intervals):
            site = flatten(s.source, coordinate)
            yield x[offset(batch, channel, site, s.channels, s.source, s.controls & LAST)]
        return
    rotated = s.controls & ROTATED
    extents = upper if rotated else [b - a for a, b in zip(start, upper)]
    if not s.controls & ALIGNED:
        extents = [width if float(width) >= 1 else 1. for width in extents]
    else:
        start = [a - .5 for a in start]
    counts = [s.samples[d] or ceil(float(n)/p) for d, (n, p) in enumerate(zip(extents, s.target))]
    for sample in coords(counts):
        shift = []
        for axis, (j, i, n, p) in enumerate(zip(cell, sample, counts, s.target)):
            u = (j + (i + .5)/n)/p + field[axis]*s.offset_scale
            shift.append((u - (.5 if rotated else 0))*extents[axis])
        if rotated:
            angle = region[-1] * (pi/180 if s.controls & DEGREES else 1)
            if s.controls & CLOCKWISE:
                angle = -angle
            y, xcoord = shift
            shift = [y*angle.cos() - xcoord*angle.sin(), xcoord*angle.cos() + y*angle.sin()]
        point = [a + u for a, u in zip(start, shift)]
        yield interpolate(s, x, batch, channel, point)


def reference(s, args):
    tape = Tape()
    vars = {i: [tape.leaf(x) for x in values] for i, values in args.items() if isinstance(i, int)}
    output = [0.] * s.total
    width = prod(s.target)
    for r in range(s.regions):
        if "enabled" in args and not args["enabled"][r]:
            continue
        region = vars[BOXES][r*s.columns:(r+1)*s.columns]
        for j in range(s.features):
            group = r*s.groups + j//(s.features//s.groups)
            for k, cell in enumerate(coords(s.target)):
                channel = j*width + k if s.controls & SENSITIVE else j
                field = [0.]*s.rank
                if OFFSET in vars:
                    field = [vars[OFFSET][(group*s.rank + d)*width + k] for d in reversed(range(s.rank))]
                values = list(samples(s, vars[X], region, channel, cell, field))
                if not values:
                    continue
                result = max(values, key=float) if s.mode in (MAX, POOL_MAX) else sum(values)/len(values)
                if WEIGHT in vars:
                    weight = vars[WEIGHT][group*width + k]
                    result *= weight.sigmoid() if s.controls & SIGMOID else weight
                output[offset(r, j, k, s.features, s.target, s.controls & LAST)] = result
    tape.pullback(output, args.get("upstream", [0.]*s.total))
    expected = {i: [x.grad for x in values] for i, values in vars.items()}
    expected["result"] = [float(x) for x in output]
    return expected


def verify(api, s, seed):
    inputs = s.sources(seed)
    info = api.plan(s)
    case.assertEqual((info.channels, info.columns), (s.features, s.columns))
    cache = s.fields * s.limit * (4*s.rank+1) if s.controls & TABLE else 0
    winners = s.mode in (MAX, POOL_MAX) and s.gradients & 7
    case.assertEqual(info.table_bytes, cache*8)
    case.assertEqual(info.winner_bytes, s.total*8 if winners else 0)
    case.assertEqual(info.scatter_bytes, len(inputs[X])*16 if s.gradients & 1 else 0)
    reduced = (s.total if s.gradients & 8 else 0) + (s.fields*2*(s.columns-1) if s.gradients & 2 else 0)
    case.assertEqual(info.reduction_bytes, reduced*8)
    case.assertEqual(info.workspace_bytes, info.table_bytes + info.winner_bytes
                     + info.scatter_bytes + info.reduction_bytes)
    expected = reference(s, inputs)
    actual = api.evaluate(s, inputs, {"result": s.total}, 1 + seed % 9)
    for key in actual:
        close(actual[key], expected[key], (seed, key))
    if not api.image and s.mode < POOL_MAX:
        s.controls ^= TABLE
        copy = api.evaluate(s, inputs, {"result": s.total}, 1)
        case.assertEqual(actual, copy)
        s.controls ^= TABLE
    return inputs


def make(rank, mode, controls, optional=12, boundary=CLIP, samples=1, features=2, regions=3):
    n = (4, 3, 2)[:rank]
    p = (2, 2, 1)[:rank]
    channels = features * (prod(p) if controls & SENSITIVE else 1)
    if mode >= POOL_MAX:
        optional &= 8
        samples = 0
        boundary = CLIP
        controls &= LAST | ENABLED | SENSITIVE | SIGMOID
    if not optional & 8:
        controls &= ~SIGMOID
    gradients = (1 if mode >= POOL_MAX else 3) | optional
    return Shape(rank, (U32*3)(*n), (U32*3)(*p), (U32*3)(*([samples]*rank)),
                 2, channels, regions, features, optional, gradients,
                 controls, mode, boundary, 0 if mode >= POOL_MAX else 128,
                 (F32*3)(*(.875, 1.34, .76)[:rank]), .31 if optional & 4 else 0)


def sweep(api):
    rng = random.Random(129)
    for i in range(62):
        rank = 1 + i % 3
        mode = i % 4
        controls = rng.randrange(16) | (SIGMOID if i % 5 else 0)
        if rank == 2 and i % 2:
            controls |= ROTATED | (DEGREES if i % 3 else CLOCKWISE)
        optional = rng.choice([0, 4, 8, 12])
        s = make(rank, mode, controls, optional, i % 5, i % 2)
        s.groups = rng.choice([1, 2])
        if i % 3:
            s.gradients &= rng.randrange(16)
        verify(api, s, i)


def main(path, image=None):
    with Planes(path, "aigpu_roi", Shape, 4, Sizes, image) as api:
        s = make(2, MAX, ALIGNED | ROTATED | TABLE | CLOCKWISE | LAST | ENABLED | SIGMOID,
                 samples=2, features=1, regions=2)
        s.limit = 4
        args = verify(api, s, 913)
        args[BOXES][0] = .5
        api.evaluate(s, args, {"result": s.total}, reject=True)
        s = make(1, MEAN, ENABLED, 0, CIRCULAR, 0, features=1, regions=2)
        verify(api, s, 814)
        s = make(2, POOL_MAX, SENSITIVE, 8, features=1, regions=1)
        verify(api, s, 715)
        if not image:
            sweep(api)
    print("Region pooling, rotated coordinates, modulation and adjoints passed", "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
