# SPDX-License-Identifier: Apache-2.0
"""Independent codebook, block layout and history oracle for the delayed quantizer."""

import bisect
import ctypes as c
import functools
import math
from pathlib import Path
import random
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, U32, library

U8, U64 = c.c_uint8, c.c_uint64
Bytes = c.POINTER(U8)
E4, E5, MXE4, MXE5, MXE3, MXE2, MX4, NV4, I8, I4, F16, BF16 = range(12)
CURRENT, MAXIMUM, LAST, RMS, FIXED = range(5)
COLUMNS, RESTORE, RESTORE_COLUMNS, POWERS = (1 << i for i in range(4))
LAYOUT = COLUMNS | RESTORE | RESTORE_COLUMNS
case = unittest.TestCase()

# Bit width, mantissa bits, exponent bias, last positive code, block length.
FORMATS = (
    (8, 3, 7, 126, 1), (8, 2, 15, 123, 1),
    (8, 3, 7, 126, 32), (8, 2, 15, 123, 32),
    (6, 2, 3, 31, 32), (6, 3, 1, 31, 32),
    (4, 1, 1, 7, 32), (4, 1, 1, 7, 16),
    (8, 0, 0, 127, 1), (4, 0, 0, 7, 1),
    (16, 10, 15, 31743, 1), (16, 7, 127, 32639, 1),
)


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "cols", "format", "mode", "flags", "history", "interval", "margin",
        "peers", "reserved",
    )] + [("minimum", F32), ("maximum", F32)]


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "elements", "row_bytes", "row_scales", "column_bytes", "column_scales",
        "workspace", "device",
    )] + [("bits", U32), ("block", U32), ("minimum", F32), ("maximum", F32)]


class State(c.Structure):
    _fields_ = [("steps", U64), ("scale", F32), ("reserved", U32)]


class Metrics(c.Structure):
    _fields_ = [(name, U64) for name in (
        "clipped", "underflow", "zeros", "saturated",
    )] + [("peak", F32), ("error", F32)]


class Summary(c.Structure):
    _fields_ = [("rows", Metrics), ("columns", Metrics)] + [(name, F32) for name in (
        "observed", "reference", "used", "next",
    )]


class Arrays(c.Structure):
    _fields_ = [("input", Array), ("peers", Array), ("history", Array), ("state", c.POINTER(State)),
                ("rows", Bytes), ("row_scales", Bytes), ("columns", Bytes), ("column_scales", Bytes),
                ("restored", Array), ("restored_columns", Array), ("summary", c.POINTER(Summary))]


def functions(path):
    lib = library(path)
    base = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_q_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    lib.aigpu_q_host.argtypes = [*base, U32]
    lib.aigpu_q_run.argtypes = [Handle, *base]
    for fn in (lib.aigpu_q_requirements, lib.aigpu_q_host, lib.aigpu_q_run):
        fn.restype = c.c_int32
    return lib


def f32(value):
    return F32(value).value


def bits(value):
    return struct.unpack("<I", struct.pack("<f", value))[0]


@functools.lru_cache(maxsize=None)
def book(fmt):
    _, mantissa, bias, largest, _ = FORMATS[fmt]
    if not bias:
        return tuple(map(float, range(largest+1)))
    values = []
    for code in range(largest+1):
        exponent, fraction = divmod(code, 1 << mantissa)
        values.append(math.ldexp(int(exponent > 0) + fraction / (1 << mantissa),
                                 max(1, exponent) - bias))
    return tuple(values)


def nearest(fmt, value):
    table = book(fmt)
    right = bisect.bisect_left(table, value)
    if right == 0:
        return 0
    if right == len(table):
        return right-1
    left = right - 1
    return min((left, right), key=lambda k: (abs(value-table[k]), k % 2))


def lane(fmt, width, value, scale):
    table = book(fmt)
    ratio = value / scale
    if fmt in (I4, I8):
        lower = -(1 << (width-1))
        upper = int(table[-1])
        reconstructed = max(lower, min(upper, round(ratio)))
        code = reconstructed % (1 << width)
        clipped = ratio > upper or ratio < lower
    else:
        index = nearest(fmt, abs(ratio))
        code = index | ((bits(value) >> 31) << (width-1))
        reconstructed = math.copysign(table[index], value)
        clipped = abs(ratio) > table[-1]
    return code, f32(reconstructed*scale), clipped


