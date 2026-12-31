# SPDX-License-Identifier: Apache-2.0
"""Compare gated delta rule, GLA and checkpoint replay to dense matrix recurrences."""

import math
import random
import sys

from reference import (
    ADDITIVE, ALL, BETA, BIAS, DECAY, DFINAL, ENABLED, FINAL, FULL, GATE, INITIAL, K,
    KEY_DECAY, LOG_A, NK, NQ, OPTIONAL, Protocol, Q, RESET, SIGMOID, SILU, SOFTPLUS,
    Shape, V, VALUE_DECAY, case, close, oracle, source,
)


def verify(api, shape, data, workers=9):
    got = api.evaluate(shape, data, shape.results(), workers=workers)
    expected = oracle(shape, data)
    case.assertEqual(expected.keys(), got.keys())
    for key in expected:
        close(got[key], expected[key], (key, shape.controls, shape.gradients))
    return got


def differences(shape, data, actual):
    def objective():
        reference = oracle(shape, data)
        return math.fsum(a*b for name, gradient in (("result", "upstream"),
                                                    ("final_state", "final_upstream"))
                         for a, b in zip(reference.get(name, ()), data.get(gradient, ())))

    step = 1e-5
    for key in range(10):
        if key not in actual:
            continue
        for i, value in enumerate(data[key]):
            data[key][i] = value + step
            high = objective()
            data[key][i] = value - step
            low = objective()
            data[key][i] = value
            estimated = (high-low)/(2*step)
            close([actual[key][i]], [estimated], ("central difference", key, i))


def split(api):
    """Propagate both streaming history and its terminal adjoint across a cut."""
    s = Shape(1, 8, 2, 1, 3, 2, OPTIONAL, ALL, FULL ^ ADDITIVE ^ RESET, 3, .625, .125)
    data = source(s, 5)
    whole = verify(api, s, data)
    cut = 3
    parts = []
    for start, end in ((0, cut), (cut, s.tokens)):
        shape = Shape.from_buffer_copy(s)
        shape.tokens = end - start
        shape.checkpoint = 0
        piece = {}
        for key, array in data.items():
            if key in (INITIAL, LOG_A, BIAS, "final_upstream"):
                piece[key] = array
            else:
                stride = len(array)//s.tokens
                piece[key] = array[start * stride:end * stride]
        parts.append((shape, piece))
    left, prefix = parts[0]
    right, suffix = parts[1]
    first = verify(api, left, prefix)
    suffix[INITIAL] = first["final_state"]
    second = verify(api, right, suffix)
    prefix["final_upstream"] = second[INITIAL]
    first = verify(api, left, prefix)
    for key in whole:
        if key in (LOG_A, BIAS):
            joined = [x+y for x, y in zip(first[key], second[key])]
        elif key == "final_state":
            joined = second[key]
        elif key == INITIAL:
            joined = first[key]
        else:
            joined = first[key] + second[key]
        close(joined, whole[key], ("stream cut", key))


def sweep(api):
    rng = random.Random(54372)
    for i in range(120):
        optional = (rng.getrandbits(7) << 3)
        flags = rng.getrandbits(11)
        if optional & ((1 << LOG_A) | (1 << BIAS)):
            optional |= 1 << DECAY
            flags |= SOFTPLUS
        if not optional & (1 << DECAY):
            flags &= ~(KEY_DECAY | SOFTPLUS)
        if not optional & (1 << GATE):
            flags &= ~SILU
        if not optional & (1 << BETA):
            flags &= ~SIGMOID
        gradients = rng.getrandbits(10) & (optional | 7) if i % 8 else 0
        if not gradients or not flags & FINAL:
            flags &= ~DFINAL
        saved = gradients & ~((1 << V) | (1 << INITIAL) | (1 << GATE))
        groups = rng.randint(1, 2)
        s = Shape(1+i%2, rng.randint(3, 8), groups*(1+i%3), groups,
                  rng.randint(1, 4), rng.randint(1, 3), optional, gradients, flags,
                  2 if saved else 0, .73125, .0625 if flags & (NQ | NK) else 0.)
        data = source(s, i)
        if i % 7 == 1 and "enabled" in data:
            data["enabled"] = [0]*len(data["enabled"])
        actual = verify(api, s, data, 1 + i%13)
        s.checkpoint = 0
        direct = api.evaluate(s, data, s.results(), workers=1)
        case.assertEqual(actual, direct)


def negatives(api):
    s = Shape(1, 2, 1, 1, 2, 2, (1 << BETA) | (1 << DECAY) | (1 << VALUE_DECAY),
              7, FINAL | ENABLED | RESET, 0, 1., 0.)
    for key, invalid in ((Q, math.nan), (K, math.inf), (BETA, 2.01), (BETA, -.01),
                         (DECAY, .1), (VALUE_DECAY, 2.), ("reset", 2), ("enabled", 3)):
        data = source(s, 2)
        data[key][-1] = invalid
        api.evaluate(s, data, s.results(), reject=True)
    data = source(s, 1)
    data[Q][0] = data[K][0] = data[V][0] = 1e30
    api.evaluate(s, data, s.results(), reject=True)


def normalized_residual(api):
    state = 1 << INITIAL
    shape = Shape(1, 1, 1, 1, 2, 1, state, state, NK, 0, 1., 1e-20)
    data = {Q: [1., 0.], K: [1., 1e-10], V: [0.], INITIAL: [1e20, 0.], "upstream": [1e20]}
    result = api.evaluate(shape, data, shape.results())
    close(result["result"], [2.], "diagonal complement")
    close(result[INITIAL], [2., -1e10], "transpose complement")


def run(path, module=None):
    with Protocol(path, "aigpu_delta", Shape, 10, module) as api:
        s = Shape(1, 4, 2, 1, 2, 2, OPTIONAL, ALL, FULL ^ ADDITIVE, 2, .65, .22)
        data = source(s, 3)
        actual = verify(api, s, data)
        if not module:
            differences(s, data, actual)
        s = Shape(1, 3, 2, 1, 2, 2, OPTIONAL & ~((1 << LOG_A) | (1 << BIAS)),
                  (1 << LOG_A)-1, KEY_DECAY | ADDITIVE | FINAL | DFINAL | RESET,
                  0, 1.2, 0.)
        data = source(s, 4)
        actual = verify(api, s, data)
        if not module:
            differences(s, data, actual)
        s = Shape(1, 3, 1, 1, 3, 1, 0, 0, 0, 0, .5, 0.)
        verify(api, s, source(s, 5))
        negatives(api)
        normalized_residual(api)
        if not module:
            split(api)
            sweep(api)
    print("Grouped gated delta, GLA, checkpointed reverse and rollback passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    run(*sys.argv[1:])
