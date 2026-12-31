# SPDX-License-Identifier: Apache-2.0
"""Round-trip delayed payloads through packed linear calls and independent adjoints."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_delayed import test_native as quant
from aigpu_operators.test_native import (
    A, B, BIAS, GAIN, GATE, LINEAR, RB, RESIDUAL, RG, W, X, Config, derivative, mask,
    reference, sizes,
)
from aigpu_paged.test_native import Array, F32, Handle, U32

U64 = c.c_uint64
DY = 11
PACKED = 1
COLUMNS = 2
case = unittest.TestCase()


class Kind(c.Structure):
    _fields_ = [("format", U32), ("flags", U32)]


class Shape(c.Structure):
    _fields_ = [("op", Config), ("batches", U32), ("shared", U32), ("types", Kind * 12)]


class Sizes(c.Structure):
    _fields_ = [("data", U64 * 12), ("scales", U64 * 12), ("mult", U64 * 12),
                ("grads", U64 * 11)] + [(n, U64) for n in (
                    "result", "scratch", "reduction", "device", "staging",
                )]


class Arrays(c.Structure):
    _fields_ = [("data", Handle * 12), ("scales", quant.Bytes * 12), ("mult", Array * 12),
                ("grads", Array * 11), ("result", Array)]


def functions(path):
    lib = quant.functions(path)
    lib.aigpu_mm_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_mm_host.argtypes = [*args, U32]
    lib.aigpu_mm_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_mm_requirements, lib.aigpu_mm_host, lib.aigpu_mm_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def geometry(op):
    m, n, k, r = op.m, op.n, op.k, op.rank
    return [(m, k), (n, k), (1, n), (1, n), (m, n), (m, n), (r, k), (n, r),
            (m, 1), (m, 1), (m, n), (m, n)]


def prepare(lib, kind, extent, original):
    """Verify delayed encoder bytes and return a separately decoded reference."""
    if not kind.flags:
        return (F32 * len(original))(*original), None, None, original
    columns = bool(kind.flags & COLUMNS)
    config = quant.Shape(*extent, kind.format, quant.CURRENT, quant.COLUMNS if columns else 0, 1, 1)
    arrays, _ = quant.allocated(lib, config)
    for i, value in enumerate(original):
        arrays.input[i] = value
    ok(lib, lib.aigpu_q_host(config, arrays, 3))
    scale = arrays.summary.contents.used
    data, scales, decoded, _ = quant.encoded(config, original, scale, columns)
    source = arrays.columns if columns else arrays.rows
    factors = arrays.column_scales if columns else arrays.row_scales
    case.assertEqual(source[:len(data)], list(data))
    if scales:
        case.assertEqual(factors[:len(scales)], list(scales))
    return data, scales, scale, decoded


def model(shape, slices):
    op = shape.op
    forecast = [[] for _ in range(DY)]
    result = []
    for batch in range(shape.batches):
        incoming = [data[0 if shape.shared & mask(i) else batch] if data else None
                    for i, data in enumerate(slices)]
        data = incoming[:DY]
        result.extend(reference(op, data))
        for i in range(DY):
            if op.leaves & mask(i):
                forecast[i].append(derivative(op, data, incoming[DY], i))
    answer = {}
    for i, contributions in enumerate(forecast):
        if contributions:
            if shape.shared & mask(i):
                answer[i] = [math.fsum(values) for values in zip(*contributions, strict=True)]
            else:
                answer[i] = sum(contributions, [])
    return result, answer


def allocate(lib, shape, seed):
    need = Sizes()
    ok(lib, lib.aigpu_mm_requirements(shape, need))
    arrays = Arrays()
    rng = random.Random(seed)
    storage = []
    slices = [[] for _ in range(12)]
    op = shape.op
    counts = sizes(op) + [op.m * op.n if op.leaves else 0]
    source_bytes = 0
    plane_bytes = 0
    folded = 0
    for i, (extent, count) in enumerate(zip(geometry(op), counts, strict=True)):
        if not count:
            case.assertEqual((need.data[i], need.scales[i], need.mult[i]), (0, 0, 0))
            continue
        kind = shape.types[i]
        copies = 1 if shape.shared & mask(i) else shape.batches
        data = bytearray()
        factors = bytearray()
        multipliers = []
        for batch in range(copies):
            original = [quant.f32(rng.uniform(-.4, .4) * (batch + 1)) for _ in range(count)]
            payload, scales, multiplier, decoded = prepare(lib, kind, extent, original)
            data.extend(bytes(payload))
            if scales:
                factors.extend(scales)
            if multiplier is not None:
                multipliers.append(multiplier)
            slices[i].append(decoded)
        case.assertEqual((need.data[i], need.scales[i], need.mult[i]),
                         (len(data), len(factors), len(multipliers)))
        source_bytes += (len(data) + len(factors)) // copies
        if kind.flags:
            private = (quant.U8 * len(data)).from_buffer(data)
        else:
            private = (F32 * (len(data) // 4)).from_buffer_copy(data)
        storage.append(private)
        arrays.data[i] = c.addressof(private)
        if factors:
            storage.append((quant.U8 * len(factors)).from_buffer(factors))
            arrays.scales[i] = storage[-1]
        if multipliers:
            storage.append((F32 * len(multipliers))(*multipliers))
            arrays.mult[i] = storage[-1]
        if op.leaves & mask(i):
            case.assertEqual(need.grads[i], count * copies)
            plane_bytes += 4 * count
            if copies == 1 and shape.batches > 1:
                folded += count
    case.assertEqual(need.reduction, folded * 32)
    case.assertEqual(need.result, op.m * op.n * shape.batches)
    case.assertEqual(need.staging, 4 * (need.result + sum(need.grads)))
    case.assertEqual(need.device,
                     source_bytes + plane_bytes + 4*op.m*op.n + need.scratch + need.reduction)
    result, derivatives = model(shape, slices)
    target = (F32 * len(result))()
    arrays.result = target
    outputs = [("result", target, result)]
    for i in range(DY):
        if i in derivatives:
            values = derivatives[i]
            case.assertEqual(len(values), need.grads[i])
            destination = (F32 * len(values))()
            arrays.grads[i] = destination
            outputs.append((i, destination, values))
        else:
            case.assertEqual(need.grads[i], 0)
    return arrays, storage, outputs


def trial(lib, shape, seed, handle=None):
    arrays, storage, outputs = allocate(lib, shape, seed)
    original = [bytes(v) for v in storage]

    def compare():
        case.assertEqual(original, [bytes(v) for v in storage])
        for name, actual, expected in outputs:
            for index, (a, b) in enumerate(zip(actual, expected, strict=True)):
                case.assertAlmostEqual(a, b, delta=5e-6 * (1 + abs(b)), msg=(name, index, seed, a, b))

    ok(lib, lib.aigpu_mm_host(shape, arrays, 1 + seed % 17))
    compare()
    if handle:
        for _, buf, _ in outputs:
            c.memset(c.addressof(buf), 0x3F, c.sizeof(buf))
        ok(lib, lib.aigpu_mm_run(handle, shape, arrays))
        compare()


def full(trial):
    optional = mask(BIAS, GAIN, GATE, RESIDUAL, RG, RB)
    op = Config(LINEAR, 2, 3, 5, 2, optional=optional, leaves=optional | mask(X, W, A, B),
                alpha=.75, beta=-.5, adapter=.125, activation=(8, 9, 12)[trial % 3], dot=trial % 3)
    shared = mask(W, GAIN, BIAS, A, RG) if trial % 2 else mask(X, GATE, B, DY, RB)
    shape = Shape(op, 3, shared)
    for offset, i in enumerate((X, W, A, B, DY, RESIDUAL, GATE)):
        kind = (trial + 7 * offset) % 12
        flags = PACKED | (COLUMNS if (trial + offset) % 2 else 0)
        shape.types[i] = Kind(kind, flags)
    return shape


def invalid(lib):
    shape = full(3)
    arrays, storage, outputs = allocate(lib, shape, 368)
    before = [bytes(buffer) for _, buffer, _ in outputs]

    def fail(other):
        case.assertNotEqual(lib.aigpu_mm_host(shape, other, 5), 0)
        case.assertTrue(lib.aigpu_flash_error())
        case.assertEqual(before, [bytes(buffer) for _, buffer, _ in outputs])

    for key, n in (("data", 12), ("scales", 12), ("mult", 12), ("grads", 11)):
        for i in range(n):
            copied = Arrays.from_buffer_copy(arrays)
            pointers = getattr(copied, key)
            pointers[i] = None if pointers[i] else c.cast(
                arrays.result, dict(Arrays._fields_)[key]._type_)
            fail(copied)
    for value in (0., math.inf, math.nan, -1., 3.e38):
        old = arrays.mult[X][2]
        arrays.mult[X][2] = value
        fail(arrays)
        arrays.mult[X][2] = old
    old = arrays.scales[X][14]
    arrays.scales[X][14] = 255
    fail(arrays)
    arrays.scales[X][14] = old
    folded = Arrays.from_buffer_copy(arrays)
    folded.grads[X] = arrays.grads[W]
    fail(folded)
    copied = Arrays.from_buffer_copy(arrays)
    copied.result = c.cast(arrays.data[X], Array)
    fail(copied)
    # The pointer tables reference Python-owned backing arrays.
    case.assertTrue(storage)


def run(path, module=None):
    lib = functions(path)
    case.assertEqual((c.sizeof(Shape), c.sizeof(Sizes), c.sizeof(Arrays)),
                     (184, 416, c.sizeof(Handle)*48))
    invalid(lib)
    for i in range(12):
        trial(lib, full(i), 53 + i)
    for fmt in range(12):
        op = Config(LINEAR, 2, 5, 35, alpha=1.)
        shape = Shape(op, 2, mask(W))
        shape.types[W] = Kind(fmt, PACKED)
        trial(lib, shape, 91 + fmt)
    handle = Handle()
    if module:
        ok(lib, lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)))
    try:
        op = Config(LINEAR, 1, 2, 3, alpha=1., optional=mask(BIAS),
                    leaves=mask(X, W, BIAS), activation=8)
        shape = Shape(op, 2, mask(W, BIAS))
        shape.types[X] = Kind(quant.NV4, PACKED)
        shape.types[W] = Kind(quant.MXE2, PACKED | COLUMNS)
        shape.types[DY] = Kind(quant.E5, PACKED)
        trial(lib, shape, 117, handle)
        shape = Shape(Config(LINEAR, 2, 1, 5, 1, alpha=1., adapter=.5), 1)
        shape.types[W] = Kind(quant.I4, PACKED)
        shape.types[A] = Kind(quant.MX4, PACKED | COLUMNS)
        trial(lib, shape, 118, handle)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes packed matrices {target} delayed payloads and broadcast adjoints passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
