# SPDX-License-Identifier: Apache-2.0
"""Independent little-endian frozen weight and linear arithmetic oracles."""

import ctypes as c
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Handle, U32, case, close, library, ok
from aigpu_causal.test_native import activate

U64 = c.c_uint64
SIGNED, AFFINE, NF4, FP4 = range(4)
F32_MODE, F16_MODE, BF16_MODE, TF32_MODE = range(4)
X, BIAS, GATE, RESIDUAL = range(4)
ORDER, ENABLED, PRECAST = 1, 1, 2


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "cols", "group", "bits", "encoding", "outliers", "flags", "reserved",
    )]

    @property
    def groups(self):
        return (self.cols + self.group - 1) // self.group

    def sizes(self):
        codes = (self.group * self.bits + 7) // 8
        start = 64 + (8 * self.cols if self.flags else 0)
        overrides = 8 + ((codes + 3) & -4)
        stride = overrides + 8 * self.outliers
        return self.groups, start + self.groups * self.rows * stride, start, stride, codes, overrides


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "groups", "bytes", "offset", "stride", "codes", "overrides",
    )]


class Pack(c.Structure):
    _fields_ = [("weight", c.POINTER(F32)), ("importance", c.POINTER(F32)),
                ("order", c.POINTER(U32)), ("trials", U32), ("minimum", F32)]


class Stats(c.Structure):
    _fields_ = [(key, c.c_double) for key in ("squared", "weighted", "max_error")] + [
        (key, U64) for key in ("zeros", "overrides", "clipped")
    ]


class Gptq(c.Structure):
    _fields_ = [("weight", c.POINTER(U32)), ("zeros", c.POINTER(U32)), ("scale", c.POINTER(F32)),
                ("index", c.POINTER(U32))] + [(key, U64) for key in (
                    "weights", "points", "scales", "indices",
                )] + [("flags", U32), ("reserved", U32)]


class Job(c.Structure):
    _fields_ = [("weight", Shape)] + [(key, U32) for key in (
        "tokens", "optional", "gradients", "controls", "activation", "input_type",
        "weight_type", "partitions",
    )] + [("alpha", F32), ("beta", F32)]


class Footprint(c.Structure):
    _fields_ = [("elements", U64 * 4)] + [(key, U64) for key in (
        "result", "workspace", "staging", "device", "resident",
    )]


class Arrays(c.Structure):
    _fields_ = [("inputs", Handle * 4), ("upstream", Handle), ("enabled", Handle),
                ("result", Handle), ("derivatives", Handle * 4)]


class Info(c.Structure):
    _fields_ = [(key, U64) for key in ("images", "bytes", "calls", "avoided")]


def load(path):
    lib = library(path)
    pointer = c.POINTER
    signatures = {
        "requirements": [pointer(Shape), pointer(Sizes)],
        "describe": [Handle, U64, pointer(Shape), pointer(Sizes)],
        "unpack": [Handle, U64, pointer(F32), U64],
        "pack": [pointer(Shape), pointer(Pack), Handle, U64, pointer(Stats)],
        "gptq": [pointer(Shape), pointer(Gptq), Handle, U64],
        "plan": [pointer(Job), pointer(Footprint)],
        "host": [U64, pointer(Job), pointer(Arrays), U32],
        "run": [Handle, U64, pointer(Job), pointer(Arrays)],
    }
    for key, signature in (("load", [Handle, U64, pointer(U64)]), ("cache", [pointer(Info)]),
                           ("release", [U64])):
        signatures[key + "_host"] = signature
        signatures[key + "_run"] = [Handle] + signature
    for name, args in signatures.items():
        function = getattr(lib, "aigpu_weight_" + name)
        function.argtypes = args
        function.restype = c.c_int32
    return lib


