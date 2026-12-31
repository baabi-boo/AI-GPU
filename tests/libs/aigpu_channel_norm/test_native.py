# SPDX-License-Identifier: Apache-2.0
"""Image normalization and derivative oracles in direct coordinates."""

import ctypes as c
from math import erf, exp, fsum, pi, prod, sqrt, tanh
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Handle, U32, case, close
from reference_spatial import Planes, offset, uniform

X, GAIN, BIAS, RESIDUAL, MEAN, VARIANCE = range(6)
BATCH, INSTANCE, GROUP, FROZEN = range(4)
LAST, ENABLED, SAVE, RMS = 1, 2, 4, 8
STATE = (1 << MEAN) | (1 << VARIANCE)


class Shape(c.Structure):
    _fields_ = [("rank", U32), ("input", U32 * 3)] + [(key, U32) for key in (
        "batches", "channels", "optional", "gradients", "controls",
        "mode", "groups", "activation", "partitions",
    )] + [("epsilon", F32), ("momentum", F32)]

    @property
    def spatial(self):
        return self.input[:self.rank]

    @property
    def records(self):
        if self.mode == GROUP:
            return self.batches*self.groups
        return self.channels*(self.batches if self.mode == INSTANCE else 1)

    @property
    def length(self):
        return self.batches*self.channels*prod(self.spatial)

    @property
    def update(self):
        return self.mode != FROZEN and (self.optional & STATE)


