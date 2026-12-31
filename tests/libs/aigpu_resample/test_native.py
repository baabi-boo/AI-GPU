# SPDX-License-Identifier: Apache-2.0
"""Independent dense sampling matrices and finite parameter differences."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import F32, Indexed, U32, case
from reference_sequence import close
from reference_spatial import uniform

HANN, KAISER, BLACKMAN = range(3)
ZERO, REFLECT, BORDER, CIRCULAR = range(4)
RAW, NORMAL, VALID = range(3)
LENGTHS, DELAYS, TABLE, DX, DD, DR, DB = (1 << i for i in range(7))
NAMES = ("input", "delays", "upstream", "lengths", "result", "d_input", "d_delays",
         "d_rolloff", "d_beta")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "channels", "samples", "source_rate", "target_rate", "lobes",
        "window", "padding", "normalization", "flags",
    )] + [("rolloff", F32), ("beta", F32), ("first", c.c_uint64),
          ("count", c.c_uint64), ("reserved", U32*2)]

    def length(self, n):
        return (n*self.target_rate+self.source_rate-1)//self.source_rate

    def selected(self):
        return self.count or self.length(self.samples)

    def outputs(self):
        channels = self.batches*self.channels
        result = {"result": channels*self.selected()}
        for bit, name, size in ((DX, "d_input", channels*self.samples), (DD, "d_delays", self.batches),
                                (DR, "d_rolloff", 1), (DB, "d_beta", 1)):
            if self.flags & bit:
                result[name] = size
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "up", "down", "radius", "taps", "phases", "total_samples", "selected_samples",
        "input_elements", "result_elements", "upstream_elements", "coefficient_bytes",
        "transpose_bytes", "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def i0(beta):
    # Midpoint quadrature of the defining integral.
    return math.fsum(math.exp(beta*math.cos(math.pi*(i+.5)/40)) for i in range(40))/40


def coefficient(s, x, beta):
    if abs(x) >= s.lobes:
        return 0.
    amplitude = math.sin(math.pi*x)/(math.pi*x) if x else 1.
    q = x/s.lobes
    if s.window == KAISER:
        taper = i0(beta*math.sqrt(1-q*q))/i0(beta)
    elif s.window == HANN:
        taper = .5 + .5*math.cos(math.pi*q)
    else:
        taper = .42 + .5*math.cos(math.pi*q) + .08*math.cos(2*math.pi*q)
    return amplitude*taper


def project(index, length, mode):
    if 0 <= index < length:
        return index
    if mode == ZERO:
        return None
    if length == 1 or mode == BORDER:
        return min(length-1, max(index, 0))
    if mode == CIRCULAR:
        return index % length
    while index < 0 or index >= length:
        index = -index if index < 0 else 2*length-2-index
    return index


def matrix(s, n, delay, rolloff, beta):
    table = []
    band = rolloff*min(1., s.target_rate/s.source_rate)
    for dst in range(s.first, s.first+s.selected()):
        row = [0.]*s.samples
        if dst < s.length(n):
            center = dst*s.source_rate/s.target_rate+delay
            mass = []
            for j in range(math.floor(center-s.lobes/band), math.ceil(center+s.lobes/band)+1):
                i = project(j, n, s.padding)
                weight = band*coefficient(s, (j-center)*band, beta)
                if i is not None:
                    row[i] += weight
                if i is not None or s.normalization != VALID:
                    mass.append(weight)
            if s.normalization != RAW:
                row = [x/math.fsum(mass) for x in row]
        table.append(row)
    return table


def reference(s, args):
    output = {key: [0.]*n for key, n in s.outputs().items()}
    source = args["input"]
    dy = args.get("upstream")
    for b in range(s.batches):
        n = args.get("lengths", [s.samples]*s.batches)[b]
        params = [args.get("delays", [0.]*s.batches)[b], s.rolloff, s.beta]

        def evaluate(values, publish):
            objective = []
            table = matrix(s, n, *values)
            for channel in range(b*s.channels, (b+1)*s.channels):
                for t, row in enumerate(table):
                    pos = channel*s.selected()+t
                    start = channel*s.samples
                    value = math.fsum(x*w for x, w in zip(source[start:start+s.samples], row))
                    if publish:
                        output["result"][pos] = value
                        if "d_input" in output:
                            for i, weight in enumerate(row):
                                output["d_input"][start+i] += dy[pos]*weight
                    if dy:
                        objective.append(dy[pos]*value)
            return math.fsum(objective)

        evaluate(params, True)
        for i, name in enumerate(("d_delays", "d_rolloff", "d_beta")):
            if name in output:
                eps = 1e-6
                plus, minus = params.copy(), params.copy()
                plus[i] += eps
                minus[i] -= eps
                derivative = (evaluate(plus, False)-evaluate(minus, False))/(2*eps)
                output[name][b if i == 0 else 0] += derivative
    return output


def check(api, s, args):
    info = api.plan(s)
    g = math.gcd(s.source_rate, s.target_rate)
    case.assertEqual((info.up, info.down), (s.target_rate//g, s.source_rate//g))
    case.assertEqual(info.total_samples, s.length(s.samples))
    case.assertEqual(info.selected_samples, s.selected())
    case.assertEqual(info.input_elements, len(args["input"]))
    case.assertEqual(info.result_elements, s.outputs()["result"])
    case.assertEqual(info.workspace_bytes, info.coefficient_bytes
                     + info.transpose_bytes + info.partial_bytes)
    actual = api.evaluate(s, args, s.outputs())
    expected = reference(s, args)
    for key in actual:
        close(actual[key], expected[key], key)
    return actual


def directed(api):
    s = Shape(1, 1, 4, 3, 2, 2, KAISER, REFLECT, NORMAL, 127, .875, 5., 0, 0)
    args = dict(input=[1., .75, -.5, .125], lengths=[4], delays=[.125], upstream=[.5, -.5, 1.])
    check(api, s, args)
    args["delays"] = [-1.]
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 2, 3, 2, 3, 3, HANN, ZERO, VALID, DX, .9375, 0., 1, 3)
    check(api, s, dict(input=[1., 2., 3., -4., 0., 2.], upstream=[.5, -.5, .25, 1., 0., 1.]))


def samples(api):
    gen = random.Random(647)
    for i in range(96):
        flags = gen.randrange(128)
        kind = i%3
        if not flags & DELAYS:
            flags &= ~DD
        if kind != KAISER:
            flags &= ~DB
        normalization = gen.randrange(3)
        pad = ZERO if normalization == VALID else gen.randrange(4)
        s = Shape(2, 2, gen.randint(2, 8), gen.randint(2, 7), gen.randint(2, 8),
                  gen.randint(2, 5), kind, pad, normalization, flags,
                  .8813, gen.uniform(.1, 16) if kind == KAISER else 0., 0, 0)
        if i%2:
            total = s.selected()
            s.first = gen.randrange(total)
            s.count = gen.randint(1, total-s.first)
        args = dict(input=uniform(gen, 4*s.samples))
        if flags & LENGTHS:
            args["lengths"] = [s.samples, gen.randrange(s.samples)]
        if flags & DELAYS:
            args["delays"] = [.1875, -.0625]
        if flags & (DX | DD | DR | DB):
            args["upstream"] = uniform(gen, 4*s.selected())
        expected = check(api, s, args)
        s.flags ^= TABLE
        case.assertEqual(expected, api.evaluate(s, args, s.outputs(), workers=1))


def crops(api):
    gen = random.Random(211)
    for source, target in ((48000, 16000), (44100, 16000), (22050, 44100)):
        s = Shape(1, 1, 1000, source, target, 8, BLACKMAN, CIRCULAR, NORMAL,
                  TABLE | DX, .9575, 0., 0, 0)
        args = dict(input=uniform(gen, s.samples), upstream=uniform(gen, s.selected()))
        whole = api.evaluate(s, args, s.outputs())
        merged = [0.]*s.samples
        total = s.selected()
        for start in range(0, total, 73):
            s.first = start
            s.count = min(73, total-start)
            stop = start+s.count
            part = api.evaluate(s, {**args, "upstream": args["upstream"][start:stop]}, s.outputs())
            case.assertEqual(part["result"], whole["result"][start:stop])
            merged = [x+y for x, y in zip(merged, part["d_input"])]
        close(merged, whole["d_input"], "crop accumulation")


def main(path, module=None):
    with Indexed(path, "aigpu_resample", Shape, Sizes, NAMES, ("lengths",), module) as api:
        directed(api)
        if module is None:
            samples(api)
            crops(api)
    print("Resampling, crops, delay, cutoff and Kaiser gradients and rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