FP32_MAX = float.fromhex("0x1.fffffep127")
FP32_MIN = 2.**-149


@functools.lru_cache(maxsize=128)
def legal_mx(fmt, outer):
    # Enumerate the E8M0 factors independently of the exponent selection.
    legal = [raw for raw in range(255)
             if FP32_MIN <= math.ldexp(outer, raw-127) <= FP32_MAX / book(fmt)[-1]]
    return legal[0], legal[-1]


def block_scale(fmt, peak, outer):
    if fmt == NV4:
        target = peak/(6*outer) if peak else 1.
        raw = nearest(E4, target)
        selected = max(1, raw)
        return selected, f32(book(E4)[selected]*outer), raw == 0 or target > 448
    maximum = book(fmt)[-1]
    exponent = 0 if not peak else math.frexp(peak/outer)[1] - math.frexp(maximum)[1]
    low, high = legal_mx(fmt, outer)
    raw = min(high, max(low, exponent+127))
    return raw, f32(math.ldexp(outer, raw-127)), raw != exponent+127


def encoded(shape, values, outer, columns):
    fmt = shape.format
    width, _, _, _, block = FORMATS[fmt]
    data, scales = bytearray(), bytearray()
    metrics = Metrics()
    restored = list(values)
    for i in range(shape.cols if columns else shape.rows):
        if columns:
            line = list(range(i, len(values), shape.cols))
        else:
            line = list(range(i*shape.cols, (i+1)*shape.cols))
        payload = 0
        for start in range(0, len(line), block):
            chunk = line[start:start+block]
            peak = max(abs(values[k]) for k in chunk)
            metrics.peak = max(metrics.peak, peak)
            scale = outer
            if block != 1:
                raw, scale, saturated = block_scale(fmt, peak, outer)
                scales.append(raw)
                metrics.saturated += saturated
            for index, k in enumerate(chunk, start):
                code, restored[k], clipped = lane(fmt, width, values[k], scale)
                payload |= code << (index*width)
                metrics.clipped += clipped
                metrics.underflow += bool(values[k] and restored[k] == 0.)
                metrics.zeros += restored[k] == 0.
                metrics.error = max(metrics.error, abs(values[k]-restored[k]))
        length = math.ceil(len(line)/block)*block*width
        data.extend(payload.to_bytes(math.ceil(length/8), "little"))
    return data, scales, restored, metrics


def selected(shape, limits, peak, previous):
    if not peak and previous:
        return previous
    span = book(shape.format)[-1] * (448 if shape.format == NV4 else 1)
    requested = peak*(2**shape.margin)/span if peak else 1.
    if shape.flags & POWERS:
        value = 2.**math.ceil(math.log2(requested))
    else:
        value = f32(requested)
        if value < requested:
            value = struct.unpack("<f", struct.pack("<I", bits(value)+1))[0]
    return max(limits.minimum, min(limits.maximum, value))


def expected_scales(shape, limits, history, old, observed, updates):
    if shape.mode == MAXIMUM:
        reference = max(history)
    elif shape.mode == RMS:
        reference = f32(math.hypot(*history) / math.sqrt(len(history)))
    else:
        reference = observed
    used = old
    if not old or shape.mode == CURRENT:
        used = selected(shape, limits, observed, old)
    following = used
    if shape.mode in (LAST, MAXIMUM, RMS) and updates % shape.interval == 0:
        following = selected(shape, limits, reference, used)
    return reference, used, following


