# SPDX-License-Identifier: Apache-2.0
"""Map SPMD program groups to independent convolution channels."""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_cc import conv
from aigpu_cc.ir.types import shape_tuple

from .contracts import dtype, positive, require
from .emitter import Emitter, Value


def _dimensions(values, size, name):
    require(type(values) is tuple and len(values) == size, f"{name} must have {size} dimensions")
    return shape_tuple(values)


def _controls(stride, padding, dilation):
    result = {}
    for name, values, size in (("stride", stride, 2), ("padding", padding, 4), ("dilation", dilation, 2)):
        require(type(values) is tuple and len(values) == size, f"expected a {size}-tuple for {name}")
        low = 0 if name == "padding" else 1
        require(all(type(x) is int and x >= low for x in values),
                f"{name} must contain compile-time integers >= {low}")
        result[name] = values
    return result


@dataclass(frozen=True, slots=True)
class _Image:
    """Batch remains the outer dimension. Each program contributes its own channel groups."""

    programs: int
    batch: int
    batched: bool

    @classmethod
    def parse(cls, emitter: Emitter, source: Value):
        require(source.ndim in (3, 4), "expected CHW or NCHW image blocks")
        many = source.ndim == 4
        return cls(emitter.programs, source.shape[0] if many else 1, many)

    def combined(self, shape):
        shape = _dimensions(shape, 4 if self.batched else 3, "image shape")
        if self.batched:
            require(shape[0] == self.batch, "image batch size mismatch")
        channels, height, width = shape[-3:]
        return self.batch, self.programs*channels, height, width

    def image(self, e: Emitter, x: Value):
        shape = self.combined(x.shape)
        name = x.name
        if self.programs > 1 and self.batch > 1:
            name = e.operation("transpose", name, axes=(1, 0, 2, 3, 4))
        return e.reshape(name, shape)

    def weights(self, shape):
        out, channels, rows, cols = _dimensions(shape, 4, "filter shape")
        return self.programs*out, channels, rows, cols

    def kernel(self, e: Emitter, w: Value):
        return e.reshape(w.name, self.weights(w.shape))

    def unpack(self, e: Emitter, name, out_dtype):
        batch, total, height, width = e.type(name).shape
        channels, rest = divmod(total, self.programs)
        require(not rest and batch == self.batch, "grouped image shape mismatch")
        if self.batch > 1 and self.programs > 1:
            name = e.reshape(name, (batch, self.programs, channels, height, width))
            name = e.operation("transpose", name, axes=(1, 0, 2, 3, 4))
        shape = ((batch,) if self.batched else ())+(channels, height, width)
        return _cast(e, e.reshape(name, (self.programs, *shape)), out_dtype)


def _cast(emitter, output, out_dtype):
    result = emitter.value(output)
    if out_dtype is None:
        return result
    requested = dtype(out_dtype, "convolution result")
    require(result.dtype is requested or result.dtype.floating and requested.floating,
            "convolution result requires an accumulator dtype or explicit floating narrowing")
    return emitter.cast(result, requested)


class Convolution:
    def __init__(self, emitter: Emitter):
        self.emit = emitter

    def _groups(self, groups, image, filters):
        groups = positive(groups, "groups")
        # Check per-program channels before combining them. In particular,
        # avoid accepting a filter sharing across two SPMD programs.
        require(not image.shape[-3] % groups and not filters[0] % groups,
                "groups must divide per-program input and output channels")
        require(image.shape[-3] == groups*filters[1], "incorrect channels per convolution group")
        return groups*self.emit.programs

    def conv2d(self, image, weights, bias=None, *, stride=(1, 1), padding=(0, 0, 0, 0),
               dilation=(1, 1), groups=1, activation="none", out_dtype=None):
        e = self.emit
        x, w = e.as_value(image), e.as_value(weights)
        mapping = _Image.parse(e, x)
        inputs = [mapping.image(e, x), mapping.kernel(e, w)]
        if bias is not None:
            offset = e.as_value(bias)
            require(offset.shape == (w.shape[0],), "expected one bias per filter")
            inputs.append(e.reshape(offset.name, (e.programs*w.shape[0],)))
        result = e.operation("conv2d", *inputs, groups=self._groups(groups, x, w.shape),
                             activation=activation, **_controls(stride, padding, dilation))
        return mapping.unpack(e, result, out_dtype)

    def conv2d_dx(self, gradient, weights, input_shape, *, stride=(1, 1), padding=(0, 0, 0, 0),
                  dilation=(1, 1), groups=1, out_dtype=None):
        e = self.emit
        dy, w = e.as_value(gradient), e.as_value(weights)
        mapping = _Image.parse(e, dy)
        target = mapping.combined(input_shape)
        filters = mapping.kernel(e, w)
        groups = positive(groups, "groups")
        require(w.shape[0] == dy.shape[-3] and not w.shape[0] % groups,
                "filter count must equal gradient channels and be divisible by groups")
        require(groups*w.shape[1] == input_shape[-3], "input shape disagrees with filter channels")
        result = e.operation("conv2d_dx", mapping.image(e, dy), filters, input_shape=target,
                             groups=e.programs*groups, **_controls(stride, padding, dilation))
        return mapping.unpack(e, result, out_dtype)

    def conv2d_dw(self, image, gradient, filter_shape, *, stride=(1, 1), padding=(0, 0, 0, 0),
                  dilation=(1, 1), groups=1, out_dtype=None):
        e = self.emit
        x, dy = e.as_value(image), e.as_value(gradient)
        mapping = _Image.parse(e, x)
        target = mapping.weights(filter_shape)
        source = mapping.image(e, x)
        derivative = mapping.image(e, dy)
        require(dy.shape[-3] == filter_shape[0], "filter count must equal gradient channels")
        result = e.operation("conv2d_dw", source, derivative, filter_shape=target,
                             groups=self._groups(groups, x, filter_shape),
                             **_controls(stride, padding, dilation))
        return _cast(e, e.reshape(result, (e.programs, *filter_shape)), out_dtype)

    def conv_transpose2d(self, image, weights, *, stride=(1, 1), padding=(0, 0, 0, 0),
                         dilation=(1, 1), output_padding=(0, 0), groups=1, out_dtype=None):
        """Per-program linear transpose with IOHW weights and a specified output remainder."""
        x, w = self.emit.as_value(image), self.emit.as_value(weights)
        require(x.ndim in (3, 4) and w.ndim == 4, "expected image and IOHW tensor")
        controls = _controls(stride, padding, dilation)
        require(type(output_padding) is tuple and len(output_padding) == 2,
                "output_padding must be a pair")
        groups = positive(groups, "groups")
        size = tuple(conv.transpose_length(x.shape[-2+i], w.shape[-2+i], stride=stride[i],
                                           dilation=dilation[i], before=padding[i], after=padding[i+2],
                                           output_padding=output_padding[i]) for i in range(2))
        target = x.shape[:-3]+(groups*w.shape[1], *size)
        return self.conv2d_dx(x, w, target, out_dtype=out_dtype, groups=groups, **controls)
