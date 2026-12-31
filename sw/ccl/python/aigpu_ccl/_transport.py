# SPDX-License-Identifier: Apache-2.0
"""Optional Linux local-process ABI. Bind on first use of a distributed object."""

from __future__ import annotations

import ctypes as ct
import threading

from . import _abi
from ._abi import Address, Binding, Handle, MAX_RANKS, Pointer, Size, Statistics, U32, U64, _fields

MAX_U64 = (1 << 64) - 1
MAX_INT = (1 << 31) - 1
MAX_TIMEOUT = 86_400_000
MAX_ARGS = 4096
MAX_WORKER_BYTES = 1 << 20
VERSION = 1


class Limits(ct.Structure):
    _fields_ = _fields(Size, "struct_size packet_bytes agreement_bytes metadata_bytes gathered_bytes")


class Call(ct.Structure):
    _fields_ = _fields(U64, "tag timeout_ms")


class CommInfo(ct.Structure):
    _fields_ = [*_fields(U32, "rank size"), ("epoch", U64), ("limits", Limits)]


class Progress(ct.Structure):
    _fields_ = [("completed", U64), *_fields(U32, "active aborted")]


class Traffic(ct.Structure):
    _fields_ = _fields(U64, "sent_frames received_frames sent_bytes received_bytes "
                            "sent_payload received_payload send_waits receive_waits")


class Report(ct.Structure):
    _fields_ = [*_fields(U64, "epoch sequence tag elapsed_ns"), ("traffic", Traffic)]


class Subgroup(ct.Structure):
    _fields_ = [("child", Handle), ("size", U32), ("members", U32 * MAX_RANKS),
                ("report", Report)]


class Directory(ct.Structure):
    _fields_ = [("size", U32), ("lengths", Size * MAX_RANKS), ("report", Report)]


class ProgramInfo(ct.Structure):
    _fields_ = [("size", U32), *_fields(Size, "agreement_bytes largest_packet")]


class Outcome(ct.Structure):
    _fields_ = [("local_saturated", Size), ("totals", Statistics), ("report", Report)]


class Worker(ct.Structure):
    _fields_ = [("executable", ct.c_char_p), ("arguments", Pointer(ct.c_char_p)),
                ("argument_count", Size), ("directory", ct.c_char_p)]


class Exit(ct.Structure):
    _fields_ = [("rank", U32), *_fields(ct.c_int32, "pid code signal_number")]


class JobReport(ct.Structure):
    _fields_ = [*_fields(U32, "reason size"), ("elapsed_ns", U64), ("workers", Exit * MAX_RANKS)]


_SIGNATURES = {
    "DefaultLimits": (Pointer(Limits),),
    "DefaultCall": (Pointer(Call),),
    "OpenLocal": (U32, U64, Pointer(Limits), Size, Pointer(Handle)),
    "LocalRank": (Handle, U32, Pointer(Handle)),
    "Attach": (U32, Pointer(ct.c_int), Size, U64, Pointer(Limits), Pointer(Handle)),
    "GetComm": (Handle, Pointer(CommInfo)),
    "GetProgress": (Handle, Pointer(Progress)),
    "Abort": (Handle,),
    "Barrier": (Handle, Pointer(Call), Pointer(Report)),
    "Split": (Handle, U64, Pointer(U32), U32, Pointer(Call), Pointer(Subgroup)),
    "GatherRecords": (Handle, Address, Size, Pointer(Call), Pointer(Handle)),
    "GetDirectory": (Handle, Pointer(Directory)),
    "ReadRecord": (Handle, U32, Address, Size),
    "Lengths": (Handle, Size, Pointer(Call), Pointer(Size), Size, Pointer(Report)),
    "Counts": (Handle, Pointer(Size), Size, Pointer(Call), Pointer(Size), Size, Pointer(Report)),
    "Prepare": (Handle, Size, Pointer(Handle)),
    "GetProgram": (Handle, Pointer(ProgramInfo)),
    "ExecuteRank": (Handle, Handle, Pointer(Binding), Pointer(Call), Pointer(Outcome)),
    "Launch": (U64, Pointer(Worker), Size, Size, Pointer(Handle)),
    "Join": (ct.c_char_p, Pointer(Limits), Pointer(Handle)),
    "CancelJob": (Handle,),
    "WaitJob": (Handle, U64, U64, Pointer(JobReport)),
}

_binding = threading.Lock()


def require(api):
    """Leave the original 32-symbol ABI usable for portable, in-memory programs."""
    with _binding:
        if getattr(api, "_transport_ready", False):
            return api
        try:
            api._bind("TransportVersion", (), U32)
        except AttributeError as error:
            raise ImportError("rank communication requires libaigpu_ccl_dist.so") from error
        if api.TransportVersion() != VERSION:
            raise ImportError("unsupported CCL local transport ABI")
        try:
            for name, arguments in _SIGNATURES.items():
                api._bind(name, arguments, U32)
        except AttributeError as error:
            raise ImportError("incomplete CCL local transport API") from error
        limits = api.query(Limits, api.DefaultLimits)
        if limits.struct_size != ct.sizeof(Limits):
            raise ImportError("CCL transport limits layout mismatch")
        api._transport_ready = True
    return api


def library(path):
    return require(_abi.library(path))


def compatible(first, second):
    if first.path != second.path:
        raise ValueError("objects belong to different CCL library paths")
