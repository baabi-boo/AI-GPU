# SPDX-License-Identifier: Apache-2.0
"""First-order PyTorch autograd for native mixed precision frozen projections."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

from ..feedforward.native import ACTIVATIONS
from ..kernels.execution import (
    BinaryPort, Bytes, Job, Port, Schedule, active, check, dims, integer, pointer, require, scalar, select,
)
from ..kernels.session import Footprint
from . import abi
from .resident import Resident, _Catalog


ARITHMETIC = ("fp32", "fp16", "bf16", "tf32")
_OPERANDS = ("input", "bias", "gate", "residual")


@dataclass(frozen=True, slots=True)
class Projection:
    """Frozen linear projection, bias, activation, gate, residual then token mask."""

    activation: str = "identity"
    input_type: str = "fp32"
    weight_type: str = "fp32"
    alpha: float = 1.
    beta: float | None = None
    partitions: int = 1
    precast: bool = False

    def __post_init__(self):
        select(self.activation, ACTIVATIONS, "activation")
        select(self.input_type, ARITHMETIC, "input_type")
        select(self.weight_type, ARITHMETIC, "weight_type")
        integer(self.partitions, "partitions")
        check(type(self.precast) is bool, "precast must be boolean")
        check(not self.precast or self.input_type != "fp32", "precast needs a reduced input type")
        for name in ("alpha", "beta"):
            value = getattr(self, name)
            if name == "beta" and value is None:
                continue
            value = scalar(value, name)
            check(value != 0., f"{name} cannot be zero")
            object.__setattr__(self, name, value)

    def _bind(self, weight, input, bias=None, *, gate=None, residual=None, enabled=None):
        check(type(weight) is Resident, "expected a resident weight")
        require(not weight.closed, "packed weight is closed")
        layout = weight.layout
        shape = dims(input, "input")
        check(shape[-1] == layout.cols, f"expected {layout.cols} input features")
        check(self.partitions <= layout.groups, "too many partitions for packed weight")
        check(self.beta is None or residual is not None, "beta requires a residual")
        integer(prod(shape[:-1]), "tokens")
        supplied = active(dict(input=input, bias=bias, gate=gate, residual=residual, enabled=enabled))
        return _Job(weight, self, shape[:-1], frozenset(supplied)), supplied

    def estimate(self, weight, input, bias=None, *, gradients=None, **options):
        """Return per-call payload. Resident bytes also participate in admission."""
        job, values = self._bind(weight, input, bias, **options)
        return job.requested(weight.session, values, gradients)

    def __call__(self, weight, input, bias=None, **options):
        job, values = self._bind(weight, input, bias, **options)
        return job.apply(weight.session, values).output


def _mask(keys):
    return sum(1 << i for i, k in enumerate(_OPERANDS) if k in keys)


@dataclass(frozen=True, slots=True)
class _Job(Job):
    weight: Resident
    spec: Projection
    leading: tuple[int, ...]
    names: frozenset[str]

    name = "aigpu_weight"

    @property
    def rows(self):
        return self.weight.layout.rows

    @property
    def inputs(self):
        result = {"input": Port((*self.leading, self.weight.layout.cols))}
        for key in ("bias", "gate", "residual"):
            if key in self.names:
                result[key] = Port((self.rows,) if key == "bias" else (*self.leading, self.rows))
        if "enabled" in self.names:
            result["enabled"] = BinaryPort(self.leading)
        return result

    @property
    def outputs(self):
        return {"output": Port((*self.leading, self.rows))}

    def _descriptor(self, gradients):
        spec = self.spec
        beta = 0.
        if "residual" in self.names:
            beta = spec.beta if spec.beta is not None else 1.
        flags = int("enabled" in self.names) | (int(spec.precast) << 1)
        return abi.Projection(
            self.weight.layout.native(), prod(self.leading), _mask(self.names) & ~1, _mask(gradients),
            flags, ACTIVATIONS.index(spec.activation), ARITHMETIC.index(spec.input_type),
            ARITHMETIC.index(spec.weight_type), spec.partitions, spec.alpha, beta,
        )

    def prepare(self, context, gradients):
        catalog = context.extension(_Catalog)
        entry = catalog.identify(self.weight)
        config = self._descriptor(gradients)
        plan = abi.Footprint()
        catalog.library("plan", config, plan)
        inputs = self.inputs
        counts = [inputs[key].elements if key in inputs else 0 for key in _OPERANDS]
        require(counts == list(plan.elements) and self.outputs["output"].elements == plan.result_elements,
                "native packed projection tensor count mismatch")
        read, write = self.volumes(gradients)
        require(plan.resident_bytes == entry.nbytes and plan.staging_bytes == write and
                plan.device_bytes == plan.workspace_bytes + read + write,
                "native projection workspace mismatch")
        native = context.native is not None
        host = write + (0 if native else plan.workspace_bytes)
        footprint = Footprint(read, write, host, plan.device_bytes if native else 0)
        return Schedule(footprint, config, catalog)

    def invoke(self, context, plan, data):
        arrays = abi.Arrays()
        for i, key in enumerate(_OPERANDS):
            arrays.inputs[i] = pointer(data.inputs.get(key))
            arrays.derivatives[i] = pointer(data.derivatives.get(key))
        arrays.enabled = pointer(data.inputs.get("enabled"), Bytes)
        arrays.upstream = pointer(data.upstream.get("output"))
        arrays.result = pointer(data.outputs["output"])
        plan.protocol.run(self.weight, plan.config, arrays)
