# SPDX-License-Identifier: Apache-2.0
"""Spatial normalization for functional ATen training and exported inference."""

from __future__ import annotations

from dataclasses import dataclass
import math

from aigpu_cc import DType

from .builder import floating
from .types import EmptyStats, TORCH, Value, need


_GROUP = {"native_group_norm", "native_group_norm_backward", "group_norm"}
_BATCH = {
    "_native_batch_norm_legit_functional", "_native_batch_norm_legit_no_training",
    "_native_batch_norm_legit", "native_batch_norm", "native_batch_norm_backward", "batch_norm",
}
NORMALIZATIONS = _GROUP | _BATCH


def _coefficient(value, label, *, positive=False):
    need(type(value) in (int, float) and math.isfinite(value) and abs(value) <= 3.4028234e38,
         f"invalid normalization {label}")
    if positive:
        need(value >= 1.1754944e-38, f"normalization {label} must be positive and normal in FP32")
    return float(value)


def _mask(args):
    selected = args["output_mask"]
    need(isinstance(selected, (tuple, list)) and len(selected) == 3
         and all(type(value) is bool for value in selected), "invalid normalization gradient selection")
    return selected


def _validate(x, values):
    """PyTorch also accepts FP32 parameters for reduced-precision input."""
    need(x.rank >= 2, "normalization requires a batch and a channel dimension")
    params = [floating(v) for v in values if v is not None]
    if not params:
        return x.dtype
    dtype = params[0].dtype
    need(dtype in (x.dtype, DType.FP32) and all(t.dtype == dtype for t in params),
         "inconsistent normalization parameter dtypes")
    need(all(t.shape == (x.shape[1],) for t in params), "expected a parameter value per channel")
    return dtype


def _saved(value, shape, dtype):
    need(isinstance(value, Value) and value.shape == shape and value.dtype == dtype,
         "normalization saved statistic shape or dtype changed")
    return value


def _own(ctx, value):
    # A rearrangement used by the lowering must never escape as an
    # alias of a saved statistic, upstream tensor or running buffer.
    return ctx.emit("copy", value) if value.views else value


@dataclass(frozen=True, slots=True)
class _Geometry:
    """Align channel affine operations and statistics in separate layouts."""

    shape: tuple[int, ...]
    groups: int | None

    @classmethod
    def parse(cls, call, x):
        args = call.values
        if call.name not in _GROUP:
            return cls(x.shape, None)
        if call.name == "group_norm":
            groups = args["num_groups"]
        else:
            groups = args["group"]
            sizes = args["N"], args["C"], args["HxW"]
            need(all(type(n) is int for n in sizes)
                 and sizes == (*x.shape[:2], math.prod(x.shape[2:])), "inconsistent group dimensions")
        need(type(groups) is int and groups > 0 and x.shape[1] % groups == 0,
             "group count must divide the channel dimension")
        return cls(x.shape, groups)

    @property
    def grouped(self):
        return self.groups is not None

    @property
    def channel_axes(self):
        return (0, *range(2, len(self.shape)))

    @property
    def channel_vector(self):
        return (1, self.shape[1], *((1,) * (len(self.shape) - 2)))

    @property
    def compact(self):
        return (self.shape[0], self.groups) if self.grouped else (self.shape[1],)

    @property
    def layout(self):
        return (*self.compact, 1) if self.grouped else self.channel_vector

    @property
    def axes(self):
        return (2,) if self.grouped else self.channel_axes

    @property
    def count(self):
        return math.prod(self.shape) // math.prod(self.compact)

    def signal(self, ctx, x):
        value = ctx.wide(x)
        if self.grouped:
            value = ctx.reshape(value, (*self.compact, self.count))
        return value

    def restore(self, ctx, value):
        return ctx.reshape(value, self.shape) if self.grouped else value

    def affine(self, ctx, values, weight, bias=None):
        if weight is not None:
            values = ctx.mul(values, ctx.reshape(ctx.wide(weight), self.channel_vector))
        if bias is not None:
            values = ctx.add(values, ctx.reshape(ctx.wide(bias), self.channel_vector))
        return values

    def statistic(self, ctx, value, dtype):
        return ctx.reshape(ctx.wide(_saved(value, self.compact, dtype)), self.layout)

    def save(self, ctx, value, dtype):
        return ctx.emit("reshape", ctx.cast(value, dtype), shape=self.compact)


def _inverse(ctx, variance, eps):
    return ctx.emit("rsqrt", ctx.add(variance, _coefficient(eps, "epsilon", positive=True)))


def _evaluation(ctx, plan, args, dtype):
    mean, var = args.get("running_mean"), args.get("running_var")
    need(mean is not None and var is not None, "evaluation requires both running statistics")
    mu = plan.statistic(ctx, mean, dtype)
    inv = _inverse(ctx, plan.statistic(ctx, var, dtype), args["eps"])
    return mu, inv


