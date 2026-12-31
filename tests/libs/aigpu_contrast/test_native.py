# SPDX-License-Identifier: Apache-2.0
"""Compare streamed two-bank retrieval with an explicit rectangular pair matrix."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import Indexed, F32, U32, case
from reference_sequence import close

DOT, COSINE, DISTANCE = range(3)
IDS, LB, RB, LW, RW, METRIC, STATS, SUM, SET, STRICT = (1 << i for i in range(10))
DROP = (1 << 32) - 1
NEGATIVE = DROP-1
FIELDS = ("left", "right", "scale", "metric", "left_bias", "right_bias", "left_weight", "right_weight")
NAMES = (*FIELDS, "upstream", "left_ids", "right_ids", "loss", "statistics",
         *("d_" + key for key in FIELDS))


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "left_rows", "right_rows", "features", "similarity", "flags", "gradients",
    )] + [(name, F32) for name in (
        "left_factor", "right_factor", "epsilon", "smoothing", "margin",
    )] + [("reserved", U32)]

    def inputs(self):
        n, m, d = self.left_rows, self.right_rows, self.features
        sizes = [n*d, m*d, 1, d if self.flags & METRIC else 0]
        for flag, length in ((LB, n), (RB, m), (LW, n), (RW, m)):
            sizes.append(length if self.flags & flag else 0)
        return dict(zip(FIELDS, sizes, strict=True))

    def outputs(self):
        result = {"loss": 1}
        if self.flags & STATS:
            result["statistics"] = 6*(self.left_rows+self.right_rows)
        for i, (name, count) in enumerate(self.inputs().items()):
            if self.gradients & (1 << i):
                result["d_"+name] = count
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "left_elements", "right_elements", "rows", "pairs", "statistics_elements",
        "normalization_bytes", "partition_bytes", "adjoint_bytes", "partial_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def samples(s, rng):
    result = {}
    for key, count in s.inputs().items():
        if count:
            lower = .125 if key in ("scale", "metric") or key.endswith("weight") else -1.25
            result[key] = [F32(rng.uniform(lower, 1.25)).value for _ in range(count)]
    if s.flags & IDS:
        for side, n in (("left", s.left_rows), ("right", s.right_rows)):
            result[side+"_ids"] = [rng.choice([0, 0, 1, 2, NEGATIVE, DROP]) for _ in range(n)]
    if s.gradients:
        result["upstream"] = [F32(rng.uniform(-2, 2)).value]
    return result


def reference(shape, args):
    n, m, d = shape.left_rows, shape.right_rows, shape.features
    labels = [args.get("left_ids", list(range(n))), args.get("right_ids", list(range(m)))]
    metric = args.get("metric", [1.]*d)
    scale = args["scale"][0]
    derivatives = {key: [0.]*length for key, length in shape.inputs().items() if length}
    results = {"loss": [0.]}
    stats = []
    banks = []
    norms = []
    for name, size in (("left", n), ("right", m)):
        matrix = []
        lengths = []
        for i in range(size):
            row = args[name][i*d:(i+1)*d]
            length = math.sqrt(sum(x*x for x in row)+shape.epsilon) if shape.similarity == COSINE else 1.
            matrix.append([x/length for x in row])
            lengths.append(length)
        banks.append(matrix)
        norms.append(lengths)

    def coordinate(x, y):
        return -.5*(x-y)**2 if shape.similarity == DISTANCE else x*y

    logits = [[sum(g*coordinate(x, y) for g, x, y in zip(metric, a, b)) for b in banks[1]]
              for a in banks[0]]
    dscore = [[0.]*m for _ in range(n)]
    upstream = args.get("upstream", [1.])[0]
    for side, direction in enumerate(("left", "right")):
        weight_name = direction+"_weight"
        bias_name = ("left" if side else "right")+"_bias"
        anchors, candidates = labels[side], labels[1-side]
        factor = shape.right_factor if side else shape.left_factor
        count = sum(label < NEGATIVE and label in candidates for label in anchors)
        if count and not shape.flags & SUM:
            factor /= count
        bias = args.get(bias_name, [0.]*len(candidates))
        weights = args.get(weight_name, [1.]*len(anchors))
        for i, label in enumerate(anchors):
            active = [j for j, key in enumerate(candidates) if key != DROP and label != DROP]
            positives = [j for j in active if candidates[j] == label and label < NEGATIVE]
            if not active:
                stats.extend([0, 0, -1, 0, 0, 0])
                continue
            values = {j: scale*(logits[j][i] if side else logits[i][j]) + bias[j]
                      - shape.margin*(j in positives) for j in active}
            ranked = sorted(active, key=lambda j: -values[j])
            peak = ranked[0]
            numerator = {j: math.exp(values[j] - values[peak]) for j in active}
            total = sum(numerator.values())
            p = {j: value/total for j, value in numerator.items()}
            mass = sum(p[j] for j in positives)
            if not positives:
                stats.extend([0, 0, peak, p[peak], 0, 0])
                continue
            rank = min(ranked.index(j)+1 for j in positives)
            if shape.flags & SET:
                target = -math.log(mass)
            else:
                target = -sum(math.log(p[j]) for j in positives)/len(positives)
            mixed = -sum(math.log(p[j]) for j in active)/len(active)
            smooth = shape.smoothing
            value = target*(1.-smooth)+mixed*smooth
            stats.extend([value, len(positives), peak, p[peak], mass, rank])
            results["loss"][0] += factor*weights[i]*value
            if weight_name in derivatives:
                derivatives[weight_name][i] = upstream*factor*value
            for j in active:
                target = 0.
                if j in positives:
                    target = p[j]/mass if shape.flags & SET else 1./len(positives)
                dl = (p[j] - target*(1.-smooth) - smooth/len(active))*factor*weights[i]*upstream
                if bias_name in derivatives:
                    derivatives[bias_name][j] += dl
                if side:
                    dscore[j][i] += dl
                else:
                    dscore[i][j] += dl
    for i, left in enumerate(banks[0]):
        for j, right in enumerate(banks[1]):
            dl = dscore[i][j]
            derivatives["scale"][0] += logits[i][j]*dl
            for k, (x, y, g) in enumerate(zip(left, right, metric)):
                if "metric" in derivatives:
                    derivatives["metric"][k] += dl*scale*coordinate(x, y)
                dx, dy = (y-x, x-y) if shape.similarity == DISTANCE else (y, x)
                derivatives["left"][i*d+k] += dl*g*scale*dx
                derivatives["right"][j*d+k] += dl*g*scale*dy
    if shape.similarity == COSINE:
        for side, name in enumerate(("left", "right")):
            for i, row in enumerate(banks[side]):
                gradient = derivatives[name][i*d:(i+1)*d]
                correction = sum(x*g for x, g in zip(row, gradient))
                for k, x in enumerate(row):
                    derivatives[name][i*d+k] = (gradient[k]-correction*x)/norms[side][i]
    if shape.flags & STATS:
        results["statistics"] = stats
    for i, key in enumerate(FIELDS):
        if shape.gradients & (1 << i):
            results["d_"+key] = derivatives[key]
    return results


def check(api, shape, args):
    actual = api.evaluate(shape, args, shape.outputs())
    expected = reference(shape, args)
    case.assertEqual(actual.keys(), expected.keys())
    for name in expected:
        close(actual[name], expected[name], (name, shape.flags, shape.gradients, shape.similarity))
    if not api.handle:
        case.assertEqual(actual, api.evaluate(shape, args, shape.outputs(), workers=1))
    return actual


def directed(api):
    s = Shape(2, 3, 2, COSINE, 127 | SET, 255, .5, .75, .01, .125, .2)
    args = samples(s, random.Random(19))
    args.update(left_ids=[1, 0], right_ids=[1, 1, 0])
    args["left_weight"][0] = 0
    check(api, s, args)
    s.flags |= STRICT
    args["right_ids"][2] = NEGATIVE
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(2, 2, 2, DISTANCE, STATS | SUM, 7, 1, 0)
    args = samples(s, random.Random(321))
    check(api, s, args)


def combinations(api):
    rng = random.Random(281)
    for i in range(320):
        flags = rng.randrange(512)
        n = rng.randint(1, 7)
        m = rng.randint(1, 9) if flags & IDS else n
        kind = rng.randrange(3)
        s = Shape(n, m, rng.randint(1, 8), kind, flags, 0, rng.choice([.25, .5, 1]), rng.choice([0, .5, 1]),
                  .03125 if kind == COSINE else 0, rng.choice([0, 0, .25, .75, 1]), rng.choice([0, .125]))
        valid = sum(1 << i for i, count in enumerate(s.inputs().values()) if count)
        s.gradients = (rng.randrange(256) if i % 3 else 255) & valid if i % 7 else 0
        args = samples(s, rng)
        if i % 11 == 0:
            args["left"][:s.features] = [0.]*s.features
        if i % 13 == 0 and "metric" in args:
            args["metric"][0] = 0.
        check(api, s, args)
    s = Shape(5, 4, 3, DOT, 127, 255, .5, .5)
    args = samples(s, rng)
    args["left_ids"] = [0, 0, 1, 1, DROP]
    args["right_ids"] = [1, NEGATIVE, 1, 1]
    args["right"] = [1.]*12
    args["right_bias"] = [0.]*4
    check(api, s, args)
    for key in ("metric", "scale", "left_weight", "right_weight"):
        bad = dict(args)
        bad[key] = [-1.]+args[key][1:]
        api.evaluate(s, bad, s.outputs(), reject=True)


def main():
    module = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    with Indexed(Path(sys.argv[1]).resolve(), "aigpu_contrast", Shape, Sizes, NAMES,
                 ("left_ids", "right_ids"), module) as api:
        directed(api)
        if not module:
            combinations(api)
    print("Contrastive retrieval, both directions, eight gradients and strict rejection passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main()
