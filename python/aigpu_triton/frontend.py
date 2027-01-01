# SPDX-License-Identifier: Apache-2.0
"""Restricted AST specialization to checked SSA. No Python eval, exec or body callbacks."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from aigpu_cc import DType, Graph, InvalidIR

from . import language
from .access import Effect
from .calls import CallTree, Recorder
from .contracts import Budget, Diagnostic, LanguageError, ResourceError, Usage, flag, require
from .emitter import Emitter
from .networks import NETWORKS, Networks
from .pointer import Pointer
from .primitives import POINTWISE, Primitives, read_attribute
from .signature import Kind, Signature, literal
from .source import Source


_OPERATORS = {
    ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div", ast.FloorDiv: "floor_div",
    ast.Mod: "mod", ast.Pow: "pow", ast.BitAnd: "and", ast.BitOr: "or", ast.BitXor: "xor",
    ast.LShift: "left_shift", ast.RShift: "right_shift",
    ast.Eq: "eq", ast.NotEq: "ne", ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge",
    ast.Is: "is", ast.IsNot: "is_not",
}
_UNARY = {ast.USub: "neg", ast.UAdd: "pos", ast.Invert: "invert", ast.Not: "not"}
_FAILURES = (InvalidIR, ArithmeticError, TypeError, ValueError, IndexError)


@dataclass(frozen=True, slots=True)
class Lowered:
    graph: Graph
    outputs: tuple[tuple[str, str], ...]
    effects: tuple[Effect, ...]
    usage: Usage
    calls: CallTree | None = None


class Frontend:
    def __init__(self, source: Source, signature: Signature, budget: Budget):
        self.source = source
        self.signature = signature
        self.budget = budget
        self.emit = Emitter(source.name, signature, budget)
        self.library = Primitives(self.emit)
        self.recorder = Recorder(source, budget) if source.links else None
        self._functions = {}
        self._links = dict(source.links)
        self._returned = None
        self._combining = False
        self.bindings = {}
        self.stack: list[tuple[str, int]] = []
        self._sites = {}
        for arg in signature.arguments:
            if arg.kind is Kind.CONSTANT:
                value = arg.constant
            elif arg.kind is Kind.SCALAR:
                value = self.emit.scalar(arg.name)
            else:
                value = Pointer(arg.name, arg.spec, self.library.idx.cast(0))
            self._write(arg.name, value)

    def _site(self, node):
        if node not in self._sites:
            self._sites[node] = self.source.site(node)
        return self._sites[node]

    def _diagnostic(self, node, error: Exception):
        if isinstance(error, Diagnostic):
            return error
        calls = self.recorder.stack() if self.recorder else ()
        return Diagnostic(self._site(node), str(error), tuple(self.stack), calls)

    def _language(self, node):
        return isinstance(node, ast.Name) and node.id in self.source.aliases

    def _write(self, name: str, value):
        require(name not in self.source.aliases and name not in self.library.builtins and name not in self._links,
                f"cannot overwrite reserved name {name!r}")
        self.bindings[name] = value

    def _read(self, name: str):
        require(name in self.bindings, f"unbound kernel name {name!r}")
        return self.bindings[name]

    def _assign(self, target: ast.expr, value):
        if isinstance(target, ast.Name):
            self._write(target.id, value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            require(type(value) is tuple and len(target.elts) == len(value),
                    "unpacking assignment has mismatched tuple lengths")
            for item, element in zip(target.elts, value, strict=True):
                self._assign(item, element)
        else:
            raise LanguageError("assign to a local name, use tl.store for pointer writes")

    def _operator(self, op, left, right):
        if isinstance(op, ast.MatMult):
            require(not self._combining, "combine_fn cannot contract multiple lanes")
            return self.library.ops.dot(left, right)
        return self.library.ops.binary(_OPERATORS[type(op)], left, right)

    @property
    def links(self):
        return self._links

    def combine(self, alias, site, args):
        """Specialize a pointwise binary operation over blocks of operand pairs."""
        require(not self._combining, "nested associative networks are unsupported")
        self._combining = True
        try:
            return self._inline(alias, site, args, {})
        finally:
            self._combining = False

    def _inline(self, alias, site, args, kwargs):
        """Enter a fresh lexical scope sharing only emission and ownership state."""
        target = self._links[alias]
        key = id(target)
        if key not in self._functions:
            self._functions[key] = target.parse(self.budget.limits)
        function = self._functions[key]
        caller = self.source, self._links, self.bindings, self._returned
        bindings = self.recorder.begin(alias, target, site, args, kwargs)
        try:
            self.source = target
            self._links = dict(target.links)
            self.bindings = bindings
            self._returned = None
            self._statements(function.body)
            self.recorder.returned(self._returned, self.library.memory.effects, tuple(self.stack))
            return self._returned
        except Diagnostic:
            raise
        except _FAILURES as exc:
            raise self._diagnostic(function, exc) from exc
        finally:
            self.recorder.frames.pop()
            self.source, self._links, self.bindings, self._returned = caller

    def _call(self, node: ast.Call):
        target = node.func
        site = self._site(node)
        helper = None
        collective = False
        if isinstance(target, ast.Name):
            if target.id in self._links:
                helper = target.id
            else:
                require(target.id in self.library.builtins, f"unsupported kernel call {target.id!r}")
                require(not self._combining or target.id != "len", "combine_fn cannot inspect the merge width")
                function = self.library.builtins[target.id]
        elif isinstance(target, ast.Attribute):
            if self._language(target.value):
                require(not self._combining or target.attr in POINTWISE,
                        f"tl.{target.attr} is not a pointwise combiner operation")
                collective = target.attr in NETWORKS
                function = (getattr(Networks(self, site), target.attr) if collective
                            else self.library.resolve(site, target.attr))
            else:
                require(not self._combining or target.attr == "to", "unsupported combiner method")
                receiver = self.expression(target.value)
                function = self.library.method(site, receiver, target.attr)
        else:
            raise LanguageError("indirect calls are unsupported")
        def argument(item, callback):
            if not collective or not callback:
                return self.expression(item)
            self.budget.take("expressions")
            require(isinstance(item, ast.Name) and item.id in self._links,
                    "combine_fn must be a named inline function")
            return item.id

        values = tuple(argument(item, i == 2) for i, item in enumerate(node.args))
        options = {}
        for kw in node.keywords:
            require(kw.arg is not None and kw.arg not in options, f"duplicate keyword {kw.arg!r}")
            options[kw.arg] = argument(kw.value, kw.arg == "combine_fn")
        if helper is not None:
            return self._inline(helper, site, values, options)
        return function(*values, **options)

    def _attribute(self, node: ast.Attribute):
        if self._language(node.value):
            value = vars(language).get(node.attr)
            require(type(value) is DType, f"expected a language dtype, got tl.{node.attr}")
            return value
        require(not self._combining or node.attr in ("dtype", "primitive_bitwidth"),
                "combine_fn cannot inspect the merge width")
        return read_attribute(self.expression(node.value), node.attr)

    def _comparison(self, node: ast.Compare):
        left = self.expression(node.left)
        for index, (operator, operand) in enumerate(zip(node.ops, node.comparators, strict=True)):
            right = self.expression(operand)
            current = self._operator(operator, left, right)
            if index == len(node.ops) - 1:
                return current
            if not flag(current, "chained comparison"):
                return False
            left = right
        raise LanguageError("malformed comparison")

    def _boolean(self, node: ast.BoolOp):
        conjunction = isinstance(node.op, ast.And)
        for value in node.values:
            if flag(self.expression(value), "boolean short circuit") != conjunction:
                return not conjunction
        return conjunction

    def _value(self, node):
        if isinstance(node, ast.Constant):
            return literal(node.value)
        if isinstance(node, ast.Name):
            return self._read(node.id)
        if isinstance(node, (ast.Tuple, ast.List)):
            require(len(node.elts) <= 64, "too many entries in a kernel tuple")
            return tuple(self.expression(item) for item in node.elts)
        if isinstance(node, ast.BinOp):
            return self._operator(node.op, self.expression(node.left), self.expression(node.right))
        if isinstance(node, ast.UnaryOp):
            if (isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
                    and type(node.operand.value) is int and node.operand.value == 1 << 31):
                return -(1 << 31)
            return self.library.ops.unary(_UNARY[type(node.op)], self.expression(node.operand))
        if isinstance(node, ast.Compare):
            return self._comparison(node)
        if isinstance(node, ast.BoolOp):
            return self._boolean(node)
        if isinstance(node, ast.IfExp):
            choice = flag(self.expression(node.test), "conditional expression")
            return self.expression(node.body if choice else node.orelse)
        if isinstance(node, ast.Call):
            return self._call(node)
        if isinstance(node, ast.Attribute):
            return self._attribute(node)
        if isinstance(node, ast.Subscript):
            value = self.expression(node.value)
            require(not self._combining or type(value) is tuple, "combine_fn cannot select individual lanes")
            return self.library.blocks.subscript(value, self.expression(node.slice))
        if isinstance(node, ast.Slice):
            return slice(*(None if item is None else self.expression(item)
                           for item in (node.lower, node.upper, node.step)))
        raise LanguageError(f"unsupported expression {type(node).__name__}")

    def expression(self, node: ast.expr):
        try:
            self.budget.take("expressions")
            return self._value(node)
        except Diagnostic:
            raise
        except _FAILURES as exc:
            raise self._diagnostic(node, exc) from exc

    def _loop(self, node: ast.For) -> bool:
        require(isinstance(node.target, ast.Name), "a static loop needs one named counter")
        sequence = self.expression(node.iter)
        require(type(sequence) is range, "a kernel loop needs range() or tl.static_range()")
        require(not node.orelse, "for-else is unsupported")
        for iteration in sequence:
            self.budget.take("loop_iterations")
            self._write(node.target.id, iteration)
            self.stack.append((node.target.id, iteration))
            try:
                if self._statements(node.body):
                    return True
            finally:
                self.stack.pop()
        return False

    def _statement(self, node: ast.stmt) -> bool:
        """Return True for a statically taken return instruction."""
        if isinstance(node, ast.Return):
            self._returned = None if node.value is None else self.expression(node.value)
            require(self.source.helper or self._returned is None,
                    "a kernel must use stores instead of returning a value")
            return True
        if isinstance(node, ast.Expr):
            self.expression(node.value)
        elif isinstance(node, ast.Pass):
            return False
        elif isinstance(node, ast.If):
            selected = flag(self.expression(node.test), "if condition")
            return self._statements(node.body if selected else node.orelse)
        elif isinstance(node, ast.For):
            return self._loop(node)
        elif isinstance(node, ast.Assign):
            value = self.expression(node.value)
            for target in node.targets:
                self._assign(target, value)
        elif isinstance(node, ast.AugAssign):
            require(isinstance(node.target, ast.Name), "update a named local or use an atomic operation")
            current = self._read(node.target.id)
            value = self._operator(node.op, current, self.expression(node.value))
            self._write(node.target.id, value)
        else:
            raise LanguageError(f"unsupported statement {type(node).__name__}")
        return False

    def _statements(self, statements: list[ast.stmt]) -> bool:
        for node in statements:
            try:
                self.budget.take("expressions")
                if self._statement(node):
                    return True
            except Diagnostic:
                raise
            except _FAILURES as exc:
                raise self._diagnostic(node, exc) from exc
        return False

    def lower(self) -> Lowered:
        function = self.source.parse(self.budget.limits)
        try:
            self._statements(function.body)
        except RecursionError as exc:
            raise ResourceError("nested expressions exceed the frontend stack limit") from exc
        try:
            memory = self.library.memory
            outputs = memory.outputs()
            graph = self.emit.finish(tuple(name for _, name in outputs))
        except _FAILURES as exc:
            raise self._diagnostic(function, exc) from exc
        calls = self.recorder.finish() if self.recorder else None
        return Lowered(graph, outputs, tuple(memory.effects), self.budget.usage(), calls)
