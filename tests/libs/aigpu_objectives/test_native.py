# SPDX-License-Identifier: Apache-2.0
"""Differentiate hard- and soft-target objectives independently of the kernels."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, U32, library

U64 = c.c_uint64
NONE = 2**32 - 1
DENSE, SAMPLE, CLASS, COLUMN, SCORE, TEMPERATURE, PROBABILITY, D_LOGITS, D_MASS = (
    1 << i for i in range(9)
)


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "classes", "reduction", "flags", "ignore", "reserved",
    )] + [(name, F32) for name in ("scale", "cap", "smoothing", "z")]


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "matrix", "loss", "upstream", "arena", "labels", "records", "device",
    )]


class Summary(c.Structure):
    _fields_ = [(name, U64) for name in ("active", "ignored", "correct")] + [
        (name, c.c_double) for name in ("entropy", "regularization", "weights", "denominator", "value")
    ]


class Arrays(c.Structure):
    _fields_ = [("logits", Array), ("labels", c.POINTER(U32))] + [(name, Array) for name in (
        "mass", "samples", "classes", "column", "bias", "temperatures", "upstream",
        "loss", "probabilities", "d_logits", "d_mass",
    )] + [("summary", c.POINTER(Summary))]


def functions(path):
    lib = library(path)
    inputs = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_ce_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    lib.aigpu_ce_requirements.restype = c.c_int32
    lib.aigpu_ce_host.argtypes = [*inputs, U32]
    lib.aigpu_ce_host.restype = c.c_int32
    lib.aigpu_ce_run.argtypes = [Handle, *inputs]
    lib.aigpu_ce_run.restype = c.c_int32
    return lib


def compute(shape, data):
    m, n = shape.rows, shape.classes
    sample_sum = hard_sum = entropy = penalty = 0.
    active = correct = 0
    losses = [0.]*m
    probabilities = [0.]*(m*n)
    for row in range(m):
        start = row*n
        if data.labels and data.labels[row] == shape.ignore:
            continue
        active += 1
        sample = data.samples[row] if data.samples else 1.
        sample_sum += sample
        if data.labels:
            label = data.labels[row]
            target = [float(i == label) for i in range(n)]
        else:
            masses = data.mass[start:start+n]
            target = [value/math.fsum(masses) for value in masses]
            label = target.index(max(target))
        hard_sum += sample*(data.classes[label] if data.classes else 1)
        scores = []
        for i in range(n):
            raw = data.logits[start+i]*shape.scale
            if data.temperatures:
                raw *= data.temperatures[row]
            if data.column:
                raw += data.column[i]
            if data.bias:
                raw += data.bias[start+i]
            scores.append(shape.cap*math.tanh(raw/shape.cap) if shape.cap else raw)
        maximum = max(scores)
        predicted = scores.index(maximum)
        correct += label == predicted
        tail = math.fsum(math.exp(x-maximum) for i, x in enumerate(scores) if i != predicted)
        log_mass = math.log1p(tail)
        probability = [math.exp(x-maximum-log_mass) for x in scores]
        probabilities[start:start+n] = probability
        local = 0.
        for i, t in enumerate(target):
            weighted = ((1-shape.smoothing)*t + shape.smoothing/n)*(data.classes[i] if data.classes else 1)
            local += weighted*((maximum-scores[i])+log_mass)
        z_penalty = shape.z*(maximum+log_mass)**2
        entropy += sample*local
        penalty += sample*z_penalty
        losses[row] = sample*(local+z_penalty)
    denominator = (1., 1., active, sample_sum, hard_sum)[shape.reduction]
    objective = math.fsum(losses)/denominator if denominator else 0.
    stats = (active, m-active, correct, entropy, penalty, sample_sum, denominator, objective)
    return (losses if not shape.reduction else [objective]), probabilities, stats


def differentiate(shape, data, field, upstream):
    def loss():
        values, _, _ = compute(shape, data)
        return math.fsum(x*y for x, y in zip(values, upstream, strict=True))

    step = 2**-15
    answer = []
    array = getattr(data, field)
    for i in range(shape.rows*shape.classes):
        initial = array[i]
        array[i] = initial + step
        high = array[i]
        plus = loss()
        array[i] = initial - step
        low = array[i]
        minus = loss()
        array[i] = initial
        answer.append((plus-minus)/(high-low))
    return answer


def example(lib, shape, handle=None):
    case = unittest.TestCase()

    def success(status):
        case.assertEqual(status, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    size = Sizes()
    success(lib.aigpu_ce_requirements(shape, size))
    m, n, flags = shape.rows, shape.classes, shape.flags
    matrix = m*n
    case.assertEqual(size.matrix, matrix)
    case.assertEqual(size.loss, 1 if shape.reduction else m)
    case.assertEqual(size.upstream, size.loss if flags & (D_MASS | D_LOGITS) else 0)
    case.assertEqual(size.labels, 0 if flags & DENSE else 4*m)
    case.assertEqual(size.records, m*40+96)
    case.assertEqual(size.device, size.arena+size.records+size.labels)
    rng = random.Random(29843)

    def vector(count, positive=False):
        return (F32*count)(*(rng.uniform(.15 if positive else -.8, .8) for _ in range(count)))

    labels = None if flags & DENSE else (U32*m)(0, shape.ignore, 1, n-1)
    masses = vector(matrix, True) if flags & DENSE else None
    samples = vector(m, True) if flags & SAMPLE else None
    if samples is not None:
        samples[2] = 0
    classes = vector(n, True) if flags & CLASS else None
    upstream = vector(size.upstream) if size.upstream else None
    arrays = Arrays(vector(matrix), labels, masses, samples, classes,
                    vector(n) if flags & COLUMN else None,
                    vector(matrix) if flags & SCORE else None,
                    vector(m, True) if flags & TEMPERATURE else None, upstream)
    loss, probabilities, expected = compute(shape, arrays)
    outputs = [(vector(size.loss), loss)]
    arrays.loss = outputs[-1][0]
    if flags & PROBABILITY:
        outputs.append((vector(matrix), probabilities))
        arrays.probabilities = outputs[-1][0]
    for bit, name in ((D_LOGITS, "logits"), (D_MASS, "mass")):
        if flags & bit:
            outputs.append((vector(matrix), differentiate(shape, arrays, name, upstream)))
            setattr(arrays, "d_" + name, outputs[-1][0])
    record = Summary()
    arrays.summary = c.pointer(record)

    def compare():
        for actual, wanted in outputs:
            for observed, value in zip(actual, wanted, strict=True):
                case.assertAlmostEqual(observed, value, delta=5e-6*(1+abs(value)))
        for (field, _), value in zip(Summary._fields_, expected, strict=True):
            case.assertAlmostEqual(getattr(record, field), value, delta=3e-10*(1+abs(value)), msg=field)

    def saved():
        return [bytes(buf) for buf, _ in outputs] + [bytes(record)]

    def reject(**options):
        previous = saved()
        bad = Arrays.from_buffer_copy(arrays)
        for name, value in options.items():
            setattr(bad, name, value)
        case.assertNotEqual(lib.aigpu_ce_host(shape, bad, 2), 0)
        case.assertTrue(lib.aigpu_flash_error())
        if handle:
            case.assertNotEqual(lib.aigpu_ce_run(handle, shape, bad), 0)
        case.assertEqual(saved(), previous)

    reject(logits=None)
    reject(mass=None if masses else arrays.logits)
    reject(labels=None if labels else c.cast(arrays.logits, c.POINTER(U32)))
    reject(loss=arrays.logits)
    reject(probabilities=arrays.loss)
    reject(summary=c.cast(arrays.logits, c.POINTER(Summary)))
    reject(upstream=None if upstream else arrays.logits)
    reject(d_logits=arrays.loss)
    reject(d_mass=arrays.loss)
    if samples is not None:
        before = samples[1]
        samples[1] = -1
        reject()
        samples[1] = before
    if arrays.temperatures:
        before = arrays.temperatures[0]
        arrays.temperatures[0] = 0
        reject()
        arrays.temperatures[0] = before
    success(lib.aigpu_ce_host(shape, arrays, 5))
    compare()
    if handle:
        for buf, _ in outputs:
            c.memset(c.addressof(buf), 0xA5, c.sizeof(buf))
        c.memset(c.addressof(record), 0xA5, c.sizeof(record))
        if labels:
            first = labels[0]
            labels[0] = n+1
            reject()
            labels[0] = first
        success(lib.aigpu_ce_run(handle, shape, arrays))
        compare()


def cancellation(lib, handle):
    case = unittest.TestCase()
    shape = Shape(1, 2, 4, SAMPLE | CLASS | D_LOGITS, NONE, 0, 1)
    for factor in (1e-24, 1e28):
        loss = (F32*1)()
        gradient = (F32*2)()
        arrays = Arrays((F32*2)(), (U32*1)(1), samples=(F32*1)(factor),
                        classes=(F32*2)(1, factor), upstream=(F32*1)(1),
                        loss=loss, d_logits=gradient)
        # The sample and class weights cancel the denominator. Their
        # product alone cannot be represented as a nonzero finite FP32.
        result = (lib.aigpu_ce_run(handle, shape, arrays) if handle
                  else lib.aigpu_ce_host(shape, arrays, 4))
        case.assertEqual(result, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(loss[0], F32(math.log(2)).value)
        case.assertEqual(list(gradient), [.5, -.5])


def run(path, module=None):
    case = unittest.TestCase()
    case.assertEqual(c.sizeof(Shape), 40)
    case.assertEqual(c.sizeof(Sizes), 56)
    case.assertEqual(c.sizeof(Summary), 64)
    case.assertEqual(c.sizeof(Arrays), 14*c.sizeof(Handle))
    lib = functions(path)
    size = Sizes()
    for name, value in (("rows", 0), ("classes", 0), ("reduction", 5), ("flags", 512),
                        ("flags", D_MASS), ("flags", DENSE), ("scale", 0), ("cap", -1),
                        ("smoothing", math.nan), ("smoothing", 1.1), ("z", -1), ("reserved", 1)):
        shape = Shape(4, 3, 4, ignore=NONE, scale=1)
        setattr(shape, name, value)
        case.assertNotEqual(lib.aigpu_ce_requirements(shape, size), 0)
        case.assertEqual(bytes(size), bytes(c.sizeof(size)))
    overflow = Shape(NONE, NONE, 0, scale=1, ignore=NONE)
    case.assertNotEqual(lib.aigpu_ce_requirements(overflow, size), 0)
    calibrated = SAMPLE | CLASS | COLUMN | SCORE | TEMPERATURE | PROBABILITY | D_LOGITS
    for reduction in range(5):
        example(lib, Shape(4, 4, reduction, 0, NONE, 0, 1))
        example(lib, Shape(4, 3, reduction, calibrated, NONE, 0, .75, 1, .12, .05))
        if reduction != 4:
            example(lib, Shape(4, 5, reduction, DENSE | D_MASS, NONE, 0, .8, 0, .3))
    cancellation(lib, None)
    handle = Handle()
    if module:
        case.assertEqual(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)), 0)
    try:
        if handle:
            cancellation(lib, handle)
        example(lib, Shape(4, 3, 4, calibrated, NONE, 0, 1.25, 0, .23, .01), handle)
        example(lib, Shape(4, 4, 0, calibrated | DENSE | D_MASS, NONE, 0, .9, 1, .1, .2), handle)
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes cross-entropy {target} accuracy, reductions and finite differences passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
