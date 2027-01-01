# SPDX-License-Identifier: Apache-2.0
"""Select RV64F scalar operators without contracting or reassociating FP32 arithmetic."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.maps import Formula, Scalar
from ..regalloc import Block


_OPCODES = {
    "neg": "fsgnjn.s",
    "abs": "fsgnjx.s",
    "square": "fmul.s",
    "sqrt": "fsqrt.s",
    "add": "fadd.s",
    "sub": "fsub.s",
    "mul": "fmul.s",
    "div": "fdiv.s",
}


@dataclass(frozen=True, slots=True)
class Edit:
    """Original local SSA id and the value numbering transformation applied to it."""

    value: int
    rule: str


@dataclass(frozen=True, slots=True)
class Selection:
    block: Block
    opcodes: tuple[str, ...]
    original: tuple[int, ...]
    edits: tuple[Edit, ...]

    def opcode(self, value):
        if type(value) is not int or value not in self.block.operations:
            raise InvalidIR("expected the virtual output of a scalar operation")
        return self.opcodes[value-self.block.arity]

    def describe(self):
        return {
            "operations": [
                {"result": dest, "opcode": self.opcode(dest), "sources": self.block.args(dest),
                 "original": self.original[dest-self.block.arity]}
                for dest in self.block.operations
            ],
            "edits": [asdict(edit) for edit in self.edits],
        }


def _simplify(step, terms):
    """Sign injection is bitwise. Preserve operand order for all numeric operations."""
    arg = step.sources[-1]
    previous = terms.get(arg)
    if previous is None:
        return step, None
    if step.op == "abs" and previous.op == "abs":
        return arg, "idempotent_abs"
    if previous.op != "neg":
        return step, None
    original = previous.sources[0]
    if step.op == "neg":
        return original, "double_negation"
    if step.op == "abs":
        return Scalar("abs", (original,)), "discard_sign"
    if step.op in ("add", "sub"):
        kind = "sub" if step.op == "add" else "add"
        return Scalar(kind, (step.sources[0], original)), "fold_rhs_sign"
    return step, None


def _compact(arity, terms, result):
    # A sign injection may have become unreachable. Number only terms
    # required by the final value so that the register allocator does not
    # introduce dead stores. None of the exact rewrites can remove an input.
    needed = {result}
    for key in reversed(terms):
        if key in needed:
            needed.update(terms[key].sources)
    if not set(range(arity)) <= needed:
        raise InvalidIR("instruction selection discarded a scalar operand")
    numbers = {v: i for i, v in enumerate(sorted(needed))}
    original = tuple(key for key in terms if key in needed)
    operands = tuple(tuple(numbers[i] for i in terms[key].sources) for key in original)
    return Block(arity, operands), tuple(_OPCODES[terms[i].op] for i in original), original


def select(formula, *, peephole=True):
    """Run exact local value numbering and select one instruction per remaining term."""
    if type(formula) is not Formula or type(peephole) is not bool:
        raise InvalidIR("expected a scalar formula and peephole switch")
    values = list(range(formula.arity))
    terms = {}
    common = {}
    edits = []
    for key, entry in enumerate(formula.steps, formula.arity):
        step = Scalar(entry.op, tuple(values[x] for x in entry.sources))
        if peephole:
            step, rule = _simplify(step, terms)
            if rule is not None:
                edits.append(Edit(key, rule))
            if type(step) is int:
                values.append(step)
                continue
            if step in common:
                values.append(common[step])
                edits.append(Edit(key, "reuse_expression"))
                continue
        common[step] = key
        terms[key] = step
        values.append(key)
    block, opcodes, original = _compact(formula.arity, terms, values[-1])
    return Selection(block, opcodes, original, tuple(edits))
