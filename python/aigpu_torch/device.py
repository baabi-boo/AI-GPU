# SPDX-License-Identifier: Apache-2.0
"""Python device hooks for torch.aigpu, with synchronous host semantics."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from numbers import Integral
import os
import operator

import torch

from . import registration


_MASK = (1 << 64) - 1
_FIELDS = ("limit", "allocated", "peak_allocated", "blocks", "peak_blocks",
           "allocations", "releases", "denied")


def _api():
    registration.configuration()
    return torch.ops.aigpu_runtime


def _is_in_bad_fork():
    config = registration._config
    return config is not None and config.pid != os.getpid()


def is_initialized():
    return registration.is_registered()


def is_available():
    return is_initialized() and device_count() > 0


def device_count():
    return _api().device_count() if is_initialized() else 0


def current_device():
    return _api().current_device()


def _ordinal(device):
    if device is None:
        return current_device()
    if isinstance(device, Integral) and not isinstance(device, bool):
        ix = int(device)
    elif isinstance(device, str):
        if device == "aigpu":
            return current_device()
        prefix, sep, suffix = device.partition(":")
        if prefix != "aigpu" or not sep or len(suffix) != 1 or suffix not in "01234567":
            raise ValueError(f"expected an aigpu device, got {device}")
        ix = int(suffix)
    elif isinstance(device, torch.device):
        if device.type != "aigpu":
            raise ValueError(f"expected an aigpu device, got {device}")
        ix = current_device() if device.index is None else device.index
    else:
        raise ValueError("expected an aigpu device or ordinal")
    if not 0 <= ix < device_count():
        raise ValueError(f"logical device {ix} unavailable")
    return ix


def _exchange_device(device):
    return _api().exchange_device(_ordinal(device))


def _maybe_exchange_device(device):
    if device == -1:
        return current_device()
    return _exchange_device(device)


def set_device(device):
    _exchange_device(device)


@contextmanager
def device(ordinal):
    """Temporarily change the current ordinal on this calling thread."""
    previous = _exchange_device(ordinal)
    try:
        yield
    finally:
        _exchange_device(previous)


def synchronize(device=None):
    _api().synchronize(_ordinal(device))


@dataclass(frozen=True, slots=True)
class DeviceProperties:
    index: int
    name: str
    total_memory: int
    execution: str
    streams_synchronous: bool
    active_hardware: bool

    def as_record(self):
        return asdict(self)


def get_device_properties(device=None):
    ordinal = _ordinal(device)
    return DeviceProperties(ordinal, f"B2 host reference {ordinal}", memory_stats(ordinal)["limit"],
                            registration.configuration().execution, True, False)


def get_device_name(device=None):
    return get_device_properties(device).name


def get_amp_supported_dtype():
    return [torch.float16, torch.bfloat16]


def reference_operators():
    """The specific ATen overloads delegated to CPU kernels."""
    return tuple(_api().reference_ops())


def memory_stats(device=None):
    return dict(zip(_FIELDS, _api().memory_stats(_ordinal(device)), strict=True))


def memory_allocated(device=None):
    return memory_stats(device)["allocated"]


def max_memory_allocated(device=None):
    return memory_stats(device)["peak_allocated"]


def memory_reserved(device=None):
    # There is no idle block cache in the framework host allocator.
    return memory_allocated(device)


def max_memory_reserved(device=None):
    return max_memory_allocated(device)


def mem_get_info(device=None):
    data = memory_stats(device)
    return data["limit"] - data["allocated"], data["limit"]


def reset_peak_memory_stats(device=None):
    _api().reset_peak(_ordinal(device))


def set_memory_limit(nbytes, device=None):
    if type(nbytes) is not int or not 1 <= nbytes <= (1 << 63) - 1:
        raise ValueError("expected a positive allocation limit")
    _api().set_limit(_ordinal(device), nbytes)


def counters(device=None):
    """Read per-kernel totals, which can advance between individual reads."""
    ordinal = _ordinal(device)
    api = _api()
    return {key: api.counter(ordinal, key) for key in api.counter_names(ordinal)}


def reset_counters(device=None):
    _api().reset_counters(_ordinal(device))


def _encode(seed):
    if isinstance(seed, bool):
        raise TypeError("seed must be an integer")
    value = operator.index(seed)
    if not -(1 << 63) <= value <= _MASK:
        raise ValueError("seed outside PyTorch's 64-bit range")
    return value - (1 << 64) if value >= (1 << 63) else value


def manual_seed(seed):
    _api().manual_seed(current_device(), _encode(seed))


def manual_seed_all(seed):
    value = _encode(seed)
    api = _api()
    for ix in range(device_count()):
        api.manual_seed(ix, value)


def initial_seed():
    return _api().initial_seed(current_device()) & _MASK


def seed():
    manual_seed(int.from_bytes(os.urandom(8), "little"))


def seed_all():
    manual_seed_all(int.from_bytes(os.urandom(8), "little"))


def get_rng_state(device=None):
    return _api().rng_state(_ordinal(device))


def set_rng_state(state, device=None):
    if not isinstance(state, torch.Tensor) or state.device.type != "cpu":
        raise TypeError("expected a CPU tensor holding the RNG state")
    _api().restore(_ordinal(device), state)


def get_rng_state_all():
    return [get_rng_state(ix) for ix in range(device_count())]


def set_rng_state_all(states):
    saved = tuple(states)
    if len(saved) != device_count():
        raise ValueError("provide one RNG state for each logical device")
    old = get_rng_state_all()
    try:
        for ix, state in enumerate(saved):
            set_rng_state(state, ix)
    except BaseException:
        for ix, state in enumerate(old):
            set_rng_state(state, ix)
        raise


def _stream(ordinal, handle):
    # The variant with three identifiers reconstructs an existing stream.
    return torch.Stream(stream_id=handle, device_index=ordinal, device_type=_get_device_type())


def _get_device_type():
    return int(torch._C._autograd.DeviceType.PrivateUse1.value)


def current_stream(device=None):
    ordinal = _ordinal(device)
    return _stream(ordinal, _api().current_stream(ordinal))


def default_stream(device=None):
    return _stream(_ordinal(device), 0)


def Stream(device=None, priority=0):
    ordinal = _ordinal(device)
    return torch.Stream(device=torch.device("aigpu", ordinal), priority=priority)


def Event(enable_timing=False):
    return torch.Event(device=torch.device("aigpu", current_device()), enable_timing=enable_timing)


def _set_stream_by_id(stream_id, device_index, device_type):
    if device_type != _get_device_type():
        raise ValueError("expected an aigpu stream")
    ordinal = _ordinal(device_index)
    _api().exchange_stream(ordinal, stream_id)
    set_device(ordinal)


def set_stream(stream):
    if not isinstance(stream, torch.Stream) or stream.device.type != "aigpu":
        raise ValueError("expected a torch.aigpu stream")
    _set_stream_by_id(stream.stream_id, stream.device_index, stream.device_type)


@contextmanager
def stream(target):
    if target is None:
        yield
        return
    if not isinstance(target, torch.Stream) or target.device.type != "aigpu":
        raise ValueError("expected a torch.aigpu stream")
    previous = current_device()
    ordinal = _ordinal(target.device_index)
    saved = _api().exchange_stream(ordinal, target.stream_id)
    try:
        set_device(ordinal)
        yield target
    finally:
        _api().exchange_stream(ordinal, saved)
        set_device(previous)
