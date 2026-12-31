# SPDX-License-Identifier: Apache-2.0
"""Static memory lowering to immutable TensorIR value versions.

A pointer expression addresses a program-local block in one user buffer.
The leading grid axis is flattened only when looking up physical offsets.
Each store returns a fresh whole-buffer value. This exposes aliases to
normal scheduling and liveness analysis, including reads after stores.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from aigpu_cc import DType, Tensor

from .access import Access, Effect, Ownership
from .contracts import Site, require
from .dxa import Transfer
from .emitter import Emitter, Value, kind_of
from .index import Indices
from .pointer import BlockPointer, Pointer


def _dense(addresses: np.ndarray) -> bool:
    """Whether a nonempty physical index stream enumerates one interval in order."""
    if addresses.size == 0:
        return False
    flat = addresses.ravel()
    if flat.size == 1:
        return True
    return int(flat[-1] - flat[0]) == flat.size - 1 and bool((np.diff(flat) == 1).all())


@dataclass(frozen=True, slots=True)
class Request:
    access: Access
    predicate: Value | None
    transfer: Transfer | None

    @property
    def pointer(self) -> Pointer:
        return self.access.pointer

    @property
    def dtype(self) -> DType:
        return self.pointer.spec.dtype

    @property
    def shape(self) -> tuple[int, ...]:
        return self.pointer.shape


class Memory:
    def __init__(self, emit: Emitter, indices: Indices):
        self.emit = emit
        self.indices = indices
        self.budget = emit.budget
        self.effects: list[Effect] = []
        self._owners: dict[str, Ownership] = {}
        self._buffers: dict[str, str] = {}
        self._outputs: set[str] = set()

    def _flat(self, name: str) -> str:
        if name not in self._buffers:
            self._buffers[name] = self.emit.linearize(name)
        return self._buffers[name]

    def _set(self, pointer: Pointer, value: str):
        spec = self.emit.type(value)
        require(spec.shape == (pointer.spec.numel,) and spec.dtype == pointer.spec.dtype,
                f"invalid store version for {pointer.name}")
        self._buffers[pointer.name] = value
        self._outputs.add(pointer.name)

    def outputs(self) -> tuple[tuple[str, str], ...]:
        """Published buffers retain argument order, storage dtype and physical layout."""
        result = []
        for arg in self.emit.signature.buffers:
            if arg.name in self._outputs:
                name = self.emit.restore(self._flat(arg.name), arg.spec)
                result.append((arg.name, self.emit.operation("copy", name)))
        return tuple(result)

    def _request(self, site: Site, action: str, address, mask,
                 boundary_check=(), padding_option="", dxa=None) -> Request:
        transfer = unavailable = predicate = None
        if type(address) is BlockPointer:
            require(mask is None, "block pointers use boundary_check instead of a lane mask")
            require(action in ("load", "store"), "block pointers cannot be used with atomics")
            if action == "load":
                if dxa is False:
                    unavailable = "DXA was explicitly disabled"
                elif padding_option == "nan":
                    unavailable = "DXA zero fill cannot implement NaN padding"
                else:
                    transfer, unavailable = address.transfer()
                if dxa is True:
                    require(transfer is not None, f"requested DXA load unavailable: {unavailable}")
            pointer, static = address.materialize(self.indices, boundary_check)
        else:
            require(type(address) is Pointer, f"{action} expects a pointer or block pointer")
            require(boundary_check == () and padding_option == "",
                    "boundary_check and padding_option require a block pointer")
            pointer = address
            if type(mask) is Value:
                # A runtime predicate cannot justify out-of-range address arithmetic.
                # It may activate any lane, so include all lanes in the ownership proof.
                require(mask.dtype is DType.BOOL, "expected a boolean runtime mask")
                predicate = self.emit.distribute(mask, pointer.shape)
                mask = None
            static = self.indices.expand(True if mask is None else mask, pointer.shape, boolean=True)

        effect = Access.analyze(pointer, static, self.budget)
        record = Effect.record(site, action, effect, dynamic=predicate is not None,
                               transfer=transfer, unavailable=unavailable)
        if pointer.name not in self._owners:
            self._owners[pointer.name] = Ownership(pointer.name, pointer.spec.numel, self.budget)
        owner = self._owners[pointer.name]
        if action == "load":
            owner.read(effect)
        elif action == "store":
            owner.write(effect)
        else:
            owner.atomic(effect)
        self.effects.append(record)
        return Request(effect, predicate, transfer)

    def gather(self, base: str, positions: np.ndarray) -> str:
        """Use views for contiguous streams, explicit gather for irregular maps."""
        e = self.emit
        if _dense(positions):
            start = int(positions.ravel()[0])
            end = start + positions.size
            if start != 0 or end != e.type(base).numel:
                base = e.operation("slice", base, starts=(start,), ends=(end,))
            return e.reshape(base, positions.shape)
        return e.operation("gather", base, e.array(positions), axis=0)

    def shared_parameter(self, site: Site, address, shape: tuple[int, ...], name: str):
        """Read a parameter shared by all programs, omitting the redundant grid dimension.

        A scalar pointer denotes a dense physical interval. A pointer
        block may specify an arbitrary map but every program must read
        precisely that map. The ordinary ownership proof still sees
        all readers before a single logical copy is taken.
        """
        if type(address) is Value:
            require(self.emit.programs == 1,
                    f"{name} requires a shared pointer on a multi-program grid")
            require(address.shape == shape, f"{name} requires block shape {shape}")
            return self.emit.reshape(address.name, shape)
        require(type(address) is Pointer, f"{name} requires a parameter pointer or single-program block")
        if not address.shape:
            self.budget.block(shape)
            contiguous = self.indices.arange(0, math.prod(shape)).reshape(shape, self.budget)
            address = address.add(contiguous, self.indices)
        require(address.shape == shape, f"{name} pointer block must have shape {shape}")
        offsets = address.offset.data
        require(bool((offsets == offsets[0]).all()), f"{name} addresses vary across programs")
        request = self._request(site, "load", address, None)
        return self.gather(self._flat(address.name), request.access.safe_offsets()[0])

    def merge(self, pointer: Pointer, updates: str, targets: np.ndarray, sources: np.ndarray):
        """Apply a one-to-one map of target addresses to indices in a flat update vector."""
        if targets.size == 0:
            return
        e = self.emit
        size = pointer.spec.numel
        if targets.size == size and _dense(targets):
            self._set(pointer, self.gather(updates, sources))
            return
        self.budget.take("index_elements", size)
        inverse = np.full(size, -1, dtype=np.int32)
        inverse[targets] = sources
        if targets.size == size:
            self._set(pointer, self.gather(updates, inverse))
            return
        selected = self.gather(updates, np.maximum(inverse, 0))
        current = self._flat(pointer.name)
        result = e.operation("where", e.array(inverse >= 0), selected, current)
        self._set(pointer, result)

    def load(self, site: Site, pointer, mask=None, other=None, *,
             boundary_check=(), padding_option="", dxa=None) -> Value:
        require(type(padding_option) is str and padding_option in ("", "zero", "nan"),
                "padding_option must be empty, 'zero' or 'nan'")
        require(dxa is None or type(dxa) is bool and type(pointer) is BlockPointer,
                "the dxa selector requires a block pointer and a static boolean")
        if type(pointer) is BlockPointer:
            require(other is None, "block loads select padding_option instead of other")
        else:
            require(mask is not None or other is None, "a load fallback requires a mask")
        request = self._request(site, "load", pointer, mask, boundary_check, padding_option, dxa)
        access = request.access
        e = self.emit
        transfer = request.transfer
        if transfer is not None:
            origins = np.frombuffer(transfer.origins, dtype="<i4").reshape(transfer.programs, -1)
            return e.value(e.operation("block_load", self._flat(transfer.name), e.array(origins),
                                       **transfer.load.attributes()))
        if padding_option == "nan":
            require(request.dtype.floating, "NaN padding requires a floating block")
            other = float("nan")
        if other is None:
            other = False if request.dtype is DType.BOOL else 0
        fallback = e.distribute(other, request.shape)
        mask = request.predicate if request.predicate is not None else access.mask
        if request.dtype.integral and fallback.dtype != request.dtype:
            zero = e.as_value(False if fallback.dtype is DType.BOOL else 0, fallback.dtype)
            fallback = e.select(mask, zero, fallback)
        fallback = e.cast(fallback, request.dtype)
        if not access.active:
            return fallback
        current = self._flat(request.pointer.name)
        data = e.value(self.gather(current, access.safe_offsets()))
        if access.full and request.predicate is None:
            return data
        return e.select(mask, data, fallback)

    def store(self, site: Site, pointer, value, mask=None, *, boundary_check=()):
        request = self._request(site, "store", pointer, mask, boundary_check)
        access = request.access
        e = self.emit
        update = e.distribute(value, request.shape)
        if request.predicate is not None:
            # Mask the value before a possibly checked narrowing conversion.
            selected = e.select(request.predicate, update,
                                e.as_value(False if update.dtype is DType.BOOL else 0, update.dtype))
            kept = self.gather(self._flat(request.pointer.name), access.safe_offsets())
            update = e.select(request.predicate, e.cast(selected, request.dtype), e.value(kept))
        else:
            if not access.full and request.dtype.integral and update.dtype != request.dtype:
                zero = e.as_value(False if update.dtype is DType.BOOL else 0, update.dtype)
                update = e.select(access.mask, update, zero)
            update = e.cast(update, request.dtype)
        if access.active:
            self.merge(request.pointer, e.reshape(update.name, (access.total,)),
                       access.targets, access.lanes)

    def atomic(self, site: Site, op: str, pointer, value, mask=None, *, compare=None) -> Value:
        """Linearize equal-address updates by source statement, program ID and C-order lane."""
        require(op in ("add", "min", "max", "xchg", "cas"), f"unsupported atomic {op}")
        require((compare is not None) == (op == "cas"), "compare operand required only for atomic_cas")
        request = self._request(site, "atomic_" + op, pointer, mask)
        target = request.dtype
        require(target in (DType.I32, DType.FP32), "atomic operations require INT32 or FP32 storage")
        require(op != "cas" or target is DType.I32, "atomic_cas requires INT32 storage")
        require(kind_of(value) is target, "atomic update must match the pointer dtype")
        e = self.emit
        access = request.access
        incoming = e.distribute(value, request.shape)
        expected = None
        if compare is not None:
            require(kind_of(compare) is target, "atomic compare must match the pointer dtype")
            expected = e.distribute(compare, request.shape)
        if not access.active:
            return e.distribute(0, request.shape, target)

        groups = access.groups
        total = groups.depth * groups.unique.size
        self.budget.check("tensor_elements", total)
        self.budget.take("index_elements", total + access.total)
        self.budget.take("loop_iterations", groups.depth)
        current = self.gather(self._flat(request.pointer.name), groups.unique)
        values = e.reshape(incoming.name, (access.total,))
        prior_rows = []
        read_index = np.zeros(access.total, dtype=np.int32)
        for wave, group in enumerate(groups.rounds()):
            prior_rows.append(current)
            active = group >= 0
            source = access.lanes[np.maximum(group, 0)]
            positions = np.flatnonzero(active)
            read_index[source[active]] = wave * groups.unique.size + positions
            predicate = e.array(active) if not active.all() else None
            if request.predicate is not None:
                masks = e.reshape(request.predicate.name, (access.total,))
                enabled = self.gather(masks, source)
                predicate = enabled if predicate is None else e.operation("logical_and", predicate, enabled)
            event = self.gather(values, source)
            if op == "xchg":
                result = event
            elif op == "cas":
                condition = self.gather(e.reshape(expected.name, (access.total,)), source)
                equal = e.operation("eq", current, condition)
                result = e.operation("where", equal, event, current)
            else:
                # Checked integer addition must never evaluate an inactive update.
                if predicate is not None and op == "add":
                    scalar = e.constant(Tensor.from_array(0, dtype=target))
                    event = e.operation("where", predicate, event, scalar)
                kind = {"add": "add", "min": "minimum", "max": "maximum"}[op]
                result = e.operation(kind, current, event)
            current = (result if predicate is None
                       else e.operation("where", predicate, result, current))

        self.merge(request.pointer, current, groups.unique,
                   np.arange(groups.unique.size, dtype=np.int32))
        previous = self._join(prior_rows)
        data = self.gather(previous, read_index.reshape(access.pointer.offset.data.shape))
        old = e.value(data)
        if request.predicate is not None or not access.full:
            pred = request.predicate if request.predicate is not None else access.mask
            return e.select(pred, old, e.as_value(0, target))
        return old

    def _join(self, rows: list[str]) -> str:
        """Keep each launch within the native operand ceiling after canonicalization."""
        while len(rows) > 1:
            level = []
            for start in range(0, len(rows), 64):
                chunk = rows[start:start + 64]
                if len(chunk) == 1:
                    name = chunk[0]
                elif len(rows) > 64 and len({self.emit.type(n).shape for n in chunk}) == 1:
                    # A tree of plain concatenations is flattened by the
                    # optimizer. Preserve the round axis for full groups.
                    stacked = self.emit.operation("stack", *chunk, axis=0)
                    name = self.emit.reshape(stacked, (self.emit.type(stacked).numel,))
                else:
                    name = self.emit.operation("concat", *chunk, axis=0)
                level.append(name)
            rows = level
        return rows[0]
