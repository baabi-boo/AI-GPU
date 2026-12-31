# SPDX-License-Identifier: Apache-2.0
"""Bit-exact safetensors interchange for TensorIR parameters and captures."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

from aigpu_sdk.checkpoint import CheckpointReceipt, save_weights
from aigpu_sdk.safetensors_io import TensorData
from aigpu_sdk.weights import WeightRegion, WeightStore, open_weights

from ..ir import DType, Graph, InvalidIR, Layout, Tensor, TensorType
from ..ir.tensor import storage_dtype
from ..ir.types import MAX_ADDRESS, axis_index, check_name, integer, permute


_DTYPES = {
    DType.BOOL: "BOOL",
    DType.I8: "I8",
    DType.U8: "U8",
    DType.I32: "I32",
    DType.FP16: "F16",
    DType.BF16: "BF16",
    DType.FP32: "F32",
}


@dataclass(frozen=True, slots=True)
class WeightBinding:
    """First select rows, then transpose. The optional digest pins the selected raw bytes."""

    key: str
    rows: tuple[int, int] | None = None
    axes: tuple[int, ...] | None = None
    sha256: str | None = None

    def __post_init__(self):
        if type(self.key) is not str or not self.key:
            raise InvalidIR("expected nonempty checkpoint key")
        if self.rows is not None:
            if (type(self.rows) is not tuple or len(self.rows) != 2
                    or any(type(i) is not int for i in self.rows)
                    or not 0 <= self.rows[0] < self.rows[1]):
                raise InvalidIR("rows must specify a nonempty half-open interval")
        if self.axes is not None and type(self.axes) is not tuple:
            raise InvalidIR("axes must be a tuple")
        if self.sha256 is not None:
            if type(self.sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}", self.sha256):
                raise InvalidIR("invalid SHA-256 digest")


@dataclass(frozen=True, slots=True)
class WeightRead:
    argument: str
    type: TensorType
    binding: WeightBinding
    region: WeightRegion
    storage_axes: tuple[int, ...]

    @property
    def rearrange(self) -> bool:
        return self.storage_axes != tuple(range(self.type.rank))


def _check_region(name: str, spec: TensorType, binding: WeightBinding,
                  region: WeightRegion) -> WeightRead:
    if region.dtype != _DTYPES[spec.dtype]:
        raise InvalidIR(f"{name}: expected {_DTYPES[spec.dtype]}, got {region.dtype} in {region.shard}")
    axes = binding.axes
    if axes is None:
        axes = tuple(range(len(region.shape)))
    shape = permute(region.shape, axes)
    if shape != spec.shape:
        raise InvalidIR(f"{name}: expected shape {spec.shape}, got {shape} from {binding.key!r}")
    order = tuple(axis_index(axes[i], spec.rank) for i in spec.storage_order)
    return WeightRead(name, spec, binding, region, order)


def plan_bindings(graph: Graph, store: WeightStore,
                  bindings: Mapping[str, WeightBinding | str] | None = None, *,
                  max_bytes: int = 256 << 20, exact: bool = False) -> tuple[WeightRead, ...]:
    """Preflight every requested argument, permutation and byte budget without reading data."""
    integer(max_bytes, "max_bytes", 0, MAX_ADDRESS)
    if store.closed:
        raise InvalidIR("cannot read a closed checkpoint")
    if bindings is None:
        bindings = {v.name: v.name for v in graph.inputs}
    if not isinstance(bindings, Mapping):
        raise InvalidIR("bindings must map input names to WeightBinding objects or checkpoint keys")
    inputs = {v.name: v.type for v in graph.inputs}
    reads = []
    size = 0
    for name, source in bindings.items():
        check_name(name)
        if name not in inputs:
            raise InvalidIR(f"{name}: no such graph input")
        binding = WeightBinding(source) if type(source) is str else source
        if not isinstance(binding, WeightBinding):
            raise InvalidIR(f"{name}: expected a checkpoint key or WeightBinding")
        if binding.key not in store:
            raise InvalidIR(f"{name}: checkpoint lacks key {binding.key!r}")
        region = store.region(binding.key, rows=binding.rows)
        read = _check_region(name, inputs[name], binding, region)
        size += region.nbytes
        if size > max_bytes:
            raise InvalidIR(f"bindings exceed {max_bytes} bytes")
        reads.append(read)
    if exact:
        unused = set(store) - {r.binding.key for r in reads}
        if unused:
            raise InvalidIR(f"unexpected checkpoint tensor {min(unused)!r}")
        missing = set(inputs) - set(bindings)
        if missing:
            raise InvalidIR(f"no binding for input {min(missing)!r}")
    return tuple(sorted(reads, key=lambda r: (r.region.shard, r.region.offset, r.argument)))


def _rearrange(raw: bytes, dtype: DType, shape: tuple[int, ...], axes: tuple[int, ...]) -> bytes:
    import numpy as np

    # Moving storage words instead of numeric values preserves BF16 NaN payloads.
    array = np.frombuffer(raw, dtype=storage_dtype(dtype)).reshape(shape)
    return array.transpose(axes).tobytes(order="C")


def load_bindings(graph: Graph, store: WeightStore,
                  bindings: Mapping[str, WeightBinding | str] | None = None, *,
                  max_bytes: int = 256 << 20, exact: bool = False) -> dict[str, Tensor]:
    """Materialize the requested parameter subset in each argument's physical layout."""
    reads = plan_bindings(graph, store, bindings, max_bytes=max_bytes, exact=exact)
    result = {}
    for read in reads:
        binding = read.binding
        data = store.raw(binding.key, rows=binding.rows)
        if binding.sha256 is not None and hashlib.sha256(data).hexdigest() != binding.sha256:
            raise InvalidIR(f"{read.argument}: checkpoint payload digest mismatch")
        if read.rearrange:
            data = _rearrange(data, read.type.dtype, read.region.shape, read.storage_axes)
        result[read.argument] = Tensor(read.type, data)
    return result


