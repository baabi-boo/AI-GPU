# SPDX-License-Identifier: Apache-2.0
"""First-order autograd for packed and ordinary operands in one matrix program."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass

import torch
from torch.autograd.function import once_differentiable

from ..kernels.execution import active, check, require
from ..kernels.operators import Operator, _KEYS
from ..kernels.session import Footprint
from ..nn.base import session_type
from ..precision import Plane, ScaleBank
from ..precision.recipe import peaks
from .native import Product
from .operands import (
    Geometry, PACKABLE, Representation, Stack, destination, names, representation, slices,
)


@dataclass(frozen=True, slots=True)
class _Saved:
    layout: Representation
    shape: tuple[int, ...]
    scales: tuple[float, ...]
    grouped: bool
    stacked: bool

    @classmethod
    def capture(cls, value, tensors):
        planes = slices(value)
        for p in planes:
            tensors.append(p.payload)
            if p.scales is not None:
                tensors.append(p.scales)
        return cls(representation(value), planes[0].shape, tuple(p.scale for p in planes),
                   planes[0].scales is not None, isinstance(value, Stack))

    def rebuild(self, iterator):
        planes = tuple(Plane(self.layout.format, self.shape, self.layout.column_major, scale,
                             next(iterator), next(iterator) if self.grouped else None)
                       for scale in self.scales)
        return Stack(planes) if self.stacked else planes[0]


def _pack(tx, geometry, name, value, columns, peers):
    if tx is None or name not in tx.states or tx.ticket.phase == "off":
        return value

    def one(tensor):
        result = tx.cast(name, tensor, columns=columns, restore=False, peers=peers)
        return result.columns if columns else result.rows

    if geometry.stacked(name):
        parts = []
        for tensor in value.unbind(0):
            plane = one(tensor)
            if tx.active:
                parts.append(plane)
        return Stack(tuple(parts)) if tx.active else value
    plane = one(value)
    return plane if tx.active else value


@dataclass(frozen=True, slots=True)
class Estimate:
    forward: Footprint
    backward: Footprint | None
    saved_bytes: int


class _Invocation:
    def __init__(self, session, op, data, bank, columns, peers, batches, shared):
        self.session = session_type(session)
        self.geometry = Geometry.infer(op, data, batches, shared)
        self.device, self.dtype = destination(data)
        self.geometry.validate(data, self.device)
        self.keys = tuple(k for k in _KEYS if k in data and isinstance(data[k], torch.Tensor))
        self.constants = {k: v for k, v in data.items() if k not in self.keys}
        self.bank = bank
        allowed = set()
        if bank is not None:
            check(isinstance(bank, ScaleBank) and bank.session is session,
                  "a projection and its precision bank must share a session")
            allowed = set(bank.streams)
            check(allowed <= PACKABLE and allowed <= {*self.keys, "upstream"},
                  "a precision bank requires present unpacked trainable or input operands")
        self.columns = names(columns, "column-major")
        check(self.columns <= allowed, "column storage requires a recipe for that operand")
        if peers is None:
            peers = {}
        check(type(peers) is dict and peers.keys() <= allowed, "unexpected peer observation")
        self.peers = {k: peaks(v) for k, v in peers.items()}

    def transaction(self, ticket=None):
        if self.bank is None:
            return nullcontext()
        check(self.bank.session is self.session, "projection session binding changed")
        return self.bank._transaction(ticket)

    def layouts(self, tx, reverse):
        result = {k: representation(v) for k, v in self.constants.items()}
        if tx is not None and tx.active:
            for key, state in tx.states.items():
                if key != "upstream" or reverse:
                    result[key] = Representation(state.recipe.format, key in self.columns)
        return result

    def job(self, tx, reverse):
        return Product(self.geometry, self.layouts(tx, reverse), self.device, self.dtype)

    def estimate(self, tx, requested):
        check(len(set(requested)) == len(requested) and all(k in self.keys for k in requested),
              "unknown, constant or duplicated projection derivative")
        job = self.job(tx, False)
        forward = self.session._submit(job, None, estimate=True)
        backward = None
        saved = 0
        if requested:
            backward = self.session._submit(self.job(tx, True), None, requested, estimate=True)
            # Include all encoded tensors retained for pullback. Explicit
            # constants borrow the original CPU bytes. Native staging is
            # temporary and has a separate footprint for each invocation.
            for key in job.packed:
                data, scales, _ = job._read(key)
                saved += data + scales
        return Estimate(forward, backward, saved)

    def cast(self, tx, key, value):
        return _pack(tx, self.geometry, key, value, key in self.columns, self.peers.get(key, ()))


class _Projection(torch.autograd.Function):
    @staticmethod
    def forward(ctx, call, requested, *tensors):
        values = dict(zip(call.keys, tensors, strict=True))
        values.update(call.constants)
        with call.transaction() as tx:
            call.estimate(tx, requested)
            current = {k: call.cast(tx, k, v) for k, v in values.items()}
            job = call.job(tx, False)
            result = call.session._submit(job, (current, None, {}))
            ctx.set_materialize_grads(False)
            if requested:
                saved = list(tensors)
                ctx.records = {k: _Saved.capture(current[k], saved) for k in job.packed}
                ctx.save_for_backward(*saved)
                ctx.requested = requested
                ctx.ticket = tx.ticket if tx is not None else None
                ctx.call = call
            return result

    @staticmethod
    @once_differentiable
    def backward(ctx, incoming):
        call = ctx.call
        if incoming is None:
            return (None, None, *(None for _ in call.keys))
        # Accessing saved_tensors performs version checks on the source
        # parameters and byte planes before any history can advance.
        saved = iter(ctx.saved_tensors)
        values = {key: next(saved) for key in call.keys}
        targets = {k: values[k].dtype for k in ctx.requested}
        for name, spec in ctx.records.items():
            values[name] = spec.rebuild(saved)
        require(next(saved, None) is None, "packed tape has trailing tensors")
        with call.transaction(ctx.ticket) as tx:
            upstream = call.cast(tx, "upstream", incoming)
            job = call.job(tx, True)
            sources = (values, upstream, targets)
            outputs = call.session._submit(job, sources, ctx.requested)
            return (None, None, *(outputs.get(k) for k in call.keys))


@dataclass(frozen=True, slots=True)
class Projection:
    """Reusable packed projection with optional explicit batch broadcasts.

    When `batches` is set each nonshared operand has a leading batch
    dimension. Supply a Stack to represent this axis for packed data.
    The native operator reduces derivatives over shared operands.
    """

    operator: Operator = Operator("linear")
    batches: int | None = None
    shared: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()

    def __post_init__(self):
        check(isinstance(self.operator, Operator) and self.operator.kind == "linear",
              "packed products require a linear operator")
        for key in ("shared", "columns"):
            object.__setattr__(self, key, tuple(sorted(names(getattr(self, key), key))))

    def _request(self, session, data, bank, peers):
        values = active(data)
        call = _Invocation(session, self.operator, values, bank, self.columns, peers,
                           self.batches, self.shared)
        requested = tuple(k for k in call.keys if values[k].requires_grad)
        return call, requested

    def estimate(self, session, input, weight, bias=None, *, bank=None, peers=None,
                 gradients=None, **options):
        """Admit the matrix programs. Individual cast calls use their own budgets."""
        data = dict(input=input, weight=weight, bias=bias, **options)
        call, requested = self._request(session, data, bank, peers)
        with call.transaction() as tx:
            return call.estimate(tx, requested if gradients is None else tuple(gradients))

    def __call__(self, session, input, weight, bias=None, *, bank=None, peers=None, **options):
        data = dict(input=input, weight=weight, bias=bias, **options)
        call, requested = self._request(session, data, bank, peers)
        if not torch.is_grad_enabled():
            requested = ()
        return _Projection.apply(call, requested, *(data[k] for k in call.keys))


def linear(session, input, weight, bias=None, *, bank=None, peers=None,
           columns=(), batches=None, shared=(), activation="identity", arithmetic="fma",
           down=None, up=None, adapter=0., gain=None, residual=None, gate=None,
           row_gain=None, row_bias=None, alpha=1., beta=None):
    """Multiply input by transposed weight, accepting tensors or pre-encoded planes."""
    if beta is None:
        beta = 1. if residual is not None else 0.
    op = Operator("linear", activation, alpha, beta, adapter, arithmetic)
    projection = Projection(op, batches, shared, columns)
    return projection(session, input, weight, bias, bank=bank, peers=peers, down=down,
                      up=up, gain=gain, residual=residual, gate=gate,
                      row_gain=row_gain, row_bias=row_bias)
