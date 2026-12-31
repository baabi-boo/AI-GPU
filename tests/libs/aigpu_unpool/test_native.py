# SPDX-License-Identifier: Apache-2.0
"""Independent collision groups and deterministic unpool gradients."""

import ctypes as c
from math import fsum, prod
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Handle, U32, case, close, ok
from reference_sampling import Pair
from reference_spatial import Planes, uniform

X, FILL = range(2)
SUM, MEAN, FIRST, LAST, MAX, REJECT = range(6)
CHANNEL_LAST, ENABLED = 1, 2


class Shape(c.Structure):
    _fields_ = [("shape", Pair)] + [(key, U32) for key in (
        "optional", "gradients", "controls", "collision",
    )]


class Sizes(c.Structure):
    _fields_ = [("elements", c.c_uint64*2)] + [(key, c.c_uint64) for key in (
        "result_elements", "indices_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Buffers(c.Structure):
    _fields_ = [("inputs", Handle*2)] + [(key, Handle) for key in (
        "indices", "upstream", "enabled", "result",
    )] + [("derivatives", Handle*2)]


def reference(s, x, indices, fill, dy, mask):
    p = s.shape
    last = s.controls & CHANNEL_LAST
    bins = [[] for _ in range(p.ny)]
    channels = [None]*p.ny
    for b in range(p.batches):
        for ch in range(p.channels):
            for j in range(prod(p.target)):
                channels[p.output_index(b, ch, j, last)] = ch
            for i in range(prod(p.source)):
                k = p.input_index(b, ch, i, last)
                if indices[k] == -1 or (mask is not None and not mask[b*prod(p.source) + i]):
                    continue
                bins[p.output_index(b, ch, indices[k], last)].append(k)
    y = [0.]*p.ny
    dx = [0.]*p.nx
    df = [0.]*p.channels
    for j, sources in enumerate(bins):
        gradient = dy[j] if dy is not None else 0.
        if not sources:
            y[j] = fill[channels[j]] if fill is not None else 0.
            df[channels[j]] += gradient
        elif s.collision in (SUM, MEAN):
            count = len(sources) if s.collision == MEAN else 1
            y[j] = fsum(x[i] for i in sources)/count
            for i in sources:
                dx[i] = gradient / count
        else:
            if s.collision == REJECT:
                case.assertEqual(len(sources), 1)
            if s.collision == MAX:
                winner = max(sources, key=lambda i: x[i])
            else:
                winner = sources[-1 if s.collision == LAST else 0]
            y[j] = x[winner]
            dx[winner] = gradient
    return y, dx, df


def ptr(values):
    return c.addressof(values) if values is not None else None


class Unpool(Planes):
    def __init__(self, path, module):
        super().__init__(path, "aigpu_unpool", Shape, 2, Sizes, module)
        jobs = [c.POINTER(Shape), c.POINTER(Buffers)]
        self.host.argtypes = [*jobs, U32]
        self.device.argtypes = [Handle, *jobs]

    def check(self, s, seed, reject=False):
        p = s.shape
        info = self.plan(s)
        case.assertEqual(list(info.elements), [p.nx, p.channels if s.optional else 0])
        case.assertEqual(info.result_elements, p.ny)
        case.assertEqual(info.indices_bytes, 8*p.nx)
        rng = random.Random(seed)
        x = (F32*p.nx)(*uniform(rng, p.nx))
        indices = (c.c_int64*p.nx)(*(rng.randint(-1, prod(p.target)-1) for _ in x))
        if reject:
            indices[:] = [0]*p.nx
        elif s.collision == REJECT:
            for b in range(p.batches):
                for ch in range(p.channels):
                    for i in range(prod(p.source)):
                        k = p.input_index(b, ch, i, s.controls & CHANNEL_LAST)
                        indices[k] = i if i < prod(p.target) else -1
        dy = (F32*p.ny)(*uniform(rng, p.ny)) if s.gradients else None
        fill = (F32*p.channels)(*uniform(rng, p.channels)) if s.optional else None
        count = p.nx // p.channels
        mask = (c.c_uint8*count)(*(int(i % 4 != 1) for i in range(count))) if s.controls & ENABLED else None
        y = (F32*p.ny)(*([911.]*p.ny))
        dx = (F32*p.nx)(*([911.]*p.nx)) if s.gradients & 1 else None
        df = (F32*p.channels)(*([911.]*p.channels)) if s.gradients & 2 else None
        args = Buffers((Handle*2)(ptr(x), ptr(fill)), ptr(indices), ptr(dy), ptr(mask),
                       ptr(y), (Handle*2)(ptr(dx), ptr(df)))
        sources = sum(c.sizeof(t) for t in (x, indices, dy, fill, mask) if t is not None)
        staging = sum(c.sizeof(t) for t in (y, dx, df) if t is not None)
        case.assertEqual(staging, info.staging_bytes)
        case.assertEqual(sources + staging + info.workspace_bytes, info.device_bytes)
        rc = self.device(self.handle, s, args) if self.handle else self.host(s, args, 1 + seed % 12)
        if reject:
            case.assertNotEqual(rc, 0)
            for values in (y, dx, df):
                if values is not None:
                    case.assertTrue(all(v == 911. for v in values))
            return
        ok(self.lib, rc)
        for key, actual, expected in zip(("y", "dx", "df"), (y, dx, df),
                                         reference(s, x, indices, fill, dy, mask)):
            if actual is not None:
                close(actual, expected, (key, seed, s.collision))


def main(path, module=None):
    with Unpool(path, module) as api:
        p = Pair.make((2, 3), (3, 2), 1, 2)
        api.check(Shape(p, 2, 3, CHANNEL_LAST | ENABLED, MEAN), 277)
        api.check(Shape(p, 0, 1, 0, MAX), 418)
        api.check(Shape(p, 2, 3, 0, REJECT), 94, reject=True)
        if not module:
            for i in range(192):
                p = Pair.make((3, 1, 7), (2, 2, 1), 2, 3) if i & 1 else Pair.make((6,), (12,), 3, 2)
                opt = 2 if (i//3) % 3 else 0
                s = Shape(p, opt, (1 | opt) & (i//6), (i//5) % 4, i % 6)
                api.check(s, i)
        print("Unpool collisions, missing-site derivatives and transaction rollback passed",
              "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
