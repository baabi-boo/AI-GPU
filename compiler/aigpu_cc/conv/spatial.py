# SPDX-License-Identifier: Apache-2.0
"""Exact spatial coverage for grouped convolution, including stride and dilation holes."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import MAX_DIM, integer


def _ceil(a, b):
    return -(-a // b)


def _divide_sum(count, slope, intercept, denominator):
    """Sum floor((slope*i + intercept) / denominator) by exchanging the axes."""
    total = 0
    while count:
        quotient, slope = divmod(slope, denominator)
        total += count*(count-1)//2 * quotient
        quotient, intercept = divmod(intercept, denominator)
        total += count * quotient
        count, intercept = divmod(slope*count+intercept, denominator)
        slope, denominator = denominator, slope
    return total


@dataclass(frozen=True, slots=True)
class Axis:
    """An axis in the relation input = output*stride + tap*dilation - before."""

    length: int
    taps: int
    stride: int = 1
    dilation: int = 1
    before: int = 0
    after: int = 0

    def __post_init__(self):
        for name in ("length", "taps", "stride", "dilation"):
            integer(getattr(self, name), name, 1, MAX_DIM)
        integer(self.before, "low padding", 0, MAX_DIM)
        integer(self.after, "high padding", 0, MAX_DIM)
        if self.available < 0:
            raise InvalidIR("window exceeds the padded extent")
        integer(self.outputs, "convolution output size", 1, MAX_DIM)

    @property
    def footprint(self):
        return 1+(self.taps-1)*self.dilation

    @property
    def available(self):
        return self.length+self.before+self.after-self.footprint

    @property
    def outputs(self):
        return 1+self.available//self.stride

    @property
    def remainder(self):
        return self.available % self.stride

    def _prefix(self, bound, outputs, taps):
        """Count (output,tap) pairs whose source lies strictly below bound."""
        top = bound+self.before-1
        if top < 0 or not outputs or not taps:
            return 0
        # The first outputs lie entirely below the bound. For the
        # partial windows, reverse their order to make the slope positive.
        stop = min(outputs, top//self.stride+1)
        full = min(stop, max(0, (top-(taps-1)*self.dilation)//self.stride+1))
        base = top-(stop-1)*self.stride
        return full*taps + stop-full + _divide_sum(stop-full, self.stride, base, self.dilation)

    def count(self, *, outputs=None, taps=None, pixels=None):
        """Count real intersections of three half-open ranges without enumerating patches."""
        def bounds(pair, name, extent):
            if pair is None:
                return 0, extent
            if type(pair) is not tuple or len(pair) != 2:
                raise InvalidIR(f"expected a {name} interval")
            lo = integer(pair[0], f"first {name}", 0, extent)
            return lo, integer(pair[1], f"{name} stop", lo, extent)

        i, j = bounds(outputs, "output", self.outputs)
        k, l = bounds(taps, "tap", self.taps)
        p, q = bounds(pixels, "input", self.length)

        def volume(end):
            return (self._prefix(end, j, l)-self._prefix(end, i, l)
                    - self._prefix(end, j, k)+self._prefix(end, i, k))

        return volume(q)-volume(p)

    @property
    def valid(self):
        return self.count()

    def input(self, output, tap):
        start = integer(output, "output position", 0, self.outputs-1)*self.stride-self.before
        index = start + integer(tap, "filter position", 0, self.taps-1)*self.dilation
        return index if 0 <= index < self.length else None

    def output(self, pixel, tap):
        end = integer(pixel, "input position", 0, self.length-1)+self.before
        position, remainder = divmod(
            end-integer(tap, "filter position", 0, self.taps-1)*self.dilation, self.stride,
        )
        return position if not remainder and 0 <= position < self.outputs else None

    def window(self, output):
        """Return the valid tap interval for one output."""
        start = integer(output, "output position", 0, self.outputs-1)*self.stride-self.before
        lower = min(self.taps, max(0, _ceil(-start, self.dilation)))
        upper = min(self.taps, max(0, _ceil(self.length-start, self.dilation)))
        return range(lower, upper)

    def positions(self, tap):
        """Return the output interval that samples real pixels at this tap."""
        shift = self.before-integer(tap, "filter position", 0, self.taps-1)*self.dilation
        lower = min(self.outputs, max(0, _ceil(shift, self.stride)))
        upper = min(self.outputs, max(0, _ceil(shift+self.length, self.stride)))
        return range(lower, upper)

    def pairs(self, tap):
        """Corresponding strided pixel and unit-stride output intervals for host slicing."""
        outputs = self.positions(tap)
        if not outputs:
            return range(0), outputs
        first = self.input(outputs.start, tap)
        return range(first, first+self.stride*len(outputs), self.stride), outputs

    def describe(self):
        return {**asdict(self), "outputs": self.outputs, "output_padding": self.remainder,
                "valid_pairs": self.valid, "padding_pairs": self.outputs*self.taps-self.valid}


def transpose_length(length, taps, *, stride=1, dilation=1, before=0, after=0, output_padding=0):
    """Infer the unique adjoint extent for a selected stride remainder."""
    integer(length, "transposed input length", 1, MAX_DIM)
    integer(taps, "filter length", 1, MAX_DIM)
    integer(stride, "stride", 1, MAX_DIM)
    integer(dilation, "dilation", 1, MAX_DIM)
    integer(before, "low padding", 0, MAX_DIM)
    integer(after, "high padding", 0, MAX_DIM)
    integer(output_padding, "output padding", 0, stride-1)
    size = (length-1)*stride + (taps-1)*dilation + 1 - before-after + output_padding
    axis = Axis(size, taps, stride, dilation, before, after)
    if axis.outputs != length or axis.remainder != output_padding:
        raise InvalidIR("inconsistent transposed convolution extent")
    return size
