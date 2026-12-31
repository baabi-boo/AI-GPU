# SPDX-License-Identifier: Apache-2.0
"""Trainable sparse projection stacks, including optional corrected group routing."""

from __future__ import annotations

import math

import torch
from torch import nn

from ..kernels.execution import check, integer
from ..kernels.experts import ExpertMLP, Gate
from .base import Bound, boolean, factory_options, input_width, optional, parameter
from .linear import Linear


class Mixture(Bound, nn.Module):
    """A trainable router and three expert stacks for a B2 gated MLP."""

    def __init__(self, session, width, intermediate, policy, *, out_features=None,
                 bias=False, router_bias=False, activation="silu", clip=0.,
                 device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "width")
        self.intermediate = integer(intermediate, "intermediate")
        self.out_features = width if out_features is None else integer(out_features, "output width")
        check(isinstance(policy, Gate), "expected a Gate policy")
        self.policy = policy
        self.operator = ExpertMLP(policy, activation, clip)
        boolean(bias, "bias")
        options = factory_options(device, dtype)
        count = policy.experts
        self.router = Linear(session, width, count, router_bias, **options)
        self.gate = parameter((count, intermediate, width), options)
        self.up = parameter((count, intermediate, width), options)
        self.down = parameter((count, self.out_features, intermediate), options)
        optional(self, "gate_bias", (count, intermediate), options, bias)
        optional(self, "up_bias", (count, intermediate), options, bias)
        optional(self, "down_bias", (count, self.out_features), options, bias)
        correction = torch.zeros(count, **options) if policy.correction else None
        self.register_buffer("correction", correction)
        self.reset_experts()

    def reset_experts(self):
        for name in ("gate", "up", "down"):
            matrix = getattr(self, name)
            bias = getattr(self, name + "_bias")
            bound = 1. / math.sqrt(matrix.size(-1))
            nn.init.uniform_(matrix, -bound, bound)
            if bias is not None:
                nn.init.uniform_(bias, -bound, bound)

    def _run(self, input, enabled, residual, logits, diagnostics):
        input_width(input, self.width)
        if logits is None:
            logits = self.router(input)
        invoke = self.operator.route if diagnostics else self.operator
        return invoke(self.session, input, logits, self.gate, self.up, self.down,
                      gate_bias=self.gate_bias, up_bias=self.up_bias, down_bias=self.down_bias,
                      correction=self.correction, enabled=enabled, residual=residual)

    def forward(self, input, *, enabled=None, residual=None, logits=None):
        """Supplying external router scores bypasses this layer's router projection."""
        return self._run(input, enabled, residual, logits, False)

    def route(self, input, *, enabled=None, residual=None, logits=None):
        """Run once and return both the module output and detached routing diagnostics."""
        return self._run(input, enabled, residual, logits, True)

    @torch.no_grad()
    def update_correction(self, dispatch, step, *, center=True):
        """Apply a load-based bias step for the next forward.

        Experts receiving fewer than the mean accepted count are boosted.
        Perform this update only after backward, which needs the previous
        routing values for replay. A batch with no accepted tokens is a no-op.
        """
        from ..kernels.execution import scalar
        from ..kernels.experts import Dispatch

        check(self.correction is not None, "this policy has no correction buffer")
        check(isinstance(dispatch, Dispatch), "expected an expert Dispatch")
        check(tuple(dispatch.counts.shape) == (self.policy.experts,)
              and dispatch.counts.dtype == torch.uint32, "wrong expert counts")
        boolean(center, "center")
        step = scalar(step, "step", low=0.)
        if not step or not dispatch.accepted:
            return
        counts = dispatch.counts.to(device="cpu", dtype=torch.float64)
        change = (counts.mean() - counts).sign() * step
        if center:
            change -= change.mean()
        updated = self.correction.to(device="cpu", dtype=torch.float64) + change
        narrowed = updated.to(self.correction.dtype)
        check(bool(narrowed.isfinite().all()), "correction would overflow parameter dtype")
        self.correction.copy_(narrowed)

    def extra_repr(self):
        return (f"width={self.width}, intermediate={self.intermediate}, "
                f"out_features={self.out_features}, experts={self.policy.experts}, top={self.policy.top}")
