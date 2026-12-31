# SPDX-License-Identifier: Apache-2.0
"""Check the optimizer ABI against a scalar reference with FP32 state boundaries."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, U32, library

U64 = c.c_uint64
F64 = c.c_double
HOLD, SGD, ADAM, ADAMW, LION, ADAGRAD, RMSPROP = range(7)
MAXIMIZE, NESTEROV, AMSGRAD, CENTERED = (1 << i for i in range(4))
PARAMETERS = ("parameter", "first", "second", "third")
UINT64_MAX = 2**64 - 1
FLT_MAX = float.fromhex("0x1.fffffep+127")
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "cols", "groups", "norm", "flags", "reserved",
    )] + [(name, F32) for name in ("scale", "max_norm", "clip_epsilon", "max_value")]


class Group(c.Structure):
    _fields_ = [
        ("end", U64), ("step", U64), ("algorithm", U32), ("flags", U32),
    ] + [(name, F64) for name in (
        "lr", "beta1", "beta2", "epsilon", "decay", "dampening", "lr_decay",
    )]


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "elements", "arena", "gradient", "table", "reduction", "device",
    )] + [("states", U32), ("reserved", U32)]


class Summary(c.Structure):
    _fields_ = [(name, U64) for name in (
        "active", "nonfinite", "clamped", "first_nonfinite",
    )] + [(name, F64) for name in (
        "l1", "l2", "maximum", "norm", "coefficient",
    )] + [("skipped", U32), ("reserved", U32)]


class Arrays(c.Structure):
    _fields_ = [(name, Array) for name in (
        "parameter", "gradient", "first", "second", "third",
    )] + [("summary", c.POINTER(Summary))]


def functions(path):
    lib = library(path)
    base = [c.POINTER(Shape), c.POINTER(Group)]
    lib.aigpu_opt_requirements.argtypes = [*base, c.POINTER(Sizes)]
    lib.aigpu_opt_host.argtypes = [*base, c.POINTER(Arrays), U32]
    lib.aigpu_opt_run.argtypes = [Handle, *base, c.POINTER(Arrays)]
    for fn in (lib.aigpu_opt_requirements, lib.aigpu_opt_host, lib.aigpu_opt_run):
        fn.restype = c.c_int32
    return lib


def needed(group):
    if group.algorithm in (ADAM, ADAMW):
        return 7 if group.flags & AMSGRAD else 3
    if group.algorithm == LION:
        return 1
    if group.algorithm == ADAGRAD:
        return 2
    if group.algorithm == RMSPROP:
        return 2 | int(bool(group.beta1)) | (4 if group.flags & CENTERED else 0)
    return int(group.algorithm == SGD and bool(group.beta1))


def configuration(lib, shape, groups):
    sizes = Sizes()
    code = lib.aigpu_opt_requirements(shape, groups, sizes)
    case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
    states = 0
    for group in groups:
        states |= needed(group)
    case.assertEqual(sizes.elements, shape.rows * shape.cols)
    case.assertEqual(sizes.states, states)
    case.assertEqual(sizes.gradient, 4 * sizes.elements)
    case.assertEqual(sizes.table, 80 * len(groups))
    case.assertEqual(sizes.reduction, 160 + 88 * math.ceil(sizes.elements / 256))
    case.assertEqual(sizes.device, sizes.arena + sizes.gradient + sizes.table + sizes.reduction)
    return sizes


def advance(group, p, m, v, third, gradient):
    if group.algorithm == HOLD:
        return p, m, v, third
    g = -gradient if group.flags & MAXIMIZE else gradient
    if group.algorithm in (ADAMW, LION):
        p -= group.lr * group.decay * p
    else:
        g += group.decay * p
    a, b = group.beta1, group.beta2
    if group.algorithm == SGD:
        if a:
            m = g if group.step == 1 else a*m + (1-group.dampening)*g
            g = g+a*m if group.flags & NESTEROV else m
    elif group.algorithm == LION:
        m, update = b*m+(1-b)*g, a*m+(1-a)*g
        g = (update > 0) - (update < 0)
    elif group.algorithm in (ADAM, ADAMW):
        m = a*m + (1-a)*g
        v = b*v + (1-b)*g*g
        variance = v
        if group.flags & AMSGRAD:
            third = variance = max(third, v)
        normalized = math.sqrt(variance) / math.sqrt(1-b**group.step)
        g = (m/(1-a**group.step)) / (normalized+group.epsilon)
    elif group.algorithm == ADAGRAD:
        v += g*g
        adjustment = 1 + (group.step-1)*group.lr_decay
        g /= adjustment * (math.sqrt(v)+group.epsilon)
    else:
        v = b*v + (1-b)*g*g
        variance = v
        if group.flags & CENTERED:
            third = b*third+(1-b)*g
            variance = max(0., variance-third*third)
        g /= math.sqrt(variance)+group.epsilon
        if a:
            g = m = a*m + g
    return p-group.lr*g, m, v, third


def reference(shape, groups, state, gradient):
    owners = []
    for group in groups:
        owners.extend([group]*(group.end-len(owners)))
    active = [index for index, group in enumerate(owners) if group.algorithm != HOLD]
    values = {i: gradient[i]/shape.scale for i in active}
    bad = [i for i in active if not math.isfinite(values[i]) or abs(values[i]) > FLT_MAX]
    for i in bad:
        values[i] = 0.
    clamped = 0
    if shape.max_value:
        for i, value in values.items():
            if abs(value) > shape.max_value:
                values[i] = math.copysign(shape.max_value, value)
                clamped += 1
    l1 = math.fsum(abs(g) for g in values.values())
    l2 = math.hypot(*values.values())
    maximum = max(map(abs, values.values()), default=0.)
    norm = (l2, l1, maximum)[shape.norm]
    factor = 1.
    if shape.max_norm and norm+shape.clip_epsilon > 0:
        factor = min(1., shape.max_norm/(norm+shape.clip_epsilon))
    summary = Summary(len(active), len(bad), clamped, min(bad, default=UINT64_MAX),
                      l1, l2, maximum, norm, 0. if bad else factor, bool(bad))
    if bad:
        return state, summary
    result = {name: [] for name in state}
    for i, group in enumerate(owners):
        before = [state[name][i] if name in state else 0. for name in PARAMETERS]
        after = advance(group, *before, values.get(i, 0.)*factor)
        for name, value in zip(PARAMETERS, after, strict=True):
            if name in result:
                result[name].append(F32(value).value)
    return result, summary


def trial(lib, shape, parameters, steps=3, handle=None, inject=False):
    groups = (Group * len(parameters))(*parameters)
    sizes = configuration(lib, shape, groups)
    count = sizes.elements
    rng = random.Random(381 + count + shape.norm)
    state = {"parameter": [F32(rng.uniform(-3, 3)).value for _ in range(count)]}
    for channel, name in enumerate(PARAMETERS[1:]):
        if sizes.states & (1 << channel):
            state[name] = [0.]*count
    storage = {name: (F32 * count)(*values) for name, values in state.items()}
    gradient = (F32 * count)()
    summary = Summary()
    arrays = Arrays(**storage, gradient=gradient, summary=c.pointer(summary))
    for iteration in range(steps):
        gradient[:] = [rng.uniform(-5, 5) for _ in range(count)]
        if inject and iteration == 0:
            if shape.scale < 1:
                gradient[0] = FLT_MAX
            else:
                gradient[0] = math.inf
                gradient[count-1] = math.nan
        state, expected = reference(shape, groups, state, gradient)
        if handle:
            code = lib.aigpu_opt_run(handle, shape, groups, arrays)
        else:
            code = lib.aigpu_opt_host(shape, groups, arrays, (7, 1, 2)[iteration % 3])
        case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
        for name, expected_values in state.items():
            for i, wanted in enumerate(expected_values):
                result = storage[name][i]
                case.assertTrue(math.isclose(result, wanted, rel_tol=4e-6, abs_tol=2e-7),
                                (iteration, name, i, result, wanted))
        for field, kind in Summary._fields_:
            actual, wanted = getattr(summary, field), getattr(expected, field)
            if kind == F64:
                case.assertTrue(math.isclose(actual, wanted, rel_tol=1e-13), (field, actual, wanted))
            else:
                case.assertEqual(actual, wanted, field)
        if not summary.skipped:
            for group in groups:
                if group.algorithm != HOLD:
                    group.step += 1


def variants():
    return [
        Group(algorithm=HOLD),
        Group(algorithm=SGD),
        Group(algorithm=SGD, beta1=.8, dampening=.2),
        Group(algorithm=SGD, beta1=.9, flags=NESTEROV | MAXIMIZE),
        Group(algorithm=ADAM, beta1=.875, beta2=.992, epsilon=1e-7),
        Group(algorithm=ADAMW, beta1=.9, beta2=.999, epsilon=1e-8, flags=AMSGRAD),
        Group(algorithm=LION, beta1=.95, beta2=.99, flags=MAXIMIZE),
        Group(algorithm=ADAGRAD, epsilon=2e-7, lr_decay=.125),
        Group(algorithm=RMSPROP, beta2=.925, epsilon=1e-6),
        Group(algorithm=RMSPROP, beta1=.8, beta2=.8, epsilon=1e-6, flags=CENTERED),
    ]


def examples(count):
    groups = variants()
    for index, group in enumerate(groups, start=1):
        group.end = (index * count) // len(groups)
        if group.algorithm:
            group.step = 1
            group.lr = .03125
            group.decay = .125
    return groups


def invalid(lib):
    shape = Shape(1, 4, 1, scale=1.)
    group = Group(4, 1, ADAMW, AMSGRAD, .125, .9, .999, 1e-8, .1)
    sizes = Sizes(elements=53)

    def reject(entry, field, value):
        old = getattr(entry, field)
        setattr(entry, field, value)
        case.assertNotEqual(lib.aigpu_opt_requirements(shape, group, sizes), 0, field)
        case.assertEqual(sizes.elements, 53)
        setattr(entry, field, old)

    for name, value in (("rows", 0), ("groups", 0), ("norm", 3), ("flags", 2), ("reserved", 1),
                        ("scale", 0), ("max_norm", -1), ("clip_epsilon", -1), ("max_value", math.inf)):
        reject(shape, name, value)
    for name, value in (("end", 0), ("end", 5), ("step", 0), ("flags", NESTEROV), ("algorithm", 7),
                        ("lr", -1), ("beta1", 1.), ("beta2", 1.), ("epsilon", 0),
                        ("dampening", .3), ("lr_decay", .2), ("decay", math.nan)):
        reject(group, name, value)
    summary = Summary(active=301)
    gradients = (F32*4)(1, 1, 1, 1)
    x, m, v, d = ((F32*4)(1, 2, 3, 4) for _ in range(4))
    for name, value in (("parameter", None), ("first", None), ("second", None),
                        ("third", None), ("summary", None), ("gradient", None),
                        ("parameter", gradients), ("third", x), ("second", m),
                        ("first", c.cast(c.byref(d, 4), Array))):
        arrays = Arrays(x, gradients, m, v, d, c.pointer(summary))
        setattr(arrays, name, value)
        case.assertNotEqual(lib.aigpu_opt_host(shape, group, arrays, 3), 0, name)
        case.assertEqual(summary.active, 301)
    arrays = Arrays(x, gradients, m, v, d, c.pointer(summary))
    v[3] = -1
    case.assertNotEqual(lib.aigpu_opt_host(shape, group, arrays, 3), 0)
    case.assertEqual(summary.active, 301)
    case.assertEqual(list(x), [1., 2., 3., 4.])

    # Negative second moments violate the update precondition. The
    # overflow path makes no update and therefore never checks their sign.
    gradients[0] = math.inf
    shape.flags = 1
    case.assertEqual(lib.aigpu_opt_host(shape, group, arrays, 3), 0)
    case.assertTrue(summary.skipped)
    case.assertEqual(list(x), [1., 2., 3., 4.])
    case.assertEqual(v[3], -1.)


def run(path, module=None):
    lib = functions(path)
    invalid(lib)
    for norm in range(3):
        shape = Shape(7, 113, 10, norm, 1, scale=2, max_norm=.875, clip_epsilon=1e-5, max_value=2)
        trial(lib, shape, examples(791), steps=5, inject=True)
    trial(lib, Shape(1, 33, 1, flags=1, scale=.5), [Group(33, 1, SGD, lr=.25)], inject=True)
    for group in examples(10):
        group.end = 33
        trial(lib, Shape(3, 11, 1, scale=1.), [group], steps=4)
    handle = Handle()
    if module:
        result = lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle))
        case.assertEqual(result, 0, lib.aigpu_flash_error().decode())
    try:
        shape = Shape(2, 7, 10, 0, 1, scale=2, max_norm=1, clip_epsilon=1e-6, max_value=1.5)
        trial(lib, shape, examples(14), steps=3, handle=handle, inject=True)
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes optimizer {target} mixed groups, multi-step state and global clipping passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
