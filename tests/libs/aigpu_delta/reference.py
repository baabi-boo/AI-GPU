# SPDX-License-Identifier: Apache-2.0
"""Dense recurrence oracle over Python lists of state matrices."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Protocol, U32, case, close

Q, K, V, BETA, DECAY, VALUE_DECAY, GATE, INITIAL, LOG_A, BIAS = range(10)
NQ, NK, SIGMOID, KEY_DECAY, SOFTPLUS, ADDITIVE, SILU, ENABLED, RESET, FINAL, DFINAL = (
    1 << i for i in range(11)
)
ALL = (1 << 10)-1
OPTIONAL = ALL ^ 7
FULL = (1 << 11)-1


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "heads", "groups", "keys", "values",
        "optional", "gradients", "controls", "checkpoint",
    )] + [("scale", F32), ("epsilon", F32)]

    @property
    def decays(self):
        return self.keys if self.controls & KEY_DECAY else 1

    def dimensions(self):
        count = self.batches * self.tokens
        q = count * self.groups * self.keys
        samples = count * self.heads
        v = samples * self.values
        state = self.batches * self.heads * self.keys * self.values
        return (q, q, v, samples, samples * self.decays, v, v, state, self.heads, self.heads)

    def results(self):
        result = {"result": self.dimensions()[V]}
        if self.controls & FINAL:
            result["final_state"] = self.dimensions()[INITIAL]
        return result


def source(shape, seed):
    rng = random.Random(seed)

    def array(n, lo=-.7, hi=.7):
        return [F32(rng.uniform(lo, hi)).value for _ in range(n)]

    data = {}
    for i, size in enumerate(shape.dimensions()):
        if i >= 3 and not shape.optional & (1 << i):
            continue
        if i == VALUE_DECAY or (i == DECAY and not shape.controls & SOFTPLUS):
            data[i] = array(size, -.9, -.1)
        elif i == BETA and not shape.controls & SIGMOID:
            data[i] = array(size, .05, 1.85)
        else:
            data[i] = array(size)
    steps = shape.batches * shape.tokens
    if shape.controls & ENABLED:
        data["enabled"] = [int((i+seed) % 4 != 2) for i in range(steps)]
    if shape.controls & RESET:
        data["reset"] = [int(i % shape.tokens in (2, 5)) for i in range(steps)]
    if shape.gradients:
        data["upstream"] = array(shape.dimensions()[V])
    if shape.controls & DFINAL:
        data["final_upstream"] = array(shape.dimensions()[INITIAL])
    return data


def sigmoid(x):
    return 1/(1+math.exp(-x))


def oracle(s, data):
    output = {key: [0.] * size for key, size in s.results().items()}
    for i, count in enumerate(s.dimensions()):
        if s.gradients & (1 << i):
            output[i] = [0.] * count

    def add(key, index, value):
        if key in output:
            output[key][index] += value

    def read(key, index, alternate=0.):
        return data[key][index] if key in data else alternate

    def feature(key, base):
        x = data[key][base:base+s.keys]
        if (NQ if key == Q else NK) & s.controls:
            norm = math.sqrt(math.fsum(y*y for y in x) + s.epsilon)
            return [y/norm for y in x], norm
        return x, None

    def adjoint(key, base, values, gradient):
        if key not in output:
            return
        x, norm = values
        if norm is None:
            for i, g in enumerate(gradient):
                add(key, base + i, g)
        else:
            dot = math.fsum(z*g for z, g in zip(x, gradient))
            for i, g in enumerate(gradient):
                add(key, base + i, (g - x[i]*dot)/norm)

    def gate(p):
        a = read(GATE, p, 1.)
        if s.controls & SILU:
            y = sigmoid(a)
            return y*a, y*(1+(1-y)*a)
        return a, 1.

    def row_decay(h, index):
        z = read(DECAY, index)
        if s.controls & SOFTPLUS:
            dt = z + read(BIAS, h)
            rate = -math.exp(read(LOG_A, h))
            log_retention = rate * math.log1p(math.exp(dt))
            return log_retention, rate * sigmoid(dt), log_retention
        return z, 1., 0.

    d, v = s.keys, s.values
    D, W = range(d), range(v)
    for b in range(s.batches):
        for h in range(s.heads):
            base = (b*s.heads+h)*d*v
            state = [[read(INITIAL, base+i*v+j) for j in W] for i in D]
            tape = []
            for t in range(s.tokens):
                row = b*s.tokens+t
                if not read("enabled", row, 1):
                    continue
                sample = row*s.heads + h
                vi = sample*v
                qi = (row*s.groups + h*s.groups//s.heads)*d
                ri = sample*s.decays
                q, _ = feature(Q, qi)
                k, _ = feature(K, qi)
                beta = read(BETA, sample, 1.)
                if s.controls & SIGMOID:
                    beta = sigmoid(beta)
                reset = read("reset", row)
                retained = [[math.exp(row_decay(h, ri+i % s.decays)[0] + read(VALUE_DECAY, vi+j))
                             for j in W] for i in D]
                p = [[0. if reset else state[i][j]*retained[i][j] for j in W] for i in D]
                prediction = [0.]*v
                if not s.controls & ADDITIVE:
                    prediction = [sum(k[i]*p[i][j] for i in D) for j in W]
                residual = [data[V][vi+j] - prediction[j] for j in W]
                state = [[p[i][j] + beta*k[i]*residual[j] for j in W] for i in D]
                for j in W:
                    value = s.scale*sum(q[i]*state[i][j] for i in D)
                    gain, slope = gate(vi+j)
                    output["result"][vi+j] = gain*value
                    add(GATE, vi+j, slope*value*read("upstream", vi+j))
                tape.append((qi, sample, retained, reset, p, residual, state, beta))
            for i in D:
                for j in W:
                    add("final_state", base+i*v+j, state[i][j])
            carry = [[read("final_upstream", base+i*v+j) for j in W] for i in D]
            for qi, sample, retained, reset, p, residual, state, beta in reversed(tape):
                q = feature(Q, qi)
                k = feature(K, qi)
                vi = sample*v
                seed = [s.scale*gate(vi+j)[0]*read("upstream", vi+j) for j in W]
                dq = [sum(state[i][j]*seed[j] for j in W) for i in D]
                ds = [[carry[i][j]+seed[j]*q[0][i] for j in W] for i in D]
                drive = [sum(ds[i][j]*k[0][i] for i in D) for j in W]
                coefficient = sum(drive[j]*residual[j] for j in W)
                if s.controls & SIGMOID:
                    coefficient *= beta*(1-beta)
                add(BETA, sample, coefficient)
                for j in W:
                    add(V, vi+j, beta*drive[j])
                signed = [0. if s.controls & ADDITIVE else -beta*a for a in drive]
                dk = [sum(beta*ds[i][j]*residual[j] + signed[j]*p[i][j] for j in W) for i in D]
                adjoint(Q, qi, q, dq)
                adjoint(K, qi, k, dk)
                for i in D:
                    ri = sample*s.decays + i % s.decays
                    _, step, rate = row_decay(h, ri)
                    for j in W:
                        dp = ds[i][j] + signed[j]*k[0][i]
                        log_grad = dp*p[i][j]
                        add(DECAY, ri, log_grad*step)
                        add(BIAS, h, log_grad*step)
                        add(LOG_A, h, log_grad*rate)
                        add(VALUE_DECAY, vi+j, log_grad)
                        carry[i][j] = 0. if reset else retained[i][j]*dp
            for i in D:
                for j in W:
                    add(INITIAL, base+i*v+j, carry[i][j])
    return output
