# SPDX-License-Identifier: Apache-2.0
"""Bind host arguments once and derive reproducible grid specializations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import TensorType
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256

from ..archive import REQUEST, Archive, Recipe
from ..contracts import Budget, Grid, Limits, require
from ..kernel import Compilation, Kernel, from_source
from ..signature import Kind, Signature, bind
from .grid import Geometry
from .policy import MAX_SPEC_BYTES, Space


REQUEST_FORMAT = "aigpu.jit.search.v1"


def _grids(grid, constants, space):
    """Evaluate each host callback once per unique meta tuple in config order."""
    if not callable(grid):
        return (Grid.parse(grid),) * len(space.configs)
    cache = {}
    results = []
    for config in space.configs:
        key = encode_json(config.describe()["kwargs"])
        if key not in cache:
            params = MappingProxyType({**constants, **config.kwargs})
            cache[key] = Grid.parse(grid(params))
        results.append(cache[key])
    return tuple(results)


@dataclass(frozen=True, slots=True)
class Request:
    """Static signature shared by all candidates plus their resolved grids."""

    buffers: Mapping[str, TensorType]
    constexpr: Mapping[str, object]
    space: Space
    grids: tuple[Grid, ...]

    def __post_init__(self):
        require(type(self.space) is Space, "expected a checked search space")
        shared = Recipe(Grid(1), self.buffers, self.constexpr)
        object.__setattr__(self, "buffers", shared.buffers)
        object.__setattr__(self, "constexpr", shared.constexpr)
        require(not (set(self.buffers) | set(self.constexpr)) & set(self.space.tuned),
                "a tuned argument cannot also be supplied by the caller")
        require(type(self.grids) in (list, tuple) and len(self.grids) == len(self.space.configs)
                and all(type(g) is Grid for g in self.grids),
                "expected one resolved grid per configuration")
        object.__setattr__(self, "grids", tuple(self.grids))
        require(len(encode_json(self.describe())) <= MAX_SPEC_BYTES, "search request exceeds the byte limit")

    def recipe(self, index: int) -> Recipe:
        integer(index, "configuration index", 0, len(self.grids) - 1)
        values = {**self.constexpr, **self.space.configs[index].kwargs}
        return Recipe(self.grids[index], self.buffers, values)

    def describe(self) -> dict:
        signature = Recipe(Grid(1), self.buffers, self.constexpr).describe()
        return {
            "format": REQUEST_FORMAT,
            "buffers": signature["buffers"],
            "constexpr": signature["constexpr"],
            "space": self.space.describe(),
            "grids": [list(g.shape) for g in self.grids],
        }

    def write(self, path: str | Path):
        publish_new(path, encode_json(self.describe()))

    @classmethod
    def from_signature(cls, signature: Signature, grid, space: Space) -> Request:
        constants = {k: v for k, v in signature.meta.items() if k not in space.tuned}
        buffers = {arg.name: arg.spec for arg in signature.buffers}
        return cls(buffers, constants, space, _grids(grid, constants, space))

    @classmethod
    def parse(cls, record: dict) -> Request:
        fixed = {"format", "buffers", "constexpr", "space"}
        require(type(record) is dict and set(record) in (fixed | {"grid"}, fixed | {"grids"}),
                "a search request needs buffers, constexpr, space and either grid or grids")
        require(record["format"] == REQUEST_FORMAT, "unknown search request format")
        space = Space.parse(record["space"])
        shared = Recipe.parse({"format": REQUEST, "grid": [1], "buffers": record["buffers"],
                               "constexpr": record["constexpr"]})
        if "grid" in record:
            values = _grids(Geometry.parse(record["grid"]), shared.constexpr, space)
        else:
            grids = record["grids"]
            require(type(grids) is list and len(grids) == len(space.configs),
                    "resolved grid count differs from configuration count")
            values = tuple(Grid.parse(g) for g in grids)
        return cls(shared.buffers, shared.constexpr, space, values)

    @classmethod
    def read(cls, path: str | Path) -> Request:
        blob = read_file(path, limit=MAX_SPEC_BYTES)
        return cls.parse(decode_json(blob, limit=MAX_SPEC_BYTES))


@dataclass(frozen=True, slots=True, init=False)
class Design:
    """Compile an independent oracle configuration even when it cannot run natively."""

    kernel: Kernel
    request: Request
    baseline: Compilation

    def __init__(self, kernel: Kernel, request: Request):
        require(type(request) is Request, "expected a checked search request")
        space = request.space
        space.validate(kernel)
        baseline = request.recipe(space.baseline).specialize(kernel)
        space.policy.limits.check(baseline.graph)
        live = set(baseline.input_names)
        for key in space.key:
            arg = baseline.signature.named(key)
            require(arg.kind is Kind.CONSTANT or key in live or key in baseline.output_names,
                    f"unused runtime parameter {key} cannot be a tuning key")
        object.__setattr__(self, "kernel", kernel)
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "baseline", baseline)

    @property
    def space(self) -> Space:
        return self.request.space

    @property
    def policy(self):
        return self.space.policy

    def compile(self, index: int) -> Compilation:
        integer(index, "configuration index", 0, len(self.space.configs) - 1)
        if index == self.space.baseline:
            return self.baseline
        variant = self.request.recipe(index).specialize(self.kernel)
        self.policy.limits.check(variant.graph)
        baseline = self.baseline
        require(baseline.signature.runtime == variant.signature.runtime,
                "candidate changes runtime storage")
        require(set(variant.input_names) == set(baseline.input_names),
                "candidate changes the live input set")
        require(set(variant.output_names) == set(baseline.output_names),
                "candidate changes the published output set")
        return variant

    @property
    def bytes_per_case(self) -> int:
        signature = self.baseline.signature
        names = self.baseline.input_names + self.baseline.output_names
        return sum(signature.named(name).spec.nbytes for name in names)

    def describe(self) -> dict:
        return {
            "format": "aigpu.jit.design.v1",
            "name": self.kernel.name,
            "source_sha256": self.kernel.source.digest,
            "baseline_archive_sha256": Archive(self.baseline).digest(),
            "specialization_limits": asdict(self.kernel.limits),
            "request": self.request.describe(),
            "inputs": self.baseline.input_names,
            "outputs": self.baseline.output_names,
            "case_bytes": self.bytes_per_case,
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))


@dataclass(frozen=True, slots=True)
class BoundDesign:
    """An ephemeral call. Persistent search artifacts contain no host pointers."""

    design: Design
    arguments: Mapping[str, object]


def bind_search(kernel: Kernel, space: Space, grid, args, kwargs) -> BoundDesign:
    space.validate(kernel)
    require(not set(kwargs) & set(space.tuned), "tuned parameter also supplied by caller")
    baseline = space.configs[space.baseline]
    values = bind(kernel.parameters, args, {**kwargs, **baseline.kwargs})
    signature = Signature.infer(kernel.parameters, values, Budget(kernel.limits, Grid(1)))
    request = Request.from_signature(signature, grid, space)
    design = Design(kernel, request)
    runtime = {a.name: values[a.name] for a in signature.runtime}
    return BoundDesign(design, MappingProxyType(runtime))


def read_design(source: str | Path, declaration: str | Path, *, aliases: tuple[str, ...] = ("tl",),
                limits: Limits = Limits()) -> Design:
    raw = read_file(source, limit=limits.source_bytes)
    filename = str(Path(source).resolve(strict=True))
    kernel = from_source(raw.decode("utf-8"), filename=filename, aliases=aliases, limits=limits)
    return Design(kernel, Request.read(declaration))
