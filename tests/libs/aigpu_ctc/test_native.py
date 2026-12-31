# SPDX-License-Identifier: Apache-2.0
"""Sum all short raw paths independently of the state machine under test."""

import ctypes as c
from itertools import product
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import F32, Indexed, U32, case, collapse, transform
from reference_sequence import close
from reference_spatial import uniform

LOGITS, LOG_PROBS, PROJECTED = range(3)
ROWS, SUM, MEAN, BATCH_MEAN = range(4)
WEIGHTS, BIAS, WINDOWS, ZERO, POST, DX, DW, DB = (1 << i for i in range(8))
NAMES = ("scores", "targets", "input_lengths", "target_lengths", "first", "stop",
         "weights", "bias", "upstream", "loss", "posterior", "d_scores", "d_weights", "d_bias")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "classes", "targets", "blank", "kind", "reduction",
        "flags", "stride", "reserved",
    )] + [("scale", F32), ("cap", F32)]

    def outputs(self):
        b, t, v = self.batches, self.tokens, self.classes
        result = {"loss": b if self.reduction == ROWS else 1}
        for key, bit, count in (("posterior", POST, b*t*v), ("d_scores", DX, b*t*v),
                                ("d_weights", DW, b), ("d_bias", DB, v)):
            if self.flags & bit:
                result[key] = count
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "score_elements", "target_elements", "loss_elements", "upstream_elements", "states",
        "checkpoint_rows", "score_record_bytes", "forward_bytes", "reverse_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def enumerate_mass(shape, args, batch, rows):
    count = args["target_lengths"][batch]
    start = batch*shape.targets
    transcript = args["targets"][start:start+count]
    hits = [[0.]*shape.classes for _ in rows]
    total = []
    for path in product(range(shape.classes), repeat=len(rows)):
        labels, runs = collapse(path, shape.blank)
        if labels != transcript:
            continue
        if shape.flags & WINDOWS and any(
            left < args["first"][start+i] or right > args["stop"][start+i]
            for i, (left, right) in enumerate(runs)
        ):
            continue
        weight = math.exp(math.fsum(rows[t][column] for t, column in enumerate(path)))
        total.append(weight)
        for t, column in enumerate(path):
            hits[t][column] += weight
    return math.fsum(total), hits


def reference(s, args):
    out = {key: [0.]*n for key, n in s.outputs().items()}
    for b in range(s.batches):
        rows, slopes = [], []
        for t in range(args["input_lengths"][b]):
            start = (b*s.tokens+t)*s.classes
            raw = args["scores"][start:start+s.classes]
            if s.kind == LOGITS:
                row, slope = transform(raw, args.get("bias", [0]*s.classes), s.scale, s.cap)
            else:
                row, slope = raw, [1]*s.classes
            rows.append(row)
            slopes.append(slope)
        mass, hits = enumerate_mass(s, args, b, rows)
        if not mass:
            case.assertTrue(s.flags & ZERO)
            continue
        index = b if s.reduction == ROWS else 0
        multiplier = 1 if s.reduction in (ROWS, SUM) else 1/s.batches
        if s.reduction == MEAN:
            multiplier /= max(1, args["target_lengths"][b])
        w = args["weights"][b] if s.flags & WEIGHTS else 1
        loss = -math.log(mass)*multiplier
        out["loss"][index] += loss*w
        dy = args["upstream"][index] if "upstream" in args else 0.
        if "d_weights" in out:
            out["d_weights"][b] = dy*loss
        for t, row in enumerate(rows):
            for i, logp in enumerate(row):
                at = (b*s.tokens+t)*s.classes + i
                occupancy = hits[t][i]/mass
                if "posterior" in out:
                    out["posterior"][at] = occupancy
                derivative = -occupancy if s.kind == LOG_PROBS else math.exp(logp) - occupancy
                z = derivative*w*dy*multiplier*slopes[t][i]
                if "d_scores" in out:
                    out["d_scores"][at] = z*s.scale
                if "d_bias" in out:
                    out["d_bias"][i] += z
    return out


def check(api, shape, args, *, workers=7):
    info = api.plan(shape)
    case.assertEqual(info.score_elements, len(args["scores"]))
    case.assertEqual(info.target_elements, len(args["targets"]))
    case.assertEqual(info.upstream_elements, len(args.get("upstream", ())))
    case.assertEqual(info.loss_elements, shape.outputs()["loss"])
    case.assertEqual(info.workspace_bytes, info.score_record_bytes
                     + info.forward_bytes + info.reverse_bytes)
    result = api.evaluate(shape, args, shape.outputs(), workers)
    expected = reference(shape, args)
    for key, values in result.items():
        close(values, expected[key], key)
    return result


