# SPDX-License-Identifier: Apache-2.0
"""Class-last, sequence and shifted language-model loss modules."""

from __future__ import annotations

import torch
from torch import nn

from ..kernels.execution import check, dims
from ..kernels.objectives import CrossEntropy
from .base import Bound, boolean


class CrossEntropyLoss(Bound, nn.Module):
    """Class-last native cross entropy, including optional next-token shifting."""

    def __init__(self, session, weight=None, *, ignore_index=-100, reduction=None,
                 label_smoothing=0., scale=1., cap=0., z_loss=0., shift=False):
        super().__init__()
        self._bind(session)
        self.shift = boolean(shift, "shift")
        self.criterion = CrossEntropy(reduction, ignore_index, label_smoothing, scale, cap, z_loss)
        if weight is not None:
            dims(weight, "weight", maximum=1)
            check(not weight.requires_grad, "class weights are fixed")
        self.register_buffer("weight", weight)

    def _shift(self, logits, target, sample_weights):
        if not self.shift:
            return logits, target, sample_weights
        shape = dims(logits, "logits", minimum=2)
        check(shape[-2] > 1, "next-token loss requires at least two time steps")
        expected = shape[:-1]
        if target.is_floating_point():
            check(tuple(target.shape) == shape, "dense target shape differs from logits")
            labels = target[..., 1:, :]
        else:
            check(tuple(target.shape) == expected, "index target shape differs from logits")
            labels = target[..., 1:]
        if sample_weights is not None:
            check(tuple(sample_weights.shape) == expected, "sample weight shape differs from target")
            sample_weights = sample_weights[..., 1:]
        return logits[..., :-1, :], labels, sample_weights

    def classify(self, logits, target, *, sample_weights=None, probabilities=False):
        scores, labels, samples = self._shift(logits, target, sample_weights)
        return self.criterion.classify(self.session, scores, labels, class_weights=self.weight,
                                       sample_weights=samples, probabilities=probabilities)

    def forward(self, input, target, *, sample_weights=None):
        return self.classify(input, target, sample_weights=sample_weights).loss

    def extra_repr(self):
        return f"shift={self.shift}, reduction={self.criterion.reduction}, ignore={self.criterion.ignore_index}"
