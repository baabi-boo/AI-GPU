# SPDX-License-Identifier: Apache-2.0
"""Compare grouped convolution to a sequence of history shifts and its transpose."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_sequence import F32, Protocol, U32, case, close

X, FILTER, BIAS, INITIAL, INPUT_GATE, GATE, RESIDUAL = range(7)
IDENTITY, RELU, SILU, GELU, APPROX, SIGMOID, SQUARED = range(7)
ENABLED, RESET, FINAL, DFINAL, RECOMPUTE = (1 << i for i in range(5))
ALL = (1 << 7) - 1
OPTIONAL = ALL ^ 3


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "input", "output", "groups", "width", "dilation",
        "optional", "gradients", "controls", "activation", "input_activation", "gate_activation",
    )] + [("beta", F32)]

    @property
    def history(self):
        return (self.width - 1) * self.dilation

    def dimensions(self):
        rows = self.batches * self.tokens
        return [rows * self.input, self.output * (self.input // self.groups) * self.width, self.output,
                self.batches * self.input * self.history, rows * self.input,
                rows * self.output, rows * self.output]

    def results(self):
        dims = self.dimensions()
        outputs = {"result": dims[GATE]}
        if self.controls & FINAL:
            outputs["final_state"] = dims[INITIAL]
        return outputs


def activate(mode, x):
    if mode == IDENTITY:
        return x, 1.
    if mode == RELU:
        return max(x, 0.), float(x > 0.)
    if mode == SQUARED:
        return max(x, 0.)**2, 2*max(x, 0.)
    if mode in (SIGMOID, SILU):
        p = 1/(1 + math.exp(-x))
        if mode == SIGMOID:
            return p, p*(1-p)
        return x*p, p*(1 + x*(1-p))
    if mode == GELU:
        p = (1 + math.erf(x/math.sqrt(2))) / 2
        return x*p, p + x*math.exp(-x*x/2)/math.sqrt(2*math.pi)
    case.assertEqual(mode, APPROX)
    k = math.sqrt(2/math.pi)
    z = math.tanh(k*(x + .044715*x**3))
    return (1+z)*x/2, (1+z + x*(1-z*z)*k*(1+.134145*x*x))/2


def reference(s, inputs):
    """Each delay line holds (value, source operand, physical source index)."""
    z = {name: [0.] * count for name, count in s.results().items()}
    for key in range(7):
        if key in inputs:
            z[key] = [0.] * len(inputs[key])

    def add(key, index, value):
        if key in inputs:
            z[key][index] += value

    def read(key, index, fallback=0.):
        return inputs[key][index] if key in inputs else fallback

    def gate(key, mode, index):
        return activate(mode, inputs[key][index]) if key in inputs else (1., 0.)

    def distribute(source, delta):
        _, key, j = source
        if key == X:
            scale, slope = gate(INPUT_GATE, s.input_activation, j)
            add(X, j, scale*delta)
            add(INPUT_GATE, j, slope*inputs[X][j]*delta)
        elif key == INITIAL:
            add(INITIAL, j, delta)

    window = s.history
    columns = s.input // s.groups
    for b in range(s.batches):
        history = []
        for i in range(s.input):
            base = (b*s.input + i)*window
            history.append([(read(INITIAL, base+j), INITIAL, base+j) for j in range(window)])
        for t in range(s.tokens):
            row = b*s.tokens + t
            if not read("enabled", row, 1):
                continue
            if read("reset", row):
                history = [[(0., None, 0)]*window for _ in range(s.input)]
            for i in range(s.input):
                index = row*s.input + i
                multiplier, _ = gate(INPUT_GATE, s.input_activation, index)
                history[i].append((inputs[X][index]*multiplier, X, index))
            for o in range(s.output):
                start = (o // (s.output // s.groups))*columns
                j = row*s.output + o
                total = read(BIAS, o)
                paths = []
                for i in range(columns):
                    for k, source in enumerate(history[start+i][::s.dilation]):
                        w = (o*columns+i)*s.width+k
                        paths.append((w, source))
                        total += inputs[FILTER][w]*source[0]
                y, slope = activate(s.activation, total)
                multiplier, rate = gate(GATE, s.gate_activation, j)
                z["result"][j] = y*multiplier + s.beta*read(RESIDUAL, j)
                dy = read("upstream", j)
                add(RESIDUAL, j, s.beta*dy)
                add(GATE, j, y*rate*dy)
                dt = slope*multiplier*dy
                add(BIAS, o, dt)
                for w, source in paths:
                    add(FILTER, w, dt*source[0])
                    distribute(source, inputs[FILTER][w]*dt)
            for line in history:
                line.pop(0)
        if s.controls & FINAL:
            for i, line in enumerate(history):
                for k, source in enumerate(line):
                    j = (b*s.input+i)*window + k
                    z["final_state"][j] = source[0]
                    distribute(source, read("final_upstream", j))
    return {k: v for k, v in z.items() if isinstance(k, str) or s.gradients & (1 << k)}


def generate(s, seed):
    rng = random.Random(seed)

    def values(n):
        return [F32(rng.uniform(-.9, .9)).value for _ in range(n)]

    n = s.batches*s.tokens
    dims = s.dimensions()
    data = {i: values(count) for i, count in enumerate(dims) if (s.optional | 3) & (1 << i)}
    if s.controls & ENABLED:
        data["enabled"] = [int(i % 4 != 1) for i in range(n)]
    if s.controls & RESET:
        data["reset"] = [int(i % 7 in (1, 4)) for i in range(n)]
    if s.gradients:
        data["upstream"] = values(dims[GATE])
    if s.controls & DFINAL:
        data["final_upstream"] = values(dims[INITIAL])
    return data


def verify(protocol, s, seed):
    data = generate(s, seed)
    expected = reference(s, data)
    outputs = protocol.evaluate(s, data, s.results())
    case.assertEqual(outputs.keys(), expected.keys())
    for key in outputs:
        close(outputs[key], expected[key], (seed, key))
    if not protocol.handle:
        altered = Shape.from_buffer_copy(s)
        if INPUT_GATE in data:
            altered.controls ^= RECOMPUTE
        serial = protocol.evaluate(altered, data, s.results(), workers=1)
        case.assertEqual(outputs, serial)
    return data, outputs


def differentiate(protocol, s, seed):
    inputs, gradients = verify(protocol, s, seed)
    step = 1e-5

    def objective():
        values = reference(s, inputs)
        primary = math.fsum(x*y for x, y in zip(inputs["upstream"], values["result"]))
        return primary + math.fsum(x*y for x, y in zip(inputs["final_upstream"], values["final_state"]))

    for i in range(7):
        for j, value in enumerate(inputs[i]):
            inputs[i][j] = value + step
            high = objective()
            inputs[i][j] = value - step
            low = objective()
            inputs[i][j] = value
            close([gradients[i][j]], [(high-low)/(2*step)], ("finite differences", i, j))


def random_shape(rng):
    g = rng.randint(1, 3)
    option = rng.randrange(ALL + 1) & OPTIONAL
    controls = rng.randrange(32)
    width = rng.randint(1, 6)
    if width == 1:
        option &= ~(1 << INITIAL)
        controls &= ~FINAL
    grad = rng.randrange(ALL+1) & (3 | option)
    if not (grad and controls & FINAL):
        controls &= ~DFINAL
    if not option & (1 << INPUT_GATE):
        controls &= ~RECOMPUTE
    return Shape(rng.randint(1, 3), rng.randint(1, 8), g*rng.randint(1, 4), g*rng.randint(1, 4),
                 g, width, rng.randint(1, 4), option, grad, controls, rng.randrange(7),
                 rng.randrange(7) if option & (1 << INPUT_GATE) else 0,
                 rng.randrange(7) if option & (1 << GATE) else 0,
                 -.75 if option & (1 << RESIDUAL) else 0.)


def streaming(protocol):
    s = Shape(1, 6, 3, 3, 3, 4, 2, 1 << INITIAL, 0, ENABLED | RESET | FINAL, SILU)
    data = generate(s, 4841)
    full = protocol.evaluate(s, data, s.results())
    chunk = Shape.from_buffer_copy(s)
    chunk.tokens = 3
    left = dict(data, enabled=data["enabled"][:3], reset=data["reset"][:3])
    left[X] = data[X][:9]
    first = protocol.evaluate(chunk, left, chunk.results())
    right = dict(data, enabled=data["enabled"][3:], reset=data["reset"][3:])
    right[X] = data[X][9:]
    right[INITIAL] = first["final_state"]
    second = protocol.evaluate(chunk, right, chunk.results())
    case.assertEqual(first["result"] + second["result"], full["result"])
    case.assertEqual(second["final_state"], full["final_state"])


def run(path, image=None):
    with Protocol(path, "aigpu_causal", Shape, 7, image) as protocol:
        full = Shape(2, 5, 4, 4, 2, 3, 2, OPTIONAL, ALL, ENABLED | RESET | FINAL | DFINAL,
                     SILU, SIGMOID, GELU, -.125)
        verify(protocol, full, 2349)
        verify(protocol, Shape(1, 3, 3, 6, 3, 2, 1, 1 << INPUT_GATE, 3, RECOMPUTE, RELU, SILU), 831)
        verify(protocol, Shape(1, 2, 2, 1, 1, 1, 1, 0, 0, 0, APPROX), 842)
        failure = Shape(1, 1, 1, 1, 1, 1, 1, 0, 3)
        bad = generate(failure, 4871)
        bad[X][0] = bad[FILTER][0] = 1e32
        protocol.evaluate(failure, bad, failure.results(), reject=True)
        verify(protocol, failure, 4871)
        if not image:
            differentiate(protocol, full, 7723)
            streaming(protocol)
            rng = random.Random(75291)
            for i in range(212):
                verify(protocol, random_shape(rng), i+391)
    print("Causal/grouped filter outputs, carry derivatives and rollback passed", "RV64" if image else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