def bind_weights(graph: Graph, path: str | Path, bindings: Mapping[str, WeightBinding | str], *,
                 max_bytes: int = 48 << 20) -> Graph:
    """Turn the selected graph parameters into immutable constants."""
    if not bindings:
        raise InvalidIR("choose at least one graph input to bind")
    with open_weights(path) as store:
        values = load_bindings(graph, store, bindings, max_bytes=max_bytes)
    return graph.specialize(values)


def read_checkpoint(graph: Graph, path: str | Path, *, max_bytes: int = 256 << 20) -> dict[str, Tensor]:
    """Read an exact set of runtime arguments from a checkpoint."""
    with open_weights(path) as store:
        return load_bindings(graph, store, exact=True, max_bytes=max_bytes)


def checkpoint_types(witness: Graph, path: str | Path) -> dict[str, TensorType]:
    """Read actual input extents for shape dispatch without reading any payloads."""
    with open_weights(path) as store:
        if set(store) != {arg.name for arg in witness.inputs}:
            raise InvalidIR("checkpoint tensor names differ from graph signature")
        types = {}
        for arg in witness.inputs:
            info = store.info(arg.name)
            if _DTYPES[arg.type.dtype] != info.dtype:
                raise InvalidIR(f"{arg.name}: checkpoint dtype differs from graph signature")
            types[arg.name] = TensorType(info.shape, arg.type.dtype, arg.type.layout)
        return types


def tensor_data(tensor: Tensor) -> TensorData:
    """Produce a safetensors row-major payload from either TensorIR layout."""
    if not isinstance(tensor, Tensor):
        raise InvalidIR("expected a Tensor")
    spec = tensor.type
    data = tensor.data
    if spec.layout == Layout.COLUMN:
        data = _rearrange(data, spec.dtype, spec.physical_shape, spec.storage_order)
    return TensorData(_DTYPES[spec.dtype], spec.shape, data)


def write_checkpoint(directory: str | Path, tensors: Mapping[str, Tensor], *,
                     metadata: Mapping[str, str] | None = None,
                     max_shard_bytes: int = 2 << 30) -> CheckpointReceipt:
    """Save compiler inputs, constants or outputs as independent safetensors files."""
    data = {name: tensor_data(value) for name, value in tensors.items()}
    return save_weights(directory, data, metadata=metadata, max_shard_bytes=max_shard_bytes)