def allocated(lib, shape):
    sizes = Sizes()
    code = lib.aigpu_q_requirements(shape, sizes)
    case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
    count = shape.rows * shape.cols
    case.assertEqual(sizes.elements, count)
    width, _, _, _, piece = FORMATS[shape.format]
    case.assertEqual((sizes.bits, sizes.block), (width, piece))

    def storage(lines, n):
        groups = math.ceil(n / piece)
        payload = lines * math.ceil(groups*piece*width / 8)
        factors = lines * groups if piece > 1 else 0
        return payload, factors

    case.assertEqual((sizes.row_bytes, sizes.row_scales), storage(shape.rows, shape.cols))
    other = storage(shape.cols, shape.rows) if shape.flags & COLUMNS else (0, 0)
    case.assertEqual((sizes.column_bytes, sizes.column_scales), other)
    case.assertEqual(sizes.workspace, 24 * math.ceil(count / 256) + 32 + 4*(shape.history+shape.peers))
    floats = 1 + bool(shape.flags & RESTORE) + bool(shape.flags & RESTORE_COLUMNS)
    case.assertEqual(sizes.device, sizes.workspace + 4*count*floats
                     + sizes.row_bytes + sizes.row_scales + sum(other))
    arrays = Arrays()
    arrays.input = (F32 * count)()
    if shape.peers:
        arrays.peers = (F32 * shape.peers)()
    arrays.history = (F32 * shape.history)()
    arrays.state = c.pointer(State())
    arrays.summary = c.pointer(Summary())
    for name, length in (("rows", sizes.row_bytes), ("row_scales", sizes.row_scales),
                         ("columns", sizes.column_bytes), ("column_scales", sizes.column_scales)):
        if length:
            setattr(arrays, name, (U8 * length)())
    if shape.flags & RESTORE:
        arrays.restored = (F32 * count)()
    if shape.flags & RESTORE_COLUMNS:
        arrays.restored_columns = (F32 * count)()
    return arrays, sizes


def compare(shape, arrays, values, used, columns):
    payload, scales, restored, metrics = encoded(shape, values, used, columns)
    data = arrays.columns if columns else arrays.rows
    factors = arrays.column_scales if columns else arrays.row_scales
    actual = arrays.restored_columns if columns else arrays.restored
    observed = arrays.summary.contents.columns if columns else arrays.summary.contents.rows
    label = (shape.format, columns, arrays.state.contents.steps)
    case.assertEqual(data[:len(payload)], list(payload), label)
    if scales:
        case.assertEqual(factors[:len(scales)], list(scales), label)
    if actual:
        case.assertEqual([bits(x) for x in actual[:len(values)]], [bits(x) for x in restored], label)
    for name, _ in Metrics._fields_:
        case.assertEqual(getattr(observed, name), getattr(metrics, name), (*label, name))


def trial(lib, shape, cycles, handle=None, initial=0.):
    rng = random.Random(7 + shape.format*31 + shape.flags)
    arrays, sizes = allocated(lib, shape)
    arrays.state.contents.scale = initial
    current = arrays.state.contents.scale
    peaks = []
    slots = [0.] * shape.history
    for step in range(cycles):
        amplitude = (3., 64., .01, .004, 0., 1., .25, 10.)[step % 8]
        values = [f32(amplitude*rng.uniform(-1., 1.)) for _ in range(sizes.elements)]
        values[0] = -0.
        for i, x in enumerate(values):
            arrays.input[i] = x
        peers = [f32(amplitude*rng.uniform(.1, 1.5)) for _ in range(shape.peers)]
        for i, x in enumerate(peers):
            arrays.peers[i] = x
        peak = max(max(map(abs, values)), max(peers, default=0.))
        peaks.append(peak)
        slots[step % shape.history] = peak
        reference, used, following = expected_scales(
            shape, sizes, peaks[-shape.history:], current, peak, step+1)
        if handle:
            code = lib.aigpu_q_run(handle, shape, arrays)
        else:
            code = lib.aigpu_q_host(shape, arrays, (1, 3, 9)[step % 3])
        case.assertEqual(code, 0, (shape.format, step, lib.aigpu_flash_error().decode()))
        record = arrays.summary.contents
        case.assertEqual((record.observed, record.reference), (peak, reference))
        case.assertEqual((record.used, record.next), (used, following))
        case.assertEqual(arrays.state.contents.steps, step+1)
        case.assertEqual(arrays.state.contents.scale, following)
        case.assertEqual(arrays.history[:shape.history], slots)
        compare(shape, arrays, values, used, False)
        if shape.flags & COLUMNS:
            compare(shape, arrays, values, used, True)
        else:
            case.assertEqual(bytes(record.columns), bytes(Metrics()))
        current = following


