# SPDX-License-Identifier: Apache-2.0
"""Replayable packed model transformations and runtime argument assembly."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
import tempfile

from aigpu_sdk.weights import open_weights

from ..bundle import publish_new, read_file
from ..frontend.weights import load_bindings
from ..ir import Graph, InvalidIR, Tensor, dumps, fingerprint, loads
from ..ir.codec import MAX_DOCUMENT, decode_json, encode_json
from ..ir.types import MAX_ADDRESS, check_name, integer
from .calibration import Search
from .checkpoint import Archive
from .rewrite import Change, rewrite
from .rewrite_spec import Options, Rule


VERSION = "aigpu.packed-rewrite.v1"
MAX_MANIFEST = 16 << 20


def _fields(obj, allowed, required=()):
    if type(obj) is not dict or set(obj)-set(allowed) or set(required)-set(obj):
        raise InvalidIR(f"expected object with keys from {sorted(allowed)}, requiring {sorted(required)}")


def _parse_rule(data):
    keys = ("node", "lhs", "rhs")
    _fields(data, keys, keys)
    return Rule(**data)


@dataclass(frozen=True, slots=True)
class Recipe:
    rules: tuple[Rule, ...]
    bindings: tuple[tuple[str, str], ...] = ()
    options: Options = Options()

    def __post_init__(self):
        if (type(self.rules) is not tuple or not self.rules or any(type(r) is not Rule for r in self.rules)
                or len({r.node for r in self.rules}) != len(self.rules)):
            raise InvalidIR("expected one or more distinct matrix rules")
        if type(self.options) is not Options or type(self.bindings) is not tuple:
            raise InvalidIR("expected rewrite options and checkpoint bindings")
        seen = set()
        for item in self.bindings:
            if (type(item) is not tuple or len(item) != 2 or type(item[1]) is not str
                    or not item[1] or check_name(item[0]) in seen):
                raise InvalidIR("expected distinct input names bound to checkpoint tensor keys")
            seen.add(item[0])

    @classmethod
    def parse(cls, data):
        _fields(data, ("rules", "weights", "options"), ("rules",))
        weights = data.get("weights", {})
        if type(data["rules"]) is not list or type(weights) is not dict:
            raise InvalidIR("rules must be an array and weights an object")
        options = data.get("options", {})
        _fields(options, ("search", "embed", "max_packed_bytes", "max_calibration_work"))
        search = options.get("search", {})
        _fields(search, ("radius", "metric"))
        checked = Options(**{**options, "search": Search(**search)})
        return cls(tuple(_parse_rule(v) for v in data["rules"]), tuple(sorted(weights.items())), checked)

    def describe(self):
        return {
            "rules": [rule.describe() for rule in self.rules],
            "weights": dict(self.bindings),
            "options": asdict(self.options),
        }


@dataclass(frozen=True, slots=True)
class Deployment:
    """A transformed TensorIR graph. Loading always repeats and checks the requested conversion."""

    source: Graph
    recipe: Recipe
    change: Change

    @classmethod
    def build(cls, source: Graph, recipe: Recipe, *, archive: Archive | None = None):
        if type(source) is not Graph or type(recipe) is not Recipe:
            raise InvalidIR("expected graph and conversion recipe")
        change = rewrite(source, recipe.rules, options=recipe.options,
                         archive=archive, weights=dict(recipe.bindings))
        return cls(source, recipe, change)

    @property
    def graph(self):
        return self.change.graph

    @property
    def ordinary(self):
        """Original inputs still supplied by the application after packing."""
        removed = self.change.selection.removed
        return tuple(v.name for v in self.source.inputs if v.name not in removed)

    def _parameters(self, archive):
        if self.change.external:
            return self.change.parameters(archive)
        if archive is not None:
            catalog_sha = self.change.selection.catalog_sha256
            if type(archive) is not Archive or archive.catalog.digest() != catalog_sha:
                raise InvalidIR("packed checkpoint differs from deployment")
        return {}

    def bind(self, values: Mapping[str, Tensor], *, archive: Archive | None = None) -> dict[str, Tensor]:
        """Assemble the transformed graph's complete runtime signature without original weights."""
        if not isinstance(values, Mapping) or set(values) != set(self.ordinary):
            raise InvalidIR(f"expected ordinary runtime arguments {self.ordinary}")
        result = dict(values)
        result.update(self._parameters(archive))
        self.graph.bindings(result)
        return result

    def read_inputs(self, directory=None, *, archive: Archive | None = None, max_bytes: int = 256 << 20):
        """Preflight input storage before reading either external checkpoint."""
        integer(max_bytes, "runtime input bytes", 1, MAX_ADDRESS)
        if sum(i.type.nbytes for i in self.graph.inputs) > max_bytes:
            raise InvalidIR("deployment inputs exceed runtime byte budget")
        if not self.ordinary:
            if directory is not None:
                raise InvalidIR("deployment has no ordinary input tensors")
            return self.bind({}, archive=archive)
        if directory is None:
            raise InvalidIR("provide an ordinary input checkpoint")
        with open_weights(directory) as source:
            if set(source) != set(self.ordinary):
                raise InvalidIR("ordinary input checkpoint differs from runtime signature")
            values = load_bindings(self.graph, source, {name: name for name in self.ordinary},
                                   max_bytes=max_bytes)
        return self.bind(values, archive=archive)

    def describe(self):
        return {
            "format": VERSION,
            "source_sha256": fingerprint(self.source),
            "recipe": self.recipe.describe(),
            "ordinary_inputs": self.ordinary,
            "change": self.change.describe(),
        }

    def encode(self):
        data = encode_json(self.describe())
        if len(data) > MAX_MANIFEST:
            raise InvalidIR("rewrite manifest exceeds size limit")
        return data

    def digest(self):
        return hashlib.sha256(self.encode()).hexdigest()

    def write(self, directory):
        path = Path(directory).absolute()
        if path.parent.resolve(strict=True) != path.parent:
            raise InvalidIR("ambiguous deployment directory")
        if os.path.lexists(path):
            raise FileExistsError(path)
        manifest = self.encode()
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / "program"
            stage.mkdir()
            publish_new(stage / "original.json", dumps(self.source))
            publish_new(stage / "graph.json", dumps(self.graph))
            publish_new(stage / "rewrite.json", manifest)
            if os.path.lexists(path):
                raise FileExistsError(path)
            stage.rename(path)

    @classmethod
    def read(cls, directory, *, archive: Archive | None = None, expected_sha256: str | None = None,
             max_packed_bytes: int = 256 << 20, max_calibration_work: int = 500_000_000):
        """Never trust saved storage estimates or a prebuilt graph as the source of truth."""
        path = Path(directory)
        raw = read_file(path / "rewrite.json", limit=MAX_MANIFEST)
        if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise InvalidIR("rewrite manifest differs from supplied digest")
        data = decode_json(raw, limit=MAX_MANIFEST)
        fields = ("format", "source_sha256", "recipe", "ordinary_inputs", "change")
        _fields(data, fields, fields)
        if data["format"] != VERSION:
            raise InvalidIR("unsupported packed rewrite format")
        recipe = Recipe.parse(data["recipe"])
        if (recipe.options.max_packed_bytes > integer(max_packed_bytes, "packed bytes", 1, MAX_ADDRESS)
                or recipe.options.max_calibration_work > integer(max_calibration_work, "work", 1, (1 << 63)-1)):
            raise InvalidIR("saved conversion budgets exceed local limits")
        source = read_file(path / "original.json", limit=MAX_DOCUMENT)
        if hashlib.sha256(source).hexdigest() != data["source_sha256"]:
            raise InvalidIR("rewrite source digest mismatch")
        result = cls.build(loads(source), recipe, archive=archive)
        if result.encode() != raw:
            raise InvalidIR("rewrite manifest differs from canonical recomputation")
        if dumps(result.graph) != read_file(path / "graph.json", limit=MAX_DOCUMENT):
            raise InvalidIR("transformed graph differs from canonical recomputation")
        return result
