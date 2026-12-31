# SPDX-License-Identifier: Apache-2.0
"""A PyTorch optimizer that submits a whole mixed-rule update to the native B2 ABI."""

from __future__ import annotations

from contextlib import contextmanager
import threading

import torch

from ..kernels.execution import FLOATS, check, scalar
from ..kernels.session import Session
from .checkpoint import metadata, restore
from .native import Batch
from .parameters import collect, publish
from .policy import Clipping, DynamicScale, Rule, group_defaults


class Optimizer(torch.optim.Optimizer):
    """SGD, Adam, AdamW, Lion, AdaGrad and RMSProp on one clipping domain.

    Each parameter group may specify its own algorithm. Omitted gradients
    and groups using `hold` retain weights and state without advancing
    their update counts. The default AdamW has zero weight decay unless
    explicitly requested. Supply an open kernel Session through the last
    step. All native parameters, gradients and accumulators use FP32.
    """

    def __init__(self, session, params, *, algorithm="adamw", lr=1.e-3,
                 weight_decay=0., maximize=False, clipping=None, dynamic_scale=None,
                 skip_nonfinite=None, **options):
        check(isinstance(session, Session) and not session.closed, "expected an open kernel session")
        self.session = session
        self._mutex = threading.Lock()
        self._last_report = None
        self.clipping = Clipping() if clipping is None else clipping
        check(isinstance(self.clipping, Clipping), "expected Clipping limits")
        if dynamic_scale is not None:
            check(isinstance(dynamic_scale, DynamicScale), "expected DynamicScale settings")
        self._scaling = None if dynamic_scale is None else dynamic_scale.start()
        if skip_nonfinite is None:
            skip_nonfinite = dynamic_scale is not None
        check(type(skip_nonfinite) is bool and (dynamic_scale is None or skip_nonfinite),
              "dynamic scaling requires overflow skipping")
        self.skip_nonfinite = skip_nonfinite
        defaults = group_defaults(algorithm, lr, weight_decay, maximize, options)
        super().__init__(params, defaults)

    def add_param_group(self, param_group):
        check(isinstance(param_group, dict), "expected a parameter group")
        options = {**self.defaults, **param_group}
        unknown = options.keys() - self.defaults.keys() - {"params", "param_names", "initial_lr", "name"}
        check(not unknown, f"unknown parameter group options {unknown}")
        Rule.parse(options)
        super().add_param_group(param_group)

    def __reduce_ex__(self, protocol):
        raise TypeError("save optimizer.state_dict(), not the bound kernel session")

    @contextmanager
    def _exclusive(self):
        if not self._mutex.acquire(blocking=False):
            raise RuntimeError("an optimizer transaction is already in progress")
        try:
            yield
        finally:
            self._mutex.release()

    @property
    def scaling(self):
        return self._scaling

    @property
    def last_report(self):
        return self._last_report

    def state_dict(self):
        """Serialize groups, FP32 state, clipping and scaling with no process resources."""
        with self._exclusive():
            result = super().state_dict()
            result["b2"] = metadata(self)
            return result

    def load_state_dict(self, state_dict):
        with self._exclusive():
            restore(self, state_dict)

    def get_scale(self):
        return self.scaling.value if self.scaling is not None else 1.

    def scale(self, loss):
        """Form a scaled FP32 loss. Accumulate gradients at one scale until step()."""
        check(isinstance(loss, torch.Tensor) and loss.layout == torch.strided
              and loss.dtype in FLOATS and loss.device.type in ("cpu", "aigpu"),
              "expected a real B2 loss tensor")
        return loss.float() * self.get_scale()

    @torch.no_grad()
    def reset_state(self, *, group=None):
        """Discard moments and masters after deliberate parameter or algorithm replacement."""
        with self._exclusive():
            if group is None:
                self.state.clear()
            else:
                check(type(group) is int and 0 <= group < len(self.param_groups),
                      "invalid parameter group")
                for parameter in self.param_groups[group]["params"]:
                    self.state.pop(parameter, None)
            self._last_report = None

    @torch.no_grad()
    def refresh_masters(self):
        """Adopt externally modified half-precision weights while keeping moments and counts."""
        with self._exclusive():
            replacements = []
            for param, data in self.state.items():
                if "master" not in data:
                    continue
                check(param.dtype in (torch.float16, torch.bfloat16)
                      and data["master"].shape == param.shape, "incompatible master parameter")
                value = param.detach().to(device="cpu", dtype=torch.float32, copy=True,
                                          memory_format=torch.contiguous_format)
                check(bool(value.isfinite().all()), "nonfinite master parameter")
                replacements.append((data, value))
            for data, value in replacements:
                data["master"] = value
            return len(replacements)

    def _capture(self, loss_scale):
        check(isinstance(self.clipping, Clipping), "expected Clipping limits")
        check(type(self.skip_nonfinite) is bool and (self.scaling is None or self.skip_nonfinite),
              "invalid overflow handling")
        if loss_scale is not None:
            check(self.scaling is None, "external and dynamic loss scaling cannot be combined")
            scale = scalar(loss_scale, "loss scale", low=2. ** -149)
        else:
            scale = self.get_scale()
        ranges, params = collect(self.param_groups, self.state)
        if not ranges:
            return None, ()
        batch = Batch(ranges, self.clipping, scale, self.skip_nonfinite, self.scaling)
        return batch, params

    def estimate(self, *, loss_scale=None):
        """Query the payload sizes for parameters with currently populated gradients."""
        with self._exclusive():
            batch, _ = self._capture(loss_scale)
            if batch is None:
                return None
            return self.session._submit(batch, None, estimate=True)

    @torch.no_grad()
    def step(self, closure=None, *, loss_scale=None):
        """Submit one update. Return the closure result and expose statistics as last_report.

        An optional closure must call backward itself. Pass loss_scale for
        externally scaled gradients, or use the dynamic policy and scale().
        Skip detection, value clipping and norm clipping occur in the
        library before any optimizer update. Caller gradients are unmodified.
        """
        with self._exclusive():
            self._last_report = None
            loss = None
            if closure is not None:
                with torch.enable_grad():
                    loss = closure()
            batch, entries = self._capture(loss_scale)
            if batch is None:
                return loss
            result = self.session._submit(batch, entries)
            if not result.report.skipped:
                publish(entries, result.candidates, self.state)
            self._scaling = result.scaling
            self._last_report = result.report
            return loss
