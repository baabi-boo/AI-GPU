# SPDX-License-Identifier: Apache-2.0
"""Process installation and context-local routing for the PyTorch private keys."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
import os
import threading

import torch

from .. import device as backend
from .. import registration
from ..kernels import Session
from ..nn.base import session_type
from .capture import Log


@dataclass(frozen=True, slots=True)
class _Binding:
    session: Session
    log: Log | None


_bindings = ContextVar("aigpu_native_sessions", default=())
_keys = ("AutogradPrivateUse1", "PrivateUse1")
_lock = threading.Lock()
_libraries = ()
_owner = None


@lru_cache(maxsize=1)
def _handlers():
    from . import interpolation, normalization, spatial

    result = {}
    for provider in (spatial, interpolation, normalization):
        for name, function in provider.handlers():
            if name in result:
                raise RuntimeError(f"duplicate native ATen operation {name}")
            result[name] = function
    return result


def operators():
    """Return the supported default ATen overloads without installing any."""
    return tuple(sorted(_handlers()))


def installed():
    """Report whether the native routes are available in the current process."""
    return bool(_libraries) and _owner == os.getpid()


def _lookup(ordinal):
    bindings = _bindings.get()
    if not bindings or bindings[ordinal] is None:
        raise RuntimeError(f"no native session for aigpu:{ordinal}, enter aigpu_torch.dispatch.bind")
    binding = bindings[ordinal]
    session_type(binding.session)
    return binding


def active_session(device=None):
    """Get the session currently serving the requested logical ordinal."""
    registration.configuration()
    return _lookup(backend._ordinal(device)).session


def _prepare(name, function):
    # The dispatcher may omit trailing defaults, including empty strides.
    # Resolve them against the installed PyTorch schema. This also avoids
    # guessing names when two variants differ only in optional scale axes.
    schema = torch._C._dispatch_find_schema_or_throw("aten::" + name, "").schema()
    if (any(arg.alias_info is not None for arg in schema.arguments)
            or any(ret.alias_info is not None for ret in schema.returns)):
        raise RuntimeError(f"native route requires a functional schema for {name}")
    names = tuple(arg.name for arg in schema.arguments)
    defaults = {arg.name: arg.default_value for arg in schema.arguments if arg.has_default_value()}
    for key in _keys:
        if torch._C._dispatch_has_kernel_for_dispatch_key("aten::" + name, key):
            raise RuntimeError(f"refusing to replace existing {key} registration for aten::{name}")

    def dispatch(*args, **kwargs):
        registration.configuration()
        if len(args) > len(names) or any(k not in names[len(args):] for k in kwargs):
            raise TypeError(f"invalid argument list for aten::{name}")
        values = dict(zip(names, args))
        values.update(kwargs)
        for label in names:
            if label not in values:
                if label not in defaults:
                    raise TypeError(f"missing {label} for aten::{name}")
                values[label] = defaults[label]
        first = values[names[0]]
        if not torch.is_tensor(first) or first.device.type != "aigpu":
            raise ValueError(f"aten::{name} requires a primary aigpu tensor")
        ordinal = first.device.index
        binding = _lookup(ordinal)
        for item in values.values():
            if torch.is_tensor(item) and item.device != first.device:
                raise ValueError(f"aten::{name} requires all tensors on {first.device}")
        if binding.log is not None:
            return binding.log._run(name, ordinal, binding.session, function, values)
        return function(binding.session, **values)

    return dispatch


def install():
    """Opt in to the native B2 dispatcher for this process.

    Call register first. Installation is idempotent and permanent. A
    scope must still bind a Session to each device used in the forward.
    """
    global _libraries, _owner
    registration.configuration()
    if installed():
        return operators()
    with _lock:
        if not installed():
            prepared = {name: _prepare(name, fn) for name, fn in _handlers().items()}
            libraries = []
            try:
                for key in _keys:
                    lib = torch.library.Library("aten", "IMPL", key)
                    libraries.append(lib)
                    for name, dispatch in prepared.items():
                        lib.impl(name, dispatch)
            except BaseException:
                for lib in reversed(libraries):
                    lib._destroy()
                raise
            _owner = os.getpid()
            _libraries = tuple(libraries)
    return operators()


def _replace(config, ordinal, binding):
    previous = _bindings.get() or (None,) * config.devices
    return _bindings.set(previous[:ordinal] + (binding,) + previous[ordinal + 1:])


@contextmanager
def bind(session, device=None, *, log=None):
    """Route a logical aigpu device to a Session for this Python context.

    Nested scopes restore their caller even after exceptions. This does
    not change torch.aigpu.current_device() or close the supplied session.
    Native backward captures the forward session independently of this scope.
    """
    config = registration.configuration()
    session_type(session)
    ordinal = backend._ordinal(device)
    if log is not None and not isinstance(log, Log):
        raise TypeError("dispatch log must be a Log")
    if not installed():
        install()
    token = _replace(config, ordinal, _Binding(session, log))
    try:
        yield session
    finally:
        _bindings.reset(token)


@contextmanager
def suspend(device=None):
    """Temporarily reject native forward calls on a selected device."""
    config = registration.configuration()
    token = _replace(config, backend._ordinal(device), None)
    try:
        yield
    finally:
        _bindings.reset(token)
