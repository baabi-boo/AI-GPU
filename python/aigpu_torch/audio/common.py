# SPDX-License-Identifier: Apache-2.0
"""Shared staging rules for the B2 audio operators."""

from __future__ import annotations

from typing import NamedTuple

import torch

from ..kernels.execution import Job, Port, Schedule, check, pointer, pointers, require
from ..kernels.session import Footprint
from ..speech.transcript import IndexPort, _canonical, _index_shape


def lengths_on(lengths, batch, device):
    if lengths is None:
        return None
    check(_index_shape(lengths, 1, "valid lengths") == (batch,), "expected one length per sequence")
    return lengths.to(device)


def valid_lengths(lengths, size=None):
    """Copy lengths in a widened integer format before extent arithmetic."""
    _index_shape(lengths, 1, "valid lengths")
    widened = _canonical(lengths, "valid lengths")
    if size is not None:
        check(widened.amax().item() <= size, "length exceeds signal extent")
    return widened


def indexed(inputs, batch, has_lengths):
    if has_lengths:
        inputs["lengths"] = IndexPort((batch,))
    return inputs


class Diagnostic(NamedTuple):
    result: torch.Tensor
    extra: torch.Tensor


class AudioJob(Job):
    """Native float output and optional detached diagnostics on the input device."""

    output_name = "output"
    diagnostic_name: str
    gradient_names: dict[str, str]
    publish: bool

    @property
    def diagnostic(self) -> Port:
        raise NotImplementedError

    def result_type(self, key, source):
        return torch.float32

    def measure(self, session, inputs, gradients):
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return self.requested(session, inputs, gradients)

    def run(self, session, inputs):
        response = self.apply(session, inputs)
        if self.publish:
            return Diagnostic(response.output, response.diagnostics[self.diagnostic_name].to(response.output.device))
        return response.output

    def resources(self, context, shape, protocol, sizes, gradients):
        read, write = self.volumes(gradients)
        report = self.publish and not gradients
        if report:
            write += self.diagnostic.nbytes
        require(sizes.staging_bytes == write and sizes.device_bytes == read + write + sizes.workspace_bytes,
                f"{self.name} staging or device layout mismatch")
        native = context.native is not None
        traffic = Footprint(read, write, write if native else write + sizes.workspace_bytes,
                            sizes.device_bytes if native else 0)
        return Schedule(traffic, shape, protocol, report)

    def invoke(self, context, plan, data):
        arrays = self.packet_type()
        pointers(arrays, **data.inputs, **data.outputs)
        arrays.upstream = pointer(data.upstream.get(self.output_name))
        for name, value in data.derivatives.items():
            setattr(arrays, self.gradient_names[name], pointer(value))
        if plan.extra:
            diagnostic = self.diagnostic.allocate()
            setattr(arrays, self.diagnostic_name, pointer(diagnostic))
            data.extra[self.diagnostic_name] = diagnostic
        plan.protocol.run(plan.config, arrays)
