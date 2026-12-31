# SPDX-License-Identifier: Apache-2.0
"""Compare streamed PCEN and its transpose against a full-state independent implementation."""

import ctypes as c
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import Indexed, F32, U32, case
from reference_sequence import close

REFERENCE, INITIAL, LENGTHS, RESET, PRIME, TRACE, FINAL = (1 << i for i in range(7))
FIELDS = ("input", "reference", "initial", "smoothing", "strength", "bias", "exponent", "epsilon")
NAMES = (*FIELDS, "upstream", "final_upstream", "lengths", "reset", "result", "final_state",
         "trace", *("d_" + key for key in FIELDS))


class Sizes(c.Structure):
    _fields_ = [(key, c.c_uint64) for key in (
        "signal_elements", "state_elements", "parameter_elements", "output_elements",
        "checkpoint_rows", "checkpoint_bytes", "replay_bytes", "recurrence_bytes",
        "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class Shape(c.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "frames", "channels", "radius", "flags", "shared", "gradients", "stride",
    )]

    def sizes(self):
        signal = self.frames*self.channels*self.batches
        state = self.channels*self.batches
        values = [signal, signal if self.flags & REFERENCE else 0, state if self.flags & INITIAL else 0]
        values.extend(1 if self.shared & (1 << i) else self.channels for i in range(3, 8))
        return dict(zip(FIELDS, values, strict=True))

    def outputs(self):
        shape = self.sizes()
        out = {"result": shape["input"], "final_state": self.batches*self.channels}
        if self.flags & TRACE:
            out["trace"] = shape["input"]
        for i, key in enumerate(FIELDS):
            if self.gradients & (1 << i):
                out["d_" + key] = shape[key]
        return out


def sample(s, rng):
    def vector(count, low=.2, high=1.):
        return [F32(rng.uniform(low, high)).value for _ in range(count)]

    sizes = s.sizes()
    args = {key: vector(n) for key, n in sizes.items() if n}
    if s.flags & LENGTHS:
        args["lengths"] = [rng.randint(0, s.frames) for _ in range(s.batches)]
    if s.flags & RESET:
        args["reset"] = [rng.randint(0, 1) for _ in range(s.batches*s.frames)]
    if s.gradients:
        args["upstream"] = vector(sizes["input"], -1, 1)
    if s.flags & FINAL:
        args["final_upstream"] = vector(s.channels*s.batches, -1, 1)
    return args


def reference(s, args):
    """Use ordinary powers and a full tape of local derivatives. Maxima use direct slices."""
    B, T, C = s.batches, s.frames, s.channels
    energy = args["input"]
    source = args.get("reference", energy)
    outputs = {key: [0.]*n for key, n in s.outputs().items()}

    def parameter(key, channel):
        return args[key][channel % len(args[key])]

    def add(key, index, value):
        grad = outputs.get("d_" + key)
        if grad is not None:
            grad[index % len(grad)] += value

    for b in range(B):
        length = args.get("lengths", [T]*B)[b]
        for j in range(C):
            cell = b*C+j
            start = args.get("initial", [0.]*(B*C))[cell]
            state = start
            tape = []
            rate, strength, bias, power, epsilon = (parameter(key, j) for key in FIELDS[3:])
            for t in range(length):
                frame = b*T+t
                reset = not t or args.get("reset", [0]*(B*T))[frame]
                prime = reset and s.flags & PRIME
                smooth = 1. if prime else rate
                old = start if reset else state
                start_col = max(0, j-s.radius)
                stop_col = min(C, j+s.radius+1)
                index = frame*C+j
                win = max(range(frame*C+start_col, frame*C+stop_col), key=source.__getitem__)
                state = old*(1.-smooth) + source[win]*smooth
                if s.flags & TRACE:
                    outputs["trace"][index] = state
                level = state+epsilon
                gain = level**(-strength)
                value = gain*energy[index]
                raised = (bias+value)**power
                outputs["result"][index] = raised - bias**power
                tape.append((index, win, smooth, old, reset, prime, gain, level, value, raised))
            outputs["final_state"][cell] = state
            if not s.gradients:
                continue
            suffix = args.get("final_upstream", [0.]*(B*C))[cell]
            if not length:
                add("initial", cell, suffix)
            for i, win, smooth, old, reset, prime, gain, level, value, raised in reversed(tape):
                seed = args["upstream"][i]
                dx = seed*power*(bias+value)**(power-1.)
                dm = -dx*value*strength/level
                add("input", i, dx*gain)
                add("strength", j, -dx*value*math.log(level))
                add("epsilon", j, dm)
                add("bias", j, dx-seed*power*bias**(power-1.))
                add("exponent", j, seed*(raised*math.log(value+bias)-bias**power*math.log(bias)))
                suffix += dm
                if not prime:
                    add("smoothing", j, suffix*(source[win]-old))
                add("reference" if s.flags & REFERENCE else "input", win, suffix*smooth)
                suffix *= 1.-smooth
                if reset:
                    add("initial", cell, suffix)
                    suffix = 0
    return outputs


