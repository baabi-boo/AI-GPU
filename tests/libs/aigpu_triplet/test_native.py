# SPDX-License-Identifier: Apache-2.0
"""Exhaustive triplet selection and a dense transpose over independently generated examples."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import Indexed, F32, U32, case
from reference_sequence import close

DROP = (1 << 32)-1
NAMES = ("input", "margin", "metric", "weights", "upstream", "labels", "groups", "tuples",
         "loss", "report", "d_input", "d_metric", "d_weights", "d_margin")


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "rows", "features", "items", "mining", "distance", "reduction", "flags", "gradients",
    )] + [("epsilon", F32), ("temperature", F32)]

    def outputs(self):
        out = {"loss": 1}
        if self.flags & 64:
            out["report"] = 8*self.items
        for j, size in enumerate((self.rows*self.features, self.features, self.items,
                                  self.items if self.flags & 4 else 1)):
            if self.gradients & (1 << j):
                out[NAMES[10+j]] = size
        return out


class Sizes(c.Structure):
    _fields_ = [(key, c.c_uint64) for key in (
        "input_elements", "margin_elements", "label_elements", "tuple_elements", "report_elements",
        "normalization_bytes", "selection_bytes", "incidence_bytes", "adjoint_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def generate(s, rng):
    def vec(n, low=0.):
        return [F32(rng.uniform(low, 1.25)).value for _ in range(n)]

    args = {"input": vec(s.rows*s.features, -1.25), "margin": vec(s.items if s.flags & 4 else 1)}
    if s.flags & 1:
        args["metric"] = vec(s.features)
    if s.flags & 2:
        args["weights"] = vec(s.items)
    if s.gradients:
        args["upstream"] = vec(1, -1)
    if s.mining:
        args["labels"] = [j//2 for j in range(s.rows-1)] + [DROP-1]
        if s.flags & 16:
            args["groups"] = [j % 2 for j in range(s.rows)]
    else:
        args["tuples"] = sum((rng.sample(range(s.rows), 3) for _ in range(s.items)), [])
    return args


def select(s, args, i, matrix):
    if not s.mining:
        return args["tuples"][i*3:i*3+3]
    labels = args["labels"]
    groups = args.get("groups", list(range(s.rows)))
    if labels[i] >= DROP-1:
        return None
    pos = [j for j, label in enumerate(labels) if label == labels[i] and groups[i] != groups[j]]
    neg = [j for j, label in enumerate(labels) if label != labels[i] and label != DROP]
    if not pos or not neg:
        return None
    p = max(pos, key=matrix[i].__getitem__)
    distances = [min(a, b) if s.flags & 8 else a for a, b in zip(matrix[i], matrix[p])]
    if s.mining == 1:
        return i, p, min(neg, key=distances.__getitem__)
    allowed = [j for j in neg if distances[j] > matrix[i][p]]
    if allowed:
        return i, p, min(allowed, key=distances.__getitem__)
    if s.mining == 2:
        return i, p, max(neg, key=distances.__getitem__)
    return None


def oracle(s, args):
    n, d = s.rows, s.features
    x = [args["input"][i*d:i*d+d] for i in range(n)]
    metric = args.get("metric", [1.]*d)
    weights = args.get("weights", [1.]*s.items)
    norm = [math.sqrt(sum(v*v for v in row)+s.epsilon) if s.epsilon else 1. for row in x]
    vectors = [[z/length for z in row] for row, length in zip(x, norm)]
    exponent = 1 if s.distance == 2 else 2

    def distance(a, b):
        total = sum(w*abs(u-v)**exponent for u, v, w in zip(a, b, metric))
        return math.sqrt(total) if s.distance == 1 else total

    distances = [[distance(a, b) for a in vectors] for b in vectors]
    outputs = {name: [0.]*size for name, size in s.outputs().items()}
    dx = [[0.]*d for _ in range(n)]
    dm = [0.]*d
    report = []
    count = 0
    for i in range(s.items):
        chosen = select(s, args, i, distances)
        if not chosen or chosen[0] == DROP:
            report.extend([-1, -1, -1, 0, 0, 0, 0, 0])
            continue
        a, p, b = chosen
        swap = bool(s.flags & 8 and distances[p][b] < distances[a][b])
        origin = p if swap else a
        pos, neg = distances[a][p], distances[origin][b]
        j = i if s.flags & 4 else 0
        gap = args["margin"][j]+pos-neg
        if s.temperature:
            slope = 1/(1+math.exp(-gap/s.temperature))
            loss = s.temperature*math.log1p(math.exp(gap/s.temperature))
        else:
            slope = int(gap > 0)
            loss = max(gap, 0)
        report.extend([a, p, b, int(swap), pos, neg, loss, int(slope > 0)])
        count += s.reduction != 2 or slope > 0
        outputs["loss"][0] += weights[i]*loss
        if "d_margin" in outputs:
            outputs["d_margin"][j] += weights[i]*slope
        if "d_weights" in outputs:
            outputs["d_weights"][i] = loss
        for first, last, signed in ((a, p, 1), (origin, b, -1)):
            alpha = signed*weights[i]*slope
            if s.distance == 1:
                alpha = .5*alpha/distances[first][last] if distances[first][last] else 0.
            for k in range(d):
                v = vectors[first][k]-vectors[last][k]
                dm[k] += alpha*abs(v)**exponent
                delta = alpha*metric[k]*(2*v if exponent == 2 else (v > 0)-(v < 0))
                dx[first][k] += delta
                dx[last][k] -= delta
    if "report" in outputs:
        outputs["report"] = report
    if "d_metric" in outputs:
        outputs["d_metric"] = dm
    if "d_input" in outputs:
        for i, row in enumerate(dx):
            inner = sum(u*g for u, g in zip(vectors[i], row)) if s.epsilon else 0.
            for k in range(d):
                outputs["d_input"][i*d+k] = (row[k]-inner*vectors[i][k])/norm[i]
    denominator = count if count and s.reduction else 1.
    outputs["loss"][0] /= denominator
    for name, values in outputs.items():
        if name.startswith("d_"):
            outputs[name] = [z*args["upstream"][0]/denominator for z in values]
    return outputs


def check(api, s, args):
    actual = api.evaluate(s, args, s.outputs())
    for name, values in oracle(s, args).items():
        close(actual[name], values, (name, s.flags, s.mining, s.distance, s.reduction))
    if not api.handle:
        case.assertEqual(actual, api.evaluate(s, args, s.outputs(), workers=1))


def main():
    image = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    rng = random.Random(8473)
    with Indexed(Path(sys.argv[1]).resolve(), "aigpu_triplet", Shape, Sizes, NAMES,
                 ("labels", "groups", "tuples"), image) as api:
        s = Shape(5, 2, 5, 2, 1, 1, 95, 15, .02, .5)
        check(api, s, generate(s, rng))
        s = Shape(3, 2, 3, 0, 2, 2, 72, 9)
        args = generate(s, rng)
        args["tuples"][:3] = [DROP]*3
        check(api, s, args)
        args["tuples"][1] = 2
        api.evaluate(s, args, s.outputs(), reject=True)
        if not image:
            for i in range(250):
                flags = rng.randrange(32 if i % 4 else 16) | 64
                n = rng.randint(4, 10)
                g = rng.randrange(16) & (9 | ((flags & 3) << 1))
                s = Shape(n, rng.randint(1, 5), n if i%4 else 17, i%4, i%3, i//3%3, flags,
                          g, rng.choice([0, .025]), rng.choice([0, .5]))
                check(api, s, generate(s, rng))
    print("Triplet mining, sparse incidence pullbacks and malformed triples passed",
          "RV64" if image else "host")


if __name__ == "__main__":
    main()
