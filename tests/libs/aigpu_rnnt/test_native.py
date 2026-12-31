# SPDX-License-Identifier: Apache-2.0
"""Enumerate emission times on short transcripts, independent of lattice evaluation."""

import ctypes as c
from itertools import combinations_with_replacement
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import F32, Indexed, U32, case, transform
from reference_sequence import close
from reference_spatial import uniform

LOGITS, LOG_PROBS, PROJECTED, JOINT = range(4)
ROWS, SUM, MEAN, BATCH_MEAN = range(4)
LINEAR, TANH, RELU, SILU = range(4)
WEIGHTS, BIAS, JOINT_BIAS, WINDOWS, ZERO, POST = (1 << i for i in range(6))
DIRECT, ENCODER, PREDICTOR, PROJECTION, DJOINT, DBIAS, DWEIGHTS = (1 << i for i in range(7))
NAMES = ("scores", "encoder", "predictor", "projection", "joint_bias", "bias", "weights",
         "upstream", "targets", "input_lengths", "target_lengths", "first", "stop",
         "loss", "blank_posterior", "label_posterior", "d_scores", "d_encoder",
         "d_predictor", "d_projection", "d_joint_bias", "d_bias", "d_weights")


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "classes", "targets", "hidden", "blank", "kind",
        "activation", "reduction", "flags", "gradients", "stride",
    )] + [("scale", F32), ("cap", F32), ("delay", F32), ("reserved", U32)]

    def volumes(self):
        b, t, v, u, h = self.batches, self.tokens, self.classes, self.targets + 1, self.hidden
        return (b*t*u*v, b*t*h, b*u*h, v*h, h, v, b)

    def outputs(self):
        result = {"loss": self.batches if self.reduction == ROWS else 1}
        if self.flags & POST:
            result["blank_posterior"] = result["label_posterior"] = (
                self.batches*self.tokens*(self.targets+1))
        for i, count in enumerate(self.volumes()):
            if self.gradients & (1 << i):
                result["d_" + NAMES[i]] = count
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "cells", "score_elements", "encoder_elements", "predictor_elements",
        "projection_elements", "target_elements", "loss_elements", "upstream_elements",
        "checkpoint_rows", "lattice_bytes", "joint_bytes", "adjoint_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def activate(kind, z):
    if kind == LINEAR:
        return z, 1.
    if kind == TANH:
        return math.tanh(z), 1/math.cosh(z)**2
    if kind == RELU:
        return max(z, 0.), float(z > 0.)
    sigmoid = 1/(1+math.exp(-z))
    return z*sigmoid, sigmoid*(1 + z*(1-sigmoid))


def cell(s, args, b, t, u):
    start = ((b*s.tokens+t)*(s.targets+1)+u)*s.classes
    joint = []
    if s.kind == JOINT:
        for h in range(s.hidden):
            z = (args["encoder"][(b*s.tokens+t)*s.hidden+h]
                 + args["predictor"][(b*(s.targets+1)+u)*s.hidden+h])
            if "joint_bias" in args:
                z += args["joint_bias"][h]
            joint.append(activate(s.activation, z))
        row = [math.fsum(args["projection"][k*s.hidden+h]*x
                         for h, (x, _) in enumerate(joint)) for k in range(s.classes)]
    else:
        row = args["scores"][start:start+s.classes]
    if s.kind in (LOGITS, JOINT):
        row, derivative = transform(row, args.get("bias", [0]*s.classes), s.scale, s.cap)
    else:
        derivative = [1.]*s.classes
    return row, derivative, joint


def enumerate_paths(s, args, b, cells, transcript):
    frames = args["input_lengths"][b]
    start = b*s.targets
    mass = []
    counts = {pair: [0., 0.] for pair in cells}
    for times in combinations_with_replacement(range(frames), len(transcript)):
        if s.flags & WINDOWS and any(
            not args["first"][start+i] <= t < args["stop"][start+i]
            for i, t in enumerate(times)
        ):
            continue
        edges = []
        u = 0
        for t in range(frames):
            while u < len(times) and times[u] == t:
                edges.append((t, u, transcript[u]))
                u += 1
            edges.append((t, u, s.blank))
        path = math.fsum(cells[t, u][0][k] for t, u, k in edges)
        weight = math.exp(path - s.delay*sum(times)/max(1, frames-1))
        mass.append(weight)
        for t, u, k in edges:
            counts[t, u][int(k != s.blank)] += weight
    return math.fsum(mass), counts