def check(api, s, args):
    wanted = reference(s, args)
    actual = api.evaluate(s, args, s.outputs())
    for key, values in wanted.items():
        close(actual[key], values, (s.flags, s.shared, s.gradients, s.stride, key))
    if s.gradients and s.stride > 1 and not api.handle:
        dense = Shape.from_buffer_copy(s)
        dense.stride = 1
        case.assertEqual(actual, api.evaluate(dense, args, dense.outputs(), workers=1))
    return actual


def directed(api):
    s = Shape(2, 3, 2, 1, 111, 88, 255, 2)
    args = sample(s, random.Random(12))
    args.update(lengths=[3, 0], reset=[0, 0, 1, 2, 2, 2], reference=[.5, .5, .2, .8, .5, 0]+[0]*6)
    args["reference"] = [F32(x).value for x in args["reference"]]
    check(api, s, args)
    args["lengths"] = [3, 4]
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 2, 2, 0, PRIME, 248, 129, 1)
    check(api, s, sample(s, random.Random(92)))


def stream(api):
    rng = random.Random(8393)
    s = Shape(1, 45, 7, 2, INITIAL | TRACE, 72)
    args = sample(s, rng)
    whole = check(api, s, args)
    exact = []
    traces = []
    start = 0
    initial = args["initial"]
    for stop in (7, 10, 11, 31, 45):
        chunk = dict(args, input=args["input"][7*start:7*stop], initial=initial)
        s.frames = stop-start
        part = check(api, s, chunk)
        exact.extend(part["result"])
        traces.extend(part["trace"])
        initial = part["final_state"]
        start = stop
    close(exact, whole["result"], "split compression")
    close(traces, whole["trace"], "split state")
    close(initial, whole["final_state"], "split final")


def random_cases(api):
    rng = random.Random(2112)
    for i in range(250):
        flags = rng.randrange(128)
        if flags & PRIME:
            flags &= ~INITIAL
        gradients = rng.randrange(256) if i % 5 else 0
        if not flags & REFERENCE:
            gradients &= ~2
        if not flags & INITIAL:
            gradients &= ~4
        if not gradients:
            flags &= ~FINAL
        frames = rng.randrange(1, 13)
        stride = rng.randint(1, frames) if gradients else 0
        s = Shape(rng.randint(1, 4), frames, rng.randint(1, 11), rng.randint(0, 6), flags,
                  rng.randrange(32)*8, gradients, stride)
        args = sample(s, rng)
        for key in ("input", "reference", "strength"):
            if key in args and i % 7 == 0:
                args[key][0] = 0.
        if i % 3 == 0:
            args["exponent"][0] = 1.
            args["smoothing"][0] = 1.
        check(api, s, args)
    s = Shape(1, 2, 3, 4, 3, 0, 255, 1)
    args = sample(s, rng)
    for key in FIELDS:
        wrong = dict(args)
        wrong[key] = args[key][:-1]+[-1.]
        api.evaluate(s, wrong, s.outputs(), reject=True)


def main():
    module = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    with Indexed(Path(sys.argv[1]).resolve(), "aigpu_pcen", Shape, Sizes, NAMES,
                 ("lengths", "reset"), module) as api:
        directed(api)
        if not module:
            random_cases(api)
            stream(api)
    print("PCEN streaming, mixed sharing, max routing and pullbacks passed",
          "RV64" if module else "host")


if __name__ == "__main__":
    main()
