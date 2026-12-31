# SPDX-License-Identifier: Apache-2.0
"""Module utilities for explicit kernel sessions and native tensor types."""

from __future__ import annotations

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, integer
from ..kernels.session import Session


def factory_options(device, dtype):
    selected = dtype if dtype is not None else torch.get_default_dtype()
    check(selected in FLOATS, "B2 kernel modules require a floating dtype up to FP32")
    if device is not None:
        check(torch.device(device).type in ("cpu", "aigpu"), "unsupported B2 tensor device")
    return {"device": device, "dtype": selected}


def boolean(value, key):
    check(type(value) is bool, f"{key} must be boolean")
    return value


def session_type(session):
    if not isinstance(session, Session):
        raise TypeError("expected a B2 kernel Session")
    session._check_process()
    session._check_live()
    return session


class Bound:
    """Mixin for native layers. Sessions are resources, never model parameters."""

    _b2_session: Session

    @property
    def session(self):
        return self._b2_session

    def _bind(self, session):
        self._b2_session = session_type(session)


def bind(module, session):
    """Rebind all B2 descendants in place before the next forward.

    This does not retarget graphs recorded by an earlier forward. Keep
    the old session open until those graphs have completed backward.
    """
    check(isinstance(module, nn.Module), "expected a PyTorch module")
    checked = session_type(session)
    for child in module.modules():
        if isinstance(child, Bound):
            child._b2_session = checked
    return module


def sessions(module):
    """Return distinct bound sessions in traversal order."""
    return tuple(dict.fromkeys(child.session for child in module.modules() if isinstance(child, Bound)))


def input_width(value, expected, label="input"):
    check(isinstance(value, torch.Tensor) and value.ndim > 0 and value.shape[-1] == expected,
          f"{label} needs a final dimension of {expected}")


def parameter(shape, options, *, trainable=True):
    for n in shape:
        integer(n, "parameter dimension")
    return nn.Parameter(torch.empty(shape, **options), requires_grad=trainable)


def optional(module, name, shape, options, enabled):
    tensor = parameter(shape, options) if enabled else None
    module.register_parameter(name, tensor)
    return tensor
