# SPDX-License-Identifier: Apache-2.0
"""Independent grouped embedding oracle for FP32 and packed native calls."""

from collections import Counter
import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_delayed import test_native as quant
from aigpu_paged.test_native import F32, Handle, U32

U64 = c.c_uint64
LOOKUP, SUM, MEAN, MAX = range(4)
PAD, WEIGHTED, FREQUENCY, TABLE, SAMPLE, SPARSE, CLIP, PACK, COLUMNS, SOURCE = (
    1 << i for i in range(10)
)
MISSING = (1 << 32) - 1
outputs = ("output", "d_table", "d_samples", "row_ids", "updated", "source")
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "width", "tokens", "bags", "mode", "flags", "padding", "format",
    )] + [(name, F32) for name in ("multiplier", "limit", "order", "epsilon")]


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "table", "scales", *outputs, "workspace", "device", "staging", "planning",
    )]


class Counts(c.Structure):
    _fields_ = [(name, U32) for name in (
        "active", "unique", "touched", "empty", "clipped", "reserved",
    )] + [("peak", c.c_double)]


class Arrays(c.Structure):
    _fields_ = [(name, Handle) for name in (
        "table", "scales", "indices", "offsets", "samples", "dy", *outputs, "counts",
    )]


def functions(path):
    lib = quant.functions(path)
    lib.aigpu_emb_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_emb_host.argtypes = [*args, U32]
    lib.aigpu_emb_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_emb_requirements, lib.aigpu_emb_host, lib.aigpu_emb_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def renormalize(shape, rows, touched):
    peak, clipped = 0, 0
    for row in touched:
        values = rows[row]
        p = shape.order
        if math.isinf(p):
            norm = max(map(abs, values))
        else:
            norm = math.fsum(abs(value) ** p for value in values) ** (1 / p)
        peak = max(peak, norm)
        if norm > shape.limit:
            factor = shape.limit / (norm + shape.epsilon)
            rows[row] = [quant.f32(x * factor) for x in values]
            clipped += 1
    return peak, clipped


def reference(shape, table, indices, offsets, weights, dy):
    width, flags = shape.width, shape.flags
    rows = [table[start:start+width] for start in range(0, len(table), width)]
    padding = shape.padding if flags & PAD else MISSING
    nonpadding = Counter(i for i in indices if i != padding)
    ordered = sorted(nonpadding)
    touched = ordered + ([padding] if padding in indices else [])
    capacity = min(shape.rows, shape.tokens)
    result = {"output": []}
    peak, clipped = 0, 0
    if flags & (SPARSE | CLIP):
        ids = touched if flags & CLIP else ordered
        result["row_ids"] = ids + [MISSING] * (capacity - len(ids))
    if flags & CLIP:
        peak, clipped = renormalize(shape, rows, touched)
        values = [v for row in touched for v in rows[row]]
        result["updated"] = values + [0.] * ((capacity - len(touched)) * width)
    boundaries = offsets or list(range(len(indices) + 1))
    dx = [[[] for _ in range(width)] for _ in rows]
    dw = [[] for _ in indices]
    winners, empty = [], 0
    for bag, (a, b) in enumerate(zip(boundaries, boundaries[1:])):
        kept = [i for i in range(a, b) if shape.mode == LOOKUP or indices[i] != padding]
        if not kept:
            empty += 1
        for col in range(width):
            value = 0.
            winner = MISSING
            if shape.mode == MAX and kept:
                winner = max(kept, key=lambda i: rows[indices[i]][col])
                value = rows[indices[winner]][col]
                if dy:
                    dx[indices[winner]][col].append(dy[bag * width + col])
            elif kept:
                divisor = len(kept) if shape.mode == MEAN else 1
                value = math.fsum(rows[indices[i]][col] * (weights[i] if weights else 1)
                                  for i in kept) / divisor
                if dy:
                    g = dy[bag * width + col]
                    for i in kept:
                        row = indices[i]
                        if row != padding:
                            dx[row][col].append(g * (weights[i] if weights else 1) / divisor)
                            dw[i].append(g * rows[row][col])
            result["output"].append(value)
            winners.append(winner)
    if flags & SOURCE:
        result["source"] = winners
    if flags & TABLE:
        values = []
        for row in ordered if flags & SPARSE else range(shape.rows):
            frequency = max(1, nonpadding[row]) if flags & FREQUENCY else 1
            values.extend(math.fsum(parts) / frequency for parts in dx[row])
        if flags & SPARSE:
            values.extend([0.] * ((capacity - len(ordered)) * width))
        result["d_table"] = values
    if flags & SAMPLE:
        result["d_samples"] = [math.fsum(parts) for parts in dw]
    summary = (sum(nonpadding.values()), len(nonpadding), len(touched), empty, clipped, 0, peak)
    return result, summary


