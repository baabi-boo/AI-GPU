# SPDX-License-Identifier: Apache-2.0
"""Frozen linear image import, cache reuse and separate forward/adjoint oracles."""

from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import math
import random
import sys

from reference import (
    AFFINE, BIAS, ENABLED, F32, FP4, GATE, Handle, NF4, ORDER, PRECAST, RESIDUAL, SIGNED,
    U32, U64, X, Arrays, Footprint, Gptq, Info, Job, Pack, Shape, Sizes, Stats, case,
    close, load, ok, reference, verified,
)


def array(kind, values):
    return (kind * len(values))(*values)


def packed(lib, shape):
    rng = random.Random(82 + shape.encoding + shape.bits)
    values = array(F32, [rng.uniform(-2, 2) for _ in range(shape.rows * shape.cols)])
    relevance = array(F32, [rng.uniform(.1, 1.) for _ in range(shape.cols)])
    order = array(U32, rng.sample(range(shape.cols), shape.cols)) if shape.flags else None
    size = Sizes()
    ok(lib, lib.aigpu_weight_requirements(shape, size))
    image = (c.c_uint8 * size.bytes)()
    args = Pack(values, relevance, order, 16, .38)
    stats = Stats()
    ok(lib, lib.aigpu_weight_pack(shape, args, image, size.bytes, stats))
    weight = verified(lib, shape, image)
    errors = [(x-y)**2 for x, y in zip(values, weight)]
    loss = math.fsum(error * relevance[i % shape.cols] for i, error in enumerate(errors))
    case.assertAlmostEqual(stats.weighted, loss, delta=1e-5)
    case.assertAlmostEqual(stats.squared, math.fsum(errors), delta=1e-5)
    case.assertEqual(stats.zeros, weight.count(0.))
    for bad_trials, bad_min in ((1, 1.), (129, .5), (128, 0.), (10, math.nan)):
        before = bytes(image), bytes(stats)
        args.trials = bad_trials
        args.minimum = bad_min
        case.assertNotEqual(lib.aigpu_weight_pack(shape, args, image, size.bytes, stats), 0)
        case.assertEqual(before, (bytes(image), bytes(stats)))
    return image, weight


