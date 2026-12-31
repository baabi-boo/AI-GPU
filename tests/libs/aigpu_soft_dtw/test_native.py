# SPDX-License-Identifier: Apache-2.0
"""Compare dynamic time warping and all derivatives with complete enumeration of tiny paths."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import Indexed, F32, U32, case
from reference_sequence import close

LENGTHS, MASK, METRIC, GAPS, WEIGHTS, ALIGNMENT, ZERO, NORMAL, ABSOLUTE = (
    1 << i for i in range(9)
)
NAMES = ("left", "right", "gamma", "metric", "gaps", "weights", "upstream", "left_lengths",
         "right_lengths", "mask", "loss", "alignment", "d_left", "d_right", "d_metric",
         "d_gaps", "d_weights", "d_gamma")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "left_frames", "right_frames", "features", "radius", "flags", "gradients",
        "reduction",
    )]

    def sizes(self):
        return (self.batches*self.features*self.left_frames,
                self.batches*self.features*self.right_frames,
                self.features, 2, self.batches, 1)

    def outputs(self):
        result = {"loss": 1 if self.reduction else self.batches}
        if self.flags & ALIGNMENT:
            result["alignment"] = self.batches*self.left_frames*self.right_frames
        for bit, size in enumerate(self.sizes()):
            if self.gradients & (1 << bit):
                result[NAMES[12+bit]] = size
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "left_elements", "right_elements", "cells", "loss_elements", "alignment_elements",
        "rolling_bytes", "transition_bytes", "adjoint_bytes", "partial_bytes", "workspace_bytes",
        "staging_bytes", "device_bytes",
    )]


def samples(s, rng, gamma):
    def vector(n, low=0):
        return [F32(rng.uniform(low, 1)).value for _ in range(n)]

    a, b, d, _, n, _ = s.sizes()
    result = {"left": vector(a, -1), "right": vector(b, -1), "gamma": [F32(gamma).value]}
    if s.flags & LENGTHS:
        result["left_lengths"] = [rng.randint(0, s.left_frames) for _ in range(n)]
        result["right_lengths"] = [rng.randint(0, s.right_frames) for _ in range(n)]
    if s.flags & MASK:
        result["mask"] = [int(rng.random() > .12) for _ in range(n*s.left_frames*s.right_frames)]
    if s.flags & METRIC:
        result["metric"] = vector(d)
    if s.flags & GAPS:
        result["gaps"] = vector(2)
    if s.flags & WEIGHTS:
        result["weights"] = vector(n)
    if s.gradients:
        result["upstream"] = vector(1 if s.reduction else n, -1)
    return result


def paths(i, j, allowed):
    """Reverse recursion fixes hard tie order without sharing dynamic program state."""
    if i == j == -1:
        yield (), 0, 0
        return
    if min(i, j) < 0 or not allowed(i, j):
        return
    for a, b in ((1, 1), (1, 0), (0, 1)):
        for tail, l, r in paths(i-a, j-b, allowed):
            yield tail + ((i, j),), l+(1-b), r+(1-a)


def oracle(s, args):
    B, L, R, D = s.batches, s.left_frames, s.right_frames, s.features
    gamma = args["gamma"][0]
    metric = args.get("metric", [1.]*D)
    gaps = args.get("gaps", [0., 0.])
    power = 1 if s.flags & ABSOLUTE else 2
    result = {key: [0.]*size for key, size in s.outputs().items()}

    def add(name, index, value):
        if name in result:
            result[name][index] += value

    for b in range(B):
        n = args.get("left_lengths", [L]*B)[b]
        m = args.get("right_lengths", [R]*B)[b]
        weight = args.get("weights", [1.]*B)[b]
        out = 0 if s.reduction else b
        divisor = B if s.reduction == 2 else 1
        if s.flags & NORMAL:
            divisor *= max(1, n+m)
        seed = args.get("upstream", [1.]*B)[out]/divisor

        def permitted(i, j):
            return abs(i-j) <= s.radius and ("mask" not in args or args["mask"][(b*L+i)*R+j])

        def delta(i, j, d):
            return args["left"][(b*L+i)*D+d] - args["right"][(b*R+j)*D+d]

        choices = list(paths(n-1, m-1, permitted))
        if not choices:
            case.assertTrue(s.flags & ZERO)
            continue
        costs = [sum(metric[d]*abs(delta(i, j, d))**power for i, j in sites for d in range(D))
                 + gaps[0]*u + gaps[1]*v for sites, u, v in choices]
        best = min(costs)
        if gamma:
            masses = [math.exp((best-c)/gamma) for c in costs]
            total = math.fsum(masses)
            p = [mass/total for mass in masses]
            value = best - gamma*math.log(total)
            entropy = -math.fsum(q*math.log(q) for q in p if q)
            add("d_gamma", 0, -seed*weight*entropy)
        else:
            value = best
            p = [0.]*len(costs)
            p[costs.index(best)] = 1
        add("loss", out, weight*value/divisor)
        add("d_weights", b, seed*value)
        for probability, (sites, u, v) in zip(p, choices, strict=True):
            term = seed*weight*probability
            add("d_gaps", 0, term*u)
            add("d_gaps", 1, term*v)
            for i, j in sites:
                add("alignment", (b*L+i)*R+j, probability)
                for d in range(D):
                    x = delta(i, j, d)
                    slope = 2*x if power == 2 else (x > 0)-(x < 0)
                    dx = term*metric[d]*slope
                    add("d_metric", d, term*abs(x)**power)
                    add("d_left", (b*L+i)*D+d, dx)
                    add("d_right", (b*R+j)*D+d, -dx)
    return result


def check(api, s, args):
    actual = api.evaluate(s, args, s.outputs())
    for key, expected in oracle(s, args).items():
        close(actual[key], expected, (key, s.flags, s.gradients, s.reduction))
    if not api.handle:
        case.assertEqual(actual, api.evaluate(s, args, s.outputs(), workers=1))


def directed(api):
    s = Shape(2, 3, 3, 2, 2, 255, 63, 2)
    args = samples(s, random.Random(882), .75)
    args.update(left_lengths=[3, 1], right_lengths=[2, 3], mask=[1]*18)
    args["mask"][3] = 0
    args["mask"][-1] = 5
    check(api, s, args)
    args["mask"][1] = 2
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 3, 2, 1, 2, ALIGNMENT | ABSOLUTE, 3, 0)
    check(api, s, {"left": [1, 1, 3], "right": [1, 3], "gamma": [0], "upstream": [1]})


def combinations(api):
    rng = random.Random(771)
    for i in range(320):
        flags = rng.randrange(512) | ZERO
        valid = (flags & 28) | 3 | (32 if i%4 else 0)
        g = valid & rng.randrange(64) if i % 7 else 0
        s = Shape(rng.randint(1, 3), rng.randint(1, 5), rng.randint(1, 5), rng.randint(1, 4),
                  rng.choice([0, 1, 2, 5]), flags, g, i%3)
        args = samples(s, rng, rng.choice([.01, .125, .5, 5]) if i%4 else 0)
        check(api, s, args)
    s = Shape(1, 3, 4, 2, 5, 60, 63, 1)
    args = samples(s, rng, 1.)
    for key in ("metric", "weights", "gamma", "gaps"):
        bad = dict(args)
        bad[key] = [-1.]+args[key][1:]
        api.evaluate(s, bad, s.outputs(), reject=True)


def main():
    image = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    with Indexed(Path(sys.argv[1]).resolve(), "aigpu_soft_dtw", Shape, Sizes, NAMES,
                 ("left_lengths", "right_lengths", "mask"), image) as api:
        directed(api)
        if not image:
            combinations(api)
    print("Soft DTW, hard paths, six derivatives, masks and rollback passed",
          "RV64" if image else "host")


if __name__ == "__main__":
    main()
