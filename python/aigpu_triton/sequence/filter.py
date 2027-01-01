# SPDX-License-Identifier: Apache-2.0
"""Launch, retain and linearize a segmented diagonal recurrence without implicit execution."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aigpu_cc import DType, Tensor, TensorType
from aigpu_cc.ir.types import integer

from ..contracts import Limits, require
from ..kernel import Compilation
from ..networks import Network
from ..runtime import Native, Reference, Report
from ..signature import host_type
from .kernels import advance, pullback, tangent


_OPERATIONS = {"forward": advance, "jvp": tangent, "vjp": pullback}


def _input(argument, value):
    expected = argument.spec
    if type(value) is Tensor:
        require(value.type == expected, f"{argument.name} requires {expected}")
        return value
    require(host_type(value) == expected, f"{argument.name} requires a contiguous {expected}")
    return Tensor.from_array(value, expected)


def _finite(name, value):
    if value.type.dtype is DType.BOOL:
        return
    data = value.array().reshape(-1)
    for start in range(0, data.size, 65536):
        block = data[start:start+65536]
        valid = np.isfinite(block)
        if not valid.all():
            index = np.unravel_index(start+int(np.argmin(valid)), value.type.shape)
            point = tuple(map(int, index))
            raise ArithmeticError(f"nonfinite {name} at {point}")


def _run(variant, arguments, launch):
    require(type(launch) in (Native, Reference) and not launch.writeback,
            "select Reference or SimX without in-place writeback")
    required = {arg.name: arg for arg in variant.signature.runtime if arg.name not in variant.output_names}
    require(set(arguments) == set(required), "incomplete recurrence input binding")
    feeds = {}
    for name, spec in required.items():
        tensor = _input(spec, arguments[name])
        _finite(name, tensor)
        feeds[name] = tensor
    report = variant.run(feeds, launch=launch)
    for name, tensor in report.outputs.items():
        _finite(name, tensor)
    return feeds, report


@dataclass(frozen=True, slots=True)
class Plan:
    """All shapes are explicit. Real-valued buffers use row-major FP32.

    A grid program processes one sequence with all channels in
    parallel. The frontend unrolls time tiles and builds a logically
    associative merge network within each tile. The final partial
    tile is specialized at its actual length.
    """

    batch: int
    steps: int
    channels: int
    tile: int
    strategy: str = "tree"

    def __post_init__(self):
        limits = Limits()
        integer(self.batch, "batch size", 1, limits.programs)
        integer(self.steps, "time steps", 1, limits.block_elements)
        integer(self.channels, "state width", 1, limits.block_elements)
        integer(self.tile, "time tile", 1, limits.block_elements)
        require(self.steps*self.channels <= limits.block_elements, "recording exceeds the JIT block cap")
        require(self.series.numel <= limits.tensor_elements, "batch exceeds the JIT tensor cap")
        require(self.blocks <= 16, "more than 16 unrolled tiles, increase tile size or split the recording")
        require(type(self.strategy) is str and self.strategy in ("tree", "doubling"),
                "unknown prefix network strategy")

    @property
    def series(self):
        return TensorType((self.batch, self.steps, self.channels), DType.FP32)

    @property
    def edge(self):
        return TensorType((self.batch, self.channels), DType.FP32)

    @property
    def resets(self):
        return TensorType((self.batch, self.steps), DType.BOOL)

    @property
    def blocks(self):
        return (self.steps+self.tile-1)//self.tile

    @property
    def lengths(self):
        return tuple(min(self.steps-start, self.tile) for start in range(0, self.steps, self.tile))

    @property
    def networks(self):
        return tuple(Network("segmented_scan", n, strategy=self.strategy) for n in self.lengths)

    @property
    def tape_bytes(self):
        """Scale, initial state, reset flags and the forward sequence."""
        return 2*self.series.nbytes+self.edge.nbytes+self.resets.nbytes

    @property
    def merges(self):
        return self.batch*self.channels*sum(net.pairs for net in self.networks)

    @property
    def constants(self):
        return {"T": self.steps, "C": self.channels, "TILE": self.tile, "STRATEGY": self.strategy}

    def buffers(self, operation):
        """Argument declarations in the kernel's public order."""
        require(type(operation) is str and operation in _OPERATIONS, "select forward, jvp or vjp")
        kernel = _OPERATIONS[operation]
        result = {}
        for parameter in kernel.parameters:
            name = parameter.name
            if name in self.constants:
                continue
            if name == "resets":
                result[name] = self.resets
            elif name.endswith("initial") or name.endswith("final"):
                result[name] = self.edge
            else:
                result[name] = self.series
        return result

    def compile(self, operation="forward") -> Compilation:
        declarations = self.buffers(operation)
        result = _OPERATIONS[operation].compile(self.batch, **declarations, **self.constants)
        require(set(result.input_names).isdisjoint(result.output_names), "incomplete recurrence writes")
        expected = self.lengths
        if operation == "vjp":
            expected = tuple(reversed(expected))
        networks = result.calls.networks
        require(tuple(item.network.extent for item in networks) == expected,
                "time decomposition differs from the recurrence plan")
        require(sum(item.merges for item in networks) == self.merges, "unexpected number of affine pairs")
        return result

    def forward(self, scale, shift, initial, resets, *, launch):
        """Evaluate y[t] = scale[t] * previous + shift[t]. A reset sets previous to zero."""
        inputs = {"scale": scale, "shift": shift, "initial": initial, "resets": resets}
        feeds, report = _run(self.compile(), inputs, launch)
        tape = Tape(self, feeds["scale"], feeds["initial"], feeds["resets"], report.outputs["states"])
        return Forward(report, tape)


