# SPDX-License-Identifier: Apache-2.0
"""Autograd over the gated expert routing, projection and reduction graph."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

import torch

from aigpu_serve.moe.abi import Arrays, Shape, Sizes
from aigpu_serve.moe.shape import Gate, Network, Operation

from .execution import (F32, U32, U64, BinaryPort, Floats, Job, Port, Schedule, active, check,
                        dims, pointers, require)
from .session import Footprint


_LEAVES = ("input", "logits", "gate", "up", "down", "gate_bias", "up_bias", "down_bias", "residual")
_PER_TOKEN = frozenset(("input", "logits", "residual", "enabled"))


class _Training(ct.Structure):
    _fields_ = [("leaves", U32), ("tied", U32), ("balance", F32), ("z_loss", F32)]


class _Sizes(ct.Structure):
    _fields_ = [("forward", Sizes), ("gradient_bytes", U64), ("device_bytes", U64)]


class _Derivatives(ct.Structure):
    _fields_ = [("upstream", Floats)] + [("d_" + key, Floats) for key in _LEAVES]


class _TrainingProtocol:
    """The expert training ABI extends a forward call with a second descriptor."""

    def __init__(self, context):
        self._context = context
        self._settings = context.symbol("aigpu_moe_train_requirements",
                                        [ct.POINTER(Shape), ct.POINTER(_Training), ct.POINTER(_Sizes)])
        signature = [ct.POINTER(k) for k in (Shape, Arrays, _Training, _Derivatives)]
        if context.native is None:
            self._invoke = context.symbol("aigpu_moe_train_host", [*signature, U32])
        else:
            self._invoke = context.symbol("aigpu_moe_train", [ct.c_void_p, *signature])

    def requirements(self, shape, settings):
        result = _Sizes()
        code = self._settings(ct.byref(shape), ct.byref(settings), ct.byref(result))
        self._context.require("aigpu_moe_train_requirements", code)
        return result

    def run(self, shape, arrays, settings, derivatives):
        context = self._context
        packets = tuple(ct.byref(v) for v in (shape, arrays, settings, derivatives))
        if context.native is None:
            status = self._invoke(*packets, context.limits.workers)
        else:
            context.native._ensure()
            status = self._invoke(context.native._handle, *packets)
        context.require("aigpu_moe_train", status)


@dataclass(frozen=True, slots=True)
class Dispatch:
    """Detached CPU snapshot of top-k choices, effective weights and accepted counts.

    Indices and counts use uint32. A disabled token has all indices equal
    to UINT32_MAX. Capacity drops keep their selected index with weight zero.
    """

    indices: torch.Tensor
    weights: torch.Tensor
    counts: torch.Tensor

    @property
    def accepted(self):
        return int(self.counts.long().sum())

    @property
    def enabled(self):
        return self.indices[..., 0].long() != (1 << 32) - 1

    @property
    def dropped(self):
        return int(self.enabled.sum()) * self.indices.shape[-1] - self.accepted

    def utilization(self, policy: Gate):
        check(isinstance(policy, Gate) and policy.experts == self.counts.numel()
              and policy.top == self.indices.shape[-1], "dispatch and policy disagree")
        capacity = policy.allowed(self.indices.numel() // policy.top)
        return self.counts.float() / capacity


@dataclass(frozen=True, slots=True)
class Routed:
    output: torch.Tensor
    dispatch: Dispatch


@dataclass(frozen=True, slots=True)
class ExpertMLP:
    """Reusable routing policy with shapes inferred from stacked PyTorch parameters."""

    policy: Gate
    activation: str = "silu"
    clip: float = 0.

    def __post_init__(self):
        check(isinstance(self.policy, Gate), "expected a Gate policy")
        # Use the same precision and validation as the serving adapter.
        checked = Network(self.policy, 1, 1, 1, self.activation, self.clip)
        object.__setattr__(self, "clip", checked.clip)

    def _job(self, x, logits, gate, up, down, *, gate_bias=None, up_bias=None,
             down_bias=None, correction=None, residual=None, enabled=None, diagnostics=False):
        shape = dims(x, "input")
        _, hidden, _ = dims(gate, "gate", minimum=3, maximum=3)
        _, width, _ = dims(down, "down", minimum=3, maximum=3)
        check(type(diagnostics) is bool, "diagnostics must be boolean")
        network = Network(self.policy, shape[-1], hidden, width, self.activation, self.clip,
                          biases=gate_bias is not None)
        tied = x is residual
        if tied:
            check(network.inputs == network.outputs, "tied residual requires equal widths")
        op = Operation(network, prod(shape[:-1]), residual is not None, enabled is not None)
        values = active({
            "input": x, "logits": logits, "gate": gate, "up": up, "down": down,
            "gate_bias": gate_bias, "up_bias": up_bias, "down_bias": down_bias,
            "correction": correction, "residual": None if tied else residual, "enabled": enabled,
        })
        return _Experts(op, shape[:-1], tied, diagnostics), values

    def estimate(self, session, x, logits, gate, up, down, *, gradients=None, **options):
        job, values = self._job(x, logits, gate, up, down, **options)
        return job.requested(session, values, gradients)

    def route(self, session, x, logits, gate, up, down, **operands):
        job, values = self._job(x, logits, gate, up, down, diagnostics=True, **operands)
        result = job.apply(session, values)
        return Routed(result.output, Dispatch(**result.diagnostics))

    def __call__(self, session, x, logits, gate, up, down, **operands):
        job, values = self._job(x, logits, gate, up, down, **operands)
        return job.apply(session, values).output


@dataclass(frozen=True, slots=True)
class _Experts(Job):
    operation: Operation
    leading: tuple[int, ...]
    tied: bool
    diagnostics: bool
    name = "experts"

    @property
    def inputs(self):
        shapes = self.operation.inputs()
        ports = {}
        for key in (*_LEAVES, "correction", "enabled"):
            if key not in shapes or (self.tied and key == "residual"):
                continue
            shape = self.leading + shapes[key][1:] if key in _PER_TOKEN else shapes[key]
            if key == "enabled":
                ports[key] = BinaryPort(shape)
            else:
                ports[key] = Port(shape, differentiable=key != "correction")
        return ports

    @property
    def outputs(self):
        return {"y": Port(self.leading + (self.operation.network.outputs,))}

    @property
    def reports(self):
        policy = self.operation.network.gate
        slots = self.leading + (policy.top,)
        return {"indices": Port(slots, torch.uint32, False), "weights": Port(slots),
                "counts": Port((policy.experts,), torch.uint32, False)}

    def _training(self, context, shape, gradients):
        # The kernel accumulates projection bias and matrix adjoints
        # together. Request the matrix into private scratch for frozen
        # weights with trainable biases.
        requested = set(gradients)
        requested.update(key.removesuffix("_bias") for key in gradients if key.endswith("_bias"))
        scratch = tuple(k for k in _LEAVES if k in requested and k not in gradients)
        mask = sum(1 << _LEAVES.index(key) for key in requested)
        settings = _Training(mask, int(self.tied and "input" in requested), 0., 0.)
        protocol = _TrainingProtocol(context)
        sizes = protocol.requirements(shape, settings)
        require(sizes.gradient_bytes > 0
                and sizes.device_bytes == sizes.forward.device_bytes + sizes.gradient_bytes,
                "invalid expert pullback size")
        return protocol, sizes.forward, sizes.gradient_bytes, (settings, scratch)

    def prepare(self, context, gradients):
        require(ct.sizeof(Shape) == 72 and ct.sizeof(Sizes) == 144
                and ct.sizeof(Arrays) == 15 * ct.sizeof(ct.c_void_p)
                and ct.sizeof(_Training) == 16 and ct.sizeof(_Sizes) == 160
                and ct.sizeof(_Derivatives) == 10 * ct.sizeof(ct.c_void_p),
                "expert ABI layout mismatch")
        shape = Shape.build(self.operation)
        source, result = self.volumes(gradients)
        reverse_bytes = extra = 0
        settings = None
        if gradients:
            protocol, sizes, reverse_bytes, settings = self._training(context, shape, gradients)
            ports = self.inputs
            extra = sum(ports[k].nbytes for k in settings[1])
        else:
            protocol = context.protocol("aigpu_moe", Shape, Sizes, Arrays)
            sizes = protocol.requirements(shape)
            if self.diagnostics:
                result += sum(port.nbytes for port in self.reports.values())
        sizes.validate(self.operation)
        # Host publication is private until every device readback and
        # validation has completed. Count it even on the native path.
        staging = sizes.routing_bytes + sizes.output_elements * 4 + reverse_bytes + extra
        if context.native is None:
            storage = 0
            staging += sizes.workspace_bytes
        else:
            storage = sizes.device_bytes + reverse_bytes
            staging += sizes.arena_bytes + reverse_bytes
        footprint = Footprint(source, result, staging, storage)
        return Schedule(footprint, shape, protocol, settings)

    def invoke(self, context, plan, data):
        arrays = Arrays()
        if self.tied:
            data.inputs["residual"] = data.inputs["input"]
        if self.diagnostics and not data.derivatives:
            data.extra.update((k, port.allocate()) for k, port in self.reports.items())
        pointers(arrays, **data.inputs, **data.outputs, **data.extra)
        if not data.derivatives:
            plan.protocol.run(plan.config, arrays)
            return
        settings, scratch = plan.extra
        leaves = dict(data.derivatives)
        if scratch:
            ports = self.inputs
            leaves.update((key, ports[key].allocate()) for key in scratch)
        adjoint = _Derivatives()
        pointers(adjoint, upstream=data.upstream["y"], **{"d_" + k: v for k, v in leaves.items()})
        plan.protocol.run(plan.config, arrays, settings, adjoint)


def experts(session, x, logits, gate, up, down, policy, *, gate_bias=None, up_bias=None,
            down_bias=None, activation="silu", clip=0., correction=None, residual=None, enabled=None):
    """Apply a gated expert stack to arbitrary token dimensions followed by input width."""
    layer = ExpertMLP(policy, activation, clip)
    return layer(session, x, logits, gate, up, down, gate_bias=gate_bias, up_bias=up_bias,
                 down_bias=down_bias, correction=correction, residual=residual, enabled=enabled)