class Problem:
    def __init__(self, lib, mode, flags, seed, fmt=0, order=2, width=7, rows=17,
                 indices=(6, 2, 1, 1, 1, 5, 6, 1, 2, 9), offsets=(0, 4, 4, 5, 8, 10)):
        rng = random.Random(seed)
        packed = bool(flags & PACK)
        columns = bool(flags & COLUMNS)
        n = len(indices)
        if mode == LOOKUP:
            offsets = ()
        active = n if mode == LOOKUP else len(offsets) - 1
        clip = bool(flags & CLIP)
        scale = .375 if packed else 0
        self.c = Shape(rows, width, n, 0 if mode == LOOKUP else active, mode, flags,
                       1 if flags & PAD else 0, fmt, scale, 1.75 if clip else 0.,
                       order if clip else 0., 1.e-5 if clip else 0.)
        self.a, need = Arrays(), Sizes()
        ok(lib, lib.aigpu_emb_requirements(self.c, need))
        self.inputs, self.targets = {}, {}

        def add(name, elem, values, dest=False):
            buffer = (elem * len(values))(*values)
            (self.targets if dest else self.inputs)[name] = buffer
            setattr(self.a, name, c.addressof(buffer) if values else None)

        def signal(count):
            return [quant.f32(rng.uniform(-2, 2)) for _ in range(count)]

        table = signal(rows * width)
        if rows >= 7:
            table[5*width:6*width] = table[6*width:7*width]
        if packed:
            config = quant.Shape(rows, width, fmt)
            data, codes, table, _ = quant.encoded(config, table, scale, columns)
            add("table", quant.U8, data)
            add("scales", quant.U8, codes)
        else:
            add("table", F32, table)
        add("indices", U32, indices)
        add("offsets", U32, offsets)
        weights = signal(n) if flags & WEIGHTED else []
        if weights:
            weights[0] = 0.
        dy = signal(active * width) if flags & (TABLE | SAMPLE) else []
        add("samples", F32, weights)
        add("dy", F32, dy)
        self.answer, self.summary = reference(self.c, table, indices, offsets, weights, dy)
        self.counts = Counts()
        self.a.counts = c.addressof(self.counts)
        for name in outputs:
            length = len(self.answer.get(name, []))
            case.assertEqual(getattr(need, name), length)
            add(name, U32 if name in ("source", "row_ids") else F32, [0] * length, True)
        case.assertEqual(need.table, c.sizeof(self.inputs["table"]))
        case.assertEqual(need.scales, c.sizeof(self.inputs["scales"]) if packed else 0)
        case.assertEqual(need.staging, c.sizeof(Counts) + sum(map(c.sizeof, self.targets.values())))
        capacity = min(rows, n)
        working = n * 20 + capacity * 12 + self.c.bags * 12 + (capacity * 24 if clip else 0)
        if mode == MAX and flags & TABLE and not flags & SOURCE:
            working += active * width * 4
        case.assertEqual(need.workspace, working)
        compact = not columns and capacity < rows
        planes = need.table + need.scales
        resident = 0 if not n else planes * capacity // rows if compact else planes
        case.assertEqual(need.planning, working + (resident if compact else 0))
        staged = need.staging - c.sizeof(Counts) - need.row_ids * 4
        case.assertEqual(need.device, working + resident + staged + 4 * (len(weights) + len(dy)))
        self.seed = seed

    def snapshot(self):
        return [bytes(buf) for buf in (*self.targets.values(), self.counts)]

    def check(self, lib, handle=None):
        before = [bytes(buf) for buf in self.inputs.values()]
        for buf in (*self.targets.values(), self.counts):
            c.memset(c.addressof(buf), 0x3F, c.sizeof(buf))
        if handle:
            ok(lib, lib.aigpu_emb_run(handle, self.c, self.a))
        else:
            ok(lib, lib.aigpu_emb_host(self.c, self.a, (self.seed % 31) + 1))
        case.assertEqual(before, [bytes(buf) for buf in self.inputs.values()])
        for name, target in self.targets.items():
            expected = self.answer.get(name, [])
            for i, (a, b) in enumerate(zip(target, expected, strict=True)):
                msg = (self.seed, name, i, a, b)
                if name in ("source", "row_ids"):
                    case.assertEqual(a, b, msg)
                else:
                    case.assertAlmostEqual(a, b, delta=2.e-6 * (1 + abs(b)), msg=msg)
        for (name, _), expected in zip(Counts._fields_, self.summary, strict=True):
            case.assertAlmostEqual(getattr(self.counts, name), expected, delta=5.e-10)