class Sizes(c.Structure):
    final_elements = 0
    _fields_ = [("elements", c.c_uint64 * 6)] + [(key, c.c_uint64) for key in (
        "result_elements", "records", "reduction_elements", "saved_elements", "updated_elements",
        "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Buffers(c.Structure):
    _fields_ = [("inputs", Handle * 6)] + [(name, Handle) for name in (
        "upstream", "enabled", "result", "saved_mean", "saved_inverse", "updated_mean", "updated_variance",
    )] + [("derivatives", Handle * 6)]


class Channel(Planes):
    def __init__(self, path, module=None):
        super().__init__(path, "aigpu_channel", Shape, 6, Sizes, module)
        self.buffers = Buffers
        jobs = [c.POINTER(Shape), c.POINTER(Buffers)]
        self.host.argtypes = [*jobs, U32]
        self.device.argtypes = [Handle, *jobs]


def activation(x, kind):
    if kind == 0:
        return x, 1
    if kind == 1:
        return max(0, x), int(x > 0)
    if kind == 2:
        p = 1/(1 + exp(-x))
        return p*x, p + x*p*(1-p)
    if kind == 3:
        p = .5*(1 + erf(x / sqrt(2)))
        return p*x, p + x*exp(-x*x/2)/sqrt(2*pi)
    scale = sqrt(2/pi)
    t = tanh(scale*(x + .044715*x**3))
    return x*(1+t)/2, (1+t + x*scale*(1+3*.044715*x*x)*(1-t*t))/2


def buckets(shape, inputs):
    entries = [[] for _ in range(shape.records)]
    sites = prod(shape.spatial)
    for b in range(shape.batches):
        for c in range(shape.channels):
            if shape.mode == GROUP:
                key = b*shape.groups + c*shape.groups//shape.channels
            elif shape.mode == INSTANCE:
                key = b*shape.channels + c
            else:
                key = c
            for j in range(sites):
                if "enabled" in inputs and not inputs["enabled"][b*sites+j]:
                    continue
                index = offset(b, c, j, shape.channels, shape.spatial, shape.controls & LAST)
                entries[key].append((index, c))
    return entries


def reference(shape, inputs):
    expected = {"result": [0.0]*shape.length}
    for i in range(6):
        if shape.gradients & (1 << i):
            expected[i] = [0.0]*len(inputs[i])
    if shape.controls & SAVE:
        expected.update(saved_mean=[0.0]*shape.records, saved_inverse=[0.0]*shape.records)
    running = [[] for _ in range(shape.channels)]
    for key, cells in enumerate(buckets(shape, inputs)):
        count = len(cells)
        if not count:
            continue
        x = [inputs[X][i] for i, _ in cells]
        if shape.mode == FROZEN:
            mean, variance = inputs[MEAN][key], inputs[VARIANCE][key]
        else:
            mean = 0 if shape.controls & RMS else fsum(x)/count
            variance = fsum((v-mean)**2 for v in x)/count
            if shape.update:
                running[key % shape.channels].append((mean, variance*count/(count-1)))
        inv = 1/sqrt(variance + shape.epsilon)
        if shape.controls & SAVE:
            expected["saved_mean"][key] = mean
            expected["saved_inverse"][key] = inv
        normalized = [(v-mean)*inv for v in x]
        weighted = []
        for z, (i, c) in zip(normalized, cells):
            gain = inputs[GAIN][c] if GAIN in inputs else 1
            bias = inputs[BIAS][c] if BIAS in inputs else 0
            residual = inputs[RESIDUAL][i] if RESIDUAL in inputs else 0
            y, derivative = activation(gain*z + bias + residual, shape.activation)
            expected["result"][i] = y
            dy = inputs["upstream"][i]*derivative if shape.gradients else 0
            weighted.append(dy*gain)
            if RESIDUAL in expected:
                expected[RESIDUAL][i] = dy
            if GAIN in expected:
                expected[GAIN][c] += dy*z
            if BIAS in expected:
                expected[BIAS][c] += dy
            if MEAN in expected:
                expected[MEAN][c] -= dy*gain*inv
            if VARIANCE in expected:
                expected[VARIANCE][c] -= .5*dy*gain*z*inv**2
        if X in expected:
            p = fsum(weighted)/count if not shape.controls & RMS else 0
            q = fsum(v*z for v, z in zip(weighted, normalized))/count
            for (i, _), v, z in zip(cells, weighted, normalized):
                expected[X][i] = v*inv if shape.mode == FROZEN else (v-p-q*z)*inv
    if shape.update:
        for field, index in (("updated_mean", MEAN), ("updated_variance", VARIANCE)):
            expected[field] = inputs[index].copy()
            for c, pairs in enumerate(running):
                if pairs:
                    value = fsum(pair[index-MEAN] for pair in pairs)/len(pairs)
                    expected[field][c] += shape.momentum*(value - expected[field][c])
    return expected

def sources(random, shape):
    result = {X: uniform(random, shape.length)}
    for i in range(1, 6):
        if shape.optional & (1 << i):
            values = uniform(random, shape.length if i == RESIDUAL else shape.channels)
            result[i] = [F32(abs(v) + .2).value for v in values] if i == VARIANCE else values
    if shape.gradients:
        result["upstream"] = uniform(random, shape.length)
    if shape.controls & ENABLED:
        sites = prod(shape.spatial)
        masks = [[random.randrange(2) for _ in range(sites)] for _ in range(shape.batches)]
        if shape.update:
            for mask in masks:
                if sum(mask) == 1:
                    mask[mask.index(1)] = 0
        result["enabled"] = sum(masks, [])
    return result


def check(api, shape, inputs, workers=7):
    info = api.plan(shape)
    case.assertEqual(info.records, shape.records)
    case.assertEqual(info.reduction_elements, shape.length//shape.records)
    case.assertEqual(info.saved_elements, shape.records if shape.controls & SAVE else 0)
    case.assertEqual(info.updated_elements, shape.channels if shape.update else 0)
    words = 7 if shape.gradients & 1 else 5
    case.assertEqual(info.partial_bytes, words*8*shape.partitions*shape.records)
    expected = reference(shape, inputs)
    results = {key: len(values) for key, values in expected.items() if isinstance(key, str)}
    outputs = api.evaluate(shape, inputs, results, workers)
    case.assertEqual(expected.keys(), outputs.keys())
    for key, values in expected.items():
        close(outputs[key], values, (shape.mode, shape.activation, shape.partitions, key))
    return outputs


def directed(api, gen):
    shape = Shape(1, (U32*3)(4), 2, 2, 62, 15, LAST | ENABLED | SAVE,
                  BATCH, 0, 2, 3, 1e-5, .1)
    args = sources(gen, shape)
    args["enabled"] = [1, 0, 1, 0, 0, 1, 1, 1]
    check(api, shape, args)
    shape.mode = INSTANCE
    check(api, shape, args)
    shape.mode = FROZEN
    shape.momentum = 0
    shape.partitions = 0
    shape.gradients = 63
    shape.activation = 3
    check(api, shape, args)

    shape.mode = GROUP
    shape.groups = 1
    shape.optional = 6
    shape.gradients = 7
    shape.controls = RMS | ENABLED
    shape.partitions = 2
    shape.activation = 0
    args = sources(gen, shape)
    args["enabled"] = [1, 0, 0, 1, 0, 0, 0, 0]
    check(api, shape, args)
    args["enabled"][3] = 2
    api.evaluate(shape, args, {"result": shape.length}, reject=True)


def running(api, gen):
    shape = Shape(2, (U32*3)(2, 3), 3, 4, 62, 15, ENABLED | SAVE,
                  INSTANCE, 0, 4, 4, 1e-3, .3)
    args = sources(gen, shape)
    args["enabled"] = [1]*6 + [1, 0, 1, 0, 0, 0] + [0]*6
    check(api, shape, args)
    args["enabled"] = [0]*18
    outputs = check(api, shape, args)
    case.assertEqual(outputs["updated_mean"], args[MEAN])
    case.assertEqual(outputs["updated_variance"], args[VARIANCE])
    results = {key: len(values) for key, values in outputs.items() if isinstance(key, str)}
    args["enabled"][0] = 1
    api.evaluate(shape, args, results, reject=True)
    args["enabled"][0] = 0
    args[VARIANCE][0] = -1
    api.evaluate(shape, args, results, reject=True)
    args[VARIANCE][0] = 1
    args[X][-1] = float("nan")
    api.evaluate(shape, args, results, reject=True)


def combinations(api, gen):
    for i in range(132):
        mode = i % 4
        rank = (i//4) % 4
        channels = gen.choice((1, 3, 6, 8))
        batches = gen.randint(2, 4)
        groups = gen.choice([n for n in range(1, channels+1) if not channels % n]) if mode == GROUP else 0
        optional = gen.randrange(8) << 1
        update = mode in (BATCH, INSTANCE) and gen.randrange(2) and (rank or mode == BATCH)
        if update or mode == FROZEN:
            optional |= STATE
        gradients = gen.randrange(64) & (optional | 1)
        if mode != FROZEN:
            gradients &= ~STATE
        spatial = [gen.randrange(2, 5) for _ in range(rank)]
        controls = gen.randrange(8)
        if mode == GROUP and gen.randrange(2):
            controls |= RMS
        shape = Shape(rank, (U32*3)(*spatial), batches, channels, optional,
                      gradients, controls, mode, groups, i % 5, 0, .004, .25 if update else 0)
        if mode != FROZEN:
            shape.partitions = gen.randint(1, min(32, shape.length//shape.records))
        args = sources(gen, shape)
        first = check(api, shape, args)
        if mode != FROZEN:
            shape.partitions = 1
            second = check(api, shape, args, 1)
            for key in first:
                close(first[key], second[key], ("partition", key))


def main():
    gen = random.Random(80163)
    with Channel(*sys.argv[1:]) as api:
        directed(api, gen)
        if not api.image:
            running(api, gen)
            combinations(api, gen)
        print("Batch, instance, group, frozen derivatives and rollback passed",
              "RV64" if api.image else "host")


if __name__ == "__main__":
    main()