def decode(s, raw):
    """Read records with Python integer bit extraction and struct, independently of C."""
    groups, size, start, stride, code_bytes, overrides = s.sizes()
    header = struct.unpack_from("<8s8I3Q", raw)
    case.assertEqual(header, (b"AIGPUW01", 64, s.rows, s.cols, s.group, s.bits, s.encoding,
                              s.outliers, s.flags, size, stride, 0))
    case.assertEqual(len(raw), size)
    order = list(range(s.cols))
    if s.flags:
        order = struct.unpack_from(f"<{s.cols}I", raw, 64)
        inverse = struct.unpack_from(f"<{s.cols}I", raw, 64 + 4*s.cols)
        case.assertEqual([order[i] for i in inverse], list(range(s.cols)))
    nf = [-1., -.6961928, -.52507305, -.39491749, -.28444138, -.18477343, -.091050036, 0.,
          .0795803, .1609302, .2461123, .33791524, .44070983, .562617, .72295684, 1.]
    fp = [0, .5, 1, 1.5, 2, 3, 4, 6]
    weight = [None] * (s.rows*s.cols)
    for row in range(s.rows):
        for g in range(groups):
            offset = start + (row*groups + g)*stride
            scale, zp = struct.unpack_from("<fI", raw, offset)
            count = min(s.group, s.cols - g*s.group)
            packed = int.from_bytes(raw[offset+8:offset+overrides], "little")
            case.assertFalse(packed >> (count*s.bits))
            case.assertGreaterEqual(overrides, 8 + code_bytes)
            exact = {}
            previous = -1
            for p in range(s.outliers):
                k, value = struct.unpack_from("<If", raw, offset + overrides + 8*p)
                if p >= count:
                    case.assertEqual((k, value), (0xffffffff, 0.0))
                else:
                    case.assertTrue(previous < k < count)
                    previous = k
                    exact[k] = value
            for k in range(count):
                code = (packed >> (s.bits * k)) % (1 << s.bits)
                if k in exact:
                    case.assertEqual(code, zp)
                    value = exact[k]
                else:
                    if s.encoding == NF4:
                        unit = F32(nf[code]).value
                    elif s.encoding == FP4:
                        unit = fp[code & 7] * (-1 if code & 8 else 1)
                    else:
                        unit = code - zp
                    value = F32(unit * scale).value
                weight[row*s.cols + order[g*s.group + k]] = value
    return weight


def cast(x, mode):
    if mode == F32_MODE or not x:
        return x
    if mode == F16_MODE:
        x = max(-65504., min(65504., x))
        return struct.unpack("<e", struct.pack("<e", x))[0]
    n = 7 if mode == BF16_MODE else 10
    maximum = math.ldexp(2 - 2**-n, 127)
    unit = math.ldexp(1., max(-126, math.frexp(abs(x))[1]-1) - n)
    return max(-maximum, min(maximum, round(x/unit)*unit))


def reference(job, weight, inputs):
    n, k, t = job.weight.rows, job.weight.cols, job.tokens
    output = [0.] * (n*t)
    gradients = {key: [0.]*len(inputs[key]) for key in range(4) if job.gradients & (1 << key)}
    rounded = [cast(x, job.weight_type) for x in weight]
    x = [cast(v, job.input_type) for v in inputs[X]]
    for i in range(t):
        if "enabled" in inputs and not inputs["enabled"][i]:
            continue
        for j in range(n):
            p = i*n+j
            projected = math.fsum(x[i*k+q]*rounded[j*k+q] for q in range(k))
            z = projected * job.alpha + (inputs[BIAS][j] if BIAS in inputs else 0.)
            y, slope = activate(job.activation, z)
            gate = inputs[GATE][p] if GATE in inputs else 1.
            residual = inputs[RESIDUAL][p] if RESIDUAL in inputs else 0.
            output[p] = y*gate + residual*job.beta
            dy = inputs["upstream"][p] if gradients else 0.
            delta = dy*gate*slope
            if GATE in gradients:
                gradients[GATE][p] = dy*y
            if RESIDUAL in gradients:
                gradients[RESIDUAL][p] = dy*job.beta
            if BIAS in gradients:
                gradients[BIAS][j] += delta
            if X in gradients:
                for q in range(k):
                    gradients[X][i*k+q] += delta*job.alpha*rounded[j*k+q]
    gradients["result"] = output
    return gradients


def verified(lib, shape, image):
    dimensions = Sizes()
    description = Shape()
    ok(lib, lib.aigpu_weight_describe(image, len(image), description, dimensions))
    case.assertEqual(bytes(shape), bytes(description))
    case.assertEqual(shape.sizes(), struct.unpack("<6Q", bytes(dimensions)))
    values = decode(shape, bytes(image))
    dense = (F32 * len(values))()
    ok(lib, lib.aigpu_weight_unpack(image, len(image), dense, len(values)))
    close(dense, values, "external decode")
    return values
