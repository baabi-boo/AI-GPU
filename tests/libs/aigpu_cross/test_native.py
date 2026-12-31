# SPDX-License-Identifier: Apache-2.0
"""Compare grouped cross-attention with a scalar differentiation tape."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_scalar import Tape
from reference_sequence import F32, U32, case, close
from reference_spatial import Planes, uniform

X, MEMORY, WQ, WK, WV, WO, BQ, BK, BV, BO, XG, MG, HEAD, SLOPE, ADD, GAIN = range(16)
SHARED, RMS_X, RMS_M, QUERIES, KEYS, VISIBLE, KEEP, RECOMPUTE = (1 << i for i in range(8))
ALL = (1 << 32) - 1
MASKS = ("queries", "keys", "visible", "keep")


class Sizes(c.Structure):
    _fields_ = [("elements", c.c_uint64*16)] + [(name, c.c_uint64) for name in (
        "result_elements", "query_bytes", "key_bytes", "visible_bytes", "keep_bytes",
        "projection_bytes", "row_bytes", "context_bytes", "adjoint_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]
    final_elements = 0


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "queries", "keys", "input", "memory", "output", "heads", "groups", "depth", "values",
        "optional", "gradients", "controls", "left", "right",
    )] + [("offset", c.c_int32)] + [(name, F32) for name in ("scale", "cap", "epsilon", "multiplier")]

    @property
    def total(self):
        return self.batches*self.queries*self.output

    @property
    def banks(self):
        return 1 if self.controls & SHARED else self.batches

    def sources(self, seed):
        gen = random.Random(seed)
        h, g, d, v = self.heads, self.groups, self.depth, self.values
        n = self.batches*self.queries
        counts = (n*self.input, self.banks*self.keys*self.memory, h*d*self.input,
                  g*d*self.memory, g*v*self.memory, self.output*h*v, h*d, g*d, g*v,
                  self.output, self.input, self.memory, h, h, self.total, self.output)
        args = {i: uniform(gen, length) for i, length in enumerate(counts)
                if (self.optional | 63) & (1 << i)}
        if HEAD in args:
            args[HEAD] = [F32(1 + x).value for x in args[HEAD]]
        if self.gradients:
            args["upstream"] = uniform(gen, self.total)
        for name, flag, size in zip(MASKS, (QUERIES, KEYS, VISIBLE, KEEP),
                                    (n, self.batches*self.keys, n*self.keys, n*h*self.keys)):
            if self.controls & flag:
                args[name] = [int(gen.random() < .74) for _ in range(size)]
        return args


def normalize(row, epsilon, gains):
    v = sum(x*x for x in row) / len(row) + epsilon
    r = math.sqrt(float(v))
    rms = v.unary(r, .5/r)
    return [x/rms * (gains[i] if gains else 1) for i, x in enumerate(row)]


def linear(x, matrix, intercept):
    n = len(x)
    result = []
    for i in range(len(matrix)//n):
        dot = sum(u*w for u, w in zip(x, matrix[i*n:(i+1)*n]))
        result.append(dot + intercept[i] if intercept else dot)
    return result


def project(s, variables, which):
    query = which == WQ
    xs = variables[X if query else MEMORY]
    width = s.input if query else s.memory
    result = []
    for start in range(0, len(xs), width):
        x = xs[start:start+width]
        if s.controls & (RMS_X if query else RMS_M):
            x = normalize(x, s.epsilon, variables.get(XG if query else MG))
        result.append(linear(x, variables[which], variables.get({WQ: BQ, WK: BK, WV: BV}[which])))
    return result


def reference(s, inputs):
    tape = Tape()
    args = {i: [tape.leaf(v) for v in values] for i, values in inputs.items() if isinstance(i, int)}
    q, k, v = [project(s, args, matrix) for matrix in (WQ, WK, WV)]

    def active(name, i):
        return name not in inputs or inputs[name][i]

    def head(b, t, h):
        token = b*s.queries+t
        row = token*s.heads+h
        group = h // (s.heads // s.groups)
        begin = h*s.depth
        keys = {}
        for j in range(s.keys):
            delta = j - t - s.offset
            if not -s.left <= delta <= s.right or not active("keys", b*s.keys+j):
                continue
            if not active("visible", token*s.keys+j):
                continue
            source = (b % s.banks)*s.keys+j
            dot = sum(q[token][begin+i] * k[source][group*s.depth+i] for i in range(s.depth))
            score = s.scale * dot
            if HEAD in args:
                score *= args[HEAD][h]
            if SLOPE in args:
                score += args[SLOPE][h] * delta
            if s.cap:
                z = math.tanh(float(score)/s.cap)
                score = score.unary(s.cap*z, 1 - z*z)
            keys[j] = score
        result = [0.]*s.values
        if keys:
            peak = max(float(z) for z in keys.values())
            weights = {j: (z - peak).exp() for j, z in keys.items()}
            total = sum(weights.values())
            for j, w in weights.items():
                if not active("keep", row*s.keys+j):
                    continue
                prob = w/total * (s.multiplier or 1)
                source = (b % s.banks)*s.keys+j
                for f in range(s.values):
                    result[f] += prob * v[source][group*s.values+f]
        return result

    outputs = []
    for token in range(s.batches*s.queries):
        if not active("queries", token):
            outputs.extend([0.] * s.output)
            continue
        b, t = divmod(token, s.queries)
        context = [z for h in range(s.heads) for z in head(b, t, h)]
        values = linear(context, args[WO], args.get(BO))
        for j, z in enumerate(values):
            if GAIN in args:
                z *= args[GAIN][j]
            if ADD in args:
                z += args[ADD][token*s.output+j]
            outputs.append(z)
    tape.pullback(outputs, inputs.get("upstream", [0.]*s.total))
    expected = {i: [x.grad for x in xs] for i, xs in args.items()}
    expected["result"] = [float(y) for y in outputs]
    return expected


def verify(api, s, seed, inputs=None):
    args = inputs or s.sources(seed)
    plan = api.plan(s)
    n = s.batches*s.queries
    m = s.banks*s.keys
    planes = (n*s.heads*s.depth, m*s.groups*s.depth, m*s.groups*s.values)
    projected = sum(planes) * 8
    case.assertEqual(plan.projection_bytes, 0 if s.controls & RECOMPUTE else projected)
    case.assertEqual(plan.context_bytes, n*s.heads*s.values*16)
    case.assertEqual(plan.workspace_bytes, plan.context_bytes + plan.projection_bytes
                     + plan.row_bytes + plan.adjoint_bytes)
    case.assertEqual([len(args.get(mask, ())) for mask in MASKS],
                     [plan.query_bytes, plan.key_bytes, plan.visible_bytes, plan.keep_bytes])
    expected = reference(s, args)
    actual = api.evaluate(s, args, {"result": s.total}, 2 + seed % 9)
    for key in actual:
        close(actual[key], expected[key], (seed, key))
    if not api.image:
        s.controls ^= RECOMPUTE
        other = api.evaluate(s, args, {"result": s.total}, 1)
        case.assertEqual(actual, other)
        case.assertEqual(abs(api.plan(s).device_bytes - plan.device_bytes), projected)
        s.controls ^= RECOMPUTE


def directed(api):
    s = Shape(2, 2, 3, 2, 3, 2, 2, 1, 2, 2, 0xffc0, 0xffff, 127,
              ALL, 0, 1, .71, 1.7, .006, 1.5)
    args = s.sources(392)
    args["queries"] = [1, 0, 1, 1]
    args["keys"] = [1, 1, 0, 0, 1, 1]
    args["visible"] = [1]*6 + [0]*3 + [1]*3
    args["keep"] = [1, 0, 1, 1, 1, 1]*4
    verify(api, s, 392, args)
    args[HEAD][0] = -1
    api.evaluate(s, args, {"result": s.total}, reject=True)
    s = Shape(1, 1, 2, 1, 1, 2, 1, 1, 1, 2, 0, 3, RECOMPUTE,
              1, ALL, 0, .5, 0, 0, 0)
    verify(api, s, 52)


def sweep(api):
    rng = random.Random(980)
    for i in range(65):
        controls = rng.randrange(128)
        optional = 0xffc0 if i % 4 else rng.randrange(0x10000) & 0xffc0
        if not controls & RMS_X:
            optional &= ~(1 << XG)
        if not controls & RMS_M:
            optional &= ~(1 << MG)
        gradients = rng.choice((0xffff, 1 << (i % 16), rng.randrange(0xffff))) & (optional | 63)
        groups = rng.randint(1, 3)
        heads = groups * (1 + i % 2)
        s = Shape(rng.randint(1, 3), 1+i%3, 2+i%4, 4, 3, 3, heads, groups, 3, 2,
                  optional, gradients, controls, rng.choice([0, 2, ALL]), rng.choice([0, 1, ALL]),
                  rng.randint(-1, 2), .58, .37 if i % 2 else 0, .04 if controls & 6 else 0,
                  1.8 if controls & KEEP else 0)
        verify(api, s, i)


def main(path, image=None):
    with Planes(path, "aigpu_cross", Shape, 16, Sizes, image, masks=MASKS) as api:
        directed(api)
        if not image:
            sweep(api)
    print("Grouped cross-attention, all projection pullbacks and rollback passed", "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
