# SPDX-License-Identifier: Apache-2.0
"""Route PyTorch's batch normalization primitive to the native channel ABI."""

from __future__ import annotations

import threading

import torch

from ..channel import ChannelNorm, Population
from ..channel.state import Running
from ..kernels.execution import FLOATS, check, dims, scalar


# A train call can be followed by a backward from another graph while
# the live population advances. Serialize snapshots and publications
# per logical device rather than locking all sessions together.
_locks = tuple(threading.RLock() for _ in range(8))


def _statistics_type(x, *parameters):
    check(x.dtype in FLOATS, "unsupported batch normalization dtype")
    types = {p.dtype for p in parameters if p is not None}
    check(not types or (len(types) == 1 and types <= {torch.float32, x.dtype}),
          "all normalization parameters must share the input dtype or be FP32")
    return next(iter(types), x.dtype)


def _batch_norm(session, input, weight, bias, running_mean, running_var, training, momentum, eps):
    """Return output and detached ATen saved statistics for a single batch."""
    shape = dims(input, "batch normalization", minimum=2, maximum=5)
    channels = shape[1]
    kind = _statistics_type(input, weight, bias, running_mean, running_var)
    check((running_mean is None) == (running_var is None),
          "running mean and variance must be provided together")
    check(training or running_mean is not None, "inference requires running statistics")
    spec = ChannelNorm("batch" if training else "frozen", eps=eps)
    momentum = scalar(momentum, "momentum", low=0., high=1.)
    lock = _locks[input.device.index]
    with lock:
        state = None
        options = {}
        if running_mean is not None:
            state = Running.capture(Population(running_mean, running_var), channels=channels,
                                    device=input.device, reads=(input, weight, bias))
            options["population"] = state.snapshot
            if training:
                options["momentum"] = momentum
        result = spec(session, input, weight, bias, save=training, **options)
        if training:
            mean = result.statistics.mean.to(dtype=kind)
            inverse = result.statistics.inverse_std.to(dtype=kind)
            if state is not None:
                state.publish(result.updated)
        else:
            mean = torch.empty(0, device=input.device, dtype=kind)
            inverse = torch.empty_like(mean)
        return result.output, mean, inverse


def handlers():
    # InstanceNorm is also implemented by an ATen composite. It reshapes
    # the instance/channel axes and calls this primitive before reducing
    # the per-instance running vectors. Keep that public contract intact.
    yield "native_batch_norm", _batch_norm
