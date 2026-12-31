# SPDX-License-Identifier: Apache-2.0
"""First-order straight-through tensor quantization and independent adjoint scaling."""

from __future__ import annotations

import torch
from torch import nn
from torch.autograd.function import once_differentiable

from ..kernels.execution import Port, check, dims, integer
from ..nn.base import boolean
from .bank import ScaleBank
from .recipe import Recipe, exact, peaks


def _convert(tensor, encoded, columns):
    restored = encoded.restored_columns if columns else encoded.restored
    if tensor.dtype != torch.float32:
        narrowed = restored.to(tensor.dtype)
        if not bool(narrowed.isfinite().all()):
            raise FloatingPointError(f"quantized reconstruction overflows {tensor.dtype}")
        restored = narrowed
    return restored.to(tensor.device)


def _quantize(tx, name, value, peers, columns):
    if tx.ticket.phase == "off":
        return value.clone()
    encoded = tx.cast(name, value, peers=peers, columns=columns,
                      restore=tx.active and not columns, restore_columns=tx.active and columns)
    if not tx.active:
        return value.clone()
    return _convert(value, encoded, columns)


class _Through(torch.autograd.Function):
    @staticmethod
    def forward(ctx, bank, value, column, gradient_column, peers, gradient_peers):
        with bank._transaction() as tx:
            ctx.bank = bank
            ctx.ticket = tx.ticket
            ctx.gradient_column = gradient_column
            ctx.gradient_peers = gradient_peers
            ctx.quantize_gradient = "gradient" in tx.states
            ctx.set_materialize_grads(False)
            return _quantize(tx, "value", value, peers, column)

    @staticmethod
    @once_differentiable
    def backward(ctx, upstream):
        if upstream is not None and ctx.quantize_gradient:
            with ctx.bank._transaction(ctx.ticket) as tx:
                upstream = _quantize(tx, "gradient", upstream,
                                     ctx.gradient_peers, ctx.gradient_column)
        return None, upstream, None, None, None, None


class Quantizer(nn.Module):
    """A lossy forward with identity derivative or a separately encoded derivative.

    Casts are explicit and independent of PyTorch autocast. The returned
    value has the original device, shape and dtype. Use `phase="calibrate"`
    to update histories while passing the original values through.
    """

    def __init__(self, session, recipe=Recipe(), *, gradient=None, columns=False,
                 gradient_columns=False, phase="train"):
        super().__init__()
        self.columns = boolean(columns, "columns")
        self.gradient_columns = boolean(gradient_columns, "gradient_columns")
        channels = {"value": recipe}
        if gradient is not None:
            channels["gradient"] = gradient
        else:
            check(not self.gradient_columns, "gradient columns require a gradient recipe")
        self.bank = ScaleBank(session, channels, phase=phase)

    @property
    def session(self):
        return self.bank.session

    @property
    def phase(self):
        return self.bank.phase

    def get_extra_state(self):
        return dict(version=1, columns=self.columns, gradient_columns=self.gradient_columns)

    def set_extra_state(self, state):
        exact(state, ("version", "columns", "gradient_columns"), "quantizer orientation")
        integer(state["version"], "quantizer version", 1, 1)
        for key in ("columns", "gradient_columns"):
            check(boolean(state[key], key) == getattr(self, key), f"quantizer {key} changed")

    def forward(self, value, *, peers=(), gradient_peers=()):
        port = Port(dims(value, "quantizer input"))
        port.check(value, "quantizer input", value.device)
        observations = peaks(gradient_peers)
        check(not observations or "gradient" in self.bank.streams,
              "gradient peers require an adjoint recipe")
        return _Through.apply(self.bank, value, self.columns, self.gradient_columns,
                              peaks(peers), observations)
