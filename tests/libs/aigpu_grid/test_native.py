# SPDX-License-Identifier: Apache-2.0
"""Cartesian interpolation oracle with explicit affine and displacement gradients."""

import ctypes as c
from itertools import product
from math import floor, prod
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sampling import Pair
from reference_sequence import U32, case, close
from reference_spatial import CIRCULAR, EDGE, REFLECT, ZERO, Planes, coords, flatten, uniform

X, FIELD, MATRIX, FILL = range(4)
NEAREST, LINEAR, CUBIC = range(3)
LAST, ENABLED, ALIGN, OFFSET, PIXEL, SHARE_F, SHARE_M = (1 << i for i in range(7))


class Shape(c.Structure):
    _fields_ = [("shape", Pair)] + [(key, U32) for key in (
        "optional", "gradients", "controls", "mode", "boundary",
    )]


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("elements", c.c_uint64*4)] + [(key, c.c_uint64) for key in (
        "result_elements", "stencil_bytes", "scatter_bytes", "coordinate_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Affine(c.Structure):
    _fields_ = [("rank", U32), ("output", U32*3)] + [(key, U32) for key in (
        "batches", "optional", "gradients", "controls",
    )]


class Generated(c.Structure):
    final_elements = 0
    _fields_ = [("elements", c.c_uint64*2)] + [(key, c.c_uint64) for key in (
        "result_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def origin(location, shape, aligned):
    def center(i, n):
        if aligned:
            return 2*i/(n-1) - 1 if n > 1 else 0.
        return (2*i+1)/n - 1
    return [center(i, n) for i, n in zip(location, shape)][::-1] + [1.]


def block(b, site, size, controls, rank):
    matrix = 0 if controls & SHARE_M else b*rank*(rank+1)
    field = site*rank if controls & SHARE_F else (b*size+site)*rank
    return matrix, field


def generation(api, shape, batches, controls, grads, seed):
    rng = random.Random(seed)
    n, rank = prod(shape), len(shape)
    size = n*rank*batches
    s = Affine(rank, (U32*3)(*shape), batches, 2, grads, controls)
    m = uniform(rng, rank*(rank+1)*(1 if controls & SHARE_M else batches))
    field = uniform(rng, n*rank*(1 if controls & SHARE_F else batches))
    sources = {0: m, 1: field}
    dy = uniform(rng, size)
    if grads:
        sources["upstream"] = dy
    if controls & ENABLED:
        sources["enabled"] = [int(i % 3 != 2) for i in range(n*batches)]
    dm = [0.]*len(m)
    df = [0.]*len(field)
    out = [0.]*size
    for b in range(batches):
        for k, site in enumerate(coords(shape)):
            pos = b*n+k
            if controls & ENABLED and not sources["enabled"][pos]:
                continue
            row = origin(site, shape, controls & ALIGN)
            matrix, start = block(b, k, n, controls, rank)
            for d in range(rank):
                j = pos*rank+d
                df[start+d] += dy[j]
                out[j] = field[start+d]
                for a in row:
                    out[j] += m[matrix]*a
                    dm[matrix] += dy[j]*a
                    matrix += 1
    expected = {"result": out, 0: dm, 1: df}
    case.assertEqual(api.plan(s).workspace_bytes, 0)
    for key, values in api.evaluate(s, sources, {"result": size}, workers=1+seed % 7).items():
        close(values, expected[key], ("generation", seed, key))


def extend(i, size, boundary, aligned):
    if 0 <= i < size:
        return i
    if boundary == ZERO:
        return None
    if boundary == EDGE:
        return min(max(i, 0), size-1)
    if boundary == CIRCULAR:
        return i % size
    if size == 1:
        return 0
    if aligned:
        period = 2*(size-1)
        return min(i % period, (-i) % period)
    period = 2*size
    return min(i % period, (-i-1) % period)


def cubic(x):
    a = -.75
    t = abs(x)
    if t < 1:
        y = (a+2)*t**3 - (a+3)*t**2 + 1
        d = 3*(a+2)*t**2 - 2*(a+3)*t
    elif t < 2:
        y = a*t**3 - 5*a*t**2 + 8*a*t - 4*a
        d = 3*a*t**2 - 10*a*t + 8*a
    else:
        return 0., 0.
    return y, -d if x < 0 else d


def interpolate(x, n, s):
    mode, boundary, aligned = s.mode, s.boundary, bool(s.controls & ALIGN)
    if mode == CUBIC:
        return [(extend(i, n, boundary, aligned), *cubic(x-i)) for i in range(floor(x)-1, floor(x)+3)]
    slope = 1.
    if boundary == REFLECT and n > 1:
        width = n-int(aligned)
        shift = 0 if aligned else .5
        phase = (x+shift) % (2*width)
        x = width - abs(phase-width) - shift
        slope = 1. if phase < width else -1.
    if boundary in (REFLECT, EDGE):
        if x <= 0 or x >= n-1:
            slope = 0.
        x = min(max(x, 0), n-1)
    if boundary == CIRCULAR:
        x %= n
    if mode == NEAREST:
        return [(extend(round(x), n, boundary, aligned), 1., 0.)]
    i = floor(x)
    return [(extend(i, n, boundary, aligned), i+1-x, -slope),
            (extend(i+1, n, boundary, aligned), x-i, slope)]


def reference(s, inputs):
    p = s.shape
    opts = s.controls
    out = {"result": [0.]*p.ny}
    for key in (X, FIELD, MATRIX, FILL):
        if key in inputs:
            out[key] = [0.]*len(inputs[key])
    dy = inputs.get("upstream", [0.]*p.ny)
    n = prod(p.target)
    scales = [(length - int(bool(opts & ALIGN)))/2 for length in reversed(p.source)]
    for b in range(p.batches):
        for k, site in enumerate(coords(p.target)):
            if opts & ENABLED and not inputs["enabled"][b*n+k]:
                continue
            matrix, field = block(b, k, n, opts, p.rank)
            root = origin(site, p.target, opts & ALIGN)
            tables = []
            for d, length in enumerate(reversed(p.source)):
                value = root[d]
                row = matrix + d*(p.rank+1)
                if MATRIX in inputs:
                    value = sum(a*v for a, v in zip(inputs[MATRIX][row:], root))
                pixel = (length-1)/2 + value*scales[d]
                if FIELD in inputs:
                    if not opts & OFFSET:
                        pixel = 0. if opts & PIXEL else (length-1)/2
                    unit = 1. if opts & PIXEL else scales[d]
                    pixel += inputs[FIELD][field+d]*unit
                tables.append(interpolate(pixel, length, s))
            for sample in product(*tables):
                location = [i for i, _, _ in reversed(sample)]
                valid = None not in location
                linear = flatten(p.source, location) if valid else None
                coefficient = prod(w for _, w, _ in sample)
                contribution = 0.
                for channel in range(p.channels):
                    j = p.output_index(b, channel, k, opts & LAST)
                    if valid:
                        index = p.input_index(b, channel, linear, opts & LAST)
                        term = inputs[X][index]
                        out[X][index] += dy[j]*coefficient
                    elif FILL in inputs:
                        term = inputs[FILL][channel]
                        out[FILL][channel] += dy[j]*coefficient
                    else:
                        term = 0.
                    out["result"][j] += term*coefficient
                    contribution += term*dy[j]
                for axis in range(p.rank):
                    factor = prod(g if i == axis else w for i, (_, w, g) in enumerate(sample))
                    pixel_gradient = contribution*factor
                    if FIELD in inputs:
                        out[FIELD][field+axis] += pixel_gradient*(1. if opts & PIXEL else scales[axis])
                    if MATRIX in inputs:
                        for j, v in enumerate(root):
                            out[MATRIX][matrix+axis*(p.rank+1)+j] += pixel_gradient*scales[axis]*v
    return out


def verify(api, s, seed):
    rng = random.Random(seed)
    p = s.shape
    opts = s.controls
    n = prod(p.target)
    inputs = {X: uniform(rng, p.nx)}
    if s.optional & 2:
        count = n*p.rank*(1 if opts & SHARE_F else p.batches)
        inputs[FIELD] = [v*8 for v in uniform(rng, count)]
    if s.optional & 4:
        count = p.rank*(p.rank+1)*(1 if opts & SHARE_M else p.batches)
        inputs[MATRIX] = uniform(rng, count)
    if s.optional & 8:
        inputs[FILL] = uniform(rng, p.channels)
    if s.gradients:
        inputs["upstream"] = uniform(rng, p.ny)
    if opts & ENABLED:
        inputs["enabled"] = [int(i % 4 != 2) for i in range(n*p.batches)]
    info = api.plan(s)
    case.assertEqual(info.stencil_bytes, 8*n*p.batches*p.rank*(1+3*(2**s.mode)))
    case.assertEqual(info.workspace_bytes, info.stencil_bytes+info.coordinate_bytes+info.scatter_bytes)
    expected = reference(s, inputs)
    actual = api.evaluate(s, inputs, {"result": p.ny}, workers=1 + seed % 9)
    for key in actual:
        close(actual[key], expected[key], (seed, s.mode, s.boundary, opts, key))


def main(path, module=None):
    with Planes(path, "aigpu_grid", Shape, 4, Sizes, module) as api:
        p = Pair.make((2, 3), (2, 2), 1, 2)
        verify(api, Shape(p, 14, 15, LAST | ENABLED | OFFSET | SHARE_M, LINEAR, ZERO), 671)
        p = Pair.make((3,), (4,), 2)
        verify(api, Shape(p, 2, 3, SHARE_F | PIXEL, CUBIC, REFLECT), 103)
        s = Shape(Pair.make((2,), (1,)), 2, 2, 0, LINEAR, EDGE)
        api.evaluate(s, {X: [-1e38, 1e38], FIELD: [0.], "upstream": [2.]}, {"result": 1}, reject=True)
        if not module:
            for seed in range(144):
                rng = random.Random(seed)
                mode = seed % 3
                boundary = (seed//3) % 4
                rank = (seed//12) % 3 + 1
                dims = [tuple(rng.randint(1, 4) for _ in range(rank)) for _ in range(2)]
                p = Pair.make(*dims, 2, 2)
                opt = (2, 4, 6, 2)[seed//36] | (8 if boundary == ZERO else 0)
                flags = seed % 8
                if opt & 2:
                    if seed % 5 == 1 or opt & 4:
                        flags |= OFFSET
                    flags |= PIXEL if seed % 7 < 4 else 0
                    flags |= SHARE_F if seed % 3 else 0
                if opt & 4 and seed % 5:
                    flags |= SHARE_M
                grads = (1 | opt) if seed % 7 else 0
                verify(api, Shape(p, opt, grads, flags, mode, boundary), seed)
    with Planes(path, "aigpu_affine_grid", Affine, 2, Generated, module) as api:
        generation(api, (2, 2), 2, ENABLED | SHARE_M | SHARE_F, 3, 177)
        if not module:
            for i in range(48):
                opts = (ALIGN if i % 2 else 0) | (ENABLED if i % 5 else 0)
                opts |= (0, SHARE_M, SHARE_F, SHARE_M | SHARE_F)[(i//2) % 4]
                generation(api, (1, 3, 4)[:i % 3 + 1], 2, opts, i % 4, i)
    print("Grid sampling, image and parameter adjoints, affine coordinates and rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
