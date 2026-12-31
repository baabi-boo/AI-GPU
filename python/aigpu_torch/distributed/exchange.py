# SPDX-License-Identifier: Apache-2.0
"""Route tensor data through CCL and coordinate rank-local publication."""

from __future__ import annotations

import time

import torch
import aigpu_ccl as ccl

from .agreement import ARITHMETIC
from .settings import check
from .tensors import separate


def _raw(tensor):
    if tensor is None:
        return None
    return tensor.view(torch.int8).numpy()


def _typed(tensor):
    if tensor.dtype == torch.bfloat16:
        return tensor.view(torch.uint16).numpy()
    return tensor.numpy()


def _tensor(array, dtype):
    # NumPy can return zero strides on empty splits. A dtype-changing
    # view in PyTorch requires a unit last stride even for zero items.
    if array is None or not array.size:
        return torch.empty(0, dtype=dtype, device="cpu")
    return torch.from_numpy(array).view(dtype).reshape(-1)


def _apply(value, contribution, op, first):
    if first:
        return contribution.clone()
    if op in ("sum", "mean"):
        return value.add_(contribution)
    if op == "product":
        return value.mul_(contribution)
    if op == "minimum":
        return torch.minimum(value, contribution, out=value)
    if op == "maximum":
        return torch.maximum(value, contribution, out=value)
    if op == "and":
        return value.bitwise_and_(contribution)
    if op == "or":
        return value.bitwise_or_(contribution)
    if op == "xor":
        return value.bitwise_xor_(contribution)
    raise ValueError(f"invalid reduction {op}")


class Exchange:
    def __init__(self, group, settings, sequence, timeout_ms):
        self.group = group
        self.settings = settings
        self.sequence = sequence
        self.rank = group.rank
        self.size = group.size
        self.deadline = time.monotonic_ns() + timeout_ms * 1_000_000
        self.traffic = 0
        self.rounds = 0
        self.gathered = 0

    def call(self):
        remaining = self.deadline - time.monotonic_ns()
        if remaining <= 0:
            raise TimeoutError("collective execution deadline exceeded")
        return ccl.Call(tag=self.sequence, timeout_ms=(remaining + 999_999) // 1_000_000)

    def record(self, report):
        self.traffic += report.traffic.sent_bytes + report.traffic.received_bytes

    def agreement(self, record):
        global_info = self.group.session.gather_records(record, call=self.call())
        self.record(global_info.report)
        return global_info.records

    def transfer(self, method, *args, **options):
        result = method(*args, call=self.call(), **options)
        self.traffic += result.traffic_bytes
        self.rounds += 1
        return result.output

    def move(self, command, lane, source):
        group = self.group
        send = _raw(source)
        op = command.operation
        if op == "broadcast":
            output = self.transfer(group.broadcast, send, root=command.root)
        elif op == "gather":
            output = self.transfer(group.gather, send, root=command.root, axis=0)
        elif op == "allgather":
            output = self.transfer(group.all_gather, send, axis=0)
        elif op == "scatter":
            sizes = group.session.lengths(lane.outputs[0].nbytes, call=self.call())
            self.record(sizes.report)
            output = self.transfer(group.scatter, send, lengths=sizes.lengths, root=command.root, axis=0)
        elif op == "alltoall":
            blocks = tuple(item.nbytes for item in lane.inputs)
            output = self.transfer(group.all_to_all_v, send, counts=blocks, axis=0)
        else:
            raise RuntimeError(f"unknown move {op}")
        return _tensor(output, lane.dtype)

    def reduce(self, command, lane, source):
        """Use the CCL arithmetic kernels when finite representability is assured."""
        group = self.group
        send = _typed(source)
        opts = dict(reduction=command.reduction, overflow="reject")
        if command.operation == "reduce":
            result = self.transfer(group.reduce, send, root=command.root, **opts)
        elif command.operation == "reduce_scatter":
            parts = tuple(t.elements for t in lane.inputs)
            result = self.transfer(group.reduce_scatter, send, lengths=parts, axis=0, **opts)
        else:
            result = self.transfer(group.all_reduce, send, **opts)
        return _tensor(result, lane.dtype)

    def generic(self, command, lane, source):
        """Use a bounded rank-major gather and PyTorch arithmetic for other dtypes.

        This path preserves modular integer reduction and propagates
        nonfinite floating inputs without saturating them. Each rank
        runs the same collectives even when it receives no result.
        """
        self.gathered += 1
        op = command.reduction
        per_window = self.settings.reduction_window // (self.size * source.element_size())
        check(per_window > 0, "window cannot hold one element per rank")
        start = 0
        if command.operation == "reduce_scatter":
            start = sum(t.elements for t in lane.inputs[:self.rank])
        count = sum(t.elements for t in lane.outputs)
        output = torch.empty(count, device="cpu", dtype=lane.dtype)
        for offset in range(0, source.numel(), per_window):
            end = min(source.numel(), offset + per_window)
            array = self.transfer(self.group.all_gather, _raw(source[offset:end]), axis=0)
            left, right = max(start, offset), min(start + count, end)
            if right <= left:
                continue
            values = _tensor(array, lane.dtype).view(self.size, end - offset)
            reduced = None
            for rank, row in enumerate(values):
                part = row[left - offset:right - offset]
                if op == "mean":
                    # Scale each contribution before summing to avoid
                    # artificial overflow in the accumulator.
                    part = part / self.size
                reduced = _apply(reduced, part, op, rank == 0)
            output[left - start:right - start].copy_(reduced)
        return output

    @torch.no_grad()
    def execute(self, command):
        staged = tuple(lane.stage() for lane in command.lanes)
        routes = command.agree(self, staged)
        writes = []
        for lane, tensor, (nonempty, native) in zip(command.lanes, staged, routes, strict=True):
            if not nonempty:
                result = torch.empty(0, dtype=lane.dtype, device="cpu")
            elif command.operation in ARITHMETIC:
                result = (self.reduce(command, lane, tensor) if native
                          else self.generic(command, lane, tensor))
            else:
                result = self.move(command, lane, tensor)
            parts = separate(result, lane.outputs)
            for item, data in zip(lane.outputs, parts, strict=True):
                writes.append((item, item.prepare(data)))
        for item, _ in writes:
            item.check_live()
        # Do not publish any of a coalesced operation until every rank
        # has received and validated every item and staged device copies.
        self.record(self.group.session.barrier(call=self.call()))
        for item, value in writes:
            item.value.copy_(value)
        return [item.value for item, _ in writes]
