# SPDX-License-Identifier: Apache-2.0
"""Native acoustic encoders, CTC classifiers and recurrent transducer training."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import torch
from torch import nn

from ..audio.features import FeatureBatch, Splice
from ..audio.frontend import Frontend
from ..embedding import Embedding
from ..kernels import linear, pointwise, softmax
from ..kernels.execution import check, dims, integer, scalar
from ..nn import Linear, sessions
from ..nn.base import Bound, boolean, factory_options
from ..recurrent import Chunks, Recurrence, Recurrent
from .batch import Batching
from .decode import Decoder
from .loss import CTC
from .text import Vocabulary
from .transcript import Transcript
from .transducer import Joiner, Transducer


@dataclass(frozen=True, slots=True)
class Stage:
    """One acoustic recurrent stack and its temporal sampling policy."""

    size: int
    cell: Recurrence = Recurrence("gru")
    layers: int = 1
    projection: int = 0
    dropout: float = 0.
    splice: Splice = Splice()
    residual: bool = False
    chunks: Chunks | None = None
    peephole: bool = False

    def __post_init__(self):
        integer(self.size, "stage hidden size")
        integer(self.layers, "number of recurrent layers", high=1024)
        integer(self.projection, "projected width", low=0, high=self.size)
        check(isinstance(self.cell, Recurrence) and self.cell.final, "expected a recurrent cell with final states")
        check(isinstance(self.splice, Splice), "expected frame splicing policy")
        check(self.chunks is None or isinstance(self.chunks, Chunks), "expected temporal partition settings")
        boolean(self.residual, "residual")
        boolean(self.peephole, "peephole")
        check(self.cell.has_cell or not (self.projection or self.peephole), "only LSTM supports cell extensions")
        check(not self.residual or self.splice.stride == 1, "a residual cannot change the frame rate")
        p = scalar(self.dropout, "stage dropout", low=0.)
        check(p < 1. and (self.layers > 1 or not p), "dropout requires multiple layers and probability below one")
        object.__setattr__(self, "dropout", p)

    @property
    def output_size(self):
        return integer((self.projection or self.size) * self.cell.directions, "stage output width")

    def build(self, session, width, *, device=None, dtype=None):
        check(not self.residual or self.output_size == width, "residual widths must agree")
        return Recurrent(session, self.splice.width(width), self.size, spec=self.cell, num_layers=self.layers,
                         projection=self.projection, batch_first=True, dropout=self.dropout, chunks=self.chunks,
                         peephole=self.peephole, device=device, dtype=dtype)


class Encoded(NamedTuple):
    frames: FeatureBatch
    state: tuple


def _per_stage(values, n, role):
    if values is None:
        return (None,) * n
    check(type(values) in (tuple, list) and len(values) == n, f"expected one {role} per encoder stage")
    return values


class Encoder(Bound, nn.Module):
    """A sequence of recurrent stages supporting ragged outputs at progressively lower frame rates."""

    def __init__(self, session, input_size, stages, *, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.input_size = integer(input_size, "input feature width")
        check(type(stages) in (tuple, list) and len(stages) and all(isinstance(s, Stage) for s in stages),
              "supply at least one acoustic stage")
        self.stages = tuple(stages)
        self.layers = nn.ModuleList()
        width = self.input_size
        for stage in self.stages:
            self.layers.append(stage.build(session, width, device=device, dtype=dtype))
            width = stage.output_size
        self.output_size = width

    @property
    def streamable(self):
        return all(s.cell.direction == "forward" and s.splice.context == 1 and s.splice.stride == 1
                   for s in self.stages)

    def output_lengths(self, lengths):
        from ..audio.common import valid_lengths
        counts = valid_lengths(lengths)
        for stage in self.stages:
            counts = (counts + stage.splice.stride - 1) // stage.splice.stride
        return counts.to(lengths.device)

    def forward(self, features, state=None, *, masks=None, return_layers=False):
        check(isinstance(features, FeatureBatch) and features.width == self.input_size, "incorrect input features")
        boolean(return_layers, "return_layers")
        if state is not None:
            check(self.streamable, "chunk state requires forward stages without temporal context or decimation")
        memory = _per_stage(state, len(self.stages), "state")
        keep = _per_stage(masks, len(self.stages), "dropout mask set")
        time = features.time
        for spec, layer in zip(self.stages, self.layers, strict=True):
            time = (time + spec.splice.stride - 1) // spec.splice.stride
            check(features.batch * time <= layer.max_tokens, "acoustic stage exceeds token budget")
        trace, carries = [], []
        current = features
        for spec, layer, seed, choices in zip(self.stages, self.layers, memory, keep, strict=True):
            selected = spec.splice(current)
            hidden, carry = layer(selected.data.to(layer.weight_ih_l0.dtype), seed, lengths=selected.lengths,
                                  masks=choices)
            if spec.residual:
                hidden = (hidden.float() + current.padded().float()).to(hidden.dtype)
            current = selected.replace(hidden)
            carries.append(carry)
            if return_layers:
                trace.append(current)
        result = Encoded(current, tuple(carries))
        return (result, tuple(trace)) if return_layers else result


class Classifier(Bound, nn.Module):
    """CTC head trained on raw logits, with the same scale and cap during inference."""

    def __init__(self, session, input_size, classes, *, objective=CTC(), bias=True,
                 batches=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.classes = integer(classes, "class count")
        self.input_size = integer(input_size, "input width")
        check(isinstance(objective, CTC) and objective.kind == "logits" and objective.blank < classes,
              "expected a compatible logits objective")
        check(batches is None or isinstance(batches, Batching), "expected CTC batch settings")
        self.objective = objective
        self.batches = batches
        self.head = Linear(session, self.input_size, classes, bias=boolean(bias, "projection bias"),
                           device=device, dtype=dtype)

    def forward(self, features):
        check(isinstance(features, FeatureBatch) and features.width == self.input_size, "incorrect encoder output")
        return self.head(features.padded().to(self.head.weight.dtype))

    def loss(self, features, targets, *, weights=None, posterior=False):
        boolean(posterior, "posterior")
        scores = self(features)
        if self.batches is not None:
            return self.batches.loss(self.session, self.objective, scores, targets,
                                     features.lengths, weights=weights, posterior=posterior)
        objective = self.objective.occupancy if posterior else self.objective
        return objective(self.session, scores, targets, features.lengths, weights=weights)

    def decoder(self, method="greedy", **settings):
        obj = self.objective
        return Decoder(method, blank=obj.blank, scale=obj.scale, cap=obj.cap, **settings)

    @torch.no_grad()
    def decode(self, features, *, search=None, targets=None, transition=None, bias=None):
        if search is None:
            search = self.decoder("forced", timestamps=True) if targets is not None else self.decoder()
        check(isinstance(search, Decoder) and search.blank == self.objective.blank and search.kind == "logits",
              "search must accept logits with the model's blank ID")
        return search(self.session, self(features), features.lengths, targets=targets,
                      transition=transition, bias=bias)


class Predictor(Bound, nn.Module):
    """Transducer prefix network. The start embedding is a real trainable row."""

    def __init__(self, session, classes, embedding_size, stage, output_size, *,
                 blank=0, start=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.classes = integer(classes, "class count")
        self.output_size = integer(output_size, "prediction width")
        self.blank = integer(blank, "blank", low=0, high=classes - 1)
        self.start = self.blank if start is None else integer(start, "start token", low=0, high=classes)
        check(isinstance(stage, Stage) and stage.cell.direction == "forward"
              and stage.splice.context == 1 and stage.splice.stride == 1 and not stage.residual,
              "predictor needs one forward stack without splicing or a residual")
        options = factory_options(device, dtype)
        self.lookup = Embedding(session, max(classes, self.start + 1), embedding_size, **options)
        self.network = stage.build(session, embedding_size, **options)
        self.head = Linear(session, stage.output_size, output_size, **options)

    def prefix(self, transcript):
        """Build [start, target...] with no embedding lookup of inactive labels."""
        check(isinstance(transcript, Transcript), "expected transducer labels")
        batch = transcript.batch
        check(batch * (transcript.capacity + 1) <= self.network.max_tokens, "prediction exceeds token budget")
        lengths = transcript.lengths.to("cpu", torch.long)
        check(bool(((lengths >= 0) & (lengths <= transcript.capacity)).all()), "invalid label count")
        pos = torch.arange(transcript.capacity, device="cpu")[None]
        mask = pos < lengths[:, None]
        labels = transcript.labels.to("cpu", torch.long)
        valid = (labels >= 0) & (labels < self.classes) & (labels != self.blank)
        check(bool((valid | ~mask).all()), "invalid nonblank label")
        indices = torch.full((batch, transcript.capacity + 1), self.start, dtype=torch.long, device="cpu")
        indices[:, 1:] = torch.where(mask, labels, self.start)
        return indices.to(self.lookup.weight.device), lengths + 1

    def forward(self, targets, *, masks=None):
        ids, lengths = self.prefix(targets)
        features = self.lookup(ids)
        values, _ = self.network(features, lengths=lengths, masks=masks)
        return self.head(values)

    def step(self, symbols, state=None):
        batch, = dims(symbols, "prediction symbols", minimum=1, maximum=1)
        check(symbols.dtype in (torch.int32, torch.int64), "integer symbols required")
        check(batch <= self.network.max_tokens, "prediction batch too large")
        ids = symbols.to(device=self.lookup.weight.device, dtype=torch.long)
        if state is not None:
            check(bool(((ids >= 0) & (ids < self.classes) & (ids != self.blank)).all()),
                  "only emitted nonblank symbols advance the prediction state")
        else:
            check(bool((ids == self.start).all()), "prediction starts with the configured start token")
        x = self.lookup(ids[:, None])
        values, next_state = self.network(x, state)
        return self.head(values)[:, 0], next_state

    def begin(self, batch):
        integer(batch, "prediction batch", high=self.network.max_tokens)
        ids = torch.full((batch,), self.start, dtype=torch.long, device=self.lookup.weight.device)
        return self.step(ids)


class TransducerHead(Bound, nn.Module):
    """Shared encoder projection, prefix prediction and fused native joint objective."""

    def __init__(self, session, input_size, classes, embedding_size, prediction, hidden_size, *,
                 spec=Transducer(), start=None, activation="tanh", bias=True, joint_bias=True,
                 device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.input_size = integer(input_size, "encoder width")
        check(isinstance(spec, Transducer) and spec.kind == "logits", "expected a logits transducer objective")
        options = factory_options(device, dtype)
        self.predictor = Predictor(session, classes, embedding_size, prediction, hidden_size,
                                   blank=spec.blank, start=start, **options)
        self.acoustic = Linear(session, input_size, hidden_size, **options)
        self.joiner = Joiner(session, hidden_size, classes, spec=spec, activation=activation,
                             bias=bias, joint_bias=joint_bias, **options)

    @property
    def classes(self):
        return self.joiner.classes

    def project(self, frames):
        check(isinstance(frames, FeatureBatch) and frames.width == self.input_size, "incorrect acoustic width")
        return self.acoustic(frames.padded().to(self.acoustic.weight.dtype))

    def forward(self, frames, targets, *, weights=None, masks=None, posterior=False):
        check(isinstance(targets, Transcript) and targets.batch == frames.batch, "incorrect transcript batch")
        prediction = self.predictor(targets, masks=masks)
        return self.joiner(self.project(frames), prediction, targets, frames.lengths,
                           weights=weights, posterior=posterior)

    def log_probs(self, acoustic, prediction):
        """Score corresponding pairs for incremental search without constructing a full lattice."""
        shape = dims(acoustic, "acoustic row", minimum=2, maximum=2)
        check(shape == dims(prediction, "prediction row", minimum=2, maximum=2)
              and shape[-1] == self.joiner.hidden_size, "incompatible joint rows")
        j = self.joiner
        activation = "identity" if j.activation == "linear" else j.activation
        z = pointwise(self.session, acoustic.float(), activation,
                      residual=prediction.float(), bias=j.joint_bias)
        scores = linear(self.session, z, j.projection)
        return softmax(self.session, scores, log=True, scale=j.spec.scale, bias=j.bias, cap=j.spec.cap)


class Objectives(NamedTuple):
    loss: torch.Tensor
    ctc: object
    transducer: object


class Recognizer(nn.Module):
    """Connect waveform features or precomputed inputs to one or both speech objectives."""

    def __init__(self, encoder, vocabulary, *, frontend=None, classifier=None, transducer=None, ctc_weight=None):
        super().__init__()
        check(isinstance(encoder, Encoder) and isinstance(vocabulary, Vocabulary), "expected encoder and alphabet")
        check(classifier is not None or transducer is not None, "select at least one speech objective")
        if frontend is not None:
            check(isinstance(frontend, Frontend) and frontend.output_size == encoder.input_size,
                  "frontend and encoder widths differ")
        if classifier is not None:
            check(isinstance(classifier, Classifier) and classifier.objective.blank == vocabulary.blank,
                  "CTC blank and vocabulary differ")
        if transducer is not None:
            check(isinstance(transducer, TransducerHead) and transducer.joiner.spec.blank == vocabulary.blank,
                  "transducer blank and vocabulary differ")
        for head in (classifier, transducer):
            if head is not None:
                check(head.input_size == encoder.output_size and head.classes == len(vocabulary),
                      "incompatible acoustic width or class count")
        if classifier is not None and transducer is not None:
            check(classifier.objective.reduction == transducer.joiner.spec.reduction,
                  "mixed speech objectives need the same reduction")
            ctc_weight = .5 if ctc_weight is None else scalar(ctc_weight, "CTC weight", low=0., high=1.)
            check(0. < ctc_weight < 1., "use a single head for zero or unit CTC weight")
        else:
            check(ctc_weight is None, "a coefficient requires both objectives")
            ctc_weight = float(classifier is not None)
        self.encoder = encoder
        self.vocabulary = vocabulary
        self.frontend = frontend
        self.classifier = classifier
        self.transducer = transducer
        self.ctc_weight = ctc_weight
        check(len(sessions(self)) == 1, "all model layers must use the same native session")

    def encode(self, input, lengths=None, *, state=None, masks=None, stats=None, augmentation=None):
        if isinstance(input, FeatureBatch):
            check(lengths is None and stats is None and augmentation is None, "features already carry preprocessing")
            features = input
        elif self.frontend is not None:
            features = self.frontend(input, lengths, stats=stats, masks=augmentation)
        else:
            check(stats is None and augmentation is None, "a frontend is required for preprocessing")
            features = FeatureBatch(input, lengths)
        return self.encoder(features, state, masks=masks)

    def objectives(self, frames, targets, *, weights=None, predictor_masks=None, posterior=False):
        """Train heads on a shared encoder pass. Both losses use the same transcript constraints."""
        boolean(posterior, "posterior")
        if not isinstance(targets, Transcript):
            targets = self.vocabulary.transcripts(targets, device=frames.data.device)
        a = b = None
        if self.classifier is not None:
            a = self.classifier.loss(frames, targets, weights=weights, posterior=posterior)
        if self.transducer is not None:
            b = self.transducer(frames, targets, weights=weights, masks=predictor_masks, posterior=posterior)
        else:
            check(predictor_masks is None, "no prediction network")
        left = a.loss if posterior and a is not None else a
        right = b.loss if posterior and b is not None else b
        if left is None:
            value = right
        elif right is None:
            value = left
        else:
            # Use FP64 for the weighted sum to keep finite convex
            # combinations representable up to the FP32 endpoint.
            value = (left.double() * self.ctc_weight + right.double() * (1. - self.ctc_weight)).float()
        return Objectives(value, a, b)

    def forward(self, input, targets, lengths=None, *, weights=None, masks=None, predictor_masks=None,
                stats=None, augmentation=None, posterior=False, details=False):
        boolean(details, "details")
        encoded = self.encode(input, lengths, masks=masks, stats=stats, augmentation=augmentation)
        result = self.objectives(encoded.frames, targets, weights=weights, predictor_masks=predictor_masks,
                                 posterior=posterior)
        return result if posterior or details else result.loss

    @torch.no_grad()
    def decode(self, input, lengths=None, *, stats=None, search=None, targets=None, transition=None, bias=None):
        """Use the CTC head for inference or transcript-constrained alignment."""
        check(not self.training, "call eval() before recognition")
        check(self.classifier is not None, "recognition requires a CTC classifier")
        if targets is not None and not isinstance(targets, Transcript):
            targets = self.vocabulary.transcripts(targets)
        encoded = self.encode(input, lengths, stats=stats)
        return self.classifier.decode(encoded.frames, search=search, targets=targets,
                                      transition=transition, bias=bias)

    def transcribe(self, input, lengths=None, **kwargs):
        return self.vocabulary.alternatives(self.decode(input, lengths, **kwargs))