def _updated(ctx, plan, args, mean, variance, dtype):
    """The normalized output uses biased variance. Running state uses unbiased variance."""
    need(plan.count > 1, "running variance needs multiple observations")
    momentum = _coefficient(args["momentum"], "momentum")
    corrected = ctx.mul(variance, plan.count / (plan.count - 1))

    def blend(key, value):
        previous = ctx.wide(args[key])
        current = ctx.reshape(value, plan.compact)
        mixed = ctx.add(ctx.mul(previous, 1. - momentum), ctx.mul(current, momentum))
        return ctx.cast(mixed, dtype)

    return blend("running_mean", mean), blend("running_var", corrected)


def _forward(ctx, call, x, plan, dtype):
    args = call.values
    train = args.get("training", call.name != "_native_batch_norm_legit_no_training")
    need(type(train) is bool, "normalization training flag must be static")
    functional = call.name == "_native_batch_norm_legit_functional"
    running = args.get("running_mean"), args.get("running_var")
    need((running[0] is None) == (running[1] is None), "running statistics must be supplied together")
    if functional:
        need(running[0] is not None, "functional batch normalization requires running statistics")
    if train:
        # Some native ATen schemas lack an alias annotation even though
        # training mutates the running buffers. Require the functional op.
        need(functional or running[0] is None, "functionalize running state updates with AOTAutograd")

    data = plan.signal(ctx, x)
    if train:
        mean = ctx.reduce("mean", data, plan.axes)
        centered = ctx.sub(data, mean)
        variance = ctx.reduce("mean", ctx.emit("square", centered), plan.axes)
        inv = _inverse(ctx, variance, args["eps"])
        saved = plan.save(ctx, mean, dtype), plan.save(ctx, inv, dtype)
        if functional:
            saved += _updated(ctx, plan, args, mean, variance, dtype)
    else:
        mean, inv = _evaluation(ctx, plan, args, dtype)
        centered = ctx.sub(data, mean)
        saved = tuple(EmptyStats(ctx.builder.fresh("stat"), ctx.device, TORCH[dtype]) for _ in range(2))
        if functional:
            saved += tuple(ctx.emit("copy", value) for value in running)
    unit = plan.restore(ctx, ctx.mul(centered, inv))
    out = plan.affine(ctx, unit, args.get("weight"), args.get("bias"))
    out = _own(ctx, ctx.cast(out, x.dtype))
    if call.name in ("group_norm", "batch_norm"):
        return out
    return (out, *saved)


def _backward(ctx, call, x, plan, dtype):
    args = call.values
    g = floating(args["grad_out"])
    need(g.shape == x.shape and g.dtype == x.dtype, "incorrect normalization upstream")
    weight = args.get("weight")
    train = args.get("train", True)
    need(type(train) is bool, "normalization training flag must be static")
    requested_x, requested_weight, requested_bias = _mask(args)
    if train:
        if plan.grouped:
            mu, scale = args["mean"], args["rstd"]
        else:
            mu, scale = args["save_mean"], args["save_invstd"]
        mean = plan.statistic(ctx, mu, dtype)
        inv = plan.statistic(ctx, scale, dtype)
    else:
        for stat in (args.get("save_mean"), args.get("save_invstd")):
            need(stat is None or isinstance(stat, EmptyStats) and stat.logical == TORCH[dtype],
                 "unexpected saved statistics during evaluation")
        mean, inv = _evaluation(ctx, plan, args, dtype)
    dy = ctx.wide(g)
    dx = dw = db = None
    if requested_weight or requested_x and train:
        unit = ctx.mul(ctx.sub(plan.signal(ctx, x), mean), inv)
    if requested_x:
        delta = plan.signal(ctx, plan.affine(ctx, dy, weight))
        if train:
            shift = ctx.reduce("mean", delta, plan.axes)
            slope = ctx.reduce("mean", ctx.mul(delta, unit), plan.axes)
            delta = ctx.sub(ctx.sub(delta, shift), ctx.mul(unit, slope))
        dx = _own(ctx, ctx.cast(plan.restore(ctx, ctx.mul(delta, inv)), x.dtype))
    if requested_weight:
        product = ctx.mul(dy, plan.restore(ctx, unit))
        dw = ctx.cast(ctx.reduce("sum", product, plan.channel_axes, keep=False), dtype)
    if requested_bias:
        db = ctx.cast(ctx.reduce("sum", dy, plan.channel_axes, keep=False), dtype)
    return dx, dw, db


def normalize(ctx, call):
    if call.name == "_native_batch_norm_legit":
        call.args("no_stats")
    else:
        call.args()
    args = call.values
    x = floating(args["input"])
    params = [args.get(key) for key in ("weight", "bias", "running_mean", "running_var")]
    dtype = _validate(x, params)
    plan = _Geometry.parse(call, x)
    if call.name.endswith("_backward"):
        # Neither gradient schema carries the bias. Without weights
        # or running state, recover its precision from the saved mean.
        if all(arg is None for arg in params):
            saved = args.get("mean" if plan.grouped else "save_mean")
            if isinstance(saved, Value) and saved.dtype == DType.FP32:
                dtype = DType.FP32
        return _backward(ctx, call, x, plan, dtype)
    return _forward(ctx, call, x, plan, dtype)
