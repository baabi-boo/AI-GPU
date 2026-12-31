# SPDX-License-Identifier: Apache-2.0
"""Compare the chunked LM head with an independent materialized reference."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import F32, Handle, U32, library

BIAS, SAMPLE, CLASS, LOGITS, PREDICT, PARTITION, DX, DW, DB = (1 << i for i in range(9))
ROWS, SUM, MEAN, SAMPLE_MEAN, LABEL_MEAN = range(5)
sources = ("input", "weight", "bias", "labels", "sample_weights", "class_weights", "upstream")
outputs = ("loss", "logits", "prediction", "log_partition", "d_input", "d_weight", "d_bias")
case = unittest.TestCase()


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "rows", "classes", "width", "chunk", "reduction", "flags", "ignore", "reserved",
    )] + [(key, F32) for key in ("scale", "cap", "smoothing", "z_loss")]


class Sizes(c.Structure):
    _fields_ = [(key, c.c_uint64) for key in (
        "input", "weight", "logits", "prediction", "log_partition", "loss",
        "upstream", "chunk", "blocks", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Summary(c.Structure):
    _fields_ = [(key, c.c_uint64) for key in ("active", "ignored", "correct")] + [
        (key, c.c_double) for key in (
            "entropy", "regularization", "sample_weights", "denominator", "objective", "hard_nll",
        )
    ]


class Arrays(c.Structure):
    _fields_ = [(key, Handle) for key in (*sources, *outputs, "summary")]


def functions(path):
    lib = library(path)
    lib.aigpu_lm_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    args = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_lm_host.argtypes = [*args, U32]
    lib.aigpu_lm_run.argtypes = [Handle, *args]
    for fn in (lib.aigpu_lm_requirements, lib.aigpu_lm_host, lib.aigpu_lm_run):
        fn.restype = c.c_int32
    return lib


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def dot(a, b):
    return math.fsum(x*y for x, y in zip(a, b, strict=True))


def matrix(array, width):
    return [array[start:start+width] for start in range(0, len(array), width)]


def reference(s, a):
    n, vocab, width = s.rows, s.classes, s.width
    x, weight = matrix(a["input"], width), matrix(a["weight"], width)
    bias = a.get("bias", [0.] * vocab)
    sample, classes = a.get("sample_weights", [1.] * n), a.get("class_weights", [1.] * vocab)
    ids = a["labels"]
    active = [i for i in range(n) if ids[i] != s.ignore]
    report = dict(active=len(active), ignored=n-len(active), correct=0, regularization=0.,
                  sample_weights=math.fsum(sample[i] for i in active), entropy=0., hard_nll=0.)
    label_weight = math.fsum(sample[i] * classes[ids[i]] for i in active)
    divisor = (1, 1, len(active), report["sample_weights"], label_weight)[s.reduction]
    report["denominator"] = divisor
    output = {"loss": [], "prediction": [], "log_partition": [], "logits": []}
    derivative = []
    for idx, features in enumerate(x):
        raw = [s.scale * dot(features, row) + b for row, b in zip(weight, bias)]
        scores = [s.cap * math.tanh(v / s.cap) for v in raw] if s.cap else raw[:]
        high = max(scores)
        exp = [math.exp(v-high) for v in scores]
        total = math.fsum(exp)
        probability = [term / total for term in exp]
        log_mass = math.log(total)
        normalizer = high + log_mass
        prediction = scores.index(high)
        output["logits"].extend(scores)
        output["prediction"].append(prediction)
        output["log_partition"].append(normalizer)
        if idx not in active:
            derivative.append([0.] * vocab)
            output["loss"].append(0.)
            continue
        goal = [(s.smoothing / vocab + (1. - s.smoothing) * (cls == ids[idx])) * classes[cls]
                for cls in range(vocab)]
        nll = [high - v + log_mass for v in scores]
        entropy = sample[idx] * dot(goal, nll)
        z = sample[idx] * s.z_loss * normalizer**2
        report["correct"] += prediction == ids[idx]
        report["entropy"] += entropy
        report["regularization"] += z
        report["hard_nll"] += nll[ids[idx]]
        output["loss"].append(entropy + z)
        upstream = a["upstream"][idx if s.reduction == ROWS else 0] if "upstream" in a else 0
        factor = sample[idx] * upstream / divisor if divisor else 0.
        residual = math.fsum(goal) + 2*s.z_loss*normalizer
        slopes = [1 - math.tanh(v / s.cap)**2 for v in raw] if s.cap else [1.] * vocab
        derivative.append([(residual * p - t) * factor * d for p, t, d in zip(probability, goal, slopes)])
    report["objective"] = math.fsum(output["loss"]) / divisor if divisor else 0.
    if s.reduction != ROWS:
        output["loss"] = [report["objective"]]
    if s.flags & DX:
        output["d_input"] = [s.scale * dot(delta, column) for delta in derivative for column in zip(*weight)]
    if s.flags & DW:
        output["d_weight"] = [s.scale * dot(column, feature) for column in zip(*derivative)
                              for feature in zip(*x)]
    if s.flags & DB:
        output["d_bias"] = [math.fsum(column) for column in zip(*derivative)]
    return output, report


def fixture(s, lib, rng):
    n, v, d, flags = s.rows, s.classes, s.width, s.flags
    sizes = Sizes()
    ok(lib, lib.aigpu_lm_requirements(s, sizes))
    chunk = s.chunk or min(v, 256)
    blocks = (v + chunk - 1) // chunk
    case.assertEqual((sizes.chunk, sizes.blocks), (chunk, blocks))
    values = {"input": n*d, "weight": v*d, "labels": n, "loss": n if s.reduction == ROWS else 1}
    if flags & (DX | DW | DB):
        values["upstream"] = values["loss"]
    for flag, key, count in (
        (BIAS, "bias", v), (SAMPLE, "sample_weights", n), (CLASS, "class_weights", v),
        (LOGITS, "logits", n*v), (PREDICT, "prediction", n), (PARTITION, "log_partition", n),
        (DX, "d_input", n*d), (DW, "d_weight", v*d), (DB, "d_bias", v),
    ):
        if flags & flag:
            values[key] = count
    for name in ("input", "weight", "loss", "upstream", "logits", "prediction", "log_partition"):
        case.assertEqual(values.get(name, 0), getattr(sizes, name))
    workspace = 96 + n * (96 + 40 + min(blocks, 8)*104)
    if "upstream" in values:
        workspace += n * chunk * 24
    if blocks > 1 and flags & DX:
        workspace += n*d*64
    case.assertEqual(sizes.workspace_bytes, workspace)
    case.assertEqual(sizes.staging_bytes, 72 + 4*sum(values.get(k, 0) for k in outputs))
    case.assertEqual(sizes.device_bytes, workspace + 72 + 4*sum(values.values()))
    data = {}
    for name, count in values.items():
        if name == "labels":
            data[name] = (U32*n)(*(rng.randrange(v) if i % 4 != 3 else s.ignore for i in range(n)))
        elif name == "prediction":
            data[name] = (U32*n)(*[2**32-1]*n)
        elif name in outputs:
            data[name] = (F32*count)(*[math.nan]*count)
        elif name in ("sample_weights", "class_weights"):
            data[name] = (F32*count)(*(rng.randrange(21)*.125 for _ in range(count)))
        else:
            data[name] = (F32*count)(*(rng.randrange(-12, 13)*.125 for _ in range(count)))
    data["summary"] = Summary()
    return data


def call(s, a, lib, handle, *, workers=5):
    pointers = Arrays(**{name: c.addressof(buffer) for name, buffer in a.items()})
    if handle:
        return lib.aigpu_lm_run(handle, s, pointers)
    return lib.aigpu_lm_host(s, pointers, workers)


def verify(s, a, lib, handle):
    expected, summary = reference(s, a)
    saved = {k: bytes(a[k]) for k in sources if k in a}
    ok(lib, call(s, a, lib, handle))
    for name, values in expected.items():
        if name not in a:
            continue
        case.assertEqual(len(a[name]), len(values))
        for i, (actual, want) in enumerate(zip(a[name], values)):
            if name == "prediction":
                case.assertEqual(actual, want)
            else:
                case.assertAlmostEqual(actual, want, delta=3e-6*(1+abs(want)), msg=(name, i))
    for name, want in summary.items():
        actual = getattr(a["summary"], name)
        case.assertAlmostEqual(actual, want, delta=2e-11*(1+abs(want)), msg=name)
    case.assertEqual(saved, {k: bytes(a[k]) for k in sources if k in a})
    if not handle:
        published = {k: bytes(v) for k, v in a.items() if k not in sources}
        ok(lib, call(s, a, lib, None, workers=1))
        case.assertEqual(published, {k: bytes(a[k]) for k in published})


def perturb(lib, rng):
    s = Shape(3, 5, 2, 2, LABEL_MEAN, 511, 99, 0, .75, 1.25, .25, .09)
    data = fixture(s, lib, rng)
    data["sample_weights"][:] = [1., .25, 0.]
    data["class_weights"][:] = [.5, 1., .75, .125, 1.25]
    ok(lib, call(s, data, lib, None))
    expected = {k: list(data["d_"+k]) for k in ("input", "weight", "bias")}
    for key, want in expected.items():
        for i, derivative in enumerate(want):
            center = data[key][i]
            objectives = []
            for shift in (-1/4096, 1/4096):
                data[key][i] = center + shift
                ok(lib, call(s, data, lib, None))
                objectives.append(data["summary"].objective * data["upstream"][0])
            data[key][i] = center
            measured = (objectives[1] - objectives[0]) * 2048
            case.assertAlmostEqual(measured, derivative, delta=5e-6*(1+abs(derivative)), msg=(key, i))


def rollback(lib, handle, rng):
    s = Shape(2, 3, 3, 2, SAMPLE_MEAN, 511, 100, 0, 1., 0., .01, 0.)
    data = fixture(s, lib, rng)
    data["summary"].hard_nll = 123.
    saved = {k: bytes(v) for k, v in data.items() if k not in sources}
    for key, value in (("input", math.nan), ("labels", 3), ("sample_weights", -1.),
                       ("class_weights", math.inf), ("upstream", -math.inf)):
        original = data[key][0]
        data[key][0] = value
        case.assertNotEqual(call(s, data, lib, handle), 0)
        case.assertEqual(saved, {k: bytes(data[k]) for k in saved})
        data[key][0] = original
    verify(s, data, lib, handle)


def run(path, image=None):
    lib = functions(path)
    rng = random.Random(938831)
    handle = Handle()
    case.assertEqual((c.sizeof(Shape), c.sizeof(Sizes), c.sizeof(Summary)), (48, 96, 72))
    case.assertEqual(c.sizeof(Arrays), 15*c.sizeof(Handle))
    if image:
        ok(lib, lib.aigpu_flash_open(str(image).encode(), 2, c.byref(handle)))
    try:
        examples = [
            Shape(4, 7, 5, 3, LABEL_MEAN, 511, 111, 0, .7, 2.5, .1, .025),
            Shape(2, 3, 2, 0, ROWS, DW | DX | LOGITS, 111, 0, 2., 0., .25, 0.),
            Shape(1, 4, 3, 3, SUM, DB | BIAS | CLASS, 111, 0, .5, .75, .2, 0.),
            Shape(2, 5, 4, 1, MEAN, PREDICT | PARTITION, 111, 0, 1.),
            Shape(1, 1, 1, 1, SAMPLE_MEAN, SAMPLE | DX, 111, 0, 1.),
        ]
        for index, s in enumerate(examples):
            data = fixture(s, lib, rng)
            if index == 4:
                data["sample_weights"][0] = 0
            verify(s, data, lib, handle)
        rollback(lib, handle, rng)
        if not handle:
            perturb(lib, rng)
            for i in range(165):
                flags = rng.randrange(512)
                if not flags & BIAS:
                    flags &= ~DB
                classes = rng.choice([1, 2, 5, 16, 31, 257, 777])
                chunk = rng.choice([0, min(classes, rng.randrange(1, 127)), classes])
                s = Shape(rng.randrange(1, 7), classes, rng.choice([1, 7, 18, 32]), chunk,
                          i % 5, flags, 2**32-1, 0, .4, 1.5 if i % 2 else 0,
                          rng.choice([0., .15, 1.]), .03 if i % 3 else 0.)
                data = fixture(s, lib, rng)
                if i % 16 == 0:
                    data["labels"][:] = [s.ignore] * s.rows
                verify(s, data, lib, None)
    finally:
        if handle:
            ok(lib, lib.aigpu_flash_close(handle))
    print("LM head projection, cross entropy, gradients and rollback passed", "RV64" if image else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
