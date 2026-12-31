# SPDX-License-Identifier: Apache-2.0
"""Train B2 decoder checkpoints with the same architecture as the serving engine."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn

from aigpu_serve.config import ModelConfig
from aigpu_serve.inventory import Inventory
from aigpu_serve.parameters import ArrayWeights, SafeWeights, Storage

from ..embedding import Embedding
from ..feedforward import Partition as FeedForwardPartition
from ..kernels import CrossEntropy, ResourceError
from ..kernels.execution import check, dims, integer, scalar, select
from ..lm import Evaluation, Head, Objective, Partition, score
from ..nn import Normalization
from ..nn.base import Bound, boolean, factory_options
from ..qkv import AttentionBatch, Documents, RotaryTable
from .configuration import checkpoint_config
from .layers import Layer, RouterReport


@dataclass(frozen=True, slots=True)
class Options:
    """Execution choices independent of pretrained parameter values."""

    grouped: bool = False
    train_rotary: bool = False
    checkpoint_layers: bool = False
    attention_splits: int = 0
    visibility: str = "auto"
    visibility_bytes: int = 1 << 26
    parameter_bytes: int = 1 << 30
    score_bytes: int = 1 << 28
    max_tokens: int = 16384
    chunk: int = 0
    partition: Partition | None = None
    ignore_index: int = -100
    smoothing: float = 0.
    z_loss: float = 0.
    balance: float = 0.
    router_z: float = 0.
    fused_mlp: bool = False
    recompute_mlp: bool = False
    mlp_partition: FeedForwardPartition | None = None

    def __post_init__(self):
        for name in ("grouped", "train_rotary", "checkpoint_layers", "fused_mlp", "recompute_mlp"):
            boolean(getattr(self, name), name)
        check(self.mlp_partition is None or isinstance(self.mlp_partition, FeedForwardPartition),
              "invalid feed-forward partition")
        check(self.fused_mlp or (self.mlp_partition is None and not self.recompute_mlp),
              "feed-forward tiling and recompute require fused_mlp")
        select(self.visibility, ("auto", "dense", "blocks"), "visibility representation")
        for name in ("parameter_bytes", "score_bytes", "visibility_bytes"):
            integer(getattr(self, name), name, 1, (1 << 63) - 1)
        integer(self.max_tokens, "maximum tokens")
        integer(self.attention_splits, "attention splits", 0)
        integer(self.ignore_index, "ignore index", -(1 << 31), (1 << 31) - 1)
        integer(self.chunk, "classes per block", 0)
        check(self.partition is None or isinstance(self.partition, Partition), "invalid token partition")
        for key in ("balance", "router_z", "z_loss", "smoothing"):
            maximum = 1. if key == "smoothing" else float("inf")
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=0., high=maximum))

    @property
    def auxiliary(self):
        return bool(self.balance or self.router_z)

    def objective(self, config):
        check(not 0 <= self.ignore_index < config.vocab, "ignore index collides with a vocabulary entry")
        criterion = CrossEntropy(ignore_index=self.ignore_index, smoothing=self.smoothing,
                                 z_loss=self.z_loss, cap=config.logit_cap or 0.)
        op = Objective(criterion, self.chunk)
        op.chunks(config.vocab)
        return op

    def validate(self, config, dtype):
        check(isinstance(config, ModelConfig), "expected a serving ModelConfig")
        checkpoint_config(config)
        check(not self.auxiliary or (config.mixture and any(config.mixture.layers)),
              "router penalties require routed layers")
        check(not self.grouped or config.latent is None,
              "expanded latent attention has its own projection order")
        objective = self.objective(config)
        inventory = Inventory(config)
        count = inventory.summarize().parameters
        if self.train_rotary:
            count += config.rotary.width // 2
        if count * dtype.itemsize > self.parameter_bytes:
            raise ResourceError("model weights exceed the decoder parameter budget")
        return inventory, objective


@dataclass(frozen=True, slots=True, eq=False)
class States:
    normalized: torch.Tensor
    routers: tuple[RouterReport, ...]

    def auxiliary(self, options):
        if not self.routers or not options.auxiliary:
            return self.normalized.new_zeros((), dtype=torch.float32)
        terms = []
        if options.balance:
            terms.append(torch.stack([r.balance for r in self.routers]).mean() * options.balance)
        if options.router_z:
            terms.append(torch.stack([r.z_loss for r in self.routers]).mean() * options.router_z)
        result = torch.stack(terms).sum().float()
        if not torch.isfinite(result).item():
            raise FloatingPointError("router penalty exceeds FP32 range")
        return result


@dataclass(frozen=True, slots=True, eq=False)
class TrainingResult:
    loss: torch.Tensor
    language: Evaluation
    auxiliary: torch.Tensor
    routers: tuple[RouterReport, ...]


class Decoder(Bound, nn.Module):
    """A full-sequence decoder with local data-only checkpoint interoperability.

    Reuse one session through all layers and all backward calls. A fresh
    decoder owns its parameters. Imports do not retain the source weight
    store. Tokens and aligned loss labels have shape [batch, time].
    """

    def __init__(self, session, config, *, options=Options(), device=None, dtype=None):
        super().__init__()
        self._bind(session)
        if isinstance(config, dict):
            config = ModelConfig.from_dict(config)
        check(isinstance(options, Options), "expected decoder Options")
        factory = factory_options(device, dtype)
        self.inventory, objective = options.validate(config, factory["dtype"])
        self.config = config
        self.options = options
        self.embed_tokens = Embedding(session, config.vocab, config.hidden, **factory)
        offset = config.latent.content_width if config.latent is not None else 0
        self.rotary = RotaryTable.from_config(config.rotary, config.context, first_feature=offset,
                                              trainable=options.train_rotary, **factory)
        self.layers = nn.ModuleList(
            Layer(session, config, index, self.rotary.rotation, grouped=options.grouped,
                  fused_mlp=options.fused_mlp, recompute_mlp=options.recompute_mlp,
                  mlp_partition=options.mlp_partition,
                  partitions=options.attention_splits, **factory)
            for index in range(config.layers))
        self.norm = Normalization(session, config.hidden, rms=True, epsilon=config.epsilon, **factory)
        if config.tied:
            self.lm_head = Head.from_embedding(session, self.embed_tokens, objective=objective,
                                               partition=options.partition)
        else:
            self.lm_head = Head(session, config.hidden, config.vocab, objective=objective,
                                partition=options.partition, **factory)
        self.register_load_state_dict_post_hook(_restore_tie)

    def _apply(self, fn, recurse=True):
        result = super()._apply(fn, recurse=recurse)
        _restore_tie(self, None)
        return result

    def _load_from_state_dict(self, state_dict, prefix, *args, **kwargs):
        if self.config.tied:
            embed = state_dict.get(prefix + "embed_tokens.weight")
            output = state_dict.get(prefix + "lm_head.weight")
            if embed is not None and output is not None:
                check(isinstance(embed, torch.Tensor) and isinstance(output, torch.Tensor)
                      and embed.dtype == output.dtype and torch.equal(embed.cpu(), output.cpu()),
                      "tied embedding and head disagree")
            elif output is not None:
                state_dict[prefix + "embed_tokens.weight"] = output
            elif embed is not None:
                state_dict[prefix + "lm_head.weight"] = embed
        super()._load_from_state_dict(state_dict, prefix, *args, **kwargs)

    @classmethod
    def from_weights(cls, session, weights, **options):
        """Copy validated source tiles into a new decoder."""
        from .weights import copy_into

        model = cls(session, weights.config, **options)
        copy_into(model, weights)
        return model

    @classmethod
    def from_arrays(cls, session, config, values, *, storage=Storage(), **options):
        if isinstance(config, dict):
            config = ModelConfig.from_dict(config)
        with ArrayWeights(config, values, storage=storage) as weights:
            return cls.from_weights(session, weights, **options)

    @classmethod
    def open(cls, session, path, *, config=None, storage=Storage(), micro_context=None, **options):
        with SafeWeights.open(path, config=config, storage=storage, micro_context=micro_context) as weights:
            return cls.from_weights(session, weights, **options)

    @property
    def device(self):
        return self.embed_tokens.weight.device

    @property
    def parameter_bytes(self):
        return sum(p.nbytes for p in self.parameters())

    def arrays(self, *, gradients=False, byte_limit=1 << 30):
        from .weights import arrays

        return arrays(self, gradients=gradients, byte_limit=byte_limit)

    def save_pretrained(self, directory, **options):
        from .weights import save_pretrained

        return save_pretrained(self, directory, **options)

    def _documents(self, tokens, documents):
        batch, time = dims(tokens, "token IDs", minimum=2, maximum=2)
        check(tokens.dtype in (torch.int32, torch.int64) and tokens.device == self.device,
              "token IDs must be integers on the decoder device")
        if batch * time > self.options.max_tokens:
            raise ResourceError("token count exceeds decoder limit")
        if documents is None:
            documents = Documents(((time,),) * batch)
        check(isinstance(documents, Documents) and documents.shape == (batch, time),
              "document lengths do not match token shape")
        check(self.options.attention_splits <= time, "attention split count exceeds sequence length")
        return documents

    def prepare(self, tokens, documents=None):
        documents = self._documents(tokens, documents)
        return AttentionBatch.prepare(documents, rotary=self.rotary, storage=self.options.visibility,
                                      max_bytes=self.options.visibility_bytes)

    def embed(self, tokens, batch):
        check(isinstance(batch, AttentionBatch) and batch.documents.shape == tuple(tokens.shape),
              "token batch mismatch")
        # A negative padding sentinel is allowed only on inactive rows.
        ids = tokens.masked_fill(~batch.enabled, 0)
        output = self.embed_tokens(ids)
        return torch.where(batch.enabled.unsqueeze(-1), output, 0.)

    def run_layers(self, hidden, batch, *, start=0, stop=None, report=False):
        """Run a depth interval for probing or pipeline composition."""
        shape = dims(hidden, "decoder hidden state", minimum=3, maximum=3)
        check(isinstance(batch, AttentionBatch) and shape[:2] == batch.documents.shape
              and shape[-1] == self.config.hidden and hidden.device == self.device,
              "incompatible state or attention batch")
        start = integer(start, "first layer", 0, len(self.layers))
        if stop is None:
            stop = len(self.layers)
        stop = integer(stop, "end layer", start, len(self.layers))
        boolean(report, "report")
        checkpointed = self.options.checkpoint_layers and self.training and torch.is_grad_enabled()
        if checkpointed:
            from torch.utils.checkpoint import checkpoint

        reports = []
        for i in range(start, stop):
            layer = self.layers[i]
            if checkpointed:
                # No decoder layer draws a random mask during this call.
                # Nonreentrant checkpointing preserves detached routing
                # diagnostics and can differentiate nested outputs.
                hidden, info = checkpoint(layer, hidden, batch, report=report,
                                          use_reentrant=False, preserve_rng_state=False)
            else:
                hidden, info = layer(hidden, batch, report=report)
            if info is not None:
                reports.append(info)
        return hidden, tuple(reports)

    def _encode(self, tokens, batch, report):
        initial = self.embed(tokens, batch)
        hidden, routers = self.run_layers(initial, batch, report=report)
        return States(self.norm(hidden), routers)

    def encode(self, tokens, documents=None, *, report=False):
        return self._encode(tokens, self.prepare(tokens, documents), report)

    def _scores(self, count):
        if count * self.config.vocab * 4 > self.options.score_bytes:
            raise ResourceError("dense scores exceed budget, use the loss or completion scoring path")

    def logits(self, tokens, documents=None, *, last=False):
        """Return all dense scores or one final vocabulary row per document."""
        batch = self.prepare(tokens, documents)
        docs = batch.documents
        if boolean(last, "last"):
            check(docs.count, "no active documents for final scores")
        self._scores(docs.count if last else tokens.numel())
        hidden = self._encode(tokens, batch, False).normalized
        if last:
            hidden = torch.stack([hidden[b, j - 1] for b, _, j, _ in docs.spans()])
        return self.lm_head.project(hidden)

    def classify(self, tokens, labels, documents=None, *, sample_weights=None, report=False,
                 logits=False, prediction=False, log_partition=False):
        """Train against aligned targets. Padding is always excluded from the objective."""
        boolean(report, "report")
        batch = self.prepare(tokens, documents)
        if boolean(logits, "logits"):
            self._scores(tokens.numel())
        check(dims(labels, "labels") == tuple(tokens.shape)
              and labels.device == tokens.device and labels.dtype in (torch.int32, torch.int64),
              "target shape or type differs from tokens")
        labels = labels.masked_fill(~batch.enabled, self.options.ignore_index)
        states = self._encode(tokens, batch, report or self.options.auxiliary)
        metrics = self.lm_head.classify(states.normalized, labels, sample_weights=sample_weights,
                                        logits=logits, prediction=prediction,
                                        log_partition=log_partition)
        auxiliary = states.auxiliary(self.options)
        return TrainingResult(metrics.loss + auxiliary, metrics, auxiliary, states.routers)

    def next_token(self, tokens, documents=None, *, sample_weights=None, **controls):
        """Shift tokens and token-aligned sample weights inside each document."""
        documents = self._documents(tokens, documents)
        labels = documents.labels(tokens, ignore=self.options.ignore_index)
        if sample_weights is not None:
            check(dims(sample_weights, "token weights") == documents.shape, "wrong token weight shape")
            check(not sample_weights.requires_grad, "token weights are fixed")
            shifted = torch.zeros_like(sample_weights)
            for b, start, end, _ in documents.spans():
                shifted[b, start:end - 1] = sample_weights[b, start + 1:end]
            sample_weights = shifted
        return self.classify(tokens, labels, documents, sample_weights=sample_weights, **controls)

    def score(self, tokens, labels, documents=None, *, mask=None, require_tokens=False):
        normalized = self.encode(tokens, documents).normalized
        return score(self.lm_head, normalized, labels, documents=documents,
                     mask=mask, require_tokens=require_tokens)

    def forward(self, tokens, labels=None, *, documents=None, sample_weights=None):
        if labels is None:
            check(sample_weights is None, "weights require labels")
            return self.logits(tokens, documents)
        return self.classify(tokens, labels, documents, sample_weights=sample_weights).loss

    def get_extra_state(self):
        return dict(version=1, config=self.config.as_record())

    def set_extra_state(self, state):
        check(type(state) is dict and state == self.get_extra_state(), "decoder configuration changed")

    def extra_repr(self):
        c = self.config
        return (f"family={c.family}, hidden={c.hidden}, layers={c.layers}, vocab={c.vocab}, "
                f"tied={c.tied}, checkpoint_layers={self.options.checkpoint_layers}")


def _restore_tie(model, incompatible_keys):
    if model.config.tied:
        model.lm_head.weight = model.embed_tokens.weight