def extreme_mx(lib):
    for fmt in (MXE4, MXE5, MXE3, MXE2, MX4):
        shape = Shape(1, 2, fmt, FIXED, LAYOUT, 1, 1)
        for outer, peak in ((2.**-60, FP32_MIN), (1.5, FP32_MAX)):
            arrays, _ = allocated(lib, shape)
            arrays.state.contents.scale = outer
            values = [peak, -peak]
            for i, value in enumerate(values):
                arrays.input[i] = value
            case.assertEqual(lib.aigpu_q_host(shape, arrays, 2), 0, (fmt, peak))
            compare(shape, arrays, values, outer, False)
            compare(shape, arrays, values, outer, True)
            case.assertEqual(arrays.summary.contents.rows.saturated, 1)
            case.assertEqual(arrays.summary.contents.columns.saturated, 2)


def invalid(lib):
    shape = Shape(2, 3, NV4, MAXIMUM, LAYOUT, 3, 2, 0, 1)
    arrays, sizes = allocated(lib, shape)
    expected = bytes(sizes)
    for key, value in (("rows", 0), ("cols", 0), ("format", 12), ("mode", 5),
                       ("flags", 16), ("flags", RESTORE_COLUMNS), ("history", 0),
                       ("history", 4097), ("interval", 0), ("margin", 32), ("peers", 4097),
                       ("reserved", 1), ("minimum", math.inf), ("maximum", -1)):
        old = getattr(shape, key)
        setattr(shape, key, value)
        case.assertNotEqual(lib.aigpu_q_requirements(shape, sizes), 0, key)
        case.assertEqual(bytes(sizes), expected)
        setattr(shape, key, old)
    for key, _ in Arrays._fields_:
        bad = Arrays.from_buffer_copy(arrays)
        setattr(bad, key, None)
        case.assertNotEqual(lib.aigpu_q_host(shape, bad, 1), 0, key)
    for key, value in (("restored", arrays.input), ("restored_columns", arrays.restored),
                       ("column_scales", arrays.rows), ("columns", arrays.row_scales)):
        bad = Arrays.from_buffer_copy(arrays)
        setattr(bad, key, value)
        case.assertNotEqual(lib.aigpu_q_host(shape, bad, 1), 0, key)
    for key, value in (("history", 1.), ("history", math.inf), ("peers", math.nan),
                       ("peers", -1.), ("input", math.inf)):
        values = getattr(arrays, key)
        values[0] = value
        case.assertNotEqual(lib.aigpu_q_host(shape, arrays, 1), 0, key)
        case.assertEqual(arrays.state.contents.steps, 0)
        values[0] = 0.
    for state in (State(1), State(0, -1), State(0, math.nan), State(0, 1, 1), State(2**64-1, 1)):
        arrays.state = c.pointer(state)
        case.assertNotEqual(lib.aigpu_q_host(shape, arrays, 1), 0)
    arrays.state = c.pointer(State())
    shape.mode = FIXED
    shape.interval = 1
    case.assertNotEqual(lib.aigpu_q_host(shape, arrays, 1), 0)


def run(path, module=None):
    lib = functions(path)
    invalid(lib)
    extreme_mx(lib)
    for fmt in range(len(FORMATS)):
        trial(lib, Shape(5, 39, fmt, CURRENT, LAYOUT, 1, 1, margin=1), 3)
        trial(lib, Shape(3, 9, fmt, FIXED, RESTORE, 1, 1), 3, initial=.125)
    for mode in (MAXIMUM, LAST, RMS):
        for interval in (1, 2, 3):
            trial(lib, Shape(2, 19, E4, mode, LAYOUT | POWERS, 4, interval, 1, 3), 9)
        trial(lib, Shape(3, 17, NV4, mode, LAYOUT, 3, 2, peers=2), 7, initial=.01)
    trial(lib, Shape(11, 25, MXE3, MAXIMUM, 0, 3, 2, minimum=.25, maximum=1.), 5)
    handle = Handle()
    if module:
        code = lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle))
        case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
    try:
        trial(lib, Shape(2, 3, E4, MAXIMUM, RESTORE, 3, 1, 0, 2), 2, handle)
        trial(lib, Shape(2, 5, NV4, CURRENT, LAYOUT, 1, 1), 1, handle)
        trial(lib, Shape(1, 5, MX4, FIXED, RESTORE, 1, 1), 1, handle, initial=1.)
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes delayed quantization {target} codebooks, ring histories and payloads passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
