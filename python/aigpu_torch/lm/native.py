# SPDX-License-Identifier: Apache-2.0
"""Chunked B2 vocabulary projection and sparse cross-entropy pullbacks."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
import math

import torch

from ..kernels.execution import (
    F32, F64, Floats, Indices, Job, MAX_U32, Port, Schedule, U32, U64, active, check, dims,
    integer, pointers, require,
)
from ..kernels.objectives import CrossEntropy, LossSummary, _labels, _REDUCTIONS, _Summary
from ..kernels.session import Footprint
from ..nn.base import boolean
from .stats import Summary


_FLAGS = ("bias", "sample_weights", "class_weights", "logits", "prediction", "log_partition",
          "d_input", "d_weight", "d_bias")


class _Shape(ct.Structure):
    _fields_ = [(k, U32) for k in (
        "rows", "classes", "width", "chunk", "reduction", "flags", "ignore", "reserved",
    )] + [(k, F32) for k in ("scale", "cap", "smoothing", "z_loss")]


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "input", "weight", "logits", "prediction", "log_partition", "loss", "upstream", "chunk",
        "blocks", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Report(ct.Structure):
    _fields_ = [("loss", _Summary), ("hard_nll", F64)]


class _Arrays(ct.Structure):
    _fields_ = [(k, Indices if k in ("labels", "prediction") else Floats) for k in (
        "input", "weight", "bias", "labels", "sample_weights", "class_weights", "upstream",
        "loss", "logits", "prediction", "log_partition", "d_input", "d_weight", "d_bias",
    )] + [("summary", ct.POINTER(_Report))]


@dataclass(frozen=True, slots=True, eq=False)
class Diagnostics:
    """Optional forward-only CPU tensors. No diagnostic contributes a gradient."""

    logits: torch.Tensor | None = None
    prediction: torch.Tensor | None = None
    log_partition: torch.Tensor | None = None

    @property
    def nbytes(self):
        return sum(v.nbytes for v in (self.logits, self.prediction, self.log_partition)
                   if v is not None)


@dataclass(frozen=True, slots=True, eq=False)
class Evaluation:
    loss: torch.Tensor
    summary: Summary
    diagnostics: Diagnostics

    @property
    def predictions(self):
        return self.diagnostics.prediction

    @property
    def logits(self):
        return self.diagnostics.logits

    @property
    def log_partition(self):
        return self.diagnostics.log_partition


@dataclass(frozen=True, slots=True)
class Memory:
    chunk: int
    blocks: int
    forward: Footprint
    backward: Footprint | None
    dense_score_bytes: int

    @property
    def peak_staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def peak_device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)


@dataclass(frozen=True, slots=True)
class Objective:
    """Cross entropy on a linear vocabulary head, with optional detached diagnostics.

    The final activation axis is the projected width. All other axes
    identify independent examples. Hard labels match these leading
    axes exactly. Class and example weights are fixed loss controls.
    """

    criterion: CrossEntropy = CrossEntropy()
    chunk: int = 0

    def __post_init__(self):
        check(isinstance(self.criterion, CrossEntropy), "expected B2 CrossEntropy settings")
        integer(self.chunk, "vocabulary chunk", 0)

    @property
    def reduction(self):
        return self.criterion.reduction or "label_mean"

    def chunks(self, classes):
        integer(classes, "vocabulary size")
        check(self.chunk <= classes, "chunk exceeds vocabulary size")
        width = self.chunk or min(classes, 256)
        return width, (classes + width - 1) // width

    def _job(self, input, weight, labels, bias=None, *, sample_weights=None, class_weights=None,
             logits=False, prediction=False, log_partition=False):
        shape = dims(input, "hidden states")
        classes, width = dims(weight, "head weight", minimum=2, maximum=2)
        check(shape[-1] == width, "head and activation widths differ")
        self.chunks(classes)
        leading = shape[:-1]
        integer(math.prod(leading), "number of tokens")
        check(dims(labels, "labels", minimum=0) == leading and labels.dtype in (torch.int32, torch.int64),
              "expected int32 or int64 labels with the activation prefix shape")
        tensors = active(dict(input=input, weight=weight, bias=bias, labels=labels,
                              sample_weights=sample_weights, class_weights=class_weights))
        ports = dict(input=Port(shape), weight=Port((classes, width)))
        if bias is not None:
            ports["bias"] = Port((classes,))
        ports["labels"] = Port(leading, labels.dtype, differentiable=False)
        if sample_weights is not None:
            ports["sample_weights"] = Port(leading, differentiable=False)
        if class_weights is not None:
            ports["class_weights"] = Port((classes,), differentiable=False)
        outputs = {"loss": Port(leading if self.reduction == "none" else ())}
        reports = {}
        if boolean(logits, "logits"):
            reports["logits"] = Port((*leading, classes), differentiable=False)
        if boolean(prediction, "prediction"):
            reports["prediction"] = Port(leading, torch.uint32, False)
        if boolean(log_partition, "log_partition"):
            reports["log_partition"] = Port(leading, differentiable=False)
        return _Job(self, ports, outputs, reports), tensors

    def estimate(self, session, input, weight, labels, bias=None, *, gradients=None, **options):
        job, values = self._job(input, weight, labels, bias, **options)
        job.validate(values)
        if gradients is None:
            gradients = tuple(k for k, v in values.items() if v.requires_grad)
        gradients = tuple(gradients)
        forward = job.estimate(session)
        backward = job.estimate(session, gradients) if gradients else None
        chunk, blocks = self.chunks(weight.shape[0])
        return Memory(chunk, blocks, forward, backward, 4 * labels.numel() * weight.shape[0])

    def classify(self, session, input, weight, labels, bias=None, **options):
        job, values = self._job(input, weight, labels, bias, **options)
        result = job.apply(session, values)
        return Evaluation(result.output, result.diagnostics["summary"], result.diagnostics["reports"])

    def __call__(self, session, input, weight, labels, bias=None, *, sample_weights=None,
                 class_weights=None):
        return self.classify(session, input, weight, labels, bias, sample_weights=sample_weights,
                             class_weights=class_weights).loss

    def with_reduction(self, reduction):
        return replace(self, criterion=replace(self.criterion, reduction=reduction))


@dataclass(frozen=True, slots=True)
class _Job(Job):
    spec: Objective
    inputs: dict
    outputs: dict
    reports: dict
    name = "vocabulary_loss"

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients):
        names = set(self.inputs)
        if gradients:
            names.update("d_" + name for name in gradients)
        else:
            names.update(self.reports)
        flags = sum(1 << i for i, name in enumerate(_FLAGS) if name in names)
        classes, width = self.inputs["weight"].shape
        ce = self.spec.criterion
        return _Shape(self.inputs["labels"].elements, classes, width, self.spec.chunk,
                      _REDUCTIONS.index(self.spec.reduction), flags, MAX_U32, 0,
                      ce.scale, ce.cap, ce.smoothing, ce.z_loss)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 48 and ct.sizeof(_Sizes) == 96 and ct.sizeof(_Report) == 72
                and ct.sizeof(_Arrays) == 15 * ct.sizeof(ct.c_void_p)
                and _Arrays.loss.offset == 7 * ct.sizeof(ct.c_void_p), "invalid language head ABI")
        shape = self._shape(gradients)
        protocol = context.protocol("aigpu_lm", _Shape, _Sizes, _Arrays)
        size = protocol.requirements(shape)
        require((size.chunk, size.blocks) == self.spec.chunks(shape.classes)
                and size.input == self.inputs["input"].elements
                and size.weight == self.inputs["weight"].elements
                and size.loss == self.outputs["loss"].elements
                and size.upstream == (size.loss if gradients else 0), "invalid loss dimensions")
        reports = {} if gradients else self.reports
        for key in ("logits", "prediction", "log_partition"):
            count = reports[key].elements if key in reports else 0
            require(getattr(size, key) == count, f"invalid diagnostic size for {key}")
        read, write = self.volumes(gradients)
        write += ct.sizeof(_Report) + sum(port.nbytes for port in reports.values())
        label_bytes = 4 * shape.rows
        packed_read = read - self.inputs["labels"].nbytes + label_bytes
        require(size.staging_bytes == write
                and size.device_bytes == size.workspace_bytes + write + packed_read,
                "inconsistent language model workspace")
        scratch = size.staging_bytes + 16 * shape.rows
        if context.native is None:
            scratch += size.workspace_bytes
        device = size.device_bytes if context.native is not None else 0
        return Schedule(Footprint(read, write, scratch, device), shape, protocol, reports)

    def invoke(self, context, plan, data):
        report = _Report()
        arrays = _Arrays(summary=ct.pointer(report))
        controls = self.spec.criterion
        data.inputs["labels"] = _labels(data.inputs["labels"], plan.config.classes,
                                        controls.ignore_index)
        diagnostics = {key: port.allocate() for key, port in plan.extra.items()}
        pointers(arrays, **data.inputs, **data.outputs, **diagnostics,
                 upstream=data.upstream.get("loss"),
                 **{"d_" + key: value for key, value in data.derivatives.items()})
        plan.protocol.run(plan.config, arrays)
        counts = LossSummary._read(report.loss, plan.config.rows)
        data.extra["summary"] = Summary(counts, report.hard_nll, self.spec.reduction)
        data.extra["reports"] = Diagnostics(**diagnostics)


def linear_cross_entropy(session, input, weight, labels, bias=None, *, chunk=0, reduction=None,
                         ignore_index=-100, smoothing=0., z_loss=0., cap=0., scale=1.,
                         class_weights=None, sample_weights=None):
    """Return only the FP32 loss from one vocabulary projection."""
    spec = Objective(CrossEntropy(reduction, ignore_index, smoothing, scale, cap, z_loss), chunk)
    return spec(session, input, weight, labels, bias,
                class_weights=class_weights, sample_weights=sample_weights)
