# SPDX-License-Identifier: Apache-2.0
"""C17 operator calls compared with independent scalar functions and derivatives."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, U32, library

X, W, GAIN, BIAS, GATE, RESIDUAL, A, B, RG, RB, SCORE = range(11)
LINEAR, POINT, LAYER, RMS, SOFTMAX, LOG = range(6)


class Config(c.Structure):
    _fields_ = [(name, U32) for name in (
        "op", "m", "n", "k", "rank", "groups", "optional", "leaves", "activation", "dot",
        "offset", "reserved",
    )] + [(name, F32) for name in (
        "alpha", "beta", "adapter", "first", "second", "epsilon", "cap",
    )] + [("tail", U32)]


class Sizes(c.Structure):
    _fields_ = [("elements", c.c_uint64 * 11)] + [(name, c.c_uint64) for name in (
        "results", "external", "temporary", "records", "total",
    )]


class Arrays(c.Structure):
    _fields_ = [("inputs", Array * 11), ("upstream", Array), ("result", Array),
                ("gradients", Array * 11)]


def mask(*indices):
    return sum(1 << i for i in indices)


def sizes(spec):
    counts = [spec.m*(spec.k or spec.n), spec.n*spec.k, spec.n, spec.n, spec.m*spec.n,
              spec.m*spec.n, spec.rank*spec.k, spec.n*spec.rank, spec.m, spec.m, spec.m*spec.n]
    present = spec.optional | mask(X)
    if spec.op == LINEAR:
        present |= mask(W)
    if spec.rank:
        present |= mask(A, B)
    return [count if present & mask(i) else 0 for i, count in enumerate(counts)]


def activate(spec, x):
    sigmoid = 1 / (1 + math.exp(-x))
    softplus = math.log1p(math.exp(x))
    return (
        x, max(0., x), min(spec.second, max(spec.first, x)),
        x * (spec.first if x < 0 else 1), spec.first * math.expm1(x) if x < 0 else x,
        sigmoid, math.tanh(x), softplus, x*sigmoid, .5*x*math.erfc(-x/math.sqrt(2)),
        .5*x*(1 + math.tanh(math.sqrt(2/math.pi)*(x + .044715*x**3))),
        x*min(6, max(0, x+3))/6, x*math.tanh(softplus), max(0., x)**2,
    )[spec.activation]


def reference(spec, data):
    x, weight, gain, bias, gate, residual, a, b, row_gain, row_bias, score = data
    result = []
    n = spec.n
    for row in range(spec.m):
        def get(source, column, default=0):
            return source[row*n+column] if source is not None else default

        if spec.op in (LINEAR, POINT):
            def dot(column, matrix, vector):
                base = column*len(vector)
                return math.fsum(value*matrix[base+i] for i, value in enumerate(vector))

            values = []
            if weight is not None:
                item = x[row*spec.k:(row+1)*spec.k]
                low_rank = [dot(i, a, item) for i in range(spec.rank)]
            for col in range(n):
                if spec.op == LINEAR:
                    value = dot(col, weight, item)
                    if spec.rank:
                        value += spec.adapter * dot(col, b, low_rank)
                else:
                    value = get(x, col)
                value *= spec.alpha
                if row_gain is not None:
                    value *= row_gain[row]
                if row_bias is not None:
                    value += row_bias[row]
                if gain is not None:
                    value *= gain[col]
                if bias is not None:
                    value += bias[col]
                value += spec.beta * get(residual, col)
                values.append(activate(spec, value)*get(gate, col, 1))
        elif spec.op in (RMS, LAYER):
            width, extra = divmod(n, spec.groups)
            values = []
            for group in range(spec.groups):
                start = len(values)
                group_cols = range(start, start + width + (group < extra))
                raw = [spec.alpha*get(x, col) + spec.beta*get(residual, col) for col in group_cols]
                mean = math.fsum(raw) / len(raw) if spec.op == LAYER else 0.
                variance = math.fsum((value-mean)**2 for value in raw) / len(raw)
                for col, entry in zip(group_cols, raw, strict=True):
                    value = (entry-mean)/math.sqrt(spec.epsilon+variance)
                    if gain is not None:
                        value *= gain[col] + spec.offset
                    if bias is not None:
                        value += bias[col]
                    values.append(value*get(gate, col, 1))
        else:
            logits = [spec.alpha*get(x, col)+get(score, col) + (bias[col] if bias is not None else 0)
                      for col in range(n)]
            if spec.cap:
                logits = [spec.cap*math.tanh(z/spec.cap) for z in logits]
            shift = max(logits)
            total = math.fsum(math.exp(z-shift) for z in logits)
            values = [z-shift-math.log(total) for z in logits]
            if spec.op == SOFTMAX:
                values = [math.exp(z) for z in values]
        result.extend(values)
    return result


def derivative(spec, data, incoming, index):
    def objective():
        return math.fsum(a*b for a, b in zip(reference(spec, data), incoming, strict=True))

    delta = 2**-16
    leaf = data[index]
    values = []
    for i, old in enumerate(leaf):
        leaf[i] = old + delta
        high = leaf[i]
        plus = objective()
        leaf[i] = old - delta
        low = leaf[i]
        minus = objective()
        leaf[i] = old
        values.append((plus-minus)/(high-low))
    return values


def functions(path):
    lib = library(path)
    args = [c.POINTER(Config), c.POINTER(Arrays)]
    lib.aigpu_op_requirements.argtypes = [c.POINTER(Config), c.POINTER(Sizes)]
    lib.aigpu_op_requirements.restype = c.c_int32
    lib.aigpu_op_host.argtypes = [*args, U32]
    lib.aigpu_op_host.restype = c.c_int32
    lib.aigpu_op_run.argtypes = [Handle, *args]
    lib.aigpu_op_run.restype = c.c_int32
    return lib


def check(lib, spec, handle=None):
    case = unittest.TestCase()

    def success(status):
        case.assertEqual(status, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    extent = Sizes()
    success(lib.aigpu_op_requirements(spec, extent))
    wanted = sizes(spec)
    case.assertEqual(list(extent.elements), wanted)
    case.assertEqual(extent.results, spec.m*spec.n)
    case.assertEqual(extent.total, extent.external + extent.temporary + extent.records)
    case.assertEqual(bool(extent.records), spec.op >= LAYER and bool(spec.leaves))
    rng = random.Random(4387 + spec.op)

    def floats(count):
        return (F32*count)(*(rng.uniform(-.75, .75) for _ in range(count))) if count else None

    arrays = Arrays()
    data = [floats(count) for count in wanted]
    inputs = [buf for buf in data if buf is not None]
    incoming = floats(extent.results if spec.leaves else 0)
    if incoming is not None:
        inputs.append(incoming)
    arrays.upstream = incoming
    target = floats(extent.results)
    arrays.result = target
    outputs = [("result", target, reference(spec, data))]
    for i, buf in enumerate(data):
        arrays.inputs[i] = buf
        if spec.leaves & mask(i):
            gradient = floats(wanted[i])
            arrays.gradients[i] = gradient
            outputs.append((i, gradient, derivative(spec, data, incoming, i)))

    frozen = [bytes(buf) for buf in inputs]

    def validate():
        case.assertEqual(frozen, [bytes(buf) for buf in inputs])
        for label, actual, expected in outputs:
            for j, (observed, correct) in enumerate(zip(actual, expected, strict=True)):
                case.assertAlmostEqual(observed, correct, delta=4e-6*(1+abs(correct)),
                                       msg=(spec.op, label, j, observed, correct))

    def fail(other):
        before = [bytes(buf) for _, buf, _ in outputs]
        case.assertNotEqual(lib.aigpu_op_host(spec, other, 4), 0)
        case.assertTrue(lib.aigpu_flash_error())
        if handle:
            case.assertNotEqual(lib.aigpu_op_run(handle, spec, other), 0)
        case.assertEqual(before, [bytes(buf) for _, buf, _ in outputs])

    for i in range(11):
        bad = Arrays.from_buffer_copy(arrays)
        bad.inputs[i] = None if wanted[i] else arrays.inputs[X]
        fail(bad)
        bad = Arrays.from_buffer_copy(arrays)
        bad.gradients[i] = target
        fail(bad)
    bad = Arrays.from_buffer_copy(arrays)
    bad.result = data[X]
    fail(bad)
    bad = Arrays.from_buffer_copy(arrays)
    bad.upstream = None if spec.leaves else data[X]
    fail(bad)

    success(lib.aigpu_op_host(spec, arrays, 7))
    validate()
    if handle:
        previous = data[X][0]
        data[X][0] = math.nan
        fail(arrays)
        data[X][0] = previous
        for _, buf, _ in outputs:
            c.memset(c.addressof(buf), 0xA5, c.sizeof(buf))
        success(lib.aigpu_op_run(handle, spec, arrays))
        validate()


def run(path, module=None):
    lib = functions(path)
    case = unittest.TestCase()
    case.assertEqual(c.sizeof(Config), 80)
    case.assertEqual(c.sizeof(Sizes), 128)
    case.assertEqual(c.sizeof(Arrays), c.sizeof(Handle)*24)
    extent = Sizes()
    for field, value in (("op", 6), ("m", 0), ("n", 0), ("k", 0), ("groups", 1),
                         ("optional", mask(W)), ("optional", mask(X)), ("activation", 15),
                         ("offset", 1), ("leaves", mask(BIAS)), ("leaves", 1 << 20),
                         ("reserved", 1), ("tail", 1), ("rank", 3), ("adapter", .5),
                         ("first", 1), ("second", 1), ("epsilon", 1e-6), ("cap", .5),
                         ("alpha", math.nan), ("beta", 1), ("dot", 3)):
        bad = Config(LINEAR, 3, 4, 2, alpha=1)
        setattr(bad, field, value)
        case.assertNotEqual(lib.aigpu_op_requirements(bad, extent), 0, field)
        case.assertEqual(bytes(extent), bytes(c.sizeof(extent)))
    for invalid in (Config(LINEAR, 2**32-1, 2**32-1, 1),
                    Config(POINT, 4, 5, k=3), Config(POINT, 4, 5, dot=1),
                    Config(RMS, 4, 5, groups=1, epsilon=1, offset=1),
                    Config(LAYER, 4, 5, groups=6, epsilon=1), Config(LAYER, 4, 5, groups=1),
                    Config(LOG, 1, 1, alpha=-1), Config(LOG, 1, 1, alpha=1, cap=-1),
                    Config(SOFTMAX, 4, 5, alpha=1, activation=3)):
        case.assertNotEqual(lib.aigpu_op_requirements(invalid, extent), 0)
    for activation in range(14):
        pair = {2: (-.21, .4), 3: (.15, 0), 4: (.89, 0)}.get(activation, (0, 0))
        check(lib, Config(POINT, 2, 5, activation=activation, alpha=.8, leaves=1,
                          first=pair[0], second=pair[1]))
    affine = mask(GAIN, BIAS, GATE, RESIDUAL, RG, RB)
    norm = mask(GAIN, BIAS, GATE, RESIDUAL)
    bias = mask(BIAS, SCORE)
    cases = [
        Config(LINEAR, 2, 3, 4, rank=2, alpha=.8, beta=.2, adapter=.45, activation=8,
               optional=affine, leaves=affine | mask(X, W, A, B)),
        Config(POINT, 2, 3, optional=affine, leaves=affine | mask(X), alpha=.9, beta=.25,
               activation=10),
        Config(LAYER, 2, 5, optional=norm, leaves=norm | mask(X), groups=2, alpha=.8,
               beta=.3, epsilon=.03),
        Config(RMS, 2, 3, optional=mask(GAIN), leaves=mask(X, GAIN), groups=1, offset=1,
               alpha=1, epsilon=1e-5),
        Config(SOFTMAX, 2, 3, optional=bias, leaves=bias | mask(X), alpha=.7, cap=.9),
        Config(LOG, 2, 3, optional=mask(BIAS), leaves=mask(BIAS), alpha=1),
    ]
    for spec in cases:
        for index in range(11):
            if spec.leaves & mask(index):
                selective = Config.from_buffer_copy(spec)
                selective.leaves = mask(index)
                check(lib, selective)
        forward = Config.from_buffer_copy(spec)
        forward.leaves = 0
        check(lib, forward)
    for mode in range(3):
        check(lib, Config(LINEAR, 2, 5, 7, dot=mode, leaves=mask(X, W), alpha=1))
    check(lib, Config(POINT, 3, 35, optional=mask(GAIN), leaves=mask(GAIN), alpha=-.7))
    check(lib, Config(RMS, 3, 35, groups=7, epsilon=.001, optional=mask(BIAS),
                      leaves=mask(BIAS), alpha=.9))
    handle = Handle()
    if module:
        case.assertEqual(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)), 0)
    try:
        for spec in cases:
            check(lib, spec, handle)
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes operator {target} six forward paths and finite differences passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
