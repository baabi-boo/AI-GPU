# SPDX-License-Identifier: Apache-2.0
"""Check selected MoE derivatives against centered differences in the scalar oracle."""

import ctypes as c
import math
import random
import sys
import unittest

from test_native import Array, Arrays, Expert, F32, Handle, Sizes, U32, library, oracle

LEAVES = ("x", "logits", "gate", "up", "down", "gate_bias", "up_bias", "down_bias", "residual")


class Settings(c.Structure):
    _fields_ = [("leaves", U32), ("tied", U32), ("balance", F32), ("z", F32)]


class Memory(c.Structure):
    _fields_ = [("forward", Sizes), ("scratch", c.c_uint64), ("total", c.c_uint64)]


class Gradients(c.Structure):
    _fields_ = [("incoming", Array)] + [(name, Array) for name in LEAVES]


def objective(shape, data, upstream, penalty):
    y, ids, _, _ = oracle(shape, data)
    value = sum(v * g for v, g in zip(y, upstream, strict=True))
    demand = [ids.count(i) for i in range(shape.experts)]
    active = sum(demand) // shape.top
    if not active:
        return value
    for t in range(shape.tokens):
        if data.mask and not data.mask[t]:
            continue
        z = data.logits[t*shape.experts:(t+1)*shape.experts]
        exponential = [math.exp(a) for a in z]
        scores = [v / (v + 1) for v in exponential] if shape.scoring else exponential
        load = sum(v*n for v, n in zip(scores, demand, strict=True)) / sum(scores)
        value += penalty.balance * shape.experts * load / (shape.top * active**2)
        value += penalty.z * math.log(sum(exponential))**2 / active
    return value


def derivative(shape, data, upstream, penalty, variable, index):
    original = variable[index]
    delta = 2**-14
    variable[index] = original + delta
    high = variable[index]
    positive = objective(shape, data, upstream, penalty)
    variable[index] = original - delta
    low = variable[index]
    negative = objective(shape, data, upstream, penalty)
    variable[index] = original
    return (positive - negative) / (high - low)


def prepare(path):
    lib = library(path)
    p = c.POINTER
    lib.aigpu_moe_train_requirements.argtypes = [p(Expert), p(Settings), p(Memory)]
    lib.aigpu_moe_train_requirements.restype = c.c_int32
    inputs = [p(Expert), p(Arrays), p(Settings), p(Gradients)]
    lib.aigpu_moe_train_host.argtypes = [*inputs, U32]
    lib.aigpu_moe_train_host.restype = c.c_int32
    lib.aigpu_moe_train.argtypes = [Handle, *inputs]
    lib.aigpu_moe_train.restype = c.c_int32
    return lib


def check(lib, handle, shape, options):
    case = unittest.TestCase()
    memory = Memory()

    def success(status):
        case.assertEqual(status, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    success(lib.aigpu_moe_train_requirements(shape, options, memory))
    size = memory.forward
    case.assertEqual(memory.total, size.total + memory.scratch)
    case.assertGreater(size.workspace, 3 * size.rows * shape.f * 4)
    counts = [getattr(size, "input" if name == "x" else name) for name in LEAVES]
    rng = random.Random(8321)

    def floats(n):
        return (F32*n)(*(rng.uniform(-1, 1) for _ in range(n))) if n else None

    mask = (c.c_uint8*shape.tokens)(1, 0, 1, 1) if size.mask else None
    arrays = Arrays(*(floats(getattr(size, name)) for name, _ in Sizes._fields_[:10]), mask)
    if options.tied:
        arrays.residual = arrays.x
    result = [floats(size.output), (U32*size.assignments)(), floats(size.assignments),
              (U32*shape.experts)()]
    arrays.y, arrays.indices, arrays.weights, arrays.counts = result
    expected = list(oracle(shape, arrays))
    upstream = floats(size.output)
    buffers = []
    bytes_required = 0
    for i, (name, count) in enumerate(zip(LEAVES, counts, strict=True)):
        if options.leaves & (1 << i):
            variable = getattr(arrays, name)
            expected.append([derivative(shape, arrays, upstream, options, variable, j)
                             for j in range(count)])
            buffers.append(floats(count))
            result.append(buffers[-1])
            bytes_required = (bytes_required + 63) // 64 * 64 + count*4
        else:
            buffers.append(None)
    bytes_required = (bytes_required + 63) // 64 * 64 + size.output*4
    case.assertEqual(memory.scratch, bytes_required)
    grads = Gradients(upstream, *buffers)

    def validate():
        for observed, wanted in zip(result, expected, strict=True):
            for value, target in zip(observed, wanted, strict=True):
                case.assertAlmostEqual(value, target, delta=5e-6*(1 + abs(target)))

    success(lib.aigpu_moe_train_host(shape, arrays, options, grads, 3))
    validate()
    for output in result:
        c.memset(c.addressof(output), 0xA5, c.sizeof(output))

    def reject(**changes):
        before = [bytes(buf) for buf in result]
        bad = Gradients.from_buffer_copy(grads)
        for key, ptr in changes.items():
            setattr(bad, key, ptr)
        case.assertNotEqual(lib.aigpu_moe_train_host(shape, arrays, options, bad, 2), 0)
        case.assertEqual(before, [bytes(buf) for buf in result])
        if handle:
            case.assertNotEqual(lib.aigpu_moe_train(handle, shape, arrays, options, bad), 0)
            case.assertEqual(before, [bytes(buf) for buf in result])

    reject(incoming=None)
    reject(incoming=arrays.y)
    reject(x=arrays.y)
    reject(logits=arrays.x)
    reject(down=grads.incoming)
    reject(residual=arrays.weights)
    reject(up_bias=grads.logits or arrays.x)
    saved = grads.incoming[0]
    grads.incoming[0] = math.nan
    reject()
    grads.incoming[0] = saved
    if options.tied:
        arrays.residual = arrays.logits
        reject()
        arrays.residual = arrays.x
    if handle:
        success(lib.aigpu_moe_train(handle, shape, arrays, options, grads))
        validate()


def run(path, module=None):
    case = unittest.TestCase()
    case.assertEqual(c.sizeof(Memory), 160)
    case.assertEqual(c.sizeof(Settings), 16)
    case.assertEqual(c.sizeof(Gradients), 10*c.sizeof(Handle))
    lib = prepare(path)
    shape = Expert(2, 4, 2, 2, 3, 2, 1, 1, 0, 1, 0, 0, 1, 0, 0, 2, 1.25, 0)
    grouped = Expert(4, 6, 2, 3, 4, 2, 3, 2, 1, 2, 1, 1, 2, 1, 2, 7, .7, .35)
    memory = Memory()
    for bad in (Settings(0), Settings(512), Settings(1, 2), Settings(256, 1),
                Settings(3, 0, -1), Settings(2, 0, 0, math.nan),
                Settings(4, 0, .01), Settings(32), Settings(36)):
        case.assertNotEqual(lib.aigpu_moe_train_requirements(shape, bad, memory), 0)
        case.assertEqual(bytes(memory), bytes(c.sizeof(Memory)))
    for leaves in (1, 2, 4, 8, 16, 36, 72, 144, 256, 510):
        check(lib, None, grouped, Settings(leaves))
    handle = Handle()
    if module:
        case.assertEqual(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)), 0)
    try:
        check(lib, handle, shape, Settings(3, 1, .25, .01))
        check(lib, handle, grouped, Settings(511, 0, .12, .06))
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes expert derivatives {target} finite differences and publication passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