def words(values, bits):
    integer = sum(v << (bits*i) for i, v in enumerate(values))
    return [(integer >> (i*32)) & 0xffffffff for i in range((len(values)*bits+31)//32)]


def imported(lib, shape, legacy):
    n, k, g, bits = shape.rows, shape.cols, shape.groups, shape.bits
    rng = random.Random(n*k + bits)
    labels = [j//shape.group for j in range(k)]
    if shape.flags:
        rng.shuffle(labels)
    scales = array(F32, [rng.uniform(.1, .9) for _ in range(g*n)])
    quantized = [[rng.randrange(1 << bits) for _ in range(k)] for _ in range(n)]
    zeros = [[rng.randrange(legacy, 1 << bits) for _ in range(n)] for _ in range(g)]
    data = array(U32, [v for col in zip(*(words(row, bits) for row in quantized)) for v in col])
    zp = array(U32, [v for group in zeros for v in words([z-legacy for z in group], bits)])
    indices = array(U32, labels) if shape.flags else None
    args = Gptq(data, zp, scales, indices, len(data), len(zp), len(scales),
                k if shape.flags else 0, legacy, 0)
    image = (c.c_uint8 * shape.sizes()[1])()
    ok(lib, lib.aigpu_weight_gptq(shape, args, image, len(image)))
    decoded = verified(lib, shape, image)
    expected = [F32((quantized[i][j]-zeros[labels[j]][i])*scales[labels[j]*n+i]).value
                for i in range(n) for j in range(k)]
    case.assertEqual(decoded, expected)
    for field in ("weights", "points", "scales", "indices", "reserved", "flags"):
        before = bytes(image)
        old = getattr(args, field)
        setattr(args, field, old+2)
        case.assertNotEqual(lib.aigpu_weight_gptq(shape, args, image, len(image)), 0)
        case.assertEqual(before, bytes(image))
        setattr(args, field, old)
    return image, decoded


def buffers(job, seed):
    n = job.weight.rows
    t = job.tokens
    rng = random.Random(seed)

    def values(count):
        return array(F32, [rng.uniform(-.8, .8) for _ in range(count)])

    inputs = {X: values(t * job.weight.cols)}
    for i in (BIAS, GATE, RESIDUAL):
        if job.optional & (1 << i):
            inputs[i] = values(n if i == BIAS else t*n)
    if job.gradients:
        inputs["upstream"] = values(t*n)
    if job.controls & ENABLED:
        inputs["enabled"] = array(c.c_uint8, [int(i % 3 != 1) for i in range(t)])
    return inputs


def check(lib, handle, token, job, weight, inputs, workers=3, reject=False):
    footprint = Footprint()
    ok(lib, lib.aigpu_weight_plan(job, footprint))
    case.assertEqual(list(footprint.elements), [len(inputs.get(i, [])) for i in range(4)])
    case.assertEqual(footprint.resident, job.weight.sizes()[1])
    output = {"result": array(F32, [97.] * footprint.result)}
    args = Arrays()
    args.result = c.addressof(output["result"])
    for i, source in inputs.items():
        if isinstance(i, int):
            args.inputs[i] = c.addressof(source)
            if job.gradients & (1 << i):
                output[i] = array(F32, [97.] * len(source))
                args.derivatives[i] = c.addressof(output[i])
        else:
            setattr(args, i, c.addressof(source))
    if handle:
        status = lib.aigpu_weight_run(handle, token, job, args)
    else:
        status = lib.aigpu_weight_host(token, job, args, workers)
    if reject:
        case.assertNotEqual(status, 0)
        for target in output.values():
            case.assertEqual(list(target), [97.] * len(target))
    else:
        ok(lib, status)
        expected = reference(job, weight, inputs)
        case.assertEqual(output.keys(), expected.keys())
        for key in expected:
            close(output[key], expected[key], (key, job.activation, job.gradients))
    return {key: bytes(value) for key, value in output.items()}


class Cache:
    def __init__(self, lib, module=None):
        self.lib = lib
        self.handle = Handle()
        if module:
            ok(lib, lib.aigpu_flash_open(str(module).encode(), 2, self.handle))
        self.module = module

    def call(self, action, *args):
        if self.handle:
            return getattr(self.lib, "aigpu_weight_" + action + "_run")(self.handle, *args)
        return getattr(self.lib, "aigpu_weight_" + action + "_host")(*args)

    def info(self):
        result = Info()
        ok(self.lib, self.call("cache", result))
        return result

    def retain(self, image):
        token = U64()
        ok(self.lib, self.call("load", image, len(image), token))
        case.assertNotEqual(token.value, 0)
        return token.value

    def close(self):
        if self.handle:
            ok(self.lib, self.lib.aigpu_flash_close(self.handle))
            self.handle = Handle()


def exercise(cache, shape, image, decoded):
    lib = cache.lib
    before = cache.info()
    token = cache.retain(image)
    case.assertEqual(cache.info().bytes, before.bytes + len(image))
    image[0] = 0
    bad_key = U64(321)
    case.assertNotEqual(cache.call("load", image, len(image), bad_key), 0)
    case.assertEqual(bad_key.value, 321)
    c.memset(image, 0, len(image))
    if cache.handle:
        case.assertNotEqual(lib.aigpu_weight_release_host(token), 0)
    calls = 0
    rng = random.Random(shape.cols)
    for i in range(2 if cache.handle else 16):
        optional = 14 if not i else 2*rng.randrange(8)
        gradients = 15 if not i else rng.randrange(16) & (optional | 1)
        controls = ENABLED | PRECAST if not i else rng.randrange(4)
        job = Job(shape, 3, optional, gradients, controls, (shape.encoding + 2 + i) % 7,
                  (1+i % 3) if controls & PRECAST else 0, (1+i) % 4,
                  shape.groups if not i else 1, -.35, .5 if optional & 8 else 0.)
        inputs = buffers(job, 818+i)
        check(lib, cache.handle, token, job, decoded, inputs)
        calls += 1
        if not i:
            inputs["enabled"][0] = 4
            check(lib, cache.handle, token, job, decoded, inputs, reject=True)
            inputs["enabled"][0] = 1
            wrong = Job.from_buffer_copy(job)
            wrong.weight.encoding = SIGNED if shape.encoding else AFFINE
            check(lib, cache.handle, token, wrong, decoded, inputs, reject=True)
    info = cache.info()
    case.assertEqual(info.calls, before.calls + calls)
    case.assertEqual(info.avoided, before.avoided + len(image) * (calls-1))
    case.assertEqual(info.images, before.images + 1)
    ok(lib, cache.call("release", token))
    case.assertNotEqual(cache.call("release", token), 0)
    check(lib, cache.handle, token, job, decoded, inputs, reject=True)
    case.assertEqual(cache.info().bytes, before.bytes)


def concurrent(cache):
    shape = Shape(3, 6, 3, 4, AFFINE, 1, ORDER)
    image, weight = packed(cache.lib, shape)
    job = Job(shape, 3, 2, 3, ENABLED, 1, 0, 0, 2, 1., 0.)
    source = buffers(job, 3)

    def worker(i):
        token = cache.retain(image)
        output = check(cache.lib, None, token, job, weight, source, workers=i+1)
        ok(cache.lib, cache.call("release", token))
        return token, output

    with ThreadPoolExecutor(max_workers=5) as pool:
        runs = list(pool.map(worker, range(30)))
    case.assertEqual(len(set(key for key, _ in runs)), len(runs))
    case.assertTrue(all(result == runs[0][1] for _, result in runs))


def run(path, module=None):
    lib = load(path)
    cache = Cache(lib, module)
    try:
        case.assertEqual(cache.info().images, 0)
        if not module:
            for bits in (2, 3, 4, 8):
                for flags in (0, ORDER):
                    for legacy in (0, 1):
                        shape = Shape(23, 39, 10, bits, AFFINE, 0, flags)
                        imported(lib, shape, legacy)
            concurrent(cache)
        for mode in (SIGNED, NF4, FP4):
            shape = Shape(2, 5, 3, 7 if mode == SIGNED else 4, mode, 1, ORDER)
            exercise(cache, shape, *packed(lib, shape))
        shape = Shape(2, 7, 4, 3, AFFINE, 0, ORDER)
        exercise(cache, shape, *imported(lib, shape, 1))
        image, _ = packed(lib, shape)
        last = cache.retain(image)
        second = cache.retain(image)
        case.assertNotEqual(last, second)
        case.assertEqual(cache.info().images, 2)
        ok(lib, cache.call("release", second))
        if not module:
            ok(lib, cache.call("release", last))
    finally:
        cache.close()
    if module:
        reopened = Cache(lib, module)
        try:
            info = reopened.info()
            case.assertEqual((info.images, info.bytes, info.calls, info.avoided), (0, 0, 0, 0))
            case.assertNotEqual(reopened.call("release", last), 0)
        finally:
            reopened.close()
    print("Frozen packing, GPTQ, split mixed precision, derivatives and cache passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
