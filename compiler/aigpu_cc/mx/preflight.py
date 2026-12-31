# SPDX-License-Identifier: Apache-2.0
"""Bounded, layout-aware inspection of external TFR streams before submission.

This scans each source plane once even under batch broadcasting. It can
identify all classes of malformed input without issuing instructions or
attempting to materialize the logical output matrix.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..lowp.formats import Format
from ..lowp.windows import Plane, Window, windows
from .planner import Program
from .problem import Operand
from .replay import Sources


@dataclass(frozen=True, slots=True)
class Witness:
    """A defective sample and plane offsets, using the last valid K for line padding.

    The bit index points to the offending field, including the unused high
    nibble for a partially occupied final byte.
    """

    coordinates: tuple[int, ...]
    k: int
    data_byte: int
    bit: int
    scale_byte: int
    raw_byte: int
    scale: int


@dataclass(frozen=True, slots=True)
class Defect:
    reason: str
    count: int
    unit: str
    first: Witness


@dataclass(frozen=True, slots=True)
class Assessment:
    operand: Operand
    value_name: str
    scale_name: str
    defects: tuple[Defect, ...]
    scales: tuple[int, ...]
    magnitudes: tuple[int, ...]
    neutralized_elements: int

    @property
    def valid(self):
        return not self.defects

    @property
    def source_elements(self):
        return self.operand.blocks.lines * self.operand.blocks.length

    @property
    def source_scales(self):
        return self.operand.blocks.lines * self.operand.blocks.groups

    def describe(self):
        return {
            "role": self.operand.role.value,
            "values": self.value_name,
            "scales": self.scale_name,
            "valid": self.valid,
            "source_elements": self.source_elements,
            "source_scales": self.source_scales,
            "neutralized_elements": self.neutralized_elements,
            "defects": [asdict(entry) for entry in self.defects],
            "scale_codes": {str(i): n for i, n in enumerate(self.scales) if n},
            "magnitude_codes": {str(i): n for i, n in enumerate(self.magnitudes) if n},
        }


@dataclass(frozen=True, slots=True)
class Preflight:
    left: Assessment
    right: Assessment

    @property
    def valid(self):
        return self.left.valid and self.right.valid

    def require(self):
        """Reject unsupported inputs with the name and first physical witness."""
        for item in (self.left, self.right):
            if not item.valid:
                fault = item.defects[0]
                where = fault.first
                raise ArithmeticFault(
                    f"{fault.reason} at {item.value_name}{where.coordinates} "
                    f"(byte {where.data_byte}, {item.scale_name} byte {where.scale_byte})"
                )

    def describe(self):
        return {
            "valid_inputs": self.valid,
            "left": self.left.describe(),
            "right": self.right.describe(),
        }


class _Scan:
    def __init__(self, source: Operand, data: Tensor, scales: Tensor):
        self.source = source
        self.blocks = source.blocks
        self.kind = self.blocks.format
        self.data = data
        self.scales = scales
        self.scale_hist = np.zeros(256, dtype=np.int64)
        self.magnitude_hist = np.zeros(self.kind.element.encoding.sign, dtype=np.int64)
        self.neutralized = 0
        self.issues = {}

    def _witness(self, window: Window, row: int, column: int, *, padding: bool):
        coord = window.coordinates(row, column)
        point = self.blocks.locate(coord, values=self.data.type, scales=self.scales.type)
        bit = 8 - self.blocks.padding if padding else point.bit
        return Witness(coord, coord[self.blocks.axis], point.byte, bit, point.scale,
                       self.data.data[point.byte], self.scales.data[point.scale])

    def _record(self, window: Window, reason: str, unit: str, mask: np.ndarray):
        count = int(np.count_nonzero(mask))
        if not count:
            return
        if reason in self.issues:
            earlier = self.issues[reason]
            entry = Defect(reason, earlier.count + count, unit, earlier.first)
        else:
            row, position = divmod(int(mask.argmax()), mask.shape[1])
            if unit == "scale":
                position *= self.kind.group
            if unit == "line":
                position = window.width-1
            witness = self._witness(window, row, position, padding=unit == "line")
            entry = Defect(reason, count, unit, witness)
        self.issues[reason] = entry

    def _values(self, window: Window, data: np.ndarray):
        if self.kind.bits == 8:
            return data
        if window.width & 1:
            self._record(window, "nonzero high nibble", "line", data[:, -1:] > 15)
        values = np.empty((window.rows, window.width), dtype=np.uint8)
        values[:, ::2] = data & 15
        values[:, 1::2] = data[:, :window.width//2] >> 4
        return values

    def _visit(self, window: Window, data: np.ndarray, scales: np.ndarray):
        field = self.kind.element.encoding
        magnitude = self._values(window, data) & (field.sign-1)
        self.magnitude_hist += np.bincount(magnitude.ravel(), minlength=field.sign)
        self.scale_hist += np.bincount(scales.ravel(), minlength=256)
        self._record(window, "reserved scale", "scale", scales > self.kind.scale.highest)
        expanded = scales[:, np.arange(window.width)//self.kind.group]
        if self.kind is Format.NVFP4:
            self._record(window, "unsupported subnormal scale", "scale", (scales > 0) & (scales < 8))
            self.neutralized += int(np.count_nonzero(expanded == 0))
            return
        self._record(window, "reserved element", "element", magnitude > field.largest)
        exponent = (magnitude >> field.fraction).astype(np.uint16)
        overflow = exponent + expanded > 254 + field.bias
        overflow &= (expanded <= self.kind.scale.highest) & (magnitude <= field.largest)
        self._record(window, "scaled element exceeds FP32", "element", overflow)

    def run(self, value_name: str, scale_name: str):
        data = Plane(self.blocks, tensor=self.data)
        scales = Plane(self.blocks, scales=True, tensor=self.scales)
        for window in windows(self.blocks):
            self._visit(window, data.read(window), scales.read(window))
        report = Assessment(
            self.source, value_name, scale_name, tuple(self.issues.values()),
            tuple(map(int, self.scale_hist)), tuple(map(int, self.magnitude_hist)), self.neutralized,
        )
        if sum(report.scales) != report.source_scales or sum(report.magnitudes) != report.source_elements:
            raise InvalidIR("incomplete MX source inspection")
        return report


def preflight(program: Program, operands: Mapping[str, Tensor]) -> Preflight:
    """Inspect all source bytes with bounded scratch, without predicting result overflow."""
    if not isinstance(operands, Mapping):
        raise InvalidIR("expected an MX operand mapping")
    snapshot = dict(operands)
    Sources(program, snapshot)
    names = program.product.operation.inputs

    def scan(side: Operand):
        value, scale = names[side.port:side.port+2]
        return _Scan(side, snapshot[value], snapshot[scale]).run(value, scale)

    return Preflight(scan(program.product.left), scan(program.product.right))
