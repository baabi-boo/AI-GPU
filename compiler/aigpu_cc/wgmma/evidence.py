# SPDX-License-Identifier: Apache-2.0
"""Physical register comparisons and operand attribution for individual WGMMA issues."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re

from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import integer
from ..rv64x import Role
from ..tile.shared import LOCAL_LIMIT
from .boundary import Boundary, LocalImage, Selection, Update, register_bytes
from .instruction import Instruction
from .warp import Registers


FORMAT = "aigpu.wgmma-issue.v1"
MAX_DOCUMENT = 64 << 10


def _record(issue: Boundary):
    """FPR and memory arrays are byte strings in increasing address order."""
    if type(issue) is not Boundary:
        raise InvalidIR("expected physical WGMMA operands")
    return {
        "format": FORMAT,
        "instruction": issue.instruction.word,
        "x10": issue.a.word if issue.a else None,
        "x11": issue.b.word,
        "local_offset": issue.local.base,
        "local": issue.local.data.hex(),
        "accumulators": register_bytes(issue.prior).hex(),
        "f24": register_bytes(issue.registers).hex() if issue.registers else None,
    }


def encode(issue: Boundary):
    return encode_json(_record(issue))


def digest(issue: Boundary):
    return hashlib.sha256(encode(issue)).hexdigest()


def _bytes(field: str, text: str, count: int | None):
    if (type(text) is not str or not 0 < len(text) <= 2*LOCAL_LIMIT
            or len(text) % 8 or (count is not None and len(text) != 2*count)
            or not re.fullmatch("[0-9a-fA-F]+", text)):
        raise InvalidIR(f"{field}: expected complete 32-bit words as hexadecimal bytes")
    return bytes.fromhex(text)


def decode(data: bytes | str, *, expected_sha256: str | None = None) -> Boundary:
    record = decode_json(data, limit=MAX_DOCUMENT)
    keys = {"format", "instruction", "x10", "x11", "local_offset", "local", "accumulators", "f24"}
    if type(record) is not dict or set(record) != keys or record["format"] != FORMAT:
        raise InvalidIR("invalid WGMMA operand document")
    instruction = Instruction.decode(record["instruction"])
    acc = _bytes("accumulators", record["accumulators"], 32*instruction.accumulators)
    local = LocalImage(record["local_offset"], _bytes("local", record["local"], None))
    f24 = record["f24"]
    if f24 is not None:
        f24 = _bytes("f24", f24, 128)
    issue = Boundary.from_dumps(instruction.word, record["x11"], local, acc, x10=record["x10"], f24=f24)
    if expected_sha256 is not None and digest(issue) != expected_sha256:
        raise InvalidIR("WGMMA input digest differs from expected value")
    return issue


@dataclass(frozen=True, slots=True, order=True)
class Destination:
    register: int
    lane: int

    def __post_init__(self):
        integer(self.register, "destination FPR", 0, 31)
        integer(self.lane, "destination lane", 0, 7)

    def describe(self, instruction: Instruction):
        row, column = instruction.result_position(self.lane, self.register)
        return {"register": self.register, "lane": self.lane, "row": row, "column": column}


@dataclass(frozen=True, slots=True)
class Difference:
    destination: Destination
    expected: int
    actual: int

    def describe(self, instruction: Instruction):
        return {
            **self.destination.describe(instruction),
            "expected": f"0x{self.expected:08x}",
            "actual": f"0x{self.actual:08x}",
            "xor": f"0x{self.expected ^ self.actual:08x}",
        }


def _differences(instruction: Instruction, expected: Registers, actual: Registers):
    for values in (expected, actual):
        if type(values) is not Registers or values.first != 0 or len(values.values) != instruction.accumulators:
            raise InvalidIR("expected a complete WGMMA accumulator bank")
    for index in range(instruction.accumulators):
        for lane in range(8):
            want, got = expected.word(lane, index), actual.word(lane, index)
            if want != got:
                yield Difference(Destination(index, lane), want, got)


@dataclass(frozen=True, slots=True)
class Verification:
    """A byte comparison with the expected two-step trace for each mismatch."""

    source: Boundary
    expected: Registers
    errors: tuple[Difference, ...]

    @property
    def exact(self):
        return not self.errors

    def explain(self, error: Difference):
        if type(error) is not Difference or error not in self.errors:
            raise InvalidIR("expected a mismatch from this comparison")
        dest = error.destination
        halves = self.source.trace(dest.lane, dest.register)
        return {
            **error.describe(self.source.instruction),
            "expected_updates": [update.describe() for update in halves],
        }

    def describe(self, *, limit: int = 4):
        integer(limit, "WGMMA mismatch limit", 0, 256)
        return {
            "expected_bank_sha256": hashlib.sha256(register_bytes(self.expected)).hexdigest(),
            "checked": self.source.instruction.accumulators*8,
            "exact": self.exact,
            "different_words": len(self.errors),
            "affected_lanes": sorted({err.destination.lane for err in self.errors}),
            "affected_fprs": sorted({err.destination.register for err in self.errors}),
            "mismatches": [self.explain(err) for err in self.errors[:limit]],
        }


def verify(issue: Boundary, observed: Registers):
    """Compare external result words before any global write, activation or bias."""
    if type(issue) is not Boundary:
        raise InvalidIR("expected a WGMMA instruction boundary")
    expected = issue.execute()
    errors = tuple(_differences(issue.instruction, expected, observed))
    return Verification(issue, expected, errors)


@dataclass(frozen=True, slots=True)
class InputChange:
    expected: Selection
    actual: Selection

    def describe(self):
        return {
            "expected": self.expected.describe(),
            "actual": self.actual.describe(),
            "xor": f"0x{self.expected.data ^ self.actual.data:08x}",
        }

    def consumers(self, instruction: Instruction):
        """Each A source participates in one row and each B source in one column."""
        word = self.expected
        rows = [word.line] if word.role is Role.A else range(8)
        columns = [word.line] if word.role is Role.B else range(instruction.accumulators)
        for row in rows:
            for col in columns:
                lane, register = instruction.result_register(row, col)
                yield Destination(register, lane)


def _pair(left: Update, right: Update):
    a, b = left.reduction, right.reduction
    return {
        "k_half": left.op.half,
        "changed_left": [i for i in range(2) if a.left[i] != b.left[i]],
        "changed_right": [i for i in range(2) if a.right[i] != b.right[i]],
        "changed_accumulator": a.accumulator != b.accumulator,
        "changed_result": a.word != b.word,
        "expected": left.describe(),
        "actual": right.describe(),
    }


@dataclass(frozen=True, slots=True)
class Differential:
    """Compare two complete physical issues, irrespective of sourcing and relocation.

    An input word can change without changing any output, for example
    through multiplication by zero or integer cancellation. The upper
    bound on affected lanes comes only from register contributors.
    """

    expected: Boundary
    actual: Boundary
    inputs: tuple[InputChange, ...]
    relocated: int
    accumulators: tuple[Difference, ...]
    reachable: tuple[Destination, ...]
    differences: tuple[Difference, ...]

    @property
    def equal_operands(self):
        return not self.inputs and not self.accumulators

    @property
    def equal_results(self):
        return not self.differences

    def explain(self, dest: Destination):
        if type(dest) is not Destination:
            raise InvalidIR("expected a WGMMA destination")
        first = self.expected.trace(dest.lane, dest.register)
        second = self.actual.trace(dest.lane, dest.register)
        return {
            **dest.describe(self.expected.instruction),
            "possible_change": dest in self.reachable,
            "deltas": [_pair(a, b) for a, b in zip(first, second, strict=True)],
        }

    def describe(self, *, limit: int = 4):
        integer(limit, "WGMMA difference limit", 0, 256)
        insn = self.expected.instruction
        return {
            "expected_sha256": digest(self.expected),
            "actual_sha256": digest(self.actual),
            "equal_operands": self.equal_operands,
            "equal_results": self.equal_results,
            "input_words_relocated": self.relocated,
            "input_words_changed": len(self.inputs),
            "accumulator_words_changed": len(self.accumulators),
            "maximum_affected_words": len(self.reachable),
            "output_words_changed": len(self.differences),
            "first_inputs": [i.describe() for i in self.inputs[:limit]],
            "first_accumulators": [a.describe(insn) for a in self.accumulators[:limit]],
            "first_outputs": [d.describe(insn) for d in self.differences[:limit]],
        }


def compare(expected: Boundary, actual: Boundary):
    """Compare logically aligned inputs and the results they can affect."""
    if type(expected) is not Boundary or type(actual) is not Boundary:
        raise InvalidIR("expected two WGMMA instruction boundaries")
    instruction = expected.instruction
    if (instruction.kind != actual.instruction.kind
            or instruction.accumulators != actual.instruction.accumulators):
        raise InvalidIR("WGMMA issue types and result dimensions must agree")
    inputs = []
    moved = 0
    accumulators = tuple(_differences(instruction, expected.prior, actual.prior))
    reachable = {diff.destination for diff in accumulators}
    for a, b in zip(expected.selections(), actual.selections(), strict=True):
        if a.origin != b.origin:
            moved += 1
        if a.data != b.data:
            change = InputChange(a, b)
            inputs.append(change)
            reachable.update(change.consumers(instruction))
    differences = tuple(_differences(instruction, expected.execute(), actual.execute()))
    if any(diff.destination not in reachable for diff in differences):
        raise InvalidIR("result difference outside changed WGMMA register dependencies")
    return Differential(expected, actual, tuple(inputs), moved, accumulators, tuple(sorted(reachable)), differences)
