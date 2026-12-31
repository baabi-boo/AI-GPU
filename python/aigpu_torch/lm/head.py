# SPDX-License-Identifier: Apache-2.0
"""Tied vocabulary parameters, scoring and shifted language-model objectives."""

from __future__ import annotations

from dataclasses import asdict

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer
from ..kernels.operators import linear
from ..nn.base import Bound, boolean, factory_options, input_width, optional
from .native import Objective
from .partition import Partition


def _validate_weight(weight):
    check(isinstance(weight, nn.Parameter), "tying requires an actual parameter")
    shape = dims(weight, "vocabulary weight", minimum=2, maximum=2)
    factory_options(weight.device, weight.dtype)
    check(weight.is_leaf and not weight.is_inference(), "expected a trainable or frozen leaf")
    return shape


def _criterion_key(spec):
    return dict(version=1, loss=asdict(spec.criterion))


class Head(Bound, nn.Module):
    """A PyTorch projection with fused B2 cross entropy for training.

    If no target is supplied, forward returns differentiable dense
    scores. Providing labels returns only the training loss, and never
    requests the full score matrix. Use classify for optional diagnostics.
    """

    def __init__(self, session, width, vocabulary, *, bias=False, objective=None, partition=None,
                 class_weights=None, tied_weight=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "hidden width")
        self.vocabulary = integer(vocabulary, "vocabulary")
        self.objective = Objective() if objective is None else objective
        check(isinstance(self.objective, Objective), "expected an Objective")
        self.objective.chunks(vocabulary)
        check(partition is None or isinstance(partition, Partition), "invalid token partition")
        self.partition = partition
        if tied_weight is not None:
            check(device is None and dtype is None, "tied parameters already select dtype and device")
            check(_validate_weight(tied_weight) == (vocabulary, width), "wrong tied weight dimensions")
            device = tied_weight.device
            dtype = tied_weight.dtype
        options = factory_options(device, dtype)
        if tied_weight is None:
            self.weight = nn.Parameter(torch.empty((vocabulary, width), **options))
            nn.init.normal_(self.weight, std=width ** -.5)
        else:
            self.weight = tied_weight
        optional(self, "bias", (vocabulary,), options, boolean(bias, "bias"))
        if self.bias is not None:
            nn.init.zeros_(self.bias)
        if class_weights is not None:
            check(dims(class_weights, "class weights") == (vocabulary,)
                  and not class_weights.requires_grad and class_weights.dtype in FLOATS,
                  "class weights require a floating, fixed vocabulary vector")
            class_weights = class_weights.detach().to(device=self.weight.device, copy=True)
            check(bool((class_weights.isfinite() & (class_weights >= 0)).all()),
                  "class weights must be finite and nonnegative")
        self.register_buffer("class_weights", class_weights)

    @classmethod
    def from_embedding(cls, session, embedding, **options):
        """Reuse exactly the embedding parameter. Construct before creating an optimizer."""
        check(isinstance(embedding, nn.Embedding), "expected a dense embedding")
        check(not embedding.sparse and embedding.max_norm is None,
              "tied training requires dense gradients and a table without in-place clipping")
        return cls(session, embedding.embedding_dim, embedding.num_embeddings,
                   tied_weight=embedding.weight, **options)

    @classmethod
    def from_linear(cls, session, layer, **options):
        """Reuse the leaf parameters of a plain PyTorch output projection."""
        check(type(layer) is nn.Linear, "expected a plain torch.nn.Linear")
        head = cls(session, layer.in_features, layer.out_features, bias=layer.bias is not None,
                   tied_weight=layer.weight, **options)
        if layer.bias is not None:
            check(layer.bias.device == layer.weight.device and layer.bias.dtype == layer.weight.dtype
                  and dims(layer.bias, "projection bias") == (layer.out_features,), "invalid head bias")
            head.bias = layer.bias
        return head.train(layer.training)

    def project(self, input):
        """Compute differentiable dense scores with the objective's scale and cap."""
        dims(input, "hidden states")
        input_width(input, self.width)
        check(input.dtype in FLOATS and self.weight.dtype in FLOATS
              and (self.bias is None or self.bias.dtype in FLOATS),
              "projection inputs and parameters require FP16, BF16 or FP32")
        controls = self.objective.criterion
        bias = self.bias.float() if self.bias is not None else None
        scores = linear(self.session, input.float(), self.weight.float(), bias, alpha=controls.scale)
        if controls.cap:
            scores = torch.tanh(scores / controls.cap) * controls.cap
        return scores

    def _dispatch(self, method, input, labels, sample_weights, options):
        call = (self.session,)
        op = self.objective
        if self.partition is not None:
            call += (self.objective,)
            op = self.partition
        return getattr(op, method)(*call, input, self.weight, labels, self.bias,
                                   class_weights=self.class_weights, sample_weights=sample_weights,
                                   **options)

    def estimate(self, input, labels, *, sample_weights=None, **options):
        return self._dispatch("estimate", input, labels, sample_weights, options)

    def classify(self, input, labels, *, sample_weights=None, **diagnostics):
        return self._dispatch("classify", input, labels, sample_weights, diagnostics)

    def next_token(self, input, tokens, *, sample_weights=None, **diagnostics):
        """Pair each activation with the following label in the same sequence.

        For batches that pack more than one document into a row, call
        classify with Documents.labels(tokens) instead. Shifting by
        physical position alone does not encode document boundaries.
        """
        shape = dims(input, "sequence activations", minimum=2)
        check(shape[-2] > 1 and dims(tokens, "token labels") == shape[:-1],
              "next-token training requires aligned sequences of length at least two")
        if sample_weights is not None:
            check(dims(sample_weights, "token weights") == shape[:-1], "sample weights are misaligned")
            sample_weights = sample_weights[..., 1:]
        return self.classify(input[..., :-1, :], tokens[..., 1:],
                             sample_weights=sample_weights, **diagnostics)

    def forward(self, input, labels=None, *, sample_weights=None):
        if labels is None:
            check(sample_weights is None, "sample weights require labels")
            return self.project(input)
        return self.classify(input, labels, sample_weights=sample_weights).loss

    def get_extra_state(self):
        return _criterion_key(self.objective)

    def set_extra_state(self, state):
        reference = self.get_extra_state()
        check(type(state) is dict and state.keys() == reference.keys()
              and type(state["version"]) is int and state["version"] == reference["version"]
              and type(state["loss"]) is dict and state["loss"].keys() == reference["loss"].keys(),
              "invalid head configuration record")
        for key, expected in reference["loss"].items():
            item = state["loss"][key]
            check(type(item) is type(expected) and item == expected, "head objective changed")

    def extra_repr(self):
        return (f"width={self.width}, vocabulary={self.vocabulary}, bias={self.bias is not None}, "
                f"reduction={self.objective.reduction}, chunk={self.objective.chunk}")
