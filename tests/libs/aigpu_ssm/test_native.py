# SPDX-License-Identifier: Apache-2.0
"""Selective recurrence tests using complex-step directional derivatives."""

import cmath
import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import F32, Handle, U32, library

X, DELTA, A, B, C, SKIP, BIAS, GATE, INITIAL = range(9)
LOG, SCALAR, FIXED_B, FIXED_C, BY_HEAD, SOFTPLUS, HOLD, ENABLED, RESET, FINAL, DFINAL = (
    1 << i for i in range(11)
)
ALL = (1 << 9) - 1
REQUIRED = (1 << SKIP) - 1
OPTIONAL = ALL ^ REQUIRED
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "channels", "states", "heads", "groups",
        "optional", "gradients", "controls", "checkpoint",
    )] + [("minimum", F32), ("maximum", F32)]


class Sizes(c.Structure):
    _fields_ = [("elements", c.c_uint64 * 9)] + [(key, c.c_uint64) for key in (
        "result_elements", "final_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Arrays(c.Structure):
    _fields_ = [("inputs", Handle * 9)] + [(key, Handle) for key in (
        "upstream", "final_upstream", "enabled", "reset", "result", "final_state",
    )] + [("derivatives", Handle * 9)]


def functions(path):
    lib = library(path)
    lib.aigpu_ssm_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_ssm_host.argtypes = [*args, U32]
    lib.aigpu_ssm_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_ssm_requirements, lib.aigpu_ssm_host, lib.aigpu_ssm_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def dimensions(s):
    d, n, h, g = s.channels, s.states, s.heads, s.groups
    m = s.batches * s.tokens
    return [m*d, m*h, h if s.controls & SCALAR else h*n,
            (d if s.controls & FIXED_B else m*g) * n,
            (d if s.controls & FIXED_C else m*g) * n,
            h if s.controls & BY_HEAD else d, h, m*d, s.batches*d*n]


def reference(s, value):
    """Forward only. Complex perturbations flow through streaming and reset."""
    d, n, h, g = s.channels, s.states, s.heads, s.groups
    flags = s.controls
    final = list(value.get(INITIAL, [0.] * (s.batches*d*n)))
    output = [0.] * (s.batches*s.tokens*d)
    for row in range(s.batches*s.tokens):
        if flags & ENABLED and not value["enabled"][row]:
            continue
        for channel in range(d):
            head = channel*h // d
            group = channel*g // d
            j = row*d + channel
            step = value[DELTA][row*h + head]
            if BIAS in value:
                step += value[BIAS][head]
            if flags & SOFTPLUS:
                step = cmath.log(1 + cmath.exp(step))
            if s.minimum and step.real < s.minimum:
                step = s.minimum
            if s.maximum and step.real > s.maximum:
                step = s.maximum
            x = value[X][j]
            start = ((row // s.tokens) * d + channel)*n
            base = (row*g + group)*n
            total = 0.
            for k in range(n):
                a = value[A][head if flags & SCALAR else head*n+k]
                if flags & LOG:
                    a = -cmath.exp(a)
                u = value[B][(channel*n if flags & FIXED_B else base) + k]
                v = value[C][(channel*n if flags & FIXED_C else base) + k]
                previous = final[start + k]
                if flags & RESET and value["reset"][row]:
                    previous = 0.
                decay = cmath.exp(a*step)
                scale = (decay - 1)/a if flags & HOLD else step
                state = previous*decay + u*x*scale
                final[start + k] = state
                total += v*state
            if SKIP in value:
                total += x*value[SKIP][head if flags & BY_HEAD else channel]
            if GATE in value:
                z = value[GATE][j]
                total *= z / (1 + cmath.exp(-z))
            output[j] = total
    return output, final


def objective(s, value):
    output, final = reference(s, value)
    terms = [x.imag * y for x, y in zip(output, value["upstream"])]
    if "final_upstream" in value:
        terms.extend(x.imag * y for x, y in zip(final, value["final_upstream"]))
    return math.fsum(terms)


def gradient(s, value, operand, index):
    step = 1e-20
    values = value[operand]
    base = values[index]
    try:
        values[index] += 1j*step
        return objective(s, value) / step
    finally:
        values[index] = base


def generate(s, seed):
    generator = random.Random(seed)

    def samples(count, low=-1., high=1.):
        return [F32(generator.uniform(low, high)).value for _ in range(count)]

    values = {}
    dims = dimensions(s)
    for i, count in enumerate(dims):
        if not ((s.optional | REQUIRED) & (1 << i)):
            continue
        if i == DELTA:
            values[i] = samples(count, -3., 2.) if s.controls & SOFTPLUS else samples(count, .125, 1.5)
        elif i == A:
            values[i] = samples(count, -2., 1.) if s.controls & LOG else samples(count, -2., -.01)
        elif i == BIAS:
            values[i] = samples(count, -.1, .1)
        else:
            values[i] = samples(count)
    if s.gradients:
        values["upstream"] = samples(dims[X])
    if s.controls & DFINAL:
        values["final_upstream"] = samples(dims[INITIAL])
    if s.controls & ENABLED:
        values["enabled"] = [int(i % 5 != 1) for i in range(s.batches*s.tokens)]
    if s.controls & RESET:
        values["reset"] = [int(i % 4 == 2 or i == 1) for i in range(s.batches*s.tokens)]
    return values


def evaluate(lib, handle, s, value, workers=7, reject=False):
    counts = Sizes()
    ok(lib, lib.aigpu_ssm_requirements(s, counts))
    dims = dimensions(s)
    case.assertEqual(list(counts.elements), [n if i in value else 0 for i, n in enumerate(dims)])
    case.assertEqual(counts.result_elements, dims[X])
    case.assertEqual(counts.final_elements, dims[INITIAL] if s.controls & FINAL else 0)
    arrays = Arrays()
    keep = {}
    for i, values in value.items():
        bits = c.c_uint8 if i in ("reset", "enabled") else F32
        keep[i] = (bits * len(values))(*values)
        if isinstance(i, int):
            arrays.inputs[i] = c.addressof(keep[i])
        else:
            setattr(arrays, i, c.addressof(keep[i]))
    destinations = {"result": counts.result_elements}
    if counts.final_elements:
        destinations["final_state"] = counts.final_elements
    for i, n in enumerate(dims):
        if s.gradients & (1 << i):
            destinations[i] = n
    buffers = {}
    for i, n in destinations.items():
        buffers[i] = (F32 * n)(*([19.25] * n))
        if isinstance(i, int):
            arrays.derivatives[i] = c.addressof(buffers[i])
        else:
            setattr(arrays, i, c.addressof(buffers[i]))
    case.assertEqual(counts.staging_bytes, 4 * sum(destinations.values()))
    case.assertEqual(counts.device_bytes,
                     counts.staging_bytes + counts.workspace_bytes + sum(c.sizeof(x) for x in keep.values()))
    if handle:
        code = lib.aigpu_ssm_run(handle, s, arrays)
    else:
        code = lib.aigpu_ssm_host(s, arrays, workers)
    if reject:
        case.assertNotEqual(code, 0)
        case.assertTrue(lib.aigpu_flash_error())
        case.assertTrue(all(z == 19.25 for target in buffers.values() for z in target))
    else:
        ok(lib, code)
    return {i: list(buf) for i, buf in buffers.items()}


def close(got, want, where):
    if not math.isclose(got, want, rel_tol=8e-6, abs_tol=3e-7):
        case.fail(f"{where} got {got} expected {want}")


def verify(lib, handle, s, seed, exhaustive):
    inputs = generate(s, seed)
    outputs = evaluate(lib, handle, s, inputs)
    expected, final = reference(s, inputs)
    for i, y in enumerate(expected):
        close(outputs["result"][i], y.real, ("result", seed, i))
    if s.controls & FINAL:
        for i, h in enumerate(final):
            close(outputs["final_state"][i], h.real, ("final", seed, i))
    for operand in range(9):
        if operand in outputs:
            arr = outputs[operand]
            indices = range(len(arr)) if exhaustive else {0, seed % len(arr), len(arr)-1}
            for index in indices:
                want = gradient(s, inputs, operand, index)
                close(arr[index], want, (seed, operand, index))
    if not handle:
        # Replay and a different grid must preserve arithmetic order.
        unrolled = Shape.from_buffer_copy(s)
        unrolled.checkpoint = 0
        case.assertEqual(evaluate(lib, None, unrolled, inputs, workers=1), outputs)
    return outputs


def streaming(lib, handle):
    flags = LOG | HOLD | SOFTPLUS | FIXED_B | FINAL | DFINAL | ENABLED | RESET
    shape = Shape(1, 6, 2, 2, 2, 1, OPTIONAL, ALL, flags)
    full = generate(shape, 762)
    full["enabled"] = [1, 0, 1, 1, 0, 1]
    full["reset"] = [0, 1, 0, 0, 0, 0]
    end_to_end = evaluate(lib, handle, shape, full)
    # Split the sequence across a forced FP32 carry boundary. Static
    # parameters receive contributions from both jobs in backward.
    chunk = Shape.from_buffer_copy(shape)
    chunk.tokens = 3
    columns = {X, DELTA, C, GATE, "upstream", "enabled", "reset"}

    def split(side):
        return {
            name: values[side*len(values)//2 : (side+1)*len(values)//2] if name in columns else values
            for name, values in full.items()
        }

    decode = Shape.from_buffer_copy(chunk)
    decode.gradients = 0
    decode.controls &= ~DFINAL
    original = split(0)
    del original["upstream"], original["final_upstream"]
    first = evaluate(lib, handle, decode, original)
    tail = split(1)
    tail[INITIAL] = first["final_state"]
    second = evaluate(lib, handle, chunk, tail)
    front = split(0)
    front["final_upstream"] = second[INITIAL]
    prefix = evaluate(lib, handle, chunk, front)
    case.assertEqual(prefix["result"], first["result"])
    case.assertEqual(prefix["final_state"], first["final_state"])
    for name, want in end_to_end.items():
        if name in columns or name == "result":
            joined = prefix[name] + second[name]
        elif name == "final_state":
            joined = second[name]
        elif name == INITIAL:
            joined = prefix[name]
        else:
            joined = [left + right for left, right in zip(prefix[name], second[name])]
        case.assertEqual(len(joined), len(want))
        for j, item in enumerate(want):
            close(joined[j], item, ("stream", name, j))


def coupled_tails(lib, handle):
    """A small softplus slope and large rate offset one another."""
    flags = LOG | SOFTPLUS | HOLD
    s = Shape(1, 1, 1, 1, 1, 1, 1 << INITIAL, (1 << DELTA) | (1 << A), flags)
    values = {X: [0.], A: [700.], B: [0.], C: [1.], DELTA: [-700.],
              INITIAL: [1e10], "upstream": [1.]}
    outputs = evaluate(lib, handle, s, values)
    for i in (A, DELTA):
        close(outputs[i][0], -1e10 / math.e, ("coupled", i))
    close(outputs["result"][0], 1e10 / math.e, "coupled state")


def rollback(lib, handle):
    s = Shape(1, 2, 1, 1, 1, 1, 0, REQUIRED, FINAL | ENABLED)
    inputs = generate(s, 871)
    inputs["enabled"] = [1, 1]
    rate = inputs[A][0]
    inputs[A][0] = -.125
    inputs[DELTA][-1] = -1.
    evaluate(lib, handle, s, inputs, reject=True)
    inputs[DELTA][-1] = 1.
    inputs[A][0] = rate
    inputs[B][-1] = 1e30
    inputs[C][-1] = 1e30
    evaluate(lib, handle, s, inputs, reject=True)
    verify(lib, handle, s, 51, True)


def random_shape(generator):
    h = generator.randint(1, 4)
    d = generator.randint(1, 3) * h
    g = generator.choice([v for v in range(1, h+1) if h % v == 0])
    flags = generator.randrange(1 << 11)
    optional = generator.randrange(ALL+1) & OPTIONAL
    gradients = generator.randrange(ALL+1) & (REQUIRED | optional)
    if not gradients or not flags & FINAL:
        flags &= ~DFINAL
    if not optional & (1 << SKIP):
        flags &= ~BY_HEAD
    tokens = generator.randint(1, 6)
    states = generator.randint(1, 4)
    checkpoint = 0
    if tokens >= 3 and gradients & ((1 << DELTA) | (1 << A) | (1 << BIAS)):
        checkpoint = generator.randint(2, tokens - 1)
    return Shape(generator.randint(1, 2), tokens, d, states, h, g, optional,
                 gradients, flags, checkpoint, generator.choice((0., .375)), generator.choice((0., .875)))


def run(path, image=None):
    lib = functions(path)
    handle = Handle()
    case.assertEqual((c.sizeof(Shape), c.sizeof(Sizes), c.sizeof(Arrays)), (48, 112, 24*c.sizeof(Handle)))
    if image:
        ok(lib, lib.aigpu_flash_open(str(image).encode(), 2, c.byref(handle)))
    try:
        flags = FINAL | DFINAL | RESET | ENABLED
        examples = [
            Shape(2, 5, 4, 2, 2, 1, OPTIONAL, ALL, flags | SCALAR | LOG | BY_HEAD | SOFTPLUS, 2),
            Shape(1, 4, 4, 2, 4, 2, OPTIONAL, ALL, flags | FIXED_B | FIXED_C | HOLD, 3, .4, .875),
            Shape(1, 3, 2, 1, 1, 1, 0, 1 << B, FIXED_C),
            Shape(2, 2, 2, 2, 1, 1, 0, 1 << C, FIXED_C | SCALAR | HOLD),
            Shape(1, 1, 4, 3, 2, 2, 1 << INITIAL, 0, FINAL | LOG | SOFTPLUS),
        ]
        for i, s in enumerate(examples):
            verify(lib, handle, s, i + 477, True)
        coupled_tails(lib, handle)
        rollback(lib, handle)
        streaming(lib, handle)
        if not handle:
            generator = random.Random(732912)
            for i in range(138):
                verify(lib, None, random_shape(generator), i + 532, i < 8)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    print("Selective recurrence, complex-step gradients, streaming state and recovery passed",
          "RV64" if image else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
