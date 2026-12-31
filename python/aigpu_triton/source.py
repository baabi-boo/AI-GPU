# SPDX-License-Identifier: Apache-2.0
"""Capture a single kernel definition without evaluating the function body or annotations."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
import inspect
from textwrap import dedent
from types import FunctionType

from aigpu_cc.ir import DType, InvalidIR
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import check_name

from . import language
from .contracts import Diagnostic, LanguageError, Limits, ResourceError, Site, require
from .signature import Kind, NO_DEFAULT, Parameter, literal


_ALLOWED = (
    ast.FunctionDef, ast.arguments, ast.arg, ast.Assign, ast.AugAssign,
    ast.Expr, ast.For, ast.If, ast.Return, ast.Pass,
    ast.Name, ast.Constant, ast.Tuple, ast.List, ast.Attribute, ast.Call,
    ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.IfExp, ast.Subscript,
    ast.Slice, ast.keyword, ast.Load, ast.Store,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift, ast.MatMult,
    ast.Invert, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Lt, ast.LtE, ast.Eq, ast.NotEq, ast.Gt, ast.GtE, ast.Is, ast.IsNot,
)
_BUILTINS = frozenset({"range", "min", "max", "abs", "len", "float", "int", "bool"})


def _literal(node: ast.expr):
    if isinstance(node, ast.Constant):
        return literal(node.value)
    if isinstance(node, (ast.Tuple, ast.List)):
        return literal(tuple(_literal(element) for element in node.elts))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        if (isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
                and type(node.operand.value) is int and node.operand.value == 1 << 31):
            return -(1 << 31)
        value = _literal(node.operand)
        require(type(value) in (int, float), "expected a numeric default value")
        return literal(-value if isinstance(node.op, ast.USub) else value)
    raise LanguageError("constexpr defaults must be literals")


def _parameters(function: ast.FunctionDef, aliases: tuple[str, ...]) -> tuple[Parameter, ...]:
    args = function.args
    require(not args.posonlyargs and args.vararg is None and args.kwarg is None,
            "kernel parameters must be ordinary or keyword-only arguments")
    require(len(args.args) + len(args.kwonlyargs) <= 128, "more than 128 kernel parameters")
    names = set()

    def parse(arg: ast.arg, default: ast.expr | None, kw: bool):
        name = arg.arg
        require(name not in names, f"duplicate kernel parameter {name}")
        require(name not in aliases and name not in _BUILTINS, f"reserved argument name {name}")
        names.add(name)
        annotation = arg.annotation
        scalar = None
        kind = Kind.POINTER
        if annotation is not None:
            require(isinstance(annotation, ast.Attribute) and isinstance(annotation.value, ast.Name)
                    and annotation.value.id in aliases, "expected tl.constexpr or a language dtype")
            if annotation.attr == "constexpr":
                kind = Kind.CONSTANT
            else:
                scalar = vars(language).get(annotation.attr)
                require(type(scalar) is DType, f"unsupported annotation {annotation.attr}")
                kind = Kind.SCALAR
        value = NO_DEFAULT if default is None else _literal(default)
        return Parameter(name, kind, scalar, value, kw)

    defaults = [None] * (len(args.args) - len(args.defaults)) + args.defaults
    result = [parse(arg, value, False) for arg, value in zip(args.args, defaults, strict=True)]
    result += [parse(arg, value, True) for arg, value in zip(args.kwonlyargs, args.kw_defaults, strict=True)]
    return tuple(result)


def _decorators(source, function):
    """Extract the only helper annotation that changes device behavior."""
    if not source.helper:
        for item in function.decorator_list:
            entry = item.func if isinstance(item, ast.Call) else item
            name = entry.id if isinstance(entry, ast.Name) else getattr(entry, "attr", None)
            if name not in ("jit", "autotune"):
                raise Diagnostic(source.site(item), "only kernel decorators may precede a definition")
        return "all"
    require(len(function.decorator_list) == 1, "device helpers need a single @inline decorator")
    item, = function.decorator_list
    entry = item.func if isinstance(item, ast.Call) else item
    name = entry.id if isinstance(entry, ast.Name) else getattr(entry, "attr", None)
    if name != "inline":
        raise Diagnostic(source.site(item), "expected @inline for a device helper")
    if not isinstance(item, ast.Call):
        return "all"
    if item.args or len(item.keywords) > 1:
        raise Diagnostic(source.site(item), "inline accepts only an effects declaration")
    if not item.keywords:
        return "all"
    key, = item.keywords
    if (key.arg != "effects" or not isinstance(key.value, ast.Constant)
            or key.value.value not in ("all", "read", "pure")):
        raise Diagnostic(source.site(item), "inline effects must be 'pure', 'read' or 'all'")
    return key.value.value


@dataclass(frozen=True, slots=True)
class Source:
    code: str
    filename: str
    first_line: int
    aliases: tuple[str, ...]
    name: str
    parameters: tuple[Parameter, ...]
    digest: str
    helper: bool = False
    effects: str = "all"
    links: tuple[tuple[str, Source], ...] = field(default=(), repr=False, compare=False)
    _lines: tuple[str, ...] = field(init=False, repr=False)

    def __post_init__(self):
        source = self.code.replace("\r\n", "\n").replace("\r", "\n")
        object.__setattr__(self, "_lines", tuple(source.split("\n")))

    def site(self, node: ast.AST) -> Site:
        row = getattr(node, "lineno", 1)
        text = self._lines[row - 1]
        # AST columns are UTF-8 byte offsets.
        offset = int(getattr(node, "col_offset", 0))
        column = len(text.encode("utf-8")[:offset].decode("utf-8", errors="replace")) + 1
        return Site(self.filename, self.first_line + row - 1, column, text)

    def _syntax(self, limits: Limits) -> tuple[ast.FunctionDef, str, int]:
        require(type(limits) is Limits, "expected specialization limits")
        if len(self.code.encode("utf-8")) > limits.source_bytes:
            raise ResourceError(f"source exceeds {limits.source_bytes} bytes")
        try:
            module = ast.parse(self.code, filename=self.filename, mode="exec")
        except SyntaxError as exc:
            where = Site(self.filename, self.first_line + (exc.lineno or 1) - 1,
                         exc.offset or 1, exc.text or "")
            raise Diagnostic(where, exc.msg) from exc
        except (ValueError, RecursionError) as exc:
            raise LanguageError(f"kernel source cannot be parsed: {exc}") from exc
        require(len(module.body) == 1 and isinstance(module.body[0], ast.FunctionDef),
                "expected the source of one synchronous Python function")
        function = module.body[0]
        effects = _decorators(self, function)
        function.decorator_list = []
        require(not getattr(function, "type_params", ()), "generic function parameters are unsupported")
        require(function.returns is None or (
            isinstance(function.returns, ast.Constant) and function.returns.value is None),
            "kernels write through pointers and return None")
        count = 0
        stack = [(function, 1)]
        while stack:
            node, depth = stack.pop()
            count += 1
            if count > limits.syntax_nodes or depth > limits.syntax_depth:
                raise ResourceError("kernel exceeds syntax size or nesting limit")
            if not isinstance(node, _ALLOWED) or (isinstance(node, ast.FunctionDef) and node != function):
                raise Diagnostic(self.site(node), f"unsupported kernel syntax {type(node).__name__}")
            if isinstance(node, ast.keyword) and node.arg is None:
                raise Diagnostic(self.site(node), "expanded keyword arguments are unsupported")
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                raise Diagnostic(self.site(node), "private attributes are unsupported")
            if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
                    and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int
                    and node.operand.value == 1 << 31):
                continue
            if isinstance(node, ast.Constant):
                try:
                    literal(node.value)
                except InvalidIR as exc:
                    raise Diagnostic(self.site(node), str(exc)) from exc
            stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        return function, effects, count

    def parse(self, limits: Limits) -> ast.FunctionDef:
        return self._syntax(limits)[0]

    @classmethod
    def read(cls, code: str, *, filename: str = "<aigpu-jit>", first_line: int = 1,
             aliases: tuple[str, ...] = ("tl",), limits: Limits = Limits(),
             helper: bool = False) -> Source:
        require(type(code) is str and bool(code.strip()), "expected nonempty Python source")
        require(type(limits) is Limits, "expected specialization limits")
        require(type(filename) is str and len(filename) <= 4096
                and type(first_line) is int and 1 <= first_line < 1 << 31,
                "invalid kernel source location")
        require(type(aliases) is tuple and len(aliases) <= 128
                and all(type(a) is str and len(a) <= 127 and a.isidentifier() for a in aliases),
                "language aliases must be Python identifiers")
        if len(code) > limits.source_bytes:
            raise ResourceError("kernel source exceeds byte limit")
        require(type(helper) is bool, "invalid device source role")
        partial = cls(dedent(code), filename, first_line, aliases, "", (), "", helper)
        function, effects, _ = partial._syntax(limits)
        try:
            name = check_name(function.name, "kernel name")
            params = _parameters(function, aliases)
        except InvalidIR as exc:
            raise Diagnostic(partial.site(function), str(exc)) from exc
        record = {"ast": ast.dump(function, annotate_fields=True), "aliases": aliases}
        if helper:
            require(name not in aliases and name not in _BUILTINS, "reserved device function name")
            record["inline"] = effects
        digest = hashlib.sha256(encode_json(record)).hexdigest()
        return cls(partial.code, filename, first_line, aliases, name, params, digest, helper, effects)

    @classmethod
    def capture(cls, function: FunctionType, limits: Limits, *, helper=False) -> Source:
        from .linker import Inline, connect

        require(type(function) is FunctionType, "jit expects a Python function")
        try:
            lines, line = inspect.getsourcelines(function)
            filename = inspect.getsourcefile(function) or "<aigpu-jit>"
        except (TypeError, OSError) as exc:
            raise LanguageError("kernel source unavailable, use from_source() for interactive code") from exc
        # A closure binding shadows a global even when the local object
        # is neither a language namespace nor a device helper.
        visible = {key: value for key, value in function.__globals__.items()
                   if type(key) is str and key.isidentifier() and (value is language or type(value) is Inline)}
        if function.__closure__:
            for key, cell in zip(function.__code__.co_freevars, function.__closure__, strict=True):
                try:
                    value = cell.cell_contents
                except ValueError:
                    visible.pop(key, None)
                    continue
                visible[key] = value
        aliases = tuple(sorted(key for key, value in visible.items() if value is language))
        source = cls.read("".join(lines), filename=filename, first_line=line,
                          aliases=aliases, limits=limits, helper=helper)
        require(source.name == function.__name__, "captured definition and Python function disagree")
        return connect(source, visible, limits)
