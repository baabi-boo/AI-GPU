# SPDX-License-Identifier: Apache-2.0
"""Shared tensor controls and native scalar objectives for embedding retrieval."""

from __future__ import annotations

import ctypes as ct

import torch

from ..kernels.execution import (MAX_U32, Job, Port, Schedule, check, dims, integer, pointer, pointers,
                                 require)
from ..kernels.session import Footprint
from ..speech.transcript import IndexPort


DROP = MAX_U32
NEGATIVE = DROP - 1


class Metadata(IndexPort):
    """Keep IDs on the caller's device until the native request has been admitted."""

    __slots__ = ()

    def check(self, value, name, device):
        check(isinstance(value, torch.Tensor), f"expected an index tensor for {name}")
        super().check(value, name, value.device)


def labels(values, *, ignore_index=-100, negative_index=-1, maximum=1 << 24):
    """Translate two signed PyTorch sentinel values to reserved native uint32 IDs."""
    size, = dims(values, "labels", minimum=1, maximum=1)
    check(values.dtype in (torch.int32, torch.int64, torch.uint32), "expected integer labels")
    check(values.device.type in ("cpu", "aigpu"), "unsupported label device")
    check(size <= integer(maximum, "label budget"), "too many labels")
    for v in (ignore_index, negative_index):
        integer(v, "sentinel", low=-(1 << 63), high=(1 << 63) - 1)
    check(ignore_index != negative_index, "the two sentinel values must be distinct")
    ids = values.to(device="cpu", dtype=torch.long)
    drop = ids == ignore_index
    negative = ids == negative_index
    check(bool((drop | negative | ((ids >= 0) & (ids < NEGATIVE))).all()), "invalid class ID")
    return torch.where(drop, DROP, torch.where(negative, NEGATIVE, ids)).to(values.device)


def bitmap(names, keys):
    return sum(1 << i for i, name in enumerate(names) if name in keys)


class Objective(Job):
    """One differentiable loss and an optional detached native report."""

    report_name: str
    report: bool
    shape_type: type
    sizes_type: type
    packet_type: type
    abi: tuple[int, int, int]

    @property
    def outputs(self):
        return {"loss": Port(())}

    @property
    def diagnostics(self):
        raise NotImplementedError

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients, publish):
        raise NotImplementedError

    def _check_sizes(self, sizes, publish):
        raise NotImplementedError

    def prepare(self, context, gradients):
        shape, sizes, count = self.abi
        require(ct.sizeof(self.shape_type) == shape and ct.sizeof(self.sizes_type) == sizes
                and ct.sizeof(self.packet_type) == count * ct.sizeof(ct.c_void_p),
                f"incompatible C structure sizes for {self.name}")
        protocol = context.protocol(self.name, self.shape_type, self.sizes_type, self.packet_type)
        publish = self.report and not gradients
        config = self._shape(gradients, publish)
        info = protocol.requirements(config)
        self._check_sizes(info, publish)
        read, write = self.volumes(gradients)
        if publish:
            write += self.diagnostics.nbytes
        require(info.staging_bytes == write and info.device_bytes == read + write + info.workspace_bytes,
                f"unexpected {self.name} buffer sizes")
        device = context.native is not None
        cost = Footprint(read, write, write if device else write + info.workspace_bytes,
                         info.device_bytes if device else 0)
        return Schedule(cost, config, protocol, publish)

    def invoke(self, context, plan, data):
        arrays = self.packet_type()
        pointers(arrays, **data.inputs, **data.outputs)
        arrays.upstream = pointer(data.upstream.get("loss"))
        if plan.extra:
            data.extra["report"] = self.diagnostics.allocate()
            setattr(arrays, self.report_name, pointer(data.extra["report"]))
        for key, value in data.derivatives.items():
            setattr(arrays, "d_" + key, pointer(value))
        plan.protocol.run(plan.config, arrays)

    def estimate_request(self, session, args, gradients):
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return self.requested(session, args, gradients)

    def run(self, session, args):
        response = self.apply(session, args)
        if not self.report:
            return response.output
        diagnostics = response.diagnostics["report"].to(response.output.device)
        return self.result(response.output, diagnostics)
