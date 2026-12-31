# SPDX-License-Identifier: Apache-2.0
"""Aligned minibatch streams for programs with a static leading dimension."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import Graph, Input, InvalidIR, Tensor, TensorType
from ..ir.codec import encode_json
from ..ir.types import MAX_ADDRESS, check_name, integer
from .config import MAX_STEPS
from .program import Program
from .state import State, bind


_MAX_SAMPLES = 1 << 24


def signature(ports):
    if not ports:
        raise InvalidIR("empty input signature")
    args = tuple(Input(name, spec) for name, spec in ports.items())
    return Graph("batch_arguments", args, (), (), tuple(ports))


def _fixed(program, shared):
    if type(program) is not Program:
        raise InvalidIR("dataset requires a training program")
    if type(shared) not in (list, tuple):
        raise InvalidIR("shared batch inputs must be a sequence of names")
    for k in shared:
        check_name(k, "shared batch input")
    names = set(shared)
    if not names.issubset(program.batch_types) or len(names) != len(shared):
        raise InvalidIR("unknown or repeated shared batch name")
    return tuple(sorted(names))


def _geometry(program, types, shared):
    ports = program.batch_types
    if set(ports) != set(types):
        raise InvalidIR("dataset inputs differ from program batch arguments")
    count = width = None
    for key, spec in ports.items():
        item = types[key]
        if type(item) is not TensorType:
            raise InvalidIR("dataset lacks tensor types")
        if key in shared:
            if item != spec:
                raise InvalidIR(f"{key}: a shared argument must match its original type")
            continue
        if not spec.rank or not item.rank:
            raise InvalidIR(f"{key}: list non-sampled scalar arguments as shared")
        if count is None:
            count, width = item.shape[0], spec.shape[0]
        if (item != TensorType((count, *spec.shape[1:]), spec.dtype, spec.layout)
                or spec.shape[0] != width):
            raise InvalidIR(f"{key}: incompatible example shape, type or batch size")
    if count is None:
        raise InvalidIR("dataset needs at least one sampled input")
    integer(count, "example count", 1, _MAX_SAMPLES)
    integer(width, "examples per attempt", 1, count)
    return count, width


def _epoch_order(seed, epoch, count):
    if seed is None:
        return None
    # Separate fixed-width fields avoid aliases when a counter crosses
    # the low 32-bit boundary. Randomness is local to one epoch.
    fields = [word for n in (seed, epoch) for word in (n & 0xffff_ffff, n >> 32)]
    stream = np.random.Generator(np.random.PCG64(np.random.SeedSequence(fields)))
    order = np.arange(count, dtype=np.int32)
    stream.shuffle(order)
    order.flags.writeable = False
    return order


@dataclass(frozen=True, slots=True)
class Sampling:
    """Independent epoch shuffles. Drop incomplete batches or span epoch boundaries."""

    seed: int | None = None
    tail: str = "drop"

    def __post_init__(self):
        if self.seed is not None:
            integer(self.seed, "shuffle seed", 0, (1 << 64)-1)
        if type(self.tail) is not str or self.tail not in ("drop", "wrap"):
            raise InvalidIR("choose drop or wrap for a partial epoch")

    def describe(self):
        return {**asdict(self), "shuffle": "pcg64-u32-v1" if self.seed is not None else "sequential"}

    def indices(self, size, width, *, attempt=0, batches=1):
        """Yield a stable row order, consuming skipped attempts as well as successful ones."""
        integer(size, "dataset size", 1, _MAX_SAMPLES)
        integer(width, "batch width", 1, size)
        integer(attempt, "initial attempt", 0, MAX_STEPS-1)
        integer(batches, "batch count", 1, MAX_STEPS-attempt)
        usable = size-(size % width) if self.tail == "drop" else size
        epoch, offset = divmod(attempt*width, usable)
        current = _epoch_order(self.seed, epoch, size)
        for _ in range(batches):
            result = np.empty(width, dtype=np.int32)
            taken = 0
            while taken < width:
                if offset == usable:
                    epoch += 1
                    current = _epoch_order(self.seed, epoch, size)
                    offset = 0
                n = min(usable-offset, width-taken)
                end = offset+n
                rows = np.arange(offset, end, dtype=np.int32) if current is None else current[offset:end]
                result[taken:taken+n] = rows
                taken += n
                offset = end
            result.flags.writeable = False
            yield result


def _gather(data, indices, target):
    # Copy opaque storage words in logical row order. In particular,
    # preserve BF16 NaN payloads and column-major source layouts.
    spec = data.type
    raw = np.frombuffer(data.data, dtype=f"<u{spec.dtype.bytes}")
    logical = raw.reshape(spec.physical_shape).transpose(spec.storage_order)
    batch = logical[indices]
    return Tensor(target, batch.transpose(target.storage_order).tobytes(order="C"))


@dataclass(frozen=True, slots=True, init=False)
class Dataset:
    """An immutable in-memory bank of aligned input rows and shared model arguments."""

    program_sha256: str
    data: Mapping[str, Tensor]
    batch_types: Mapping[str, TensorType]
    shared: tuple[str, ...]
    count: int
    width: int
    nbytes: int
    digest: str

    def __init__(self, program, data, *, shared=(), max_bytes=256 << 20):
        integer(max_bytes, "dataset byte limit", 1, MAX_ADDRESS)
        fixed = _fixed(program, shared)
        if not isinstance(data, Mapping) or not all(type(v) is Tensor for v in data.values()):
            raise InvalidIR("expected a mapping of dataset tensors")
        types = {key: item.type for key, item in data.items()}
        count, width = _geometry(program, types, fixed)
        nbytes = sum(t.nbytes for t in types.values())
        if nbytes > max_bytes:
            raise InvalidIR("dataset exceeds byte limit")
        values = bind(data, types, "dataset")
        manifest = {
            "program": program.digest, "width": width, "count": count, "shared": fixed,
            "data": {key: v.digest() for key, v in values.items()},
        }
        object.__setattr__(self, "program_sha256", program.digest)
        object.__setattr__(self, "data", MappingProxyType(values))
        object.__setattr__(self, "batch_types", MappingProxyType(program.batch_types))
        object.__setattr__(self, "shared", fixed)
        object.__setattr__(self, "count", count)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "nbytes", nbytes)
        object.__setattr__(self, "digest", hashlib.sha256(encode_json(manifest)).hexdigest())

    @classmethod
    def read(cls, program, path, *, shared=(), max_bytes=256 << 20):
        """Check all tensor types and the aggregate read size before accessing payloads."""
        from ..frontend import checkpoint_types, read_checkpoint
        fixed = _fixed(program, shared)
        types = checkpoint_types(signature(program.batch_types), path)
        _geometry(program, types, fixed)
        data = read_checkpoint(signature(types), path, max_bytes=max_bytes)
        return cls(program, data, shared=fixed, max_bytes=max_bytes)

    def batches(self, start, count, *, sampling=Sampling()):
        if type(start) is not State or start.program_sha256 != self.program_sha256:
            raise InvalidIR("resume state differs from dataset program")
        return Samples(self, sampling, start.clock.attempts, count)

    def gather(self, indices):
        """Select exactly one static batch of arbitrary examples, allowing repeats."""
        if type(indices) not in (tuple, list, np.ndarray) or np.shape(indices) != (self.width,):
            raise InvalidIR("expected one index per example in a batch")
        array = np.asarray(indices)
        if array.dtype.kind not in ("i", "u") or array.min() < 0 or array.max() >= self.count:
            raise InvalidIR("invalid dataset row indices")
        rows = array.astype(np.intp, copy=False)
        return {name: value if name in self.shared else _gather(value, rows, self.batch_types[name])
                for name, value in self.data.items()}


@dataclass(frozen=True, slots=True)
class Samples:
    """Replayable stream bound to the exact consumed-attempt counter of a checkpoint."""

    dataset: Dataset
    sampling: Sampling
    start: int
    count: int

    def __post_init__(self):
        if type(self.dataset) is not Dataset or type(self.sampling) is not Sampling:
            raise InvalidIR("samples require a dataset and a sampling policy")
        integer(self.start, "starting counter", 0, MAX_STEPS-1)
        integer(self.count, "attempts", 1, MAX_STEPS-self.start)

    def __len__(self):
        return self.count

    def indices(self):
        return self.sampling.indices(self.dataset.count, self.dataset.width,
                                     attempt=self.start, batches=self.count)

    def __iter__(self):
        for rows in self.indices():
            yield self.dataset.gather(rows)

    def describe(self):
        return {
            "dataset_sha256": self.dataset.digest, "sampling": self.sampling.describe(),
            "start": self.start, "count": self.count, "examples": self.dataset.count,
            "batch_size": self.dataset.width, "dataset_bytes": self.dataset.nbytes,
        }
