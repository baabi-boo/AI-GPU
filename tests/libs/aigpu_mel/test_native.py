# SPDX-License-Identifier: Apache-2.0
"""Dense filter matrices and explicit time Jacobians for Mel and MFCC tests."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import Indexed, F32, U32, case
from reference_sequence import close
from reference_spatial import uniform

HTK, SLANEY, HZ, CUSTOM = range(4)
IDENTITY, LOG, LOG10, DB, LOG1P = range(5)
COMPLEX, AREA, LENGTHS, ORTHO, NONEMPTY, BANK, DX, DW = (1 << i for i in range(8))
NAMES = ("input", "filter", "upstream", "lengths", "result", "d_input", "d_filter", "bank")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "frames", "fft", "bands", "cepstra", "order", "radius",
        "mode", "compression", "flags",
    )] + [(name, F32) for name in (
        "sample_rate", "low", "high", "power", "minimum", "top", "gain", "bias", "lifter",
    )] + [("reserved", U32)]

    def bins(self):
        return self.fft//2+1

    def channels(self):
        return self.cepstra or self.bands

    def inputs(self):
        return self.batches*self.frames*self.bins()*(2 if self.flags & COMPLEX else 1)

    def outputs(self):
        result = {"result": self.batches*self.frames*(1+self.order)*self.channels()}
        if self.flags & DX:
            result["d_input"] = self.inputs()
        if self.flags & DW:
            result["d_filter"] = self.bands*self.bins()
        if self.flags & BANK:
            result["bank"] = self.bands*self.bins()
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "bins", "channels", "input_elements", "filter_elements", "result_elements",
        "upstream_elements", "bank_elements", "table_bytes", "energy_bytes", "feature_bytes",
        "adjoint_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def filters(s, args):
    k = s.bins()
    if s.mode == CUSTOM:
        return [args["filter"][i:i+k] for i in range(0, k*s.bands, k)]

    def encode(hz):
        if s.mode == HTK:
            return 2595*math.log10(1+hz/700)
        if s.mode == SLANEY:
            return hz*.015 if hz <= 1000 else 15+27*math.log(hz/1000, 6.4)
        return hz

    def decode(mel):
        if s.mode == HTK:
            return 700*(10**(mel/2595)-1)
        if s.mode == SLANEY:
            return mel/.015 if mel <= 15 else 1000*6.4**((mel-15)/27)
        return mel

    left, right = encode(s.low), encode(s.high)
    grid = [decode(left+i*(right-left)/(s.bands+1)) for i in range(s.bands+2)]
    grid[0], grid[-1] = s.low, s.high
    rows = []
    for band in range(s.bands):
        a, b, d = grid[band:band+3]
        area = 2/(d-a) if s.flags & AREA else 1.
        rows.append([area*max(0., min((x-a)/(b-a), (d-x)/(d-b)))
                     for x in (s.sample_rate*j/s.fft for j in range(k))])
    return rows


def projection(s):
    rows = []
    for i in range(s.channels()):
        if not s.cepstra:
            rows.append([float(j == i) for j in range(s.bands)])
            continue
        factor = 2.
        if s.flags & ORTHO:
            factor = math.sqrt((2 if i else 1)/s.bands)
        if s.lifter:
            factor *= 1+s.lifter/2*math.sin(math.pi*(i+1)/s.lifter)
        rows.append([factor*math.cos(math.pi*(j+.5)*i/s.bands) for j in range(s.bands)])
    return rows


def jacobian(s, frames):
    base = [[float(a == b) for b in range(frames)] for a in range(frames)]
    if s.order == 0:
        return [base]
    slope = [[0.]*frames for _ in range(frames)]
    divisor = sum(i*i for i in range(-s.radius, s.radius+1))
    for i in range(frames):
        for distance in range(-s.radius, s.radius+1):
            slope[i][min(max(i+distance, 0), frames-1)] += distance/divisor
    if s.order == 1:
        return [base, slope]
    second = [[math.fsum(x*y for x, y in zip(row, column)) for column in zip(*slope)]
              for row in slope]
    return [base, slope, second]


def power(row, exponent):
    norm = math.hypot(*row)
    if not norm:
        return 0., [float(len(row) == 1 and exponent == 1)]*len(row)
    return norm**exponent, [exponent*norm**(exponent-2)*v for v in row]


def compress(s, x):
    if s.compression == IDENTITY:
        return x, 1.
    if s.compression == LOG1P:
        return math.log1p(x), 1/(1+x)
    base = max(s.minimum, x)
    if s.compression == LOG:
        return math.log(base), 1/base if x > s.minimum else 0.
    factor = 20/s.power if s.compression == DB else 1.
    return factor*math.log10(base), factor/(math.log(10)*base) if x > s.minimum else 0.


def reference(s, args):
    out = {key: [0.]*n for key, n in s.outputs().items()}
    matrix = filters(s, args)
    dct = projection(s)
    if "bank" in out:
        out["bank"] = sum(matrix, [])
    width = 2 if s.flags & COMPLEX else 1
    for b in range(s.batches):
        length = args.get("lengths", [s.frames]*s.batches)[b]
        if not length:
            continue
        time = jacobian(s, length)
        first = b*s.frames*s.bins()*width
        columns = []
        values = []
        for t in range(length):
            start = first+t*s.bins()*width
            frame = [power(args["input"][i:i+width], s.power)
                     for i in range(start, start+s.bins()*width, width)]
            columns.append(frame)
            values.append([compress(s, math.fsum(w*x for w, (x, _) in zip(row, frame)))
                           for row in matrix])
        high = max(z for row in values for z, _ in row)
        limit = high-s.top if s.top else -math.inf
        winners = sum(z == high for row in values for z, _ in row)
        dvalues = [[0.]*s.bands for _ in range(length)]
        for t in range(length):
            for level, jac in enumerate(time):
                for channel, basis in enumerate(dct):
                    dest = ((b*s.frames+t)*(s.order+1)+level)*s.channels()+channel
                    gradient = args["upstream"][dest] if "upstream" in args else 0.
                    for j, wt in enumerate(jac[t]):
                        for m, freq in enumerate(basis):
                            weight = wt*freq
                            x = max(limit, values[j][m][0])
                            out["result"][dest] += weight*(s.gain*x+s.bias)
                            dvalues[j][m] += gradient*weight*s.gain
        extra = math.fsum(dvalues[t][m] for t in range(length) for m in range(s.bands)
                          if values[t][m][0] < limit)
        for t in range(length):
            for m, (x, slope) in enumerate(values[t]):
                if x < limit:
                    continue
                g = slope*(dvalues[t][m] + (extra/winners if x == high else 0.))
                for j, (squared, derivatives) in enumerate(columns[t]):
                    if "d_filter" in out:
                        out["d_filter"][m*s.bins()+j] += g*squared
                    if "d_input" in out:
                        for a, derivative in enumerate(derivatives):
                            at = first+(t*s.bins()+j)*width+a
                            out["d_input"][at] += g*matrix[m][j]*derivative
    return out


def check(api, s, args):
    info = api.plan(s)
    case.assertEqual(info.bins, s.bins())
    case.assertEqual(info.channels, s.channels())
    case.assertEqual(info.input_elements, s.inputs())
    case.assertEqual(info.filter_elements, len(args.get("filter", ())))
    case.assertEqual(info.result_elements, s.outputs()["result"])
    case.assertEqual(info.workspace_bytes, info.table_bytes + info.energy_bytes
                     + info.feature_bytes + info.adjoint_bytes)
    result = api.evaluate(s, args, s.outputs())
    expected = reference(s, args)
    for key, values in result.items():
        close(values, expected[key], key)
    return result


def directed(api):
    gen = random.Random(917)
    s = Shape(1, 3, 4, 2, 2, 2, 1, CUSTOM, DB, COMPLEX | BANK | DX | DW | LENGTHS | ORTHO,
              0, 0, 0, 2., .0001, 2., .25, 1., 4., 0)
    args = dict(input=uniform(gen, s.inputs()), filter=[1., 0., .5, 0., 1., 1.],
                lengths=[3], upstream=uniform(gen, s.outputs()["result"]))
    check(api, s, args)
    args["filter"][1] = -1.
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 1, 9, 3, 0, 0, 0, SLANEY, LOG10, AREA | DX | BANK,
              8000, 0, 4000, 1., 1e-9, 8., .25, 1., 0, 0)
    check(api, s, dict(input=[.5, 1., .125, 1.5, .75], upstream=[1., 0., -.5]))


def combinations(api):
    rng = random.Random(8073)
    for i in range(144):
        kind = i%4
        mode = i%5
        bands = rng.randint(1, 6)
        cepstra = rng.randint(0, bands)
        order = i%3
        flags = rng.randrange(256) & ~NONEMPTY
        if not cepstra:
            flags &= ~ORTHO
        if kind == CUSTOM:
            flags &= ~AREA
        else:
            flags &= ~DW
        s = Shape(3, 4, rng.randint(2, 27), bands, cepstra, order, rng.randint(1, 6) if order else 0,
                  kind, mode, flags, 0, 0, 0, rng.choice((1., 1.375, 2., 4.)),
                  .0001 if mode in (LOG, LOG10, DB) else 0., rng.choice((.25, 0., 4.)) if mode else 0.,
                  .75, -.25, 13 if cepstra and i%2 else 0., 0)
        if kind != CUSTOM:
            s.low, s.high, s.sample_rate = 30., 7700., 16000.
        args = dict(input=uniform(rng, s.inputs()))
        if not flags & COMPLEX:
            args["input"] = list(map(abs, args["input"]))
        if flags & LENGTHS:
            args["lengths"] = [4, rng.randint(0, 4), rng.randint(0, 1)]
        if kind == CUSTOM:
            args["filter"] = list(map(abs, uniform(rng, bands*s.bins())))
        if flags & (DX | DW):
            args["upstream"] = uniform(rng, s.outputs()["result"])
        result = check(api, s, args)
        case.assertEqual(result, api.evaluate(s, args, s.outputs(), workers=1))
        if flags & LENGTHS:
            args["lengths"][-1] = 5
            api.evaluate(s, args, s.outputs(), reject=True)


def main(path, module=None):
    with Indexed(path, "aigpu_mel", Shape, Sizes, NAMES, ("lengths",), module) as api:
        directed(api)
        if module is None:
            combinations(api)
    print("Mel, MFCC, dynamic range, deltas, input/filter derivatives and rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