@dataclass(frozen=True, slots=True)
class Forward:
    report: Report
    tape: Tape

    @property
    def states(self):
        return self.tape.states

    @property
    def final(self):
        return self.report.outputs["final"]


@dataclass(frozen=True, slots=True)
class Tape:
    """Immutable primal values sufficient for both products of the mathematical Jacobian."""

    plan: Plan
    scale: Tensor
    initial: Tensor
    resets: Tensor
    states: Tensor

    def __post_init__(self):
        require(type(self.plan) is Plan, "expected a recurrence plan")
        for name, spec in self.plan.buffers("forward").items():
            if name not in ("shift", "final"):
                value = getattr(self, name)
                require(type(value) is Tensor and value.type == spec, f"incorrect tape tensor {name}")

    def arguments(self):
        return {"scale": self.scale, "initial": self.initial, "resets": self.resets, "states": self.states}

    def jvp(self, delta_scale, delta_shift, delta_initial, *, launch):
        """Differentiate all states, including a separate output for the terminal state."""
        arguments = self.arguments()
        arguments.update(delta_scale=delta_scale, delta_shift=delta_shift, delta_initial=delta_initial)
        inputs, report = _run(self.plan.compile("jvp"), arguments, launch)
        return Tangent(self, inputs["delta_scale"], inputs["delta_shift"], inputs["delta_initial"], report)

    def vjp(self, grad_states, grad_final=None, *, launch):
        """Accumulate both state and optional terminal adjoints, stopping at sequence resets."""
        if grad_final is None:
            grad_final = Tensor.splat(self.plan.edge, 0.)
        arguments = self.arguments()
        arguments.update(grad_states=grad_states, grad_final=grad_final)
        inputs, report = _run(self.plan.compile("vjp"), arguments, launch)
        return Gradient(self, inputs["grad_states"], inputs["grad_final"], report)


@dataclass(frozen=True, slots=True)
class Tangent:
    tape: Tape
    scale: Tensor
    shift: Tensor
    initial: Tensor
    report: Report

    @property
    def states(self):
        return self.report.outputs["delta_states"]

    @property
    def final(self):
        return self.report.outputs["delta_final"]


@dataclass(frozen=True, slots=True)
class Gradient:
    tape: Tape
    states: Tensor
    final: Tensor
    report: Report

    @property
    def scale(self):
        return self.report.outputs["grad_scale"]

    @property
    def shift(self):
        return self.report.outputs["grad_shift"]

    @property
    def initial(self):
        return self.report.outputs["grad_initial"]
