# SPDX-License-Identifier: Apache-2.0
"""Direct real-valued sine/cosine matrices for transform and transpose checks."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import F32, Indexed, U32, case
from reference_sequence import close
from reference_spatial import uniform

RECT, HANN, HAMMING, BLACKMAN, HARRIS, BARTLETT, CUSTOM = range(7)
ZERO, REFLECT, BORDER, CIRCULAR = range(4)
CENTER, PAD_END, ONE, UNITARY, SYMMETRIC, INVERSE, LENGTHS, GAPS, DX, DW, ENERGY = (
    1 << i for i in range(11))
NAMES = ("input", "coefficients", "upstream", "lengths", "output", "d_input", "d_window", "envelope")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "samples", "fft", "hop", "window", "mode", "padding", "flags",
    )] + [("preemphasis", F32), ("minimum", F32), ("reserved", U32 * 2)]

    def border(self):
        return self.fft//2 if self.flags & CENTER else 0

    def frames(self, length):
        if not length:
            return 0
        span = length + 2*self.border() - self.fft
        if self.flags & PAD_END:
            return 1 + math.ceil(max(0, span)/self.hop)
        return max(0, 1 + span//self.hop)

    def bins(self):
        return self.fft//2 + 1 if self.flags & ONE else self.fft

    def volumes(self):
        x = self.batches*self.samples
        y = self.batches*self.frames(self.samples)*self.bins()*2
        return (y, x) if self.flags & INVERSE else (x, y)

    def outputs(self):
        x, y = self.volumes()
        result = {"output": y}
        if self.flags & DX:
            result["d_input"] = x
        if self.flags & DW:
            result["d_window"] = self.window
        if self.flags & ENERGY:
            result["envelope"] = self.batches*self.samples
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "frames", "bins", "transform_size", "signal_elements", "spectrum_elements",
        "input_elements", "output_elements", "upstream_elements", "table_bytes", "transform_bytes",
        "overlap_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def window(s, args):
    if s.mode == CUSTOM:
        return args["coefficients"]
    if s.window == 1:
        return [1.]
    period = s.window - int(bool(s.flags & SYMMETRIC))
    result = []
    for i in range(s.window):
        x = math.tau*i/period
        a, b, d = math.cos(x), math.cos(2*x), math.cos(3*x)
        options = (1., .5*(1-a), .54-.46*a, .42-.5*a+.08*b,
                   .35875-.48829*a+.14128*b-.01168*d, 1-abs(2*i/period-1))
        result.append(options[s.mode])
    return result


def extend(position, n, padding):
    if 0 <= position < n:
        return position
    if padding == ZERO:
        return None
    if padding == BORDER or n == 1:
        return min(n-1, max(0, position))
    if padding == CIRCULAR:
        return position % n
    while not 0 <= position < n:
        position = -position if position < 0 else 2*n-2-position
    return position


def matrix(s):
    basis = []
    inverse = s.flags & INVERSE
    factor = 1/math.sqrt(s.fft) if s.flags & UNITARY else (1/s.fft if inverse else 1.)
    for k in range(s.bins()):
        mult = factor
        if inverse and s.flags & ONE and k and 2*k != s.fft:
            mult *= 2
        pos = (s.fft-s.window)//2
        phase = [-math.tau*k*j/s.fft for j in range(pos, pos+s.window)]
        basis.append([mult*math.cos(x) for x in phase])
        basis.append([mult*math.sin(x) for x in phase])
    return basis


def reference(s, args):
    out = {name: [0.]*n for name, n in s.outputs().items()}
    w = window(s, args)
    basis = matrix(s)
    dy = args.get("upstream", [0.]*s.volumes()[1])
    dw = [0.]*s.window
    for b in range(s.batches):
        length = args["lengths"][b] if "lengths" in args else s.samples
        frames = s.frames(length)
        sample = b*s.samples
        time = b*s.frames(s.samples)
        offsets = [f*s.hop-s.border()+(s.fft-s.window)//2 for f in range(frames)]
        den = [math.fsum(w[i-start]**2 for start in offsets if 0 <= i-start < s.window)
               for i in range(length)]
        if "envelope" in out:
            out["envelope"][sample:sample+length] = den
        if not s.flags & INVERSE:
            signal = args["input"][sample:sample+length]
            x = [v-s.preemphasis*(signal[i-1] if i else 0.) for i, v in enumerate(signal)]
            dx = [0.]*length
            for f, start in enumerate(offsets):
                indices = [extend(start+i, length, s.padding) for i in range(s.window)]
                for k, row in enumerate(basis):
                    dst = (time+f)*len(basis)+k
                    for i, j in enumerate(indices):
                        if j is not None:
                            out["output"][dst] += row[i]*w[i]*x[j]
                            dx[j] += dy[dst]*w[i]*row[i]
                            dw[i] += dy[dst]*x[j]*row[i]
            if "d_input" in out:
                for j in range(length):
                    g = dx[j] - (s.preemphasis*dx[j+1] if j+1 < length else 0.)
                    out["d_input"][sample+j] = g
            continue
        patches = []
        num = [0.]*length
        for f, start in enumerate(offsets):
            first = (time+f)*len(basis)
            patch = [math.fsum(row[i]*args["input"][first+k] for k, row in enumerate(basis))
                     for i in range(s.window)]
            patches.append(patch)
            for i, v in enumerate(patch):
                if 0 <= start+i < length:
                    num[start+i] += w[i]*v
        x = [0.]*length
        for j, energy in enumerate(den):
            if energy > s.minimum:
                x[j] = num[j]/energy + (s.preemphasis*x[j-1] if j else 0.)
            else:
                case.assertTrue(s.flags & GAPS)
        out["output"][sample:sample+length] = x
        grad = 0.
        for j in reversed(range(length)):
            if den[j] <= s.minimum:
                grad = 0.
                continue
            grad = dy[sample+j] + s.preemphasis*grad
            for f, start in enumerate(offsets):
                i = j-start
                if 0 <= i < s.window:
                    dw[i] += grad*(patches[f][i]/den[j] - 2*w[i]*num[j]/den[j]**2)
                    if "d_input" in out:
                        for k, row in enumerate(basis):
                            dst = (time+f)*len(basis)+k
                            out["d_input"][dst] += grad*row[i]*w[i]/den[j]
    if "d_window" in out:
        out["d_window"] = dw
    return out


def check(api, shape, args):
    plan = api.plan(shape)
    case.assertEqual(plan.bins, shape.bins())
    case.assertEqual(plan.frames, shape.frames(shape.samples))
    case.assertEqual(plan.input_elements, len(args["input"]))
    case.assertEqual(plan.upstream_elements, len(args.get("upstream", ())))
    case.assertEqual(plan.workspace_bytes, plan.table_bytes + plan.transform_bytes + plan.overlap_bytes)
    result = api.evaluate(shape, args, shape.outputs())
    expected = reference(shape, args)
    for key in result:
        close(result[key], expected[key], key)
    return result


def directed(api):
    gen = random.Random(198)
    flags = CENTER | ONE | UNITARY | LENGTHS | DX | DW | ENERGY
    s = Shape(1, 4, 5, 2, 5, CUSTOM, REFLECT, flags, .375, 0)
    args = dict(input=uniform(gen, 4), coefficients=[.25, .5, 1., .5, .25],
                upstream=uniform(gen, s.volumes()[1]), lengths=[4])
    spectrum = check(api, s, args)["output"]
    s.flags |= INVERSE
    s.padding = ZERO
    arg = dict(input=spectrum, coefficients=args["coefficients"], lengths=[4], upstream=uniform(gen, 4))
    close(check(api, s, arg)["output"], args["input"], "prime length round trip")
    arg["coefficients"] = [0.]*5
    api.evaluate(s, arg, s.outputs(), reject=True)


def random_cases(api):
    gen = random.Random(5301)
    for i in range(180):
        inverse = i % 2
        n = gen.randint(1, 19)
        mode = gen.randrange(7)
        flags = gen.randrange(2048) & ~(INVERSE | GAPS)
        if mode == CUSTOM:
            flags &= ~SYMMETRIC
        else:
            flags &= ~DW
        if inverse:
            flags |= GAPS | INVERSE
        s = Shape(3, gen.randint(2, 21), n, gen.randint(1, n+2), gen.randint(1, n), mode,
                  ZERO if inverse else gen.randrange(4), flags, gen.choice((-.625, 0., .75, 1.)),
                  1e-4 if inverse else 0.)
        if not s.frames(s.samples):
            s.flags |= PAD_END
        x, y = s.volumes()
        args = dict(input=uniform(gen, x))
        if flags & LENGTHS:
            args["lengths"] = [s.samples, gen.randint(0, s.samples), gen.randint(0, 1)]
        if mode == CUSTOM:
            args["coefficients"] = uniform(gen, s.window)
        if flags & (DX | DW):
            args["upstream"] = uniform(gen, y)
        result = check(api, s, args)
        case.assertEqual(result, api.evaluate(s, args, s.outputs(), workers=1))


def stress(api):
    rng = random.Random(870)
    for fft in (128, 251, 400):
        flags = ONE | CENTER | PAD_END | LENGTHS
        s = Shape(2, 750, fft, fft//3, fft, HANN, CIRCULAR, flags, .9375, 0.)
        x = uniform(rng, 1500)
        args = dict(input=x, lengths=[750, 331])
        result = api.evaluate(s, args, s.outputs())
        s.flags |= INVERSE
        s.padding = ZERO
        args["input"] = result["output"]
        actual = api.evaluate(s, args, s.outputs())["output"]
        close(actual, x[:1081] + [0.]*419, "round trip")
        args["lengths"] = [750, 751]
        api.evaluate(s, args, s.outputs(), reject=True)


def main(path, module=None):
    with Indexed(path, "aigpu_stft", Shape, Sizes, NAMES, ("lengths",), module) as api:
        directed(api)
        if module is None:
            random_cases(api)
            stress(api)
    print("STFT, overlap-add inverse, input/window pullbacks and gap rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
