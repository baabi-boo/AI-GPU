# SPDX-License-Identifier: Apache-2.0
"""Process-wide PrivateUse1 selection, separate from any native SimX session."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import threading


@dataclass(frozen=True, slots=True)
class Configuration:
    library: Path
    devices: int
    memory_bytes: int
    torch_version: str
    pid: int
    execution: str = "synchronous_host"

    def properties(self):
        return {"device_type": "aigpu", "devices": self.devices,
                "memory_bytes": self.memory_bytes, "torch_version": self.torch_version,
                "execution": self.execution}


_lock = threading.RLock()
_config: Configuration | None = None
_failed = False


def is_registered():
    return _config is not None and _config.pid == os.getpid()


def configuration():
    if _config is None:
        raise RuntimeError("call aigpu_torch.register() before using the backend")
    if _config.pid != os.getpid():
        raise RuntimeError("aigpu state cannot cross fork, start a fresh process with spawn")
    return _config


def _library(value):
    value = value if value is not None else os.environ.get("AIGPU_TORCH_PLUGIN")
    if not value:
        raise ValueError("pass a trusted local plugin path or set AIGPU_TORCH_PLUGIN")
    try:
        path = Path(value).resolve(strict=True)
        if not path.is_file():
            raise ValueError("the aigpu extension must be a regular file")
        return path
    except (OSError, TypeError, RuntimeError) as exc:
        raise ValueError("cannot locate the aigpu extension") from exc


def _positive(value, label, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"expected {label} between 1 and {maximum}")
    return value


def _available(torch):
    name = torch._C._get_privateuse1_backend_name()
    if name != "privateuseone":
        raise RuntimeError(f"PyTorch PrivateUse1 is already named {name}")
    if hasattr(torch, "aigpu"):
        raise RuntimeError("torch.aigpu is already in use")
    for op in ("aten::empty.memory_format", "aten::empty_strided", "aten::copy_"):
        if torch._C._dispatch_has_kernel_for_dispatch_key(op, "PrivateUse1"):
            raise RuntimeError(f"another backend owns PrivateUse1 for {op}")


def _check_receipt(torch, path):
    receipt = path.with_name("aigpu_torch.json")
    if path.name != "libaigpu_torch.so" or not receipt.exists():
        return
    try:
        data = json.loads(receipt.read_text(encoding="utf-8"))
        tools = data["recipe"]["tools"]
        actual = (tools["torch"], tools["abi"], tools["machine"])
        expected = (str(torch.__version__), int(torch._C._GLIBCXX_USE_CXX11_ABI), platform.machine())
        if actual != expected:
            raise RuntimeError(f"incompatible extension build {actual}, expected {expected}")
        with path.open("rb") as library:
            if hashlib.file_digest(library, "sha256").hexdigest() != data["sha256"]:
                raise RuntimeError("extension bytes differ from the build receipt")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise RuntimeError("invalid aigpu extension build receipt") from exc


def register(library=None, *, devices=1, memory_bytes=1 << 30):
    """Register the synchronous host-backed device for the current process.

    This is process-wide and permanent. Supply a local library built
    against this PyTorch installation. Repeating an identical registration
    is harmless. Each ordinal has an independent allocator budget and RNG.
    """
    global _config, _failed
    if _config is not None and _config.pid != os.getpid():
        configuration()
    path = _library(library)
    n = _positive(devices, "logical devices", 8)
    budget = _positive(memory_bytes, "bytes per logical device", (1 << 63) - 1)
    import torch

    request = Configuration(path, n, budget, str(torch.__version__), os.getpid())
    with _lock:
        if _config is not None:
            if configuration() != request:
                raise RuntimeError("aigpu already registered with different options")
            return _config
        if _failed:
            raise RuntimeError("partial registration, start a fresh Python process")
        _available(torch)
        _check_receipt(torch, path)
        from . import device

        # Do not install Python aliases until C++ loading and initialization
        # have succeeded. PyTorch has no supported rollback of a global key.
        _failed = True
        torch.ops.load_library(str(path))
        torch.ops.aigpu_runtime.configure(n, budget)
        torch.utils.rename_privateuse1_backend("aigpu")
        torch._register_device_module("aigpu", device)
        _config = request
        _failed = False
        return request
