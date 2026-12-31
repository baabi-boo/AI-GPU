# SPDX-License-Identifier: Apache-2.0
"""Reference microscale arithmetic, packed matrix layouts and TensorIR conversion."""

from .formats import Element, Format, Scale
from .geometry import Blocks, Dot, Location

__all__ = (
    "Blocks", "Dot", "Element", "Format", "Location", "Packed", "Sample", "Scale",
    "block_dequantize", "block_quantize", "block_scale", "dot_scaled", "pack", "product",
)


def __getattr__(name):
    # Static graph parsing and type inference retain the standard-library
    # dependency boundary. Only numerical entry points require NumPy.
    from importlib import import_module

    if name not in __all__:
        raise AttributeError(name)
    module = "contraction" if name in ("dot_scaled", "product") else "packing"
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value
