# SPDX-License-Identifier: Apache-2.0
"""Common ABI, activation and state contracts for streaming sequence layers."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math

import torch

from ..kernels.batch import BatchJob
from ..kernels.execution import BinaryPort, Bytes, Floats, Port, U64, check, dims, integer, require


@dataclass(frozen=True, slots=True, eq=False)
class Result:
    """Time-major within a batch row, with optional FP32 recurrent state."""

    output: torch.Tensor
    final: torch.Tensor | None

    def carry(self, *, detach=False):
        check(self.final is not None, "this sequence call did not return a final state")
        check(type(detach) is bool, "detach must be boolean")
        return self.final.detach() if detach else self.final


def counts(length):
    return [("elements", U64 * length)] + [(name, U64) for name in (
        "result_elements", "final_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def fields(length):
    return [("inputs", Floats * length), ("output_upstream", Floats), ("final_upstream", Floats),
            ("enabled", Bytes), ("reset", Bytes), ("output", Floats), ("final", Floats),
            ("derivatives", Floats * length)]


class SequenceJob(BatchJob):
    """A recurrent kernel can return an end state even if no step is enabled."""

    batches: int
    tokens: int
    supplied: frozenset[str]
    final: bool

    def sizes(self):
        raise NotImplementedError

    @property
    def state_shape(self):
        raise NotImplementedError

    @property
    def sequence_keys(self):
        raise NotImplementedError

    @property
    def inputs(self):
        shapes = self.sizes()
        shapes.update(initial=self.state_shape, enabled=(self.batches, self.tokens),
                      reset=(self.batches, self.tokens))
        return {key: (BinaryPort if key in self.interface.masks else Port)(shape)
                for key, shape in shapes.items() if key in self.supplied}

    @property
    def outputs(self):
        ports = {"output": Port((self.batches, self.tokens, self.channels_out))}
        if self.final:
            ports["final"] = Port(self.state_shape)
        return ports

    def result_counts(self, native):
        return native.result_elements, native.final_elements

    def result_type(self, key, source):
        # Chunks cross a publication boundary in FP32. Do not round a
        # carried state to the dtype used for model activations.
        return torch.float32 if key == "final" else source["input"].dtype

    def validate_layout(self, shape, size):
        require(ct.sizeof(shape) == size and ct.sizeof(self.interface.sizes) ==
                (len(self.interface.operands) + 5) * ct.sizeof(U64),
                "stateful batch interface mismatch")

    def bits(self, required, gradients):
        return (self.interface.mask(self.supplied.difference(required, self.interface.masks)),
                self.interface.mask(gradients))

    def run(self, session, values):
        outputs = self.apply(session, values).values
        return Result(outputs[0], outputs[1] if self.final else None)


def time_shape(tensor, label):
    return dims(tensor, label, minimum=3, maximum=3)


def same_steps(input, values, keys):
    identity = time_shape(input, "sequence input")[:2]
    for key in keys.intersection(values):
        shape = dims(values[key], key, minimum=2)
        check(shape[:2] == identity, f"{key} has different batch or token dimensions")


def validate_checkpoint(checkpoint):
    if checkpoint != "auto":
        integer(checkpoint, "checkpoint interval", 0)
        check(checkpoint != 1, "a replay interval must contain at least two tokens")


def interval(checkpoint, tokens):
    """Minimize the sum of retained boundaries and per-window state rows."""
    n = integer(tokens, "token count")
    if n < 3:
        return 0
    if checkpoint != "auto":
        return checkpoint if checkpoint < n else 0
    base = max(2, math.isqrt(n))
    candidates = (base, base + 1)
    best = min(candidates, key=lambda k: (n + k - 1) // k + k - 1)
    return best if (n + best - 1) // best + best - 1 < n else 0
