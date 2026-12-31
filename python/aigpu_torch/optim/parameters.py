# SPDX-License-Identifier: Apache-2.0
"""Typed optimizer input ranges, version checks and publication into live PyTorch parameters."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import torch

from ..kernels.execution import FLOATS, check, dims, integer, require
from .native import Range
from .policy import Rule


MAX_STEP = (1 << 64) - 1


@dataclass(frozen=True, slots=True)
class Region:
    device: torch.device
    start: int
    stop: int
    description: str

    def check_disjoint(self, other):
        if self.device == other.device and self.stop > other.start and self.start < other.stop:
            raise ValueError(f"{self.description} overlaps {other.description}")


def _extent(value, name, *, writable=False):
    dims(value, name, minimum=0)
    check(value.device.type in ("cpu", "aigpu") and value.dtype in FLOATS,
          f"{name} must be a floating CPU or aigpu tensor in FP32, FP16 or BF16")
    check(not value.is_neg() and not value.is_conj() and not value.is_inference(),
          f"{name} uses an unsupported lazy or inference representation")
    start = value.data_ptr()
    check(start != 0 and value.numel() > 0, f"empty storage for {name}")
    span = 1
    for stride, size in sorted(zip(value.stride(), value.shape, strict=True)):
        if size > 1:
            check(stride >= (span if writable else 0), f"overlapping or reversed {name}")
            span += stride * (size - 1)
    return Region(value.device, start, start + span * value.element_size(), name)


def _disjoint(writes, reads):
    """Use bounding intervals to avoid quadratic alias checks on many small tensors."""
    per_device = {}
    for region in writes:
        per_device.setdefault(region.device, ([], []))[0].append(region)
    for region in reads:
        if region.device in per_device:
            per_device[region.device][1].append(region)
    for changes, operands in per_device.values():
        changes.sort(key=lambda entry: entry.start)
        operands.sort(key=lambda entry: entry.start)
        for left, right in zip(changes, changes[1:]):
            left.check_disjoint(right)
        index = 0
        for operand in operands:
            while index < len(changes) and changes[index].stop <= operand.start:
                index += 1
            if index < len(changes):
                changes[index].check_disjoint(operand)


def _check_tensor(tensor, param, key, *, scan):
    check(type(tensor) is torch.Tensor and tensor.device.type == "cpu" and tensor.dtype == torch.float32,
          f"state {key} must be a CPU FP32 tensor")
    check(tensor.shape == param.shape and tensor.layout == torch.strided
          and tensor.is_contiguous() and not tensor.requires_grad,
          f"state {key} must be a detached contiguous parameter-shaped tensor")
    if scan:
        check(bool(tensor.isfinite().all()), f"nonfinite optimizer state {key}")


def state_fields(param, rule):
    return rule.channels + (("master",) if param.dtype != torch.float32 else ())


def check_state(param, rule, state, *, scan=False):
    check(type(state) is dict, "invalid optimizer state entry")
    if not state:
        return 0
    fields = state_fields(param, rule)
    check(state.keys() == {"step", "algorithm", *fields}, "optimizer state channels do not match rule")
    check(state["algorithm"] == rule.algorithm, "reset state before changing the update algorithm")
    step = integer(state["step"], "completed optimizer steps", 1, MAX_STEP)
    for name in fields:
        _check_tensor(state[name], param, name, scan=scan)
    if scan:
        if "second" in fields:
            check(bool((state["second"] >= 0).all()), "negative accumulator in optimizer state")
        if "third" in fields and rule.algorithm in ("adam", "adamw"):
            check(bool((state["third"] >= 0).all()), "negative AMSGrad maximum")
    return step


@dataclass(frozen=True, slots=True)
class Candidate:
    before: torch.Tensor
    after: torch.Tensor
    state: dict


@dataclass(frozen=True, slots=True)
class Entry:
    parameter: torch.Tensor
    gradient: torch.Tensor
    previous: dict
    versions: tuple[int, ...]
    state_names: tuple[str, ...]

    @classmethod
    def bind(cls, parameter, gradient, previous):
        names = tuple(k for k, v in previous.items() if isinstance(v, torch.Tensor))
        tracked = (parameter, gradient, *(previous[k] for k in names))
        return cls(parameter, gradient, previous, tuple(v._version for v in tracked), names)

    def check_versions(self):
        require(self.parameter.grad is self.gradient, "gradient was replaced during optimizer update")
        values = (self.parameter, self.gradient, *(self.previous[k] for k in self.state_names))
        require(tuple(v._version for v in values) == self.versions,
                "parameter, gradient or optimizer state changed during update")

    def pack(self, tensors, spec):
        self.check_versions()
        target = slice(spec.start, spec.end)
        shape = self.parameter.shape
        require(prod(shape) == spec.end - spec.start, "parameter shape changed after admission")
        source = self.previous.get("master")
        if source is not None:
            actual = self.parameter.detach().cpu()
            require(torch.equal(actual, source.to(actual.dtype)),
                    "parameter changed outside the FP32 master update, refresh or reset its state")
        else:
            source = self.parameter.detach()
        tensors["parameter"][target].view(shape).copy_(source)
        tensors["gradient"][target].view(shape).copy_(self.gradient.detach())
        if self.previous:
            for name in spec.rule.channels:
                values = self.previous[name]
                if name == "second" or (name == "third" and spec.rule.algorithm in ("adam", "adamw")):
                    check(bool((values >= 0).all()), f"negative {name} state")
                tensors[name][target].view(shape).copy_(values)

    def candidate(self, tensors, spec):
        parameter = self.parameter
        shape = tuple(parameter.shape)

        def extract(name):
            return tensors[name][spec.start:spec.end].view(shape).clone()

        state = {"step": spec.step, "algorithm": spec.rule.algorithm}
        state.update((name, extract(name)) for name in spec.rule.channels)
        master = extract("parameter")
        if parameter.dtype != torch.float32:
            state["master"] = master
        after = master.to(dtype=parameter.dtype)
        if not bool(after.isfinite().all()):
            raise FloatingPointError("updated parameter cannot be represented in the requested dtype")
        before = parameter.detach().to(device="cpu", copy=True, memory_format=torch.contiguous_format)
        self.check_versions()
        return Candidate(before, after, state)


def collect(groups, state):
    """Omit absent gradients entirely, including their weight decay and step counter."""
    ranges = []
    entries = []
    reads = []
    writes = []
    seen = set()
    offset = 0
    for group_id, group in enumerate(groups):
        rule = Rule.parse(group)
        for param_id, parameter in enumerate(group["params"]):
            name = f"group {group_id} parameter {param_id}"
            check(id(parameter) not in seen, f"repeated parameter in {name}")
            seen.add(id(parameter))
            region = _extent(parameter, name, writable=True)
            check(parameter.is_leaf, f"{name} must be a leaf")
            gradient = parameter.grad
            if rule.held or gradient is None:
                reads.append(region)
                if gradient is not None:
                    reads.append(_extent(gradient, name + " held gradient"))
                for key, value in state.get(parameter, {}).items():
                    if isinstance(value, torch.Tensor):
                        reads.append(_extent(value, name + " retained " + key))
                continue
            writes.append(region)
            reads.append(_extent(gradient, name + " gradient"))
            check(gradient.shape == parameter.shape and gradient.device == parameter.device
                  and gradient.dtype == parameter.dtype, f"{name} has incompatible gradient metadata")
            previous = state.get(parameter, {})
            completed = check_state(parameter, rule, previous)
            for key, value in previous.items():
                if isinstance(value, torch.Tensor):
                    reads.append(_extent(value, name + " " + key))
            step = integer(completed + 1, "update number", 1, MAX_STEP)
            end = integer(offset + parameter.numel(), "flat update length")
            ranges.append(Range(group_id, param_id, offset, end, step, rule))
            entries.append(Entry.bind(parameter, gradient, previous))
            offset = end
    _disjoint(writes, reads)
    return tuple(ranges), tuple(entries)


def publish(entries, candidates, state):
    """Preflight every version before any live write and roll back copy errors."""
    require(len(entries) == len(candidates), "missing native optimizer results")
    for entry in entries:
        entry.check_versions()
    attempted = 0
    try:
        for entry, candidate in zip(entries, candidates, strict=True):
            attempted += 1
            entry.parameter.copy_(candidate.after)
    except BaseException:
        # Same shapes, dtypes and checked writable layouts as the normal
        # path. A rollback restores contents but still advances versions.
        for index in range(attempted - 1, -1, -1):
            entries[index].parameter.copy_(candidates[index].before)
        raise
    for entry, candidate in zip(entries, candidates, strict=True):
        state[entry.parameter] = candidate.state
