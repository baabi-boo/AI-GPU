# SPDX-License-Identifier: Apache-2.0
"""B2 cross entropy with differentiable normalized mass targets."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

import torch

from .execution import (F32, F64, MAX_U32, U32, U64, Floats, Indices, Job, Port, Schedule,
                        active, check, dims, integer, pointers, require, scalar, select)
from .session import Footprint


_REDUCTIONS = ("none", "sum", "mean", "sample_mean", "label_mean")
_FLAGS = ("mass", "sample_weights", "class_weights", "column_bias", "score_bias",
          "temperatures", "probabilities", "d_logits", "d_mass")


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in ("rows", "classes", "reduction", "flags", "ignore", "reserved")] + [
        (key, F32) for key in ("scale", "cap", "smoothing", "z_loss")
    ]


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "matrix_elements", "loss_elements", "upstream_elements", "arena_bytes", "label_bytes",
        "record_bytes", "device_bytes"
    )]


class _Summary(ct.Structure):
    _fields_ = [(key, U64) for key in ("active", "ignored", "correct")] + [
        (key, F64) for key in ("entropy", "regularization", "sample_weights", "denominator", "objective")
    ]


class _Arrays(ct.Structure):
    _fields_ = [("logits", Floats), ("labels", Indices)] + [(key, Floats) for key in (
        "mass", "sample_weights", "class_weights", "column_bias", "score_bias", "temperatures",
        "upstream", "loss", "probabilities", "d_logits", "d_mass",
    )] + [("summary", ct.POINTER(_Summary))]


@dataclass(frozen=True, slots=True)
class LossSummary:
    """Double precision aggregates before conversion to the public FP32 loss."""

    active: int
    ignored: int
    correct: int
    entropy: float
    regularization: float
    sample_weights: float
    denominator: float
    objective: float

    @property
    def accuracy(self):
        return self.correct / self.active if self.active else None

    @classmethod
    def _read(cls, record, rows):
        require(record.active + record.ignored == rows and record.correct <= record.active,
                "invalid cross entropy counters")
        return cls(*(getattr(record, k) for k, _ in record._fields_))


@dataclass(frozen=True, slots=True)
class Classification:
    loss: torch.Tensor
    summary: LossSummary
    probabilities: torch.Tensor | None


@dataclass(frozen=True, slots=True)
class CrossEntropy:
    """Apply smoothing after normalizing targets, before class weighting.

    With no explicit reduction, hard labels use the sum of active sample
    times label weights as denominator. Dense targets use the number of
    active rows. For a zero denominator the library returns zero. Scores
    and labels always have the class dimension last when present.
    """

    reduction: str | None = None
    ignore_index: int | None = -100
    smoothing: float = 0.
    scale: float = 1.
    cap: float = 0.
    z_loss: float = 0.

    def __post_init__(self):
        if self.reduction is not None:
            select(self.reduction, _REDUCTIONS, "reduction")
        if self.ignore_index is not None:
            integer(self.ignore_index, "ignore_index", -(1 << 63), (1 << 63) - 1)
        for key in ("smoothing", "scale", "cap", "z_loss"):
            value = scalar(getattr(self, key), key, low=0., high=1. if key == "smoothing" else float("inf"))
            object.__setattr__(self, key, value)
        check(self.scale > 0., "expected a positive scale")

    def _job(self, logits, target, probabilities=False, *, sample_weights=None,
             class_weights=None, column_bias=None, score_bias=None, temperatures=None):
        matrix = dims(logits, "logits")
        integer(prod(matrix[:-1]), "flattened sample count")
        dims(target, "target", minimum=0)
        dense = target.is_floating_point()
        if dense:
            check(self.ignore_index in (None, -100), "dense targets do not support ignoring labels")
            check(self.reduction != "label_mean", "label_mean requires hard labels")
        else:
            check(target.dtype in (torch.int32, torch.int64), "indices must be int32 or int64")
        check(type(probabilities) is bool, "probabilities must be boolean")
        values = active({
            "logits": logits, "mass" if dense else "labels": target, "sample_weights": sample_weights,
            "class_weights": class_weights, "column_bias": column_bias, "score_bias": score_bias,
            "temperatures": temperatures,
        })
        job = _Criterion(self, matrix, target.dtype, frozenset(values), probabilities)
        return job, values

    def estimate(self, session, logits, target, *, gradients=None, probabilities=False, **controls):
        job, values = self._job(logits, target, probabilities, **controls)
        return job.requested(session, values, gradients)

    def classify(self, session, logits, target, *, probabilities=False, **controls):
        """Return loss, detached summary and optional detached CPU probabilities."""
        job, values = self._job(logits, target, probabilities, **controls)
        result = job.apply(session, values)
        return Classification(result.output, result.diagnostics["summary"],
                              result.diagnostics.get("probabilities"))

    def __call__(self, session, logits, target, **controls):
        return self.classify(session, logits, target, **controls).loss


@dataclass(frozen=True, slots=True)
class _Criterion(Job):
    op: CrossEntropy
    matrix: tuple[int, ...]
    target_dtype: torch.dtype
    supplied: frozenset[str]
    probabilities: bool
    name = "cross_entropy"

    @property
    def dense(self):
        return "mass" in self.supplied

    @property
    def reduction(self):
        return self.op.reduction or ("mean" if self.dense else "label_mean")

    @property
    def inputs(self):
        shape = self.matrix
        leading = shape[:-1]
        ports = {"logits": Port(shape)}
        if self.dense:
            ports["mass"] = Port(shape)
        else:
            ports["labels"] = Port(leading, self.target_dtype, False)
        for key, extent in (("sample_weights", leading), ("class_weights", shape[-1:]),
                            ("column_bias", shape[-1:]), ("score_bias", shape),
                            ("temperatures", leading)):
            if key in self.supplied:
                ports[key] = Port(extent, differentiable=False)
        return ports

    @property
    def outputs(self):
        return {"loss": Port(self.matrix[:-1] if self.reduction == "none" else ())}

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients):
        op = self.op
        flags = set(self.supplied)
        flags.update("d_" + key for key in gradients)
        if self.probabilities and not gradients:
            flags.add("probabilities")
        bits = sum(1 << i for i, key in enumerate(_FLAGS) if key in flags)
        return _Shape(prod(self.matrix[:-1]), self.matrix[-1], _REDUCTIONS.index(self.reduction),
                      bits, MAX_U32, 0, op.scale, op.cap, op.smoothing, op.z_loss)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 40 and ct.sizeof(_Sizes) == 56 and ct.sizeof(_Summary) == 64
                and ct.sizeof(_Arrays) == 14 * ct.sizeof(ct.c_void_p), "cross entropy ABI mismatch")
        shape = self._shape(gradients)
        protocol = context.protocol("aigpu_ce", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(shape)
        count = self.outputs["loss"].elements
        require(sizes.matrix_elements == prod(self.matrix) and sizes.loss_elements == count
                and sizes.upstream_elements == (count if gradients else 0)
                and sizes.label_bytes == (0 if self.dense else 4 * shape.rows)
                and sizes.record_bytes == shape.rows * 40 + 96, "cross entropy size mismatch")
        require(sizes.device_bytes == sizes.label_bytes + sizes.arena_bytes + sizes.record_bytes,
                "invalid cross entropy workspace")
        read, write = self.volumes(gradients)
        if self.probabilities and not gradients:
            write += self.inputs["logits"].nbytes
        # Account for int64 widening, the ignore mask and uint32 narrowing.
        scratch = 0 if self.dense else 16 * shape.rows
        scratch += sizes.arena_bytes
        if context.native is None:
            scratch += sizes.record_bytes
        memory = Footprint(read, write + ct.sizeof(_Summary), scratch,
                           0 if context.native is None else sizes.device_bytes)
        return Schedule(memory, shape, protocol)

    def _labels(self, source):
        labels = source.to(torch.int64)
        # This is a private staging copy, even for contiguous CPU tensors.
        # Check the full signed range before narrowing to avoid truncating
        # an invalid label to a valid class or the reserved ignored index.
        if self.op.ignore_index is not None:
            ignored = labels == self.op.ignore_index
            labels.masked_fill_(ignored, 0)
        check(int(labels.min()) >= 0 and int(labels.max()) < self.matrix[-1],
              "class index is out of range")
        if self.op.ignore_index is not None:
            labels.masked_fill_(ignored, MAX_U32)
        return labels.to(torch.uint32)

    def invoke(self, context, plan, data):
        summary = _Summary()
        arrays = _Arrays()
        if not self.dense:
            data.inputs["labels"] = self._labels(data.inputs["labels"])
        if self.probabilities and not data.derivatives:
            data.extra["probabilities"] = self.inputs["logits"].allocate()
        pointers(arrays, **data.inputs, **data.outputs, **data.extra,
                 upstream=data.upstream.get("loss"), d_logits=data.derivatives.get("logits"),
                 d_mass=data.derivatives.get("mass"))
        arrays.summary = ct.pointer(summary)
        plan.protocol.run(plan.config, arrays)
        data.extra["summary"] = LossSummary._read(summary, plan.config.rows)


def cross_entropy(session, logits, target, class_weights=None, *, sample_weights=None,
                  ignore_index=-100, smoothing=0., reduction=None, z_loss=0.,
                  scale=1., cap=0., column_bias=None, score_bias=None, temperatures=None):
    """Weighted FP32 cross entropy. Gradients are available for logits and dense targets."""
    objective = CrossEntropy(reduction, ignore_index, smoothing, scale, cap, z_loss)
    return objective(session, logits, target, class_weights=class_weights, sample_weights=sample_weights,
                     column_bias=column_bias, score_bias=score_bias, temperatures=temperatures)
