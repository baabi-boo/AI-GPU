# SPDX-License-Identifier: Apache-2.0
"""Independent scalar reverse tape for both directions and each gate convention."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_scalar import Tape
from reference_sequence import F32, U32, Protocol, case, close, ok
from reference_spatial import uniform

X, WI, WH, BI, BH, INITIAL, PEEP, WP, BP, XS, HS = range(11)
TANH, RELU, AFTER, BEFORE, LSTM, COUPLED = range(6)
ENABLED, RESET, FINAL, TERMINAL, RECOMPUTE = 1, 2, 4, 8, 16


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "input", "hidden", "projection", "cell", "direction",
        "optional", "gradients", "controls",
    )] + [(name, F32) for name in ("forget_bias", "cell_clip", "projection_clip")]

    @property
    def d(self):
        return 2 if self.direction == 2 else 1

    @property
    def width(self):
        return self.projection or self.hidden

    @property
    def gates(self):
        return (1, 1, 3, 3, 4, 3)[self.cell]

    @property
    def state(self):
        return self.width + (self.hidden if self.cell >= LSTM else 0)

    @property
    def count(self):
        return self.batches * self.tokens * self.d * self.width

    @property
    def terminal(self):
        return self.batches * self.d * self.state

    def sources(self, seed):
        gen = random.Random(seed)
        b, t, i, h, p, d = self.batches, self.tokens, self.input, self.hidden, self.width, self.d
        n = d*self.gates*h
        counts = (b*t*i, n*i, n*p, n, n, self.terminal, n-d*h, d*p*h, d*p, b*d*i, b*d*p)
        args = {j: uniform(gen, size) for j, size in enumerate(counts) if (self.optional | 7) & (1 << j)}
        if self.gradients:
            args["upstream"] = uniform(gen, self.count)
        if self.controls & TERMINAL:
            args["final_upstream"] = uniform(gen, self.terminal)
        if self.controls & ENABLED:
            args["enabled"] = [int(gen.random() < .8) for _ in range(b*t)]
        if self.controls & RESET:
            args["reset"] = [int(gen.random() < .2) for _ in range(d*b*t)]
        return args


def tanh(x):
    y = math.tanh(float(x))
    return x.unary(y, 1 - y*y)


def clip(x, limit):
    if limit and abs(float(x)) >= limit:
        return x.unary(math.copysign(limit, float(x)), 0.)
    return x


def mul(x, factors):
    return [u*v for u, v in zip(x, factors)] if factors else x


def reference(s, sources):
    tape = Tape()
    args = {i: [tape.leaf(x) for x in values] for i, values in sources.items() if isinstance(i, int)}
    h, p = s.hidden, s.width
    result = [0.] * s.count
    final = []

    def load(i, row, width, value=0.):
        if i not in args:
            return [value]*width
        return args[i][row*width:(row+1)*width]

    def affine(x, op, bias, group, units):
        first = group*units
        b = load(bias, group, units)
        return [v + sum(u*w for u, w in zip(x, load(op, first+j, len(x)))) for j, v in enumerate(b)]

    for direction in range(s.d):
        reverse = s.direction == 1 or direction == 1
        for batch in range(s.batches):
            stream = direction*s.batches + batch
            initial = load(INITIAL, stream, s.state)
            previous, cell = initial[:p], initial[p:]
            for time in (reversed(range(s.tokens)) if reverse else range(s.tokens)):
                row = batch*s.tokens + time
                if "enabled" in sources and not sources["enabled"][row]:
                    continue
                if "reset" in sources and sources["reset"][stream*s.tokens + time]:
                    previous = [0.]*p
                    cell = [0.]*(s.state - p)
                x = mul(load(X, row, s.input), load(XS, stream, s.input, 1))
                scaled = mul(previous, load(HS, stream, p, 1))
                raw = []
                for gate in range(s.gates):
                    bank = direction*s.gates + gate
                    a = affine(x, WI, BI, bank, h)
                    state = scaled
                    if gate == 2 and s.cell == BEFORE:
                        state = mul(state, [z.sigmoid() for z in raw[0]])
                    b = affine(state, WH, BH, bank, h)
                    if gate == 2 and s.cell == AFTER:
                        b = mul(b, [z.sigmoid() for z in raw[0]])
                    raw.append([u+v for u, v in zip(a, b)])
                if s.cell == RELU:
                    output = [z if float(z) > 0 else 0. for z in raw[0]]
                elif s.cell == TANH:
                    output = [tanh(z) for z in raw[0]]
                elif s.cell in (AFTER, BEFORE):
                    updates = [z.sigmoid() for z in raw[1]]
                    output = [gate*u + (1-gate)*tanh(z)
                              for gate, u, z in zip(updates, previous, raw[2])]
                else:
                    f = int(s.cell == LSTM)

                    def peephole(j):
                        return load(PEEP, direction*(s.gates-1)+j, h)

                    forget = [(z+w*v+s.forget_bias).sigmoid()
                              for z, w, v in zip(raw[f], peephole(f), cell)]
                    if s.cell == COUPLED:
                        drive = [1-z for z in forget]
                    else:
                        drive = [(z+w*v).sigmoid() for z, w, v in zip(raw[0], peephole(0), cell)]
                    cell = [clip(a*v + b*tanh(z), s.cell_clip)
                            for a, b, v, z in zip(forget, drive, cell, raw[-2])]
                    output = [tanh(v)*(z+w*v).sigmoid() for z, w, v in zip(raw[-1], peephole(f+1), cell)]
                    if s.projection:
                        output = [clip(y, s.projection_clip) for y in affine(output, WP, BP, direction, p)]
                previous = output
                start = (row*s.d + direction)*p
                result[start:start+p] = output
            final.extend(previous + cell)
    tape.pullback(result + final, sources.get("upstream", [0.]*s.count)
                  + sources.get("final_upstream", [0.]*s.terminal))
    expected = {"result": list(map(float, result)), "final_state": list(map(float, final))}
    expected.update({i: [v.grad for v in values] for i, values in args.items()})
    return expected


def verify(api, s, seed, sources=None):
    args = sources or s.sources(seed)
    expected = reference(s, args)
    results = {"result": s.count}
    if s.controls & FINAL:
        results["final_state"] = s.terminal
    actual = api.evaluate(s, args, results, seed % 9 + 1)
    for key in actual:
        close(actual[key], expected[key], (s.cell, s.direction, seed, key))
    if s.gradients and not api.image:
        size = api.counts()
        ok(api.lib, api.requirements(s, size))
        s.controls ^= RECOMPUTE
        case.assertEqual(actual, api.evaluate(s, args, results, 1))
        copy = api.counts()
        ok(api.lib, api.requirements(s, copy))
        s.controls ^= RECOMPUTE
        features = s.hidden * (s.gates + int(s.cell in (BEFORE, AFTER)))
        case.assertEqual(abs(size.workspace_bytes - copy.workspace_bytes),
                         8 * s.d*s.batches*(s.tokens-1)*features)


def directed(api):
    shape = Shape(1, 3, 2, 2, 1, LSTM, 2, 2040, 2047, 31, .35, .4, .3)
    args = shape.sources(245)
    args["enabled"] = [1, 0, 1]
    args["reset"] = [0, 1, 0, 1, 0, 0]
    verify(api, shape, 245, args)
    shape = Shape(1, 2, 1, 2, 0, AFTER, 1, 56, 63, FINAL | TERMINAL, 0, 0, 0)
    verify(api, shape, 386)


def sweep(api):
    gen = random.Random(157)
    for i in range(104):
        kind = i % 6
        hidden = gen.randint(1, 4)
        projection = gen.randint(1, hidden) if kind >= LSTM and i % 5 else 0
        optional = 2040 if i % 3 else gen.randrange(1 << 11) & 2040
        if kind < LSTM:
            optional &= ~(1 << PEEP)
        if projection:
            optional |= 1 << WP
        else:
            optional &= ~((1 << WP) | (1 << BP))
        mask = gen.choice((2047, 1 << (i % 11), gen.randrange(1 << 11)))
        gradients = mask & (optional | 7)
        controls = gen.randrange(8)
        if gradients and controls & FINAL and i % 4:
            controls |= TERMINAL
        shape = Shape(gen.randint(1, 3), gen.randint(1, 6), gen.randint(1, 4), hidden, projection,
                      kind, i//6 % 3, optional, gradients, controls, .5 if kind >= LSTM else 0,
                      .43 if kind >= LSTM and i % 4 else 0, .19 if projection and i % 3 else 0)
        verify(api, shape, i)


def main(path, image=None):
    with Protocol(path, "aigpu_recurrent", Shape, 11, image) as api:
        directed(api)
        if not image:
            sweep(api)
    print("Projected bidirectional LSTM, reverse GRU and terminal gradients passed", "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])