def reference(s, args):
    out = {name: [0.]*n for name, n in s.outputs().items()}

    def add(key, at, value):
        if key in out:
            out[key][at] += value

    for b in range(s.batches):
        n = args["target_lengths"][b]
        transcript = args["targets"][b*s.targets:b*s.targets+n]
        cells = {(t, u): cell(s, args, b, t, u) for t in range(args["input_lengths"][b])
                 for u in range(n+1)}
        mass, hits = enumerate_paths(s, args, b, cells, transcript)
        if not mass:
            case.assertTrue(s.flags & ZERO)
            continue
        idx = b if s.reduction == ROWS else 0
        factor = 1 if s.reduction in (ROWS, SUM) else 1/s.batches
        if s.reduction == MEAN:
            factor /= max(1, n)
        weight = args["weights"][b] if s.flags & WEIGHTS else 1.
        dy = args["upstream"][idx] if s.gradients else 0.
        loss = -math.log(mass)*factor
        add("loss", idx, loss*weight)
        add("d_weights", b, dy*loss)
        for (t, u), (row, slopes, joint) in cells.items():
            blank, label = (x/mass for x in hits[t, u])
            at = (b*s.tokens+t)*(s.targets+1)+u
            add("blank_posterior", at, blank)
            add("label_posterior", at, label)
            for k, logp in enumerate(row):
                grad = -blank*(k == s.blank) - label*(u < n and k == transcript[u])
                if s.kind != LOG_PROBS:
                    grad += (blank+label)*math.exp(logp)
                db = grad*slopes[k]*factor*dy*weight
                add("d_bias", k, db)
                ds = db*s.scale
                add("d_scores", at*s.classes+k, ds)
                for h, (z, slope) in enumerate(joint):
                    add("d_projection", k*s.hidden+h, ds*z)
                    dz = ds*args["projection"][k*s.hidden+h]*slope
                    add("d_encoder", (b*s.tokens+t)*s.hidden+h, dz)
                    add("d_predictor", (b*(s.targets+1)+u)*s.hidden+h, dz)
                    add("d_joint_bias", h, dz)
    return out


def check(api, shape, args, workers=7):
    info = api.plan(shape)
    case.assertEqual(info.cells, shape.batches*shape.tokens*(shape.targets+1))
    case.assertEqual(info.workspace_bytes, info.lattice_bytes + info.joint_bytes + info.adjoint_bytes)
    for field in ("score", "encoder", "predictor", "projection", "target", "upstream"):
        name = field+"s" if field in ("score", "target") else field
        case.assertEqual(getattr(info, field+"_elements"), len(args.get(name, ())))
    result = api.evaluate(shape, args, shape.outputs(), workers)
    expected = reference(shape, args)
    for key, value in result.items():
        close(value, expected[key], key)
    return result


def directed(api):
    gen = random.Random(343)
    s = Shape(1, 2, 3, 2, 2, 1, JOINT, TANH, MEAN, 63, 126, 2, .75, 1.5, .25, 0)
    args = dict(encoder=uniform(gen, 4), predictor=uniform(gen, 6), projection=uniform(gen, 6),
                joint_bias=uniform(gen, 2), bias=uniform(gen, 3), weights=[1.5], upstream=[-.75],
                targets=[2, 2], input_lengths=[2], target_lengths=[2], first=[0, 0], stop=[1, 2])
    check(api, s, args)
    args["targets"][1] = 1
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 2, 2, 1, 0, 0, PROJECTED, LINEAR, ROWS, POST, DIRECT, 1, 1, 0, 0, 0)
    args = dict(scores=[F32(math.log(p)).value for p in (.75, .25, .5, .5, .25, .75, .875, .125)],
                input_lengths=[2], target_lengths=[1], targets=[1], upstream=[1.25])
    check(api, s, args)


