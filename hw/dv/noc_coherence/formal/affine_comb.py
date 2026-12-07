# SPDX-License-Identifier: Apache-2.0
"""Translate flattened combinational Yosys gates to SMT with canonical XOR parity.

Each signal is the parity of a set of atoms. AND introduces a defined atom;
A ? B : C is C xor (A and (B xor C)). Unsupported or sequential logic fails
closed. No input is approximated or dropped to simplify a CRC proof.
"""
from __future__ import annotations

from functools import cache
import json
from pathlib import Path
import sys

ZERO = frozenset()
ONE = frozenset({-1})
GATES = {
    "$_NOT_": ("A",), "$_BUF_": ("A",),
    "$_AND_": ("A", "B"), "$_OR_": ("A", "B"),
    "$_XOR_": ("A", "B"), "$_XNOR_": ("A", "B"),
    "$_MUX_": ("A", "B", "S"),
}
PROPERTY_CELLS = {"$assert", "$assume", "$cover"}


def normal_form(source: Path) -> tuple[str, dict[str, int]]:
    modules = json.loads(source.read_text())["modules"]
    if len(modules) != 1:
        raise ValueError("Expected a flattened module")
    m = next(iter(modules.values()))
    primary = {b for p in m["ports"].values() if p["direction"] == "input" for b in p["bits"]}
    drivers = {}
    props = {k: [] for k in PROPERTY_CELLS}
    nodes = {}
    declarations = ["(set-logic QF_UF)"]

    def single(c, p):
        [b] = c["connections"][p]
        return b

    for c in m["cells"].values():
        kind = c["type"]
        if kind in PROPERTY_CELLS:
            props[kind].append((single(c, "EN"), single(c, "A")))
        else:
            if kind not in GATES:
                raise ValueError(f"Unexpected cell: {kind}")
            y = single(c, "Y")
            if y in drivers or y in primary or not isinstance(y, int):
                raise ValueError(f"Unexpected second or constant driver for {y}")
            drivers[y] = (kind, tuple(single(c, p) for p in GATES[kind]))

    def expr(bits):
        parts = ["true" if i == -1 else f"n{i}" for i in sorted(bits)]
        if not parts:
            return "false"
        return parts[0] if len(parts) == 1 else f'(xor {" ".join(parts)})'

    def atom(key, rhs=None):
        if key not in nodes:
            index = nodes[key] = len(nodes)
            declarations.append(f"(declare-const n{index} Bool)" if rhs is None
                                else f"(define-fun n{index} () Bool {rhs})")
        return frozenset({nodes[key]})

    def and_(a, b):
        if not a or not b or (a ^ b) == ONE:
            return ZERO
        if a == ONE or a == b:
            return b
        if b == ONE:
            return a
        key = ("and", *sorted((tuple(sorted(a)), tuple(sorted(b)))))
        return atom(key, f"(and {expr(a)} {expr(b)})")

    @cache
    def trace(b):
        if b == "0":
            return ZERO
        if b == "1":
            return ONE
        if b in primary:
            return atom(("primary", b))
        if b not in drivers:
            raise ValueError(f"Unsupported undriven, unknown or sequential bit: {b}")
        kind, inputs = drivers[b]
        v = [trace(i) for i in inputs]
        if kind == "$_BUF_":
            return v[0]
        if kind == "$_NOT_":
            return v[0] ^ ONE
        if kind in ("$_XOR_", "$_XNOR_"):
            return v[0] ^ v[1] ^ (ONE if kind == "$_XNOR_" else ZERO)
        if kind == "$_AND_":
            return and_(v[0], v[1])
        if kind == "$_OR_":
            return and_(v[0] ^ ONE, v[1] ^ ONE) ^ ONE
        if kind == "$_MUX_":
            return v[0] ^ and_(v[2], v[0] ^ v[1])
        raise AssertionError(kind)

    pred = {k: [(expr(trace(en)), expr(trace(a))) for en, a in pairs]
            for k, pairs in props.items()}
    if not all(pred.values()):
        raise ValueError(f"Missing formal checks: {dict((k,len(v)) for k,v in pred.items())}")
    commands = [*(f"(assert (=> {en} {a}))" for en, a in pred["$assume"]),
                '(echo "assumptions")', "(check-sat)", "(push)"]
    failures = " ".join(f"(and {en} (not {a}))" for en, a in pred["$assert"])
    commands.extend([f"(assert (or {failures}))", '(echo "assertions")', "(check-sat)", "(pop)"])
    for i, (en, a) in enumerate(pred["$cover"]):
        commands.extend(["(push)", f"(assert (and {en} {a}))", f'(echo "cover_{i}")', "(check-sat)", "(pop)"])
    return "\n".join(declarations + commands) + "\n", {k: len(v) for k, v in pred.items()}


if __name__ == "__main__":
    sys.setrecursionlimit(50000)
    print(normal_form(Path(sys.argv[1]))[0], end="")
