# SPDX-License-Identifier: Apache-2.0
"""Small offline vector plots for hardware-counter and file-model captures."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from math import ceil, floor, isfinite, log2

from .profile import Capture
from .records import check, real


@dataclass(frozen=True)
class Axis:
    lower: int
    upper: int
    start: float
    end: float

    @classmethod
    def covering(cls, values, start: float, end: float) -> Axis:
        points = [log2(x) for x in values]
        lo = floor(min(points)) - 1
        hi = ceil(max(points)) + 1
        return cls(lo, hi, start, end)

    def point(self, power: float) -> float:
        return self.start + (self.end - self.start) * (power - self.lower) / (self.upper - self.lower)

    def project(self, value: float) -> float:
        return self.point(log2(value))

    def ticks(self, limit: int):
        step = max(1, ceil((self.upper - self.lower) / limit))
        first = -((-self.lower) // step) * step
        for power in range(first, self.upper + 1, step):
            if -5 <= power <= 14:
                label = f"{2.0**power:g}"
            else:
                label = f"2^{power}"
            yield self.point(power), label


def _line(x1, y1, x2, y2, style="grid"):
    return (f'<line class="{style}" x1="{x1:.2f}" y1="{y1:.2f}" '
            f'x2="{x2:.2f}" y2="{y2:.2f}"/>')


def _label(x, y, text, anchor="middle", style="tick"):
    return (f'<text class="{style}" x="{x:.2f}" y="{y:.2f}" '
            f'text-anchor="{anchor}">{escape(text)}</text>')


def _chart(title: str, description: str, children: list[str], height: int) -> str:
    return f"""
    <section class="section plot">
      <h2>{escape(title)}</h2>
      <p>{escape(description)}</p>
      <div class="scroll">
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 {height}" role="img"
             aria-label="{escape(title + '. ' + description)}">
          <title>{escape(title)}</title>
          <desc>{escape(description)}</desc>
          {''.join(children)}
        </svg>
      </div>
    </section>"""


def roofline(capture: Capture) -> str:
    """Use logarithms throughout so the drawing never divides by a tiny axis range."""
    index = capture.index()
    if capture.kind != "pmu" or "roofline.ceiling" not in index:
        return ""
    required = ("intensity", "throughput", "roofline.compute_ceiling", "roofline.crossover")
    check(all(k in index for k in required), "incomplete roofline data")
    intensity, throughput, peak, knee = (index[k].value for k in required)
    check(all(real(x, "roofline") > 0 for x in (intensity, throughput, peak, knee)),
          "roofline axes must be positive")
    x = Axis.covering((intensity, knee), 105, 882)
    slope = log2(peak) - log2(knee)
    y_lo = floor(min(log2(throughput), x.lower + slope)) - 1
    y_hi = ceil(max(log2(throughput), log2(peak))) + 1
    y = Axis(y_lo, y_hi, 328, 38)
    output = []
    for x0, label in x.ticks(8):
        output.append(_line(x0, y.start, x0, y.end))
        output.append(_label(x0, y.start + 23, label))
    for y0, label in y.ticks(6):
        output.append(_line(x.start, y0, x.end, y0))
        output.append(_label(x.start - 15, y0 + 5, label, "end"))
    output.append(_label(0.5 * (x.start + x.end), 389, "Arithmetic intensity (operations / byte)"))
    output.append('<text class="tick" transform="translate(21 182) rotate(-90)" '
                  'text-anchor="middle">Operations / cycle</text>')
    output.append(_line(x.start, y.start, x.start, y.end, "axis"))
    output.append(_line(x.start, y.start, x.end, y.start, "axis"))
    peak_y, knee_x = y.project(peak), x.project(knee)
    output.append(_line(x.start, y.point(x.lower + slope), knee_x, peak_y, "bandwidth"))
    output.append(_line(knee_x, peak_y, x.end, peak_y, "compute"))
    pt_x, pt_y = x.project(intensity), y.project(throughput)
    nearest = y.point(min(log2(peak), log2(intensity) + slope))
    output.append(_line(pt_x, pt_y, pt_x, nearest, "gap"))
    output.append(f'<circle class="point" cx="{pt_x:.2f}" cy="{pt_y:.2f}" r="7"/>')
    for offset, name, shade in ((105, "Memory limit", "bandwidth"), (325, "Compute limit", "compute")):
        output.append(_line(offset, 15, offset + 34, 15, shade))
        output.append(_label(offset + 44, 20, name, "start"))
    output.append('<circle class="point" cx="570" cy="15" r="6"/>')
    output.append(_label(585, 20, "Workload", "start"))
    detail = (f"{throughput:.5g} operations per cycle at {intensity:.5g} operations per estimated byte. "
              f"The two supplied ceilings meet at {knee:.5g} operations per byte. Both axes are logarithmic.")
    return _chart("Roofline", detail, output, 405)


def balance(capture: Capture) -> str:
    if capture.kind != "pmu" or not capture.attributes.get("detail"):
        return ""
    count = capture.attributes.get("cores")
    if type(count) is not int or not 2 <= count <= 64:
        return ""
    index = capture.index()
    names = ("cycles", "instructions")
    if any(f"core{i}.{name}" not in index for name in names for i in range(count)):
        return ""
    values = [[index[f"core{i}.{name}"].value for i in range(count)] for name in names]
    check(all(isfinite(n) and n >= 0 for row in values for n in row), "invalid core counters")
    maxima = [max(row) for row in values]
    output = []
    for col, label in enumerate(("Active cycles", "Instructions")):
        left = 110 + col * 410
        output.append(_label(left, 23, label, "start"))
        for i in range(count):
            y = 44 + 26 * i
            value = values[col][i]
            if not col:
                output.append(_label(left - 18, y + 5, f"Core {i}", "end"))
            span = 232 * (value / maxima[col] if maxima[col] else 0)
            output.append(_line(left, y, left + 232, y, "track"))
            if span:
                style = "activity" if col == 0 else "retired"
                output.append(_line(left, y, left + span, y, style))
            output.append(_label(left + 246, y + 5, f"{value:,}", "start"))
    return _chart("Core balance", "Bar lengths are relative to the largest value in each column.",
                  output, 57 + 26 * count)


def compression(capture: Capture) -> str:
    if capture.kind != "dxa-stream":
        return ""
    index = capture.index()
    categories = (("literal_bits", "Literal data", "literal"), ("copy_bits", "Backreferences", "reference"),
                  ("framing_bits", "Framing", "framing"))
    slots = ("first", "second")
    amounts = []
    for slot in slots:
        keys = [f"{slot}.{name}" for name, _, _ in categories]
        if not all(key in index for key in keys):
            return ""
        values = [index[key].value for key in keys]
        check(all(type(n) is int and 0 <= n <= 161 * 8 for n in values), "invalid compression ledger")
        amounts.append(values)
    peak = max(map(sum, amounts))
    check(peak > 0, "no compressed bits")
    output = []
    for i, (_, label, shade) in enumerate(categories):
        x = 105 + 233 * i
        output.append(_line(x, 18, x + 31, 18, shade))
        output.append(_label(x + 42, 23, label, "start"))
    for i, values in enumerate(amounts):
        y = 62 + i * 43
        output.append(_label(86, y + 5, slots[i].capitalize(), "end"))
        begin = 105
        for (_, label, shade), bits in zip(categories, values, strict=True):
            end = begin + 650 * bits / peak
            if bits:
                output.append(f'<g><title>{label} · {bits:,} bits</title>{_line(begin, y, end, y, shade)}</g>')
            begin = end
        output.append(_label(begin + 16, y + 5, f"{sum(values):,} bits", "start"))
    return _chart("Compressed inputs", "Two members on a common bit scale, including gzip headers and trailers.",
                  output, 136)
