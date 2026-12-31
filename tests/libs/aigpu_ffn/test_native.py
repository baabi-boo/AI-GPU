# SPDX-License-Identifier: Apache-2.0
"""Scalar feed-forward reference with independently differentiated branches."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import F32, Handle, U32, library

X, GATE, UP, DOWN, BG, BU, BD, GAIN, OFFSET, RESIDUAL, CHANNEL = range(11)
IDENTITY, RELU, SILU, GELU, GELU_TANH, SIGMOID, SQUARED = range(7)
LINEAR, RMS, LAYER = range(3)
HIDDEN_KEEP, OUTPUT_KEEP, ENABLED, UNIT_OFFSET, CHECKPOINT, UPPER = (1 << i for i in range(6))
ALL = (1 << 11) - 1
REQUIRED = (1 << X) | (1 << GATE) | (1 << DOWN)
OPTIONAL = ALL ^ REQUIRED
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "rows", "input", "hidden", "output", "optional", "gradients",
        "activation", "normalization", "controls", "reserved",
    )] + [(key, F32) for key in (
        "epsilon", "alpha", "beta", "silu_scale", "gate_limit",
        "up_limit", "up_shift", "hidden_multiplier", "output_multiplier",
    )] + [("reserved_tail", U32)]


class Sizes(c.Structure):
    _fields_ = [("elements", c.c_uint64 * 11)] + [(key, c.c_uint64) for key in (
        "result_elements", "hidden_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Arrays(c.Structure):
    _fields_ = [("inputs", Handle * 11)] + [(key, Handle) for key in (
        "upstream", "hidden_keep", "output_keep", "enabled", "result",
    )] + [("derivatives", Handle * 11)]


def functions(path):
    lib = library(path)
    lib.aigpu_ffn_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_ffn_host.argtypes = [*args, U32]
    lib.aigpu_ffn_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_ffn_requirements, lib.aigpu_ffn_host, lib.aigpu_ffn_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def activation(s, x):
    if s.activation == RELU:
        return max(x, 0), float(x > 0)
    if s.activation == SQUARED:
        return max(x, 0)**2, 2 * max(x, 0)
    if s.activation == SILU:
        k = s.silu_scale or 1.
        p = 1 / (1 + math.exp(-k*x))
        return p*x, p * (1 + k*x*(1-p))
    if s.activation == GELU:
        cdf = (1 + math.erf(x / math.sqrt(2))) / 2
        return cdf*x, cdf + x * math.exp(-x*x/2) / math.sqrt(2*math.pi)
    if s.activation == GELU_TANH:
        factor = math.sqrt(2 / math.pi)
        z = math.tanh(factor * (x + .044715*x**3))
        rate = factor * (1 + .134145*x*x)
        return x * (1+z)/2, (1+z + x*(1-z*z)*rate)/2
    if s.activation == SIGMOID:
        p = 1 / (1 + math.exp(-x))
        return p, p*(1-p)
    case.assertEqual(s.activation, IDENTITY)
    return x, 1.


def gate(s, g, u, keep):
    clip_g = bool(s.gate_limit) and (g >= s.gate_limit or
                                      (not s.controls & UPPER and g <= -s.gate_limit))
    clip_u = bool(s.up_limit) and abs(u) >= s.up_limit
    if clip_g:
        g = math.copysign(s.gate_limit, g)
    if clip_u:
        u = math.copysign(s.up_limit, u)
    y, slope = activation(s, g)
    u += s.up_shift
    return keep*y*u, 0. if clip_g else keep*slope*u, 0. if clip_u else keep*y


def normalize(s, x):
    if s.normalization == LINEAR:
        return x, 1.
    mean = math.fsum(x) / len(x) if s.normalization == LAYER else 0.
    centered = [value - mean for value in x]
    inv = (s.epsilon + math.fsum(z*z for z in centered)/len(x))**-.5
    return [v*inv for v in centered], inv


def reference(s, inputs):
    d, h, o = s.input, s.hidden, s.output
    dx = {i: [0.] * len(inputs[i]) for i in range(11) if i in inputs}
    y = [0.] * (s.rows * o)

    def value(i, j, default=0.):
        return inputs[i][j] if i in inputs else default

    def add(i, j, v):
        if i in dx:
            dx[i][j] += v

    def dense(matrix, bias, row, x):
        offset = row * len(x)
        return value(bias, row) + math.fsum(inputs[matrix][offset+j]*v for j, v in enumerate(x))

    def drop(name, multiplier, index):
        return inputs[name][index] * multiplier if name in inputs else 1.

    for t in range(s.rows):
        if not value("enabled", t, 1):
            continue
        x = inputs[X][t*d:(t+1)*d]
        norm, inverse = normalize(s, x)
        gains = [value(GAIN, j, 1.) + int(bool(s.controls & UNIT_OFFSET)) for j in range(d)]
        z = [v*gains[j] + value(OFFSET, j) for j, v in enumerate(norm)]
        hidden, gate_rate, up_rate = [], [], []
        for j in range(h):
            g = dense(GATE, BG, j, z)
            u = dense(UP, BU, j, z) if UP in inputs else 1.
            factor = drop("hidden_keep", s.hidden_multiplier, t*h+j)
            hv, gate_slope, up_slope = gate(s, g, u, factor)
            hidden.append(hv)
            gate_rate.append(gate_slope)
            up_rate.append(up_slope)
        dh = [0.] * h
        for channel in range(o):
            index = t*o + channel
            branch = dense(DOWN, BD, channel, hidden)
            scale = value(CHANNEL, channel, 1.)
            factor = s.alpha * drop("output_keep", s.output_multiplier, index)
            y[index] = branch * scale * factor + s.beta * value(RESIDUAL, index)
            dy = value("upstream", index)
            add(RESIDUAL, index, dy * s.beta)
            add(CHANNEL, channel, dy * factor * branch)
            delta = dy * factor * scale
            add(BD, channel, delta)
            for k in range(h):
                add(DOWN, channel*h+k, delta * hidden[k])
                dh[k] += delta * inputs[DOWN][channel*h+k]
        dz = [0.] * d
        for k in range(h):
            dg = dh[k] * gate_rate[k]
            du = dh[k] * up_rate[k]
            add(BG, k, dg)
            add(BU, k, du)
            for j in range(d):
                add(GATE, k*d+j, dg * z[j])
                add(UP, k*d+j, du * z[j])
                dz[j] += dg * inputs[GATE][k*d+j] + du * value(UP, k*d+j)
        for j in range(d):
            add(GAIN, j, dz[j] * norm[j])
            add(OFFSET, j, dz[j])
        dy = [v*g for v, g in zip(dz, gains)]
        projection = math.fsum(v*g for v, g in zip(norm, dy))/d if s.normalization else 0.
        shift = math.fsum(dy) / d if s.normalization == LAYER else 0.
        for j in range(d):
            add(X, t*d+j, inverse * (dy[j] - shift - norm[j]*projection))
    return {"result": y, **dx}


def counts(s):
    t, d, h, o = s.rows, s.input, s.hidden, s.output
    return (t*d, h*d, h*d, o*h, h, h, o, d, d, t*o, o)


def fixture(s, lib, rng):
    a, outputs = {}, {}
    sizes = Sizes()
    ok(lib, lib.aigpu_ffn_requirements(s, sizes))
    source_bytes = 0

    def numbers(n):
        return (F32*n)(*(rng.randint(-15, 15)/16 for _ in range(n)))

    for i, count in enumerate(counts(s)):
        present = (s.optional | REQUIRED) & (1 << i)
        case.assertEqual(sizes.elements[i], count if present else 0)
        if present:
            a[i] = numbers(count)
            source_bytes += 4*count
        if s.gradients & (1 << i):
            outputs[i] = (F32*count)(*[math.nan]*count)
    for flag, key, n in ((ENABLED, "enabled", s.rows), (HIDDEN_KEEP, "hidden_keep", s.rows*s.hidden),
                         (OUTPUT_KEEP, "output_keep", s.rows*s.output)):
        if s.controls & flag:
            a[key] = (c.c_uint8*n)(*(int((i+1) % 3 != 0) for i in range(n)))
            source_bytes += n
    outputs["result"] = (F32*sizes.result_elements)(*[math.nan]*sizes.result_elements)
    if s.gradients:
        a["upstream"] = numbers(sizes.result_elements)
        source_bytes += 4*sizes.result_elements
    case.assertEqual(sizes.staging_bytes, sum(map(c.sizeof, outputs.values())))
    case.assertEqual(sizes.workspace_bytes + sizes.staging_bytes + source_bytes, sizes.device_bytes)
    case.assertEqual(sizes.hidden_elements, s.rows*s.hidden)
    case.assertEqual(sizes.result_elements, s.rows*s.output)
    return a, outputs


def call(lib, handle, s, a, outputs, workers=11):
    ptr = Arrays()
    for i, array in a.items():
        if isinstance(i, int):
            ptr.inputs[i] = c.addressof(array)
        else:
            setattr(ptr, i, c.addressof(array))
    for i, array in outputs.items():
        if i == "result":
            ptr.result = c.addressof(array)
        else:
            ptr.derivatives[i] = c.addressof(array)
    if handle:
        return lib.aigpu_ffn_run(handle, s, ptr)
    return lib.aigpu_ffn_host(s, ptr, workers)


def through_gate(s):
    return bool(s.gradients & (ALL ^ ((1 << DOWN) | (1 << BD) | (1 << CHANNEL) | (1 << RESIDUAL))))


def verify(lib, handle, s, rng):
    inputs, outputs = fixture(s, lib, rng)
    before = {key: bytes(value) for key, value in inputs.items()}
    expected = reference(s, inputs)
    ok(lib, call(lib, handle, s, inputs, outputs))
    for key, array in outputs.items():
        for i, (actual, want) in enumerate(zip(array, expected[key], strict=True)):
            case.assertAlmostEqual(actual, want, delta=4e-6*(1+abs(want)), msg=(s.activation, key, i))
    case.assertEqual(before, {key: bytes(value) for key, value in inputs.items()})
    if handle:
        return
    # Exact invariance to worker count and replay choices.
    if through_gate(s):
        s.controls ^= CHECKPOINT
    original = {key: bytes(value) for key, value in outputs.items()}
    ok(lib, call(lib, None, s, inputs, outputs, workers=1))
    case.assertEqual(original, {key: bytes(value) for key, value in outputs.items()})


def example():
    return Shape(3, 5, 4, 3, OPTIONAL, ALL, SILU, LAYER, 63, 0,
                 .03, -.75, .5, 1.702, 1.7, 1.3, 1., 1.5, 1.25)


def perturb(lib, rng):
    shape = Shape(2, 3, 2, 2, OPTIONAL, ALL, GELU, RMS, UNIT_OFFSET | CHECKPOINT,
                  epsilon=.07, alpha=1.5, beta=-.25)
    inputs, outputs = fixture(shape, lib, rng)
    ok(lib, call(lib, None, shape, inputs, outputs))
    for i in range(11):
        for j, want in enumerate(outputs[i]):
            saved = inputs[i][j]
            totals = []
            for delta in (-1/4096, 1/4096):
                inputs[i][j] = saved + delta
                y = reference(shape, inputs)["result"]
                totals.append(math.fsum(result*dy for result, dy in zip(y, inputs["upstream"])))
            inputs[i][j] = saved
            measured = (totals[1] - totals[0])*2048
            case.assertAlmostEqual(measured, want, delta=2e-5*(1+abs(want)), msg=(i, j))


def rollback(lib, handle, rng):
    s = example()
    inputs, outputs = fixture(s, lib, rng)
    saved = {key: bytes(value) for key, value in outputs.items()}
    for key, invalid in (("hidden_keep", 2), ("enabled", 255), (GATE, math.nan), ("upstream", math.inf)):
        value = inputs[key][0]
        inputs[key][0] = invalid
        case.assertNotEqual(call(lib, handle, s, inputs, outputs), 0)
        case.assertEqual(saved, {key: bytes(value) for key, value in outputs.items()})
        inputs[key][0] = value
    # Fail on output conversion after computing a valid hidden plane.
    saved_down = list(inputs[DOWN])
    inputs[DOWN][:] = [3e38] * len(saved_down)
    s.alpha = 1e6
    case.assertNotEqual(call(lib, handle, s, inputs, outputs), 0)
    case.assertEqual(saved, {key: bytes(value) for key, value in outputs.items()})
    inputs[DOWN][:] = saved_down
    s.alpha = -.75
    ok(lib, call(lib, handle, s, inputs, outputs))


def random_shape(rng, index):
    extra = rng.randrange(1 << 11) & OPTIONAL
    if not extra & (1 << UP):
        extra &= ~(1 << BU)
    mask = rng.randrange(8)
    if index % 2 and extra & (1 << GAIN):
        mask |= UNIT_OFFSET
    activation_id = index % 7
    norm = index % 3
    config = Shape(rng.randrange(1, 7), rng.choice([1, 3, 9, 31]),
                   rng.choice([1, 2, 7, 16]), rng.choice([1, 3, 7]),
                   extra, (extra | REQUIRED) & rng.randrange(1 << 11), activation_id, norm, mask,
                   epsilon=.125 if norm else 0., alpha=-1.25,
                   beta=.75 if extra & (1 << RESIDUAL) else 0.,
                   hidden_multiplier=1.5 if mask & HIDDEN_KEEP else 0.,
                   output_multiplier=2 if mask & OUTPUT_KEEP else 0.)
    if through_gate(config) and index % 2:
        config.controls |= CHECKPOINT
    if index % 5 == 1:
        config.controls |= UPPER
        config.gate_limit = 1.7
        if extra & (1 << UP):
            config.up_limit = 2.3
            config.up_shift = .5
    if activation_id == SILU and index % 2:
        config.silu_scale = 1.702
    return config


def run(path, image=None):
    lib = functions(path)
    rng = random.Random(734272)
    case.assertEqual((c.sizeof(Shape), c.sizeof(Sizes), c.sizeof(Arrays)), (80, 128, 27*c.sizeof(Handle)))
    handle = Handle()
    if image:
        ok(lib, lib.aigpu_flash_open(str(image).encode(), 2, c.byref(handle)))
    try:
        examples = [
            example(),
            Shape(2, 3, 5, 4, 1 << UP, REQUIRED | (1 << UP), GELU, RMS, epsilon=.01, alpha=1.),
            Shape(2, 2, 4, 3, 0, REQUIRED, GELU_TANH, LINEAR, alpha=1.),
            Shape(1, 2, 3, 2, 1 << UP, 1 << UP, RELU, LINEAR, CHECKPOINT, alpha=.5),
            Shape(1, 2, 3, 1, 0, 0, SIGMOID, LINEAR, alpha=1.),
        ]
        for shape in examples:
            verify(lib, handle, shape, rng)
        rollback(lib, handle, rng)
        if not handle:
            perturb(lib, rng)
            for i in range(250):
                verify(lib, None, random_shape(rng, i), rng)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    print("FFN gating, deterministic masks, derivatives and checkpoint replay passed", "RV64" if image else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
