# SPDX-License-Identifier: Apache-2.0
"""Tensor payloads use little-endian element storage and logical array indexing."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib

from .types import DType, InvalidIR, Layout, TensorType


_STORAGE = {
    DType.BOOL: "|b1",
    DType.I8: "|i1",
    DType.U8: "|u1",
    DType.I32: "<i4",
    DType.FP16: "<f2",
    DType.BF16: "<u2",
    DType.FP32: "<f4",
}


class ArithmeticFault(ArithmeticError):
    """A value cannot be represented by the declared tensor operation."""


def encode_bf16(array):
    import numpy as np

    words = np.asarray(array, dtype="<f4").view("<u4")
    odd = (words >> 16) & 1
    rounded = ((words + np.uint32(0x7FFF) + odd) >> 16).astype("<u2")
    # Rounding an sNaN with payload only in the low half would produce infinity.
    is_nan = (words & 0x7FFF_FFFF) > 0x7F80_0000
    nan = ((words >> 16) | 0x0040).astype("<u2")
    return np.where(is_nan, nan, rounded)


def storage_dtype(dtype: DType) -> str:
    return _STORAGE[dtype]


def _check_numeric(array, dtype: DType):
    import numpy as np

    if array.dtype.kind not in "biuf":
        raise InvalidIR(f"non-numeric array of dtype {array.dtype}")
    if dtype == DType.BOOL:
        if array.dtype.kind != "b":
            raise InvalidIR("boolean tensors require boolean input")
    elif dtype.integral:
        if array.dtype.kind not in "iu":
            raise InvalidIR("integer tensors require integer input")
        low, high = dtype.bounds
        if int(array.min()) < low or int(array.max()) > high:
            raise ArithmeticFault(f"integer conversion exceeds {dtype.value} range")
    elif array.dtype.kind == "b":
        raise InvalidIR("cannot use boolean data for a floating tensor")
    return np.asarray(array, dtype=_STORAGE[dtype]) if dtype != DType.BF16 else encode_bf16(array)


@dataclass(frozen=True, slots=True)
class Tensor:
    type: TensorType
    data: bytes

    def __post_init__(self):
        if not isinstance(self.type, TensorType):
            raise InvalidIR("expected a tensor type")
        if type(self.data) is not bytes:
            raise InvalidIR("tensor payload must be immutable bytes")
        if len(self.data) != self.type.nbytes:
            raise InvalidIR(f"{self.type} expects {self.type.nbytes} bytes, got {len(self.data)}")
        if self.type.dtype == DType.BOOL and self.data.translate(None, b"\x00\x01"):
            raise InvalidIR("non-canonical boolean element")

    @classmethod
    def from_array(cls, array, spec: TensorType | None = None,
                   *, dtype: DType | str | None = None, layout: Layout | str = Layout.ROW) -> Tensor:
        import numpy as np

        values = np.asarray(array)
        if spec is not None:
            if dtype is not None or layout != Layout.ROW:
                raise InvalidIR("use a tensor type or individual type arguments")
            if spec.shape != values.shape:
                raise InvalidIR(f"expected shape {spec.shape}, got {values.shape}")
        else:
            if dtype is None:
                native = values.dtype.newbyteorder("<").str
                for kind, encoding in _STORAGE.items():
                    if native == encoding and kind != DType.BF16:
                        dtype = kind
                        break
                if dtype is None:
                    raise InvalidIR(f"specify a target dtype for {values.dtype}")
            spec = TensorType(values.shape, dtype, layout)
        with np.errstate(over="ignore", invalid="ignore"):
            raw = _check_numeric(values, spec.dtype)
        return cls(spec, raw.transpose(spec.storage_order).tobytes(order="C"))

    @classmethod
    def splat(cls, spec: TensorType, value: int | float | bool) -> Tensor:
        scalar = cls.from_array(value, dtype=spec.dtype)
        return cls(spec, scalar.data * spec.numel)

    def array(self):
        """Return logical elements. BF16 is widened exactly to FP32."""
        import numpy as np

        encoded = np.frombuffer(self.data, dtype=_STORAGE[self.type.dtype])
        raw = encoded.reshape(self.type.physical_shape).transpose(self.type.storage_order)
        if self.type.dtype == DType.BF16:
            raw = (raw.astype("<u4") << 16).view("<f4")
            raw.setflags(write=False)
        return raw

    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def __repr__(self) -> str:
        return f"Tensor({self.type}, sha256={self.digest()[:16]}…)"
