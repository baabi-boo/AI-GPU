# SPDX-License-Identifier: Apache-2.0
"""Typed bindings for the AIGPUW01 image and projection protocols."""

from __future__ import annotations

import ctypes as ct

from ..kernels.execution import Bytes, F32, F64, Floats, Indices, U32, U64, require


class Shape(ct.Structure):
    _fields_ = [(k, U32) for k in ("rows", "cols", "group", "bits", "encoding",
                                   "outliers", "flags", "reserved")]


class Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in ("groups", "image_bytes", "record_offset",
                                   "record_bytes", "code_bytes", "override_offset")]


class Pack(ct.Structure):
    _fields_ = [("weight", Floats), ("importance", Floats), ("order", Indices),
                ("trials", U32), ("minimum", F32)]


class Statistics(ct.Structure):
    _fields_ = [("squared_error", F64), ("weighted_error", F64), ("max_error", F64),
                ("zeros", U64), ("overrides", U64), ("clipped_groups", U64)]


class Gptq(ct.Structure):
    _fields_ = [("qweight", Indices), ("qzeros", Indices), ("scales", Floats),
                ("group_index", Indices), ("weight_words", U64), ("zero_words", U64),
                ("scale_elements", U64), ("group_indices", U64), ("flags", U32), ("reserved", U32)]


class Projection(ct.Structure):
    _fields_ = [
        ("weight", Shape), ("tokens", U32), ("optional", U32), ("gradients", U32),
        ("controls", U32), ("activation", U32), ("input_type", U32), ("weight_type", U32),
        ("partitions", U32), ("alpha", F32), ("beta", F32),
    ]


class Footprint(ct.Structure):
    _fields_ = [
        ("elements", U64 * 4), ("result_elements", U64), ("workspace_bytes", U64),
        ("staging_bytes", U64), ("device_bytes", U64), ("resident_bytes", U64),
    ]


class Arrays(ct.Structure):
    _fields_ = [("inputs", Floats * 4), ("upstream", Floats), ("enabled", Bytes),
                ("result", Floats), ("derivatives", Floats * 4)]


class Cache(ct.Structure):
    _fields_ = [("images", U64), ("bytes", U64), ("successful_calls", U64), ("avoided_bytes", U64)]


_P = ct.POINTER
_IMAGE = ct.c_char_p
_INPUT = [_IMAGE, U64]
_CODEC = {
    "requirements": [_P(Shape), _P(Sizes)],
    "describe": [*_INPUT, _P(Shape), _P(Sizes)],
    "unpack": [*_INPUT, Floats, U64],
    "pack": [_P(Shape), _P(Pack), Bytes, U64, _P(Statistics)],
    "gptq": [_P(Shape), _P(Gptq), Bytes, U64],
    "plan": [_P(Projection), _P(Footprint)],
}
_CACHE = {
    "load": [*_INPUT, _P(U64)],
    "release": [U64],
    "cache": [_P(Cache)],
    "project": [U64, _P(Projection), _P(Arrays)],
}


class Library:
    """Session-owned symbol table. Build it lazily to keep older ABIs usable."""

    def __init__(self, ctx):
        require(ct.sizeof(ct.c_void_p) == 8, "packed weights need a 64-bit host")
        for kind, size in ((Shape, 32), (Sizes, 48), (Pack, 32), (Statistics, 48), (Gptq, 72),
                           (Projection, 72), (Footprint, 72), (Arrays, 88), (Cache, 32)):
            require(ct.sizeof(kind) == size, f"wrong C layout for {kind.__name__}")
        self._ctx = ctx
        self._functions = {}
        for key, types in _CODEC.items():
            self._functions[key] = ctx.symbol("aigpu_weight_" + key, types)
        for key, types in _CACHE.items():
            stem = "aigpu_weight_" + ("" if key == "project" else key + "_")
            if ctx.native is None:
                name = stem + "host"
                signature = [*types, U32] if key == "project" else types
            else:
                name = stem + "run"
                signature = [ct.c_void_p, *types]
            self._functions[key] = ctx.symbol(name, signature)

    def __call__(self, key, *args):
        function = self._functions[key]
        if key in _CACHE:
            if self._ctx.native is not None:
                native = self._ctx.native
                native._ensure()
                args = (native._handle, *args)
            elif key == "project":
                args = (*args, self._ctx.limits.workers)
        self._ctx.require(function.__name__, function(*args))

    def close(self):
        self._functions.clear()
        self._ctx = None
