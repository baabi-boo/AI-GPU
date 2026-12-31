# SPDX-License-Identifier: Apache-2.0
"""Independent packed QKV transpose, normalization and rotation oracle."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import F32, Handle, U32, library

LINEAR, RMS, LAYER = range(3)
RESIDUAL, BIAS, Q_GAIN, K_GAIN, Q_BIAS, K_BIAS, HEADS, UNIT, GROUPED, MASK, IDS = (
    1 << i for i in range(11)
)
streams = ("query", "key", "value")
inputs = ("input", "residual", "bias", "q_gain", "k_gain", "q_bias", "k_bias", "rotary")
controls = ("position_ids", "enabled")
upstreams = tuple("g_" + name for name in streams)
partials = tuple("d_" + name for name in inputs)
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "heads", "kv_heads", "width", "values", "order",
        "normalization", "flags", "gradients", "first_position", "positions",
        "first_feature", "rotary_features", "pairing", "reserved",
    )] + [("beta", F32), ("epsilon", F32)]


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "input", "channels", "query", "key", "value", "query_parameters",
        "key_parameters", "rotary", "token_count", "workspace_bytes",
        "device_bytes", "staging_bytes", "planning_bytes",
    )]


class Arrays(c.Structure):
    _fields_ = [(name, Handle) for name in (
        *inputs, *controls, *upstreams, *streams, *partials,
    )]


def functions(path):
    lib = library(path)
    lib.aigpu_qkv_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_qkv_host.argtypes = [*args, U32]
    lib.aigpu_qkv_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_qkv_requirements, lib.aigpu_qkv_host, lib.aigpu_qkv_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def packed(s):
    order = [(name, i) for name, n in zip(streams, (s.heads, s.kv_heads, s.kv_heads))
             for i in range(n)]
    if s.flags & GROUPED:
        # Stable partition by group, preserving Q then K then V within each.
        order.sort(key=lambda pair: pair[1] * s.kv_heads // s.heads
                   if pair[0] == "query" else pair[1])
    channel = 0
    for name, head in order:
        heads = s.heads if name == "query" else s.kv_heads
        width = s.values if name == "value" else s.width
        yield name, head, heads, width, channel
        channel += width


def project(s, x, dy, position, head, name, a, result):
    d = len(x)
    mean = math.fsum(x) / d if s.normalization == LAYER else 0
    z = [v - mean for v in x]
    inverse = 1.0
    if s.normalization:
        inverse /= math.sqrt(math.fsum(v*v for v in z) / d + s.epsilon)
    norm = [v * inverse for v in z]
    gain, bias = name[0] + "_gain", name[0] + "_bias"
    base = head * d if s.flags & HEADS else 0
    unit = int(bool(s.flags & UNIT))
    scale = ([a[gain][base+j] + unit for j in range(d)] if gain in a else [1] * d)
    y = [v * scale[j] + (a[bias][base+j] if bias in a else 0)
         for j, v in enumerate(norm)]
    for pair in range(s.rotary_features // 2):
        index = position * s.rotary_features + 2 * pair
        co, si = a["rotary"][index:index+2]
        lo = s.first_feature + (pair if s.pairing else 2 * pair)
        hi = lo + (s.rotary_features // 2 if s.pairing else 1)
        u, v = y[lo], y[hi]
        da, db = dy[lo], dy[hi]
        y[lo], y[hi] = u*co-v*si, u*si+v*co
        dy[lo], dy[hi] = da*co+db*si, db*co-da*si
        if "d_rotary" in result:
            result["d_rotary"][index] += da*u + db*v
            result["d_rotary"][index+1] += db*u - da*v
    for j, pre in enumerate(dy):
        if "d_" + gain in result:
            result["d_" + gain][base+j] += norm[j] * pre
        if "d_" + bias in result:
            result["d_" + bias][base+j] += pre
    dx = [v * f for v, f in zip(dy, scale)]
    if s.normalization:
        average = math.fsum(dx) / d if s.normalization == LAYER else 0
        projection = math.fsum(v*g for v, g in zip(norm, dx)) / d
        dx = [(g - average - v * projection) * inverse for g, v in zip(dx, norm)]
    return y, dx


def reference(s, a):
    result = {key: [0.] * len(data) for key, data in a.items() if key in streams + partials}
    channels = sum(entry[3] for entry in packed(s))
    for token in range(s.batches * s.tokens):
        if "enabled" in a and not a["enabled"][token]:
            continue
        batch, time = divmod(token, s.tokens)
        position = (a["position_ids"][token] - s.first_position if s.flags & IDS else time)
        for name, head, heads, width, channel in packed(s):
            start = token * channels + channel
            row = token * heads + head if s.order else (batch * heads + head) * s.tokens + time
            offset = row * width
            x = []
            for i in range(width):
                total = math.fsum((
                    a["input"][start+i],
                    a["residual"][start+i] * s.beta if s.flags & RESIDUAL else 0,
                    a["bias"][channel+i] if s.flags & BIAS else 0,
                ))
                x.append(F32(total).value)
            dy = a["g_" + name][offset:offset+width] if s.gradients else [0.] * width
            if name == "value":
                y, dx = x, dy
            else:
                y, dx = project(s, x, dy, position, head, name, a, result)
            result[name][offset:offset+width] = y
            for i, g in enumerate(dx):
                if "d_input" in result:
                    result["d_input"][start+i] = g
                if "d_residual" in result:
                    result["d_residual"][start+i] = s.beta * g
                if "d_bias" in result:
                    result["d_bias"][channel+i] += g
    return result


def make(s, lib, rng):
    t = s.batches * s.tokens
    counts = {
        "query": s.heads * s.width * t,
        "key": s.kv_heads * s.width * t,
        "value": s.kv_heads * s.values * t,
    }
    total = sum(counts.values())
    channels = total // t
    q = s.width * (s.heads if s.flags & HEADS else 1)
    k = s.width * (s.kv_heads if s.flags & HEADS else 1)
    counts["input"] = total
    for i, size in enumerate((total, channels, q, k, q, k)):
        if s.flags & (1 << i):
            counts[inputs[i+1]] = size
    if s.rotary_features:
        counts["rotary"] = s.rotary_features * s.positions
    if s.gradients:
        for name in streams:
            counts["g_" + name] = counts[name]
        for i, name in enumerate(inputs):
            if s.gradients & (1 << i):
                counts["d_" + name] = counts[name]

    buffers = {}
    for name, n in counts.items():
        values = ([math.nan] * n if name in streams + partials else
                  [rng.uniform(-2, 2) for _ in range(n)])
        buffers[name] = (F32 * n)(*values)
    if s.flags & MASK:
        buffers["enabled"] = (c.c_uint8 * t)(*(int(i % 3 != 1) for i in range(t)))
    if s.flags & IDS:
        ids = [s.first_position + (i//2 + i%3) % s.positions for i in range(t)]
        if s.flags & MASK:
            ids = [p if enabled else 0 for p, enabled in zip(ids, buffers["enabled"])]
        buffers["position_ids"] = (U32 * t)(*ids)
    size = Sizes()
    ok(lib, lib.aigpu_qkv_requirements(s, size))
    records = (s.heads + s.kv_heads) * t
    workspace = 4 * (s.positions + 1 + t) if s.gradients & 128 else 0
    if s.normalization:
        if s.gradients & (31 | 128):
            workspace += records * 64
        if s.gradients & 4:
            workspace += records * 56
    staging = sum(c.sizeof(v) for n, v in buffers.items() if n in streams + partials)
    device = workspace + sum(c.sizeof(data) for data in buffers.values())
    expected = (total, channels, *(counts[n] for n in streams),
                q if s.flags & (Q_GAIN | Q_BIAS) else 0,
                k if s.flags & (K_GAIN | K_BIAS) else 0,
                counts.get("rotary", 0), t, workspace, device, staging,
                workspace + counts.get("rotary", 0) * 4)
    case.assertEqual(tuple(getattr(size, name) for name, _ in Sizes._fields_), expected)
    return buffers, Arrays(**{name: c.addressof(data) for name, data in buffers.items()})


def verify(s, lib, handle, rng):
    buffers, arrays = make(s, lib, rng)
    before = {name: list(values) for name, values in buffers.items()}
    expected = reference(s, before)
    ok(lib, lib.aigpu_qkv_host(s, arrays, 9))
    host = {n: list(buffers[n]) for n in expected}

    def check():
        for name, values in expected.items():
            for i, (actual, want) in enumerate(zip(buffers[name], values)):
                case.assertTrue(math.isclose(actual, want, abs_tol=3e-6, rel_tol=3e-6),
                                (name, i, actual, want))
        for name in before.keys() - expected.keys():
            case.assertEqual(list(buffers[name]), before[name])

    check()
    for name in expected:
        buffers[name][:] = [math.nan] * len(buffers[name])
    if handle:
        ok(lib, lib.aigpu_qkv_run(handle, s, arrays))
    else:
        ok(lib, lib.aigpu_qkv_host(s, arrays, 1))
        for name in expected:
            case.assertEqual(list(buffers[name]), host[name])
    check()
    return buffers, arrays


def perturb(lib, rng):
    s = Shape(1, 2, 2, 1, 4, 2, 0, LAYER, 63 | GROUPED | UNIT | IDS, 255,
              100, 2, 0, 4, 1, 0, -0.5, 0.125)
    arrays, ptr = verify(s, lib, None, rng)
    gradients = {name: list(arrays["d_" + name]) for name in inputs}
    s.gradients = 0
    for name in partials + upstreams:
        setattr(ptr, name, None)

    def objective():
        ok(lib, lib.aigpu_qkv_host(s, ptr, 1))
        return math.fsum(value * grad for key in streams
                         for value, grad in zip(arrays[key], arrays["g_" + key]))

    for key in inputs:
        for index, saved in enumerate(arrays[key]):
            h = 2.**-9
            arrays[key][index] = saved + h
            hi = objective()
            arrays[key][index] = saved - h
            lo = objective()
            arrays[key][index] = saved
            case.assertAlmostEqual((hi-lo)/(2*h), gradients[key][index], delta=0.002)


def rollback(lib, handle, rng):
    s = Shape(1, 2, 2, 1, 3, 2, 0, RMS, 63 | IDS | MASK, 255,
              333, 3, 1, 2, 0, 0, -0.125, 0.0625)
    buffers, ptr = make(s, lib, rng)

    def invalid():
        rc = lib.aigpu_qkv_run(handle, s, ptr) if handle else lib.aigpu_qkv_host(s, ptr, 4)
        case.assertNotEqual(rc, 0)
        case.assertTrue(lib.aigpu_flash_error())
        for key in streams + partials:
            case.assertTrue(all(map(math.isnan, buffers[key])))

    for key, value in (("enabled", 2), ("position_ids", 336), ("rotary", math.nan),
                       ("g_key", math.inf), ("input", math.nan)):
        saved = buffers[key][0]
        buffers[key][0] = value
        invalid()
        buffers[key][0] = saved
    # Verify recovery on the same handle after the failing requests.
    ok(lib, lib.aigpu_qkv_run(handle, s, ptr) if handle else lib.aigpu_qkv_host(s, ptr, 2))
    case.assertTrue(all(math.isfinite(v) for n in streams + partials for v in buffers[n]))


def run(path, image=None):
    lib = functions(path)
    rng = random.Random(3391)
    case.assertEqual(c.sizeof(Shape), 72)
    case.assertEqual(c.sizeof(Sizes), 104)
    case.assertEqual(c.sizeof(Arrays), 24 * c.sizeof(Handle))
    handle = Handle()
    if image:
        ok(lib, lib.aigpu_flash_open(str(image).encode(), 2, c.byref(handle)))
    try:
        examples = [
            Shape(2, 3, 4, 2, 6, 3, 0, LAYER, 2047, 255, 19, 5, 1, 4, 1, 0, -0.75, 0.0001),
            Shape(1, 2, 3, 1, 4, 5, 1, RMS, 63, 255, 17, 2, 0, 4, 0, 0, 1.5, 0.01),
            Shape(1, 2, 2, 1, 5, 2, 1, LINEAR, BIAS | MASK, 5),
            Shape(1, 2, 1, 1, 4, 1, 0, RMS, BIAS, 4, epsilon=0.2),
            Shape(1, 1, 1, 1, 2, 1),
        ]
        for shape in examples:
            verify(shape, lib, handle, rng)
        rollback(lib, handle, rng)
        if not image:
            perturb(lib, rng)
            for i in range(130):
                f = rng.randrange(2048)
                mode = i % 3
                if not f & (Q_GAIN | K_GAIN):
                    f &= ~UNIT
                    if not f & (Q_BIAS | K_BIAS):
                        f &= ~HEADS
                g = rng.randrange(256) & (129 | (f & 63) << 1)
                width = rng.choice([5, 7, 16, 33, 66])
                pairing = i % 2
                rotary = width // 2 * 2
                first = rng.randrange(width - rotary + 1)
                window = 4
                start = (1 << 32) - 4
                if i % 4 == 1:
                    f &= ~IDS
                    g &= ~128
                    first = rotary = pairing = window = start = 0
                shape = Shape(2, 3, 6, 2, width, rng.choice([1, 5, 17]), i // 2 % 2, mode,
                              f, g, start, window, first, rotary, pairing, 0,
                              0.75 if f & RESIDUAL else 0, 1e-4 if mode else 0)
                verify(shape, lib, None, rng)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    print("QKV ctypes forward, pullbacks and recovery passed", "RV64" if image else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
