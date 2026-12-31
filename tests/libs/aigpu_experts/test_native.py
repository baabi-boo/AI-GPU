# SPDX-License-Identifier: Apache-2.0
"""Mixed attention and grouped-expert session with an independent scalar oracle."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, Shape, U32, library, source


class Expert(c.Structure):
    _fields_ = [(name, U32) for name in (
        "tokens", "experts", "top", "h", "f", "o", "groups", "keep", "capacity", "alignment",
        "scoring", "grouping", "normalize", "priority", "activation", "flags",
    )] + [("scale", F32), ("clip", F32)]


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "input", "logits", "correction", "gate", "up", "down", "gate_bias", "up_bias",
        "down_bias", "residual", "mask", "output", "assignments", "rows", "arena",
        "routing", "workspace", "total",
    )]


class Arrays(c.Structure):
    _fields_ = [(name, Array) for name in (
        "x", "logits", "correction", "gate", "up", "down", "gate_bias", "up_bias",
        "down_bias", "residual",
    )] + [("mask", c.POINTER(c.c_uint8)), ("y", Array), ("indices", c.POINTER(U32)),
         ("weights", Array), ("counts", c.POINTER(U32))]


def oracle(s, buffers):
    scores = []
    priorities = []
    bids = [[] for _ in range(s.experts)]
    width = s.experts // s.groups
    ids = [2**32 - 1] * (s.tokens * s.top)
    for t in range(s.tokens):
        values = buffers.logits[t*s.experts:(t+1)*s.experts]
        if s.scoring:
            p = [1 / (1 + math.exp(-v)) for v in values]
        else:
            p = [math.exp(v - max(values)) for v in values]
            p = [v / sum(p) for v in p]
        scores.extend(p)
        priorities.extend(p[i] + (buffers.correction[i] if s.grouping else 0)
                          for i in range(s.experts))
        if buffers.mask and not buffers.mask[t]:
            continue

        def order(i):
            return -priorities[t*s.experts+i]

        groups = [sorted(range(i, i+width), key=order) for i in range(0, s.experts, width)]
        groups.sort(key=lambda group: sum(order(i) for i in group[:s.grouping+1]))
        available = sorted(i for group in groups[:s.keep] for i in group)
        for rank, i in enumerate(sorted(available, key=order)[:s.top]):
            slot = t*s.top+rank
            ids[slot] = i
            bids[i].append(slot)

    def score(slot):
        return scores[slot//s.top*s.experts+ids[slot]]

    counts = []
    accepted = set()
    for candidates in bids:
        if s.priority == 1:
            candidates.sort(key=lambda slot: -score(slot))
        if s.priority == 2:
            candidates.sort(key=lambda slot: slot % s.top)
        chosen = candidates[:s.capacity] if s.capacity else candidates
        counts.append(len(chosen))
        accepted.update(chosen)
    factors = [0.] * len(ids)
    result = list(buffers.residual[:s.tokens*s.o]) if buffers.residual else [0.] * (s.tokens*s.o)
    for slot in sorted(accepted):
        t, expert = slot // s.top, ids[slot]
        lanes = range(t*s.top, (t+1)*s.top)
        mass = sum(score(i) for i in lanes if s.normalize == 1 or i in accepted)
        factors[slot] = score(slot) * s.scale / (mass if s.normalize else 1)
        x = buffers.x[t*s.h:(t+1)*s.h]

        def project(weight, bias, row, data):
            value = sum(w*v for w, v in zip(weight[row*len(data):(row+1)*len(data)], data,
                                             strict=True))
            return value + (bias[row] if bias else 0)

        hidden = []
        for i in range(expert*s.f, (expert+1)*s.f):
            a = project(buffers.gate, buffers.gate_bias, i, x)
            b = project(buffers.up, buffers.up_bias, i, x)
            if s.clip:
                a = min(s.clip, max(-s.clip, a))
                b = min(s.clip, max(-s.clip, b))
            if s.activation == 0:
                y = a / (1 + math.exp(-a))
            elif s.activation == 1:
                y = a * .5 * math.erfc(-a / math.sqrt(2))
            elif s.activation == 2:
                y = a * .5 * (1 + math.tanh(math.sqrt(2 / math.pi) * (a + .044715*a**3)))
            else:
                y = max(0., a)
            hidden.append(y * b)
        for i in range(s.o):
            y = project(buffers.down, buffers.down_bias, expert*s.o+i, hidden)
            result[t*s.o+i] += factors[slot] * y
    return result, ids, factors, counts


def run(path, module):
    case = unittest.TestCase()
    lib = library(path)
    lib.aigpu_moe_requirements.argtypes = [c.POINTER(Expert), c.POINTER(Sizes)]
    lib.aigpu_moe_requirements.restype = c.c_int32
    inputs = [c.POINTER(Expert), c.POINTER(Arrays)]
    lib.aigpu_moe_host.argtypes = [*inputs, U32]
    lib.aigpu_moe_host.restype = c.c_int32
    lib.aigpu_moe_run.argtypes = [Handle, *inputs]
    lib.aigpu_moe_run.restype = c.c_int32
    case.assertEqual(c.sizeof(Expert), 72)
    case.assertEqual(c.sizeof(Sizes), 144)

    def success(status):
        case.assertEqual(status, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    sizes = Sizes()
    plain = Expert(2, 4, 2, 2, 3, 3, 1, 1, 0, 1, 0, 0, 1, 0, 0, 0, 1.25, 0)
    grouped = Expert(4, 6, 2, 3, 4, 2, 3, 2, 1, 2, 1, 1, 2, 1, 2, 7, .7, .35)
    success(lib.aigpu_moe_requirements(plain, sizes))
    case.assertEqual((sizes.input, sizes.logits, sizes.gate, sizes.down, sizes.output),
                     (4, 8, 24, 36, 6))
    for field, value in (("tokens", 0), ("top", 5), ("h", 0), ("o", 2**32-1), ("groups", 0),
                         ("keep", 2), ("alignment", 0), ("scoring", 2), ("grouping", 1),
                         ("normalize", 3), ("priority", 4), ("activation", 4), ("flags", 8),
                         ("clip", -1), ("scale", math.nan)):
        bad = Expert.from_buffer_copy(plain)
        setattr(bad, field, value)
        saved = bytes(sizes)
        case.assertNotEqual(lib.aigpu_moe_requirements(bad, sizes), 0)
        case.assertEqual(saved, bytes(sizes))
        case.assertTrue(lib.aigpu_flash_error())

    handle = Handle()
    success(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)))
    try:
        for spec in (plain, grouped):
            success(lib.aigpu_moe_requirements(spec, sizes))
            case.assertEqual(sizes.total, sizes.arena+sizes.routing+sizes.workspace+sizes.mask)
            case.assertEqual(sizes.workspace, sizes.rows*spec.f*4)
            case.assertEqual(sizes.assignments, spec.tokens*spec.top)
            rng = random.Random(8321)

            def floats(n):
                return (F32 * n)(*(rng.uniform(-1, 1) for _ in range(n))) if n else None

            mask = (c.c_uint8 * sizes.mask)(1, 0, 1, 1) if sizes.mask else None
            arrays = Arrays(*(floats(getattr(sizes, name)) for name, _ in Sizes._fields_[:10]), mask)
            outputs = [floats(sizes.output), (U32 * sizes.assignments)(),
                       floats(sizes.assignments), (U32 * spec.experts)()]
            arrays.y, arrays.indices, arrays.weights, arrays.counts = outputs
            expected = oracle(spec, arrays)

            def reject(**overrides):
                before = [bytes(buf) for buf in outputs]
                changed = Arrays.from_buffer_copy(arrays)
                for name, value in overrides.items():
                    setattr(changed, name, value)
                case.assertNotEqual(lib.aigpu_moe_run(handle, spec, changed), 0)
                case.assertTrue(lib.aigpu_flash_error())
                case.assertEqual(before, [bytes(buf) for buf in outputs])

            reject(x=None)
            reject(y=arrays.logits)
            reject(indices=arrays.counts)
            reject(down_bias=None if mask else arrays.x)
            if mask:
                reject(correction=None)
                mask[0] = 3
                reject()
                mask[0] = 1

            def check_outputs():
                for observed, wanted in zip(outputs, expected, strict=True):
                    for value, target in zip(observed, wanted, strict=True):
                        case.assertAlmostEqual(value, target, delta=3e-6)

            success(lib.aigpu_moe_host(spec, arrays, 3))
            check_outputs()
            for output in outputs:
                c.memset(c.addressof(output), 0xA5, c.sizeof(output))
            success(lib.aigpu_moe_run(handle, spec, arrays))
            check_outputs()
            arrays.weights = arrays.counts = arrays.indices = None
            success(lib.aigpu_moe_run(handle, spec, arrays))
            check_outputs()
            attention = Shape(1, 1, 1, 1, 2, 2, 0, 0, 0, 0, 1, 1, 0)
            data = source(2, 5)
            target = source(2, 6)
            success(lib.aigpu_flash_run(handle, attention, data, data, data, None, target))
            case.assertEqual(list(target), list(data))
    finally:
        success(lib.aigpu_flash_close(handle))
    print("C17 ctypes expert host, RV64 routing, attention and recovery passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