def invalid(lib):
    p = Problem(lib, SUM, PAD | WEIGHTED | TABLE | SAMPLE | SPARSE | PACK | CLIP, 123, quant.MXE4)
    before = p.snapshot()

    def fail(other):
        case.assertNotEqual(lib.aigpu_emb_host(p.c, other, 5), 0)
        case.assertTrue(lib.aigpu_flash_error())
        case.assertEqual(before, p.snapshot())

    for name, _ in Arrays._fields_:
        bad = Arrays.from_buffer_copy(p.a)
        setattr(bad, name, None if getattr(bad, name) else bad.output)
        fail(bad)
    for name, i, replacement in (("scales", 1, 255), ("indices", 4, p.c.rows),
                                 ("offsets", 2, p.c.tokens+1), ("offsets", 0, 1),
                                 ("offsets", 5, 2), ("samples", 2, math.nan),
                                 ("dy", 12, math.inf)):
        array = p.inputs[name]
        value = array[i]
        array[i] = replacement
        fail(p.a)
        array[i] = value
    for name in ("output", "d_table", "row_ids", "counts", "updated"):
        bad = Arrays.from_buffer_copy(p.a)
        setattr(bad, name, bad.table)
        fail(bad)


def run(path, module=None):
    lib = functions(path)
    case.assertEqual((c.sizeof(Shape), c.sizeof(Sizes), c.sizeof(Counts), c.sizeof(Arrays)),
                     (48, 96, 32, c.sizeof(Handle) * 13))
    invalid(lib)
    for fmt in range(12):
        for mode in (LOOKUP, SUM, MEAN, MAX):
            for orientation in (0, COLUMNS):
                flags = PAD | TABLE | CLIP | PACK | orientation
                flags |= SOURCE if mode == MAX else WEIGHTED | SAMPLE if mode == SUM else FREQUENCY
                flags |= SPARSE if fmt % 2 else 0
                p = Problem(lib, mode, flags, fmt * 17 + mode, fmt, (1., 2., 3.75, math.inf)[fmt % 4],
                            width=35, rows=39)
                p.check(lib)
    for mode in (LOOKUP, SUM, MEAN, MAX):
        for flags in (0, PAD, TABLE, PAD | TABLE | SPARSE | FREQUENCY):
            Problem(lib, mode, flags, 42 + flags).check(lib)
            Problem(lib, mode, flags | CLIP, 11, indices=(), offsets=(0, 0, 0)).check(lib)
            Problem(lib, mode, flags, 37, indices=(1,) * 10, rows=3).check(lib)
    handle = Handle()
    if module:
        ok(lib, lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)))
    try:
        examples = (
            Problem(lib, SUM, PAD | TABLE | SAMPLE | WEIGHTED | SPARSE | FREQUENCY | CLIP | PACK,
                    831, quant.NV4, 2),
            Problem(lib, MAX, TABLE | PAD | SOURCE | PACK | COLUMNS, 94, quant.MXE3),
            Problem(lib, LOOKUP, PAD | TABLE | SPARSE, 255, width=3),
            Problem(lib, MEAN, TABLE | PAD | CLIP, 12, order=3.5, rows=10, width=3),
            Problem(lib, MAX, TABLE | SOURCE, 14, indices=(), offsets=(0, 0), width=2, rows=1),
        )
        for p in examples:
            p.check(lib)
            if handle:
                p.check(lib, handle)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    print("C17 ctypes embedding", "host and RV64" if module else "host",
          "pooled values, sparse row adjoints and sample gradients passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