def directed(api):
    rng = random.Random(111)
    shape = Shape(2, 4, 3, 2, 1, LOGITS, MEAN, 255, 3, 0, .75, 2.)
    args = dict(scores=uniform(rng, 24), targets=[2, 2, 0, 2],
                input_lengths=[4, 3], target_lengths=[2, 2],
                first=[0, 2, 0, 1], stop=[2, 4, 2, 3],
                weights=[1.375, .375], bias=[1., -.5, 0.], upstream=[-.75])
    check(api, shape, args)
    args["stop"][0] = 5
    api.evaluate(shape, args, shape.outputs(), reject=True)
    shape = Shape(1, 3, 3, 2, 2, PROJECTED, ROWS, POST | DX, 1, 0, 1, 0)
    args = dict(scores=[F32(math.log(x)).value for x in (.25, .25, .5, .75, .125, .125)] + [2.]*3,
                targets=[1, 0xffffffff], input_lengths=[2], target_lengths=[1], upstream=[.625])
    check(api, shape, args)


def combinations(api):
    gen = random.Random(5509)
    for i in range(144):
        kind, reduction = i % 3, i % 4
        b, t, csize, n = 3, 5, gen.randint(2, 4), gen.randint(0, 4)
        flags = gen.randint(0, 255) | ZERO
        if kind:
            flags &= ~(BIAS | DB)
        if not flags & BIAS:
            flags &= ~DB
        if not flags & WEIGHTS:
            flags &= ~DW
        blank = gen.randrange(csize)
        reverse = flags & (POST | DX | DB)
        shape = Shape(b, t, csize, n, blank, kind, reduction, flags,
                      gen.randint(1, t) if reverse else 0, 0, 1, 0)
        scores = uniform(gen, b*t*csize)
        if kind == LOGITS:
            shape.scale = .8125
            shape.cap = gen.choice((.125, .5, 0))
        else:
            for start in range(0, len(scores), csize):
                row = scores[start:start+csize]
                normal, _ = transform(row, [0]*csize, 1, 0)
                scores[start:start+csize] = [F32(x).value for x in normal]
        lengths = [t, gen.randint(0, t), gen.randint(0, t)]
        counts = [gen.randint(0, n) for _ in range(b)]
        args = dict(scores=scores, targets=[], input_lengths=lengths, target_lengths=counts)
        usable = [k for k in range(csize) if k != blank]
        for j in range(b):
            for k in range(n):
                args["targets"].append(gen.choice(usable) if k < counts[j] else 0xffffffff)
                if flags & WINDOWS:
                    left = gen.randint(0, lengths[j])
                    right = gen.randint(left, lengths[j])
                    args.setdefault("first", []).append(left if k < counts[j] else 0xffffffff)
                    args.setdefault("stop", []).append(right if k < counts[j] else 0xffffffff)
        if flags & BIAS:
            args["bias"] = uniform(gen, csize)
        if flags & WEIGHTS:
            args["weights"] = [0, .375, 1.5]
        if flags & (DX | DB | DW):
            args["upstream"] = uniform(gen, shape.outputs()["loss"])
        result = check(api, shape, args)
        if reverse:
            shape.stride = 1
        case.assertEqual(result, check(api, shape, args, workers=1))


def long_sequence(api):
    gen = random.Random(9000)
    s = Shape(1, 192, 7, 31, 0, LOGITS, SUM, POST | DX, 1, 0, 1, 0)
    args = dict(scores=uniform(gen, 192*7), targets=[gen.randint(1, 6) for _ in range(31)],
                input_lengths=[192], target_lengths=[31], upstream=[1])
    complete = api.plan(s).workspace_bytes
    result = api.evaluate(s, args, s.outputs())
    s.stride = 14
    case.assertLess(api.plan(s).workspace_bytes, complete//4)
    case.assertEqual(result, api.evaluate(s, args, s.outputs()))
    for key, expected in (("posterior", 1.), ("d_scores", 0.)):
        v = result[key]
        close([math.fsum(v[i:i+7]) for i in range(0, len(v), 7)], [expected]*192, key)


def rejected(api):
    s = Shape(1, 3, 2, 1, 0, LOGITS, SUM, WEIGHTS | WINDOWS | POST | DX, 1, 0, 1, 0)
    args = dict(scores=[0.]*6, targets=[1], input_lengths=[3], target_lengths=[1],
                first=[1], stop=[3], weights=[1], upstream=[1])
    for changes in ({"first": [3]}, {"first": [4]}, {"stop": [4]}, {"targets": [2]},
                    {"targets": [0]}, {"input_lengths": [4]}, {"target_lengths": [2]},
                    {"weights": [-1]}, {"scores": [math.inf]*6}, {"upstream": [math.nan]}):
        api.evaluate(s, {**args, **changes}, s.outputs(), reject=True)
    s.flags |= ZERO
    check(api, s, {**args, "first": [3]})
    api.evaluate(s, {**args, "first": [4]}, s.outputs(), reject=True)


def main(path, module=None):
    with Indexed(path, "aigpu_ctc", Shape, Sizes, NAMES, NAMES[1:6], module) as api:
        directed(api)
        if module is None:
            combinations(api)
            long_sequence(api)
            rejected(api)
    print("CTC transcript sums, posterior, replay, gradients and rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
