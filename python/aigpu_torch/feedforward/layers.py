# SPDX-License-Identifier: Apache-2.0
"""Feed-forward residual layers with explicit dropout replay and projection sharing."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar
from ..nn import GatedMLP, Linear, Normalization
from ..nn.base import Bound, boolean, factory_options, optional
from .native import FeedForward
from .partition import Partition


@dataclass(frozen=True, slots=True, eq=False)
class Masks:
    """Keep masks can be replayed on another execution backend or across a checkpoint."""

    hidden: torch.Tensor | None = None
    output: torch.Tensor | None = None

    def to(self, device):
        def convert(value):
            return None if value is None else value.to(device)
        return Masks(convert(self.hidden), convert(self.output))


def _probability(value, name):
    number = scalar(value, name, low=0.)
    check(number < 1., "dropout probability must be less than one")
    return number


def _draw(leading, width, probability, device, generator):
    if not probability:
        return None
    values = torch.rand((*leading, width), generator=generator, device=device, dtype=torch.float32)
    return values >= probability


def _placeholder(leading, width, probability, device):
    if not probability:
        return None
    return torch.ones((), dtype=torch.bool, device=device).expand(*leading, width)


@dataclass(frozen=True, slots=True)
class Dropout:
    hidden: float = 0.
    output: float = 0.

    def __post_init__(self):
        object.__setattr__(self, "hidden", _probability(self.hidden, "hidden dropout"))
        object.__setattr__(self, "output", _probability(self.output, "output dropout"))

    def apply(self, spec):
        return replace(spec, hidden_multiplier=1. / (1. - self.hidden) if self.hidden else None,
                       output_multiplier=1. / (1. - self.output) if self.output else None)

    def sample(self, input, hidden, output, *, generator=None):
        leading = dims(input, "dropout input")[:-1]
        integer(hidden, "hidden width")
        integer(output, "output width")
        return Masks(_draw(leading, hidden, self.hidden, input.device, generator),
                     _draw(leading, output, self.output, input.device, generator))

    def placeholder(self, input, hidden, output):
        leading = dims(input, "dropout input")[:-1]
        return Masks(_placeholder(leading, hidden, self.hidden, input.device),
                     _placeholder(leading, output, self.output, input.device))

    def check(self, masks):
        check(isinstance(masks, Masks), "expected feed-forward masks")
        check(bool(self.hidden) == (masks.hidden is not None) and bool(self.output) == (masks.output is not None),
              "dropout masks differ from active probabilities")


def _parameters(gate, down, up, norm, channel):
    return dict(gate=gate.weight, down=down.weight, up=up.weight if up is not None else None,
                gate_bias=gate.bias, down_bias=down.bias, up_bias=up.bias if up is not None else None,
                gain=norm.weight if norm is not None else None, offset=norm.bias if norm is not None else None,
                channel=channel)


def _plan_partition(value):
    check(value is None or isinstance(value, Partition), "expected a feed-forward Partition")
    return value


def _plain(layer, session, activation):
    # Specialized subclasses may quantize or update scale history in
    # forward. Reading their master parameters would bypass that work.
    check(type(layer) is Linear and layer.session is session and not layer.rank
          and layer.activation.kind == activation and layer.arithmetic == "fma",
          "requires a plain FMA projection with matching activation and session")


def _check_gated(mlp, norm):
    check(type(mlp) is GatedMLP, "expected a plain B2 gated MLP")
    _plain(mlp.up_proj, mlp.session, "identity")
    _plain(mlp.down_proj, mlp.session, "identity")
    _plain(mlp.gate_proj, mlp.session, mlp.gate_proj.activation.kind)
    if norm is not None:
        check(type(norm) is Normalization and norm.session is mlp.session
              and norm.width == mlp.width and norm.groups == 1,
              "pre-normalization must match the feed-forward width and session")


def _normalization(norm):
    if norm is None:
        return {}
    return dict(normalization="rms" if norm.rms else "layer", epsilon=norm.epsilon,
                unit_offset=norm.unit_offset)


def fused_gated(mlp, input, *, norm=None, residual=None, enabled=None, checkpoint=False, partition=None):
    """Call an existing gated block without introducing a second set of parameters."""
    _check_gated(mlp, norm)
    spec = FeedForward(activation=mlp.gate_proj.activation.kind, checkpoint=checkpoint,
                       **_normalization(norm))
    params = _parameters(mlp.gate_proj, mlp.down_proj, mlp.up_proj, norm, None)
    params.update(residual=residual, enabled=enabled)
    if _plan_partition(partition) is not None:
        return partition(mlp.session, spec, input, **params)
    return spec(mlp.session, input, **params)


class Block(Bound, nn.Module):
    """Optional pre-normalization, gated or ordinary FFN, LayerScale and residual.

    Matrix parameters have standard PyTorch Linear layout. All internal
    operations use the native FP32 path. One activation of the source
    dtype is returned per output channel.
    """

    def __init__(self, session, width, hidden, *, output=None, gated=True, bias=False,
                 spec=FeedForward(), dropout=Dropout(), affine=None, shift=None,
                 channel_scale=None, partition=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "feed-forward width")
        self.hidden = integer(hidden, "hidden width")
        self.output = self.width if output is None else integer(output, "output width")
        check(isinstance(spec, FeedForward), "expected a FeedForward operator")
        check(spec.hidden_multiplier is None and spec.output_multiplier is None,
              "specify dropout rates on the layer")
        check(isinstance(dropout, Dropout), "invalid feed-forward dropout")
        self.spec = spec
        self.dropout = dropout
        self.partition = _plan_partition(partition)
        self.gated = boolean(gated, "gated")
        check(self.gated or not (spec.up_shift or spec.up_limit), "up controls require a gated block")
        self.bias = boolean(bias, "bias")
        normalized = spec.normalization != "linear"
        affine = normalized if affine is None else boolean(affine, "affine")
        shift = affine and spec.normalization == "layer" if shift is None else boolean(shift, "shift")
        check(normalized or not (affine or shift), "affine terms require a normalization")
        check(affine or not (shift or spec.unit_offset), "shift and unit offset require a gain")
        options = factory_options(device, dtype)
        self.norm = None
        if normalized:
            self.norm = Normalization(session, width, rms=spec.normalization == "rms", affine=affine,
                                      bias=shift, unit_offset=spec.unit_offset, epsilon=spec.epsilon, **options)
        self.gate_proj = nn.Linear(width, hidden, bias=bias, **options)
        self.up_proj = nn.Linear(width, hidden, bias=bias, **options) if gated else None
        self.down_proj = nn.Linear(hidden, self.output, bias=bias, **options)
        self.initial_scale = None if channel_scale is None else scalar(channel_scale, "channel scale")
        optional(self, "channel", (self.output,), options, self.initial_scale is not None)
        if self.channel is not None:
            nn.init.constant_(self.channel, self.initial_scale)

    @classmethod
    def from_gated(cls, mlp, *, norm=None, share=False, checkpoint=False, dropout=Dropout(), partition=None):
        """Share or copy an unadapted gated layer and an optional normalization."""
        _check_gated(mlp, norm)
        boolean(share, "share parameters")
        spec = FeedForward(activation=mlp.gate_proj.activation.kind, checkpoint=checkpoint,
                           **_normalization(norm))
        bias = mlp.gate_proj.bias is not None
        check((mlp.down_proj.bias is not None) == (mlp.up_proj.bias is not None) == bias,
              "all three projections must agree on bias")
        weight = mlp.gate_proj.weight
        layer = cls(mlp.session, mlp.width, mlp.intermediate, spec=spec, dropout=dropout, partition=partition,
                    affine=norm is not None and norm.weight is not None,
                    shift=norm is not None and norm.bias is not None, bias=bias,
                    device=weight.device, dtype=weight.dtype)
        for name, source in (("norm", norm), ("gate_proj", mlp.gate_proj),
                             ("up_proj", mlp.up_proj), ("down_proj", mlp.down_proj)):
            if source is None:
                continue
            for key in ("weight", "bias"):
                param = getattr(source, key)
                if param is not None:
                    if not share:
                        param = nn.Parameter(param.detach().clone(), requires_grad=param.requires_grad)
                    setattr(getattr(layer, name), key, param)
        return layer.train(mlp.training)

    @property
    def active_dropout(self):
        return self.dropout if self.training else Dropout()

    def sample(self, input, *, generator=None):
        return self.active_dropout.sample(input, self.hidden, self.output, generator=generator)

    def _prepare(self, input, residual, enabled, masks):
        check(dims(input, "input")[-1] == self.width, "incorrect feed-forward feature count")
        active = self.active_dropout
        active.check(masks)
        operands = _parameters(self.gate_proj, self.down_proj, self.up_proj, self.norm, self.channel)
        operands.update(residual=residual, enabled=enabled, hidden_keep=masks.hidden, output_keep=masks.output)
        return active.apply(self.spec), operands

    def estimate(self, input, *, residual=None, enabled=None, gradients=None):
        """Plan both directions without advancing a random generator."""
        masks = self.active_dropout.placeholder(input, self.hidden, self.output)
        spec, operands = self._prepare(input, residual, enabled, masks)
        planner = self.partition or Partition(allow_recompute=False)
        plan = planner.estimate(self.session, spec, input, gradients=gradients, **operands)
        if self.partition is None and plan.calls != 1:
            from ..kernels import ResourceError
            raise ResourceError("the feed-forward layer requires a smaller token partition")
        return plan

    def forward(self, input, *, residual=None, enabled=None, masks=None, generator=None):
        check(masks is None or generator is None, "specify replay masks or a generator")
        if masks is None:
            masks = self.sample(input, generator=generator)
        spec, operands = self._prepare(input, residual, enabled, masks)
        if self.partition is None:
            return spec(self.session, input, **operands)
        return self.partition(self.session, spec, input, **operands)

    def get_extra_state(self):
        return dict(version=1, spec=asdict(self.spec), dropout=asdict(self.dropout), gated=self.gated)

    def set_extra_state(self, state):
        check(type(state) is dict and state == self.get_extra_state(),
              "incompatible feed-forward checkpoint settings")

    def extra_repr(self):
        return (f"width={self.width}, hidden={self.hidden}, output={self.output}, gated={self.gated}, "
                f"activation={self.spec.activation}, normalization={self.spec.normalization}, "
                f"checkpoint={self.spec.checkpoint}")
