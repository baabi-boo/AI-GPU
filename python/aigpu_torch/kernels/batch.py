# SPDX-License-Identifier: Apache-2.0
"""PyTorch protocol for native batch jobs with private result staging."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

from .execution import Bytes, Floats, Job, Schedule, pointer, require
from .session import Footprint


@dataclass(frozen=True, slots=True)
class Interface:
    """Field order for a batch ABI with a fixed operand index space."""

    name: str
    operands: tuple[str, ...]
    masks: tuple[str, ...]
    results: tuple[str, ...]
    sizes: type[ct.Structure]
    arrays: type[ct.Structure]

    def mask(self, names):
        selected = frozenset(names)
        require(selected.issubset(self.operands), f"unknown derivative or operand in {self.name}")
        return sum(1 << i for i, key in enumerate(self.operands) if key in selected)

    def verify(self):
        count = len(self.operands)
        pointers = 2 * (count + len(self.results)) + len(self.masks)
        require(ct.sizeof(self.arrays) == pointers * ct.sizeof(ct.c_void_p),
                f"{self.name} has an invalid pointer layout")
        require(self.sizes.elements.offset == 0 and self.arrays.inputs.offset == 0
                and self.arrays.derivatives.offset == (pointers - count) * ct.sizeof(ct.c_void_p),
                f"{self.name} has invalid array offsets")


class BatchJob(Job):
    """All FP32 operands and derivatives are indexed by the same bit positions."""

    interface: Interface

    @property
    def name(self):
        return self.interface.name

    def config(self, gradients):
        raise NotImplementedError

    def result_counts(self, native):
        return (native.result_elements,)

    def prepare(self, context, gradients):
        abi = self.interface
        abi.verify()
        shape = self.config(gradients)
        protocol = context.protocol(abi.name, type(shape), abi.sizes, abi.arrays)
        native = protocol.requirements(shape)
        inputs, outputs = self.inputs, self.outputs
        expected = [inputs[k].elements if k in inputs else 0 for k in abi.operands]
        require(list(native.elements) == expected, f"{self.name} input sizes differ from the library")
        expected = tuple(outputs[k].elements if k in outputs else 0 for k in abi.results)
        require(self.result_counts(native) == expected, f"{self.name} output sizes differ from the library")
        read, write = self.volumes(gradients)
        # One contiguous result area is private until every device stage
        # and readback succeeds. Scratch lives on only one backend.
        require(native.staging_bytes == write
                and native.device_bytes == native.workspace_bytes + read + write,
                f"{self.name} invalid native workspace estimate")
        device = context.native is not None
        host = write + (0 if device else native.workspace_bytes)
        footprint = Footprint(read, write, host, native.device_bytes if device else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        abi = self.interface
        arrays = abi.arrays()
        for index, key in enumerate(abi.operands):
            arrays.inputs[index] = pointer(data.inputs.get(key))
            arrays.derivatives[index] = pointer(data.derivatives.get(key))
        for key in abi.masks:
            setattr(arrays, key, pointer(data.inputs.get(key), Bytes))
        for key in abi.results:
            setattr(arrays, key, pointer(data.outputs.get(key), Floats))
            setattr(arrays, key + "_upstream", pointer(data.upstream.get(key), Floats))
        plan.protocol.run(plan.config, arrays)