def combinations(api):
    gen = random.Random(5404)
    for i in range(160):
        kind = [LOGITS, LOG_PROBS, PROJECTED, JOINT, JOINT][i % 5]
        flags = gen.randint(0, 63) | ZERO
        gradients = gen.randint(0, 127)
        if kind != JOINT:
            flags &= ~JOINT_BIAS
            gradients &= DIRECT | DBIAS | DWEIGHTS
        else:
            gradients &= ~DIRECT
        if kind in (LOG_PROBS, PROJECTED):
            flags &= ~BIAS
        for bit, grad in ((WEIGHTS, DWEIGHTS), (BIAS, DBIAS), (JOINT_BIAS, DJOINT)):
            if not flags & bit:
                gradients &= ~grad
        reverse = flags & POST or gradients & ~DWEIGHTS
        b, t, v, n = 3, 4, gen.randint(2, 6), gen.randint(0, 5)
        s = Shape(b, t, v, n, gen.randint(1, 4) if kind == JOINT else 0, gen.randrange(v), kind,
                  i%4 if kind == JOINT else LINEAR, gen.randrange(4), flags, gradients,
                  gen.randint(1, t) if reverse else 0, 1, 0, gen.choice((0., 1.375)), 0)
        allowed = [k for k in range(v) if k != s.blank]
        lengths = [t, gen.randint(0, t), gen.randint(0, t)]
        counts = [n, gen.randint(0, n), gen.randint(0, n)]
        args = dict(targets=[], input_lengths=lengths, target_lengths=counts)
        for r, length in enumerate(lengths):
            for j in range(n):
                args["targets"].append(gen.choice(allowed) if j < counts[r] else 0xffffffff)
                if flags & WINDOWS:
                    left = gen.randint(0, length) if r else 0
                    right = gen.randint(left, length) if r else length
                    args.setdefault("first", []).append(left if j < counts[r] else 0xffffffff)
                    args.setdefault("stop", []).append(right if j < counts[r] else 0xffffffff)
        for j, count in enumerate(s.volumes()):
            if j < 4:
                active = (kind == JOINT) == (j != 0)
            else:
                active = flags & (1 << (6-j))
            if active:
                args[NAMES[j]] = uniform(gen, count)
        if "weights" in args:
            args["weights"] = [.625, 0., 1.5]
        if gradients:
            args["upstream"] = uniform(gen, s.outputs()["loss"])
        if kind in (LOGITS, JOINT):
            s.scale = .875
            s.cap = gen.choice((0., .25, 3.))
        else:
            scores = args["scores"]
            for start in range(0, len(scores), v):
                row, _ = transform(scores[start:start+v], [0]*v, 1, 0)
                scores[start:start+v] = [F32(x).value for x in row]
        result = check(api, s, args)
        if reverse:
            s.stride = 1
        case.assertEqual(result, check(api, s, args, 1))


def long_transcript(api):
    gen = random.Random(102)
    t, v, n = 144, 4, 29
    s = Shape(1, t, v, n, 0, 0, LOGITS, LINEAR, SUM, POST, DIRECT, 1, 1, 0, 0, 0)
    args = dict(scores=uniform(gen, t*(n+1)*v), targets=[gen.randint(1, 3) for _ in range(n)],
                input_lengths=[t], target_lengths=[n], upstream=[1.])
    result = api.evaluate(s, args, s.outputs())
    complete = api.plan(s)
    s.stride = 12
    case.assertLess(api.plan(s).lattice_bytes * 4, complete.lattice_bytes)
    case.assertEqual(api.evaluate(s, args, s.outputs()), result)
    blanks = result["blank_posterior"]
    labels = result["label_posterior"]
    close([math.fsum(blanks[i:i+n+1]) for i in range(0, len(blanks), n+1)], [1.]*t, "blanks")
    close([math.fsum(labels[j::n+1]) for j in range(n+1)], [1.]*n + [0.], "labels")
    scores = result["d_scores"]
    close([math.fsum(scores[i:i+v]) for i in range(0, len(scores), v)], [0.]*complete.cells, "scores")


def main(path, module=None):
    with Indexed(path, "aigpu_rnnt", Shape, Sizes, NAMES, NAMES[8:13], module) as api:
        directed(api)
        if module is None:
            combinations(api)
            long_transcript(api)
    print("RNN-T edge marginals, joint and direct gradients, rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
