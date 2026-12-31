# SPDX-License-Identifier: Apache-2.0
"""Bindings for the standalone, explicitly selected owner scan library."""

from __future__ import annotations

import ctypes as ct
from functools import lru_cache
import os
from pathlib import Path

import numpy as np

from .._abi import Address, CollectiveError, Handle, Pointer, U32, U64, _fields


VERSION = 1
HOST = 1
SIMX = 2
METRICS = ("dot", "cosine")
PAIR = np.dtype([("row", "<i8"), ("score", "<f8")])


class Options(ct.Structure):
    _fields_ = (_fields(U32, "struct_size backend block_threads reserved")
                + _fields(U64, "host_bytes device_bytes products")
                + [("image", ct.c_char_p)])


class Shape(ct.Structure):
    _fields_ = _fields(U32, "struct_size metric rows first owned width queries k padding "
                       "tile exclusions reserved")


class Input(ct.Structure):
    _fields_ = (_fields(Address, "queries offsets exclusions")
                + _fields(U64, "query_elements offset_elements excluded_elements"))


class TypedInput(ct.Structure):
    _fields_ = (_fields(Address, "queries offsets exclusions")
                + _fields(U64, "query_bytes offset_elements excluded_elements"))


class Plan(ct.Structure):
    _fields_ = (_fields(U32, "capacity scan_rows maximum_tile minimum_pushes")
                + _fields(U64, "products pairs host_bytes device_bytes upload_bytes download_bytes"))


class Progress(ct.Structure):
    _fields_ = _fields(U32, "next remaining pushes aborted")


class Receipt(ct.Structure):
    _fields_ = (_fields(U32, "backend pushes launches block_threads")
                + _fields(U64, "products norm_products filtered considered replacements "
                          "selected sentinels upload_bytes download_bytes issued_threads execution_ns"))


_SIGNATURES = {
    "Defaults": (U32, Pointer(Options)),
    "Open": (Pointer(Options), Pointer(Handle)),
    "Close": (Handle,),
    "Estimate": (Handle, Pointer(Shape), Pointer(Plan)),
    "Begin": (Handle, Pointer(Shape), Pointer(Input), Pointer(U64)),
    "Push": (Handle, U64, U32, U32, Address, U64),
    "Inspect": (Handle, U64, Pointer(Progress)),
    "Finish": (Handle, U64, Address, U64, Pointer(Receipt)),
    "Cancel": (Handle, U64),
}

_TYPED = {
    "EstimateTyped": (Handle, Pointer(Shape), U32, U32, Pointer(Plan)),
    "BeginTyped": (Handle, Pointer(Shape), U32, U32, Pointer(TypedInput), Pointer(U64)),
    "PushTyped": (Handle, U64, U32, U32, U32, Address, U64),
}


def image(value):
    if not isinstance(value, (str, os.PathLike)):
        raise TypeError("kernel path must be a string or path")
    path = Path(value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"expected a regular file, got {path}")
    return path


class Api:
    """Immutable dispatch table. No run or device is cached here."""

    def __init__(self, path):
        if not np.little_endian or ct.sizeof(Address) != 8:
            raise ImportError("owner binding requires a little-endian 64-bit host")
        self.path = path
        self.library = ct.CDLL(str(path))
        try:
            self._bind("Version", (), U32)
            if self.Version() != VERSION:
                raise ImportError("incompatible owner ABI version")
            self._bind("Backends", (), U32)
            self._bind("LastError", (), ct.c_char_p)
            for name, signature in _SIGNATURES.items():
                self._bind(name, signature, U32)
            self.typed = all(hasattr(self.library, "aigpuCclOwner" + name) for name in _TYPED)
            if self.typed:
                for name, signature in _TYPED.items():
                    self._bind(name, signature, U32)
        except AttributeError as exc:
            raise ImportError(f"missing owner API in {path}") from exc
        if self.query(Options, self.Defaults, HOST).struct_size != ct.sizeof(Options):
            raise ImportError("owner options layout mismatch")

    def _bind(self, name, args, result):
        method = getattr(self.library, "aigpuCclOwner" + name)
        method.argtypes = args
        method.restype = result
        setattr(self, name, method)

    def check(self, status):
        if status:
            detail = self.LastError().decode("utf-8", errors="replace")
            raise CollectiveError(status, detail)

    def query(self, kind, method, *args):
        result = kind()
        self.check(method(*args, ct.byref(result)))
        return result


@lru_cache(maxsize=8)
def _load(path):
    return Api(path)


def library(path):
    return _load(image(path))
