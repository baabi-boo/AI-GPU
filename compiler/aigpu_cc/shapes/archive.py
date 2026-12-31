# SPDX-License-Identifier: Apache-2.0
"""Ahead-of-time compilation for one complete grid or an explicit set of shapes."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile
from types import MappingProxyType

from ..bundle import Bundle, parse_options, publish_new, read_file
from ..ir import InvalidIR, Tensor, TensorType, fingerprint
from ..ir.codec import MAX_DOCUMENT, decode_json, encode_json
from ..ir.types import MAX_ADDRESS, integer
from ..program import Options
from .family import Family, Variant
from .template import MAX_GRID, ShapeTemplate


FORMAT = "aigpu.shape-archive.v1"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(value) -> str:
    if type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value):
        raise InvalidIR("invalid archive digest")
    return value


def _manifest(template: ShapeTemplate, options: Options, entries) -> dict:
    body = {
        "format": FORMAT,
        "template_sha256": template.fingerprint(),
        "options": asdict(options),
        "entries": [
            {"values": list(key), "bundle_sha256": digest}
            for key, digest in sorted(entries.items())
        ],
    }
    return {**body, "sha256": _sha(encode_json(body))}


def _entries(template: ShapeTemplate, records) -> Mapping[tuple[int, ...], str]:
    if type(records) is not list or not 1 <= len(records) <= MAX_GRID:
        raise InvalidIR("invalid archive entry count")
    entries = {}
    previous = ()
    for record in records:
        if type(record) is not dict or set(record) != {"values", "bundle_sha256"}:
            raise InvalidIR("invalid shape archive entry")
        values = record["values"]
        if type(values) is not list or len(values) != len(template.dimensions):
            raise InvalidIR("incorrect number of dimensions in archive")
        key = template.key(dict(zip(template.defaults, values)))
        if key <= previous:
            raise InvalidIR("entries must be unique and sorted by dimension values")
        entries[key] = _digest(record["bundle_sha256"])
        previous = key
    return MappingProxyType(entries)


def _assignment_list(template, assignments, limit):
    integer(limit, "archive entry limit", 1, MAX_GRID)
    points = template.grid(limit=limit) if assignments is None else iter(assignments)
    selected = {}
    for point in points:
        values = template.values(point)
        key = tuple(values.values())
        if key in selected:
            raise InvalidIR(f"duplicate archive specialization {values}")
        if len(selected) >= limit:
            raise InvalidIR(f"more than {limit} requested archive entries")
        selected[key] = values
    if not selected:
        raise InvalidIR("choose one or more archive specializations")
    return selected


@dataclass(frozen=True, slots=True)
class ShapeArchive:
    directory: Path
    template: ShapeTemplate
    options: Options
    entries: Mapping[tuple[int, ...], str]
    sha256: str

    @classmethod
    def build(cls, directory: str | Path, template: ShapeTemplate, options: Options, *,
              assignments: Iterable[Mapping[str, int]] | None = None, limit: int = 256,
              max_bytes: int = 1 << 30) -> ShapeArchive:
        """Reject the entire archive if any requested specialization fails."""
        integer(max_bytes, "archive byte budget", 1, MAX_ADDRESS)
        family = Family(template, options, max_entries=1)
        selected = _assignment_list(template, assignments, limit)
        target = Path(directory).absolute()
        if target.parent.resolve(strict=True) != target.parent:
            raise InvalidIR("ambiguous shape archive destination")
        if os.path.lexists(target):
            raise FileExistsError(target)
        entries = {}
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            stage = Path(temp) / "archive"
            stage.mkdir()
            variants = stage / "variants"
            variants.mkdir()
            raw = template.dumps()
            remaining = max_bytes - len(raw)
            if remaining < 0:
                raise InvalidIR("archive template exceeds byte budget")
            publish_new(stage / "template.json", raw)
            for key, values in sorted(selected.items()):
                bundle = family.compile(values)
                encoded = bundle.encode()
                remaining -= len(encoded)
                if remaining < 0:
                    raise InvalidIR(f"shape {values} exceeds remaining archive budget")
                digest = bundle.digest()
                entries[key] = digest
                publish_new(variants / f"{digest}.json", encoded)
            record = _manifest(template, options, entries)
            manifest = encode_json(record)
            if len(manifest) > min(remaining, MAX_DOCUMENT):
                raise InvalidIR("archive manifest exceeds byte budget")
            publish_new(stage / "manifest.json", manifest)
            if os.path.lexists(target):
                raise FileExistsError(target)
            stage.rename(target)
        return cls.open(target, expected_sha256=record["sha256"])

    @classmethod
    def open(cls, directory: str | Path, *, expected_sha256: str | None = None) -> ShapeArchive:
        """Check the manifest and template, deferring bundle reads until selection."""
        root = Path(directory).absolute()
        raw = read_file(root / "manifest.json", limit=MAX_DOCUMENT)
        record = decode_json(raw)
        fields = {"format", "sha256", "template_sha256", "entries", "options"}
        if type(record) is not dict or set(record) != fields or record["format"] != FORMAT:
            raise InvalidIR("invalid shape archive manifest")
        digest = _digest(record["sha256"])
        if expected_sha256 is not None and digest != expected_sha256:
            raise InvalidIR("archive differs from the supplied digest")
        source = read_file(root / "template.json", limit=MAX_DOCUMENT)
        if _sha(source) != _digest(record["template_sha256"]):
            raise InvalidIR("shape template digest mismatch")
        template = ShapeTemplate.loads(source)
        options = parse_options(record["options"])
        entries = _entries(template, record["entries"])
        if raw != encode_json(_manifest(template, options, entries)):
            raise InvalidIR("shape archive digest or canonical encoding mismatch")
        return cls(root, template, options, entries, digest)

    def describe(self) -> dict:
        return {
            "archive_sha256": self.sha256,
            "template_sha256": self.template.fingerprint(),
            "target": self.options.target.value,
            "dimensions": [asdict(dim) for dim in self.template.dimensions],
            "grid_size": self.template.variants,
            "entries": len(self.entries),
        }

    def select(self, assignment: Mapping[str, int]) -> Bundle:
        """Return only an admitted shape, with canonical recompilation and source binding."""
        values = self.template.values(assignment)
        digest = self.entries.get(tuple(values.values()))
        if digest is None:
            raise InvalidIR(f"shape {values} is absent from archive")
        path = self.directory / "variants" / f"{_digest(digest)}.json"
        bundle = Bundle.read(path, expected_sha256=digest)
        if bundle.program.options != self.options:
            raise InvalidIR("selected compiler options differ from archive options")
        expected = self.template.specialize(values)
        if fingerprint(expected) != bundle.program.source_sha256:
            raise InvalidIR(f"selected bundle does not implement shape {values}")
        return bundle

    def dispatch(self, arguments: Mapping[str, Tensor | TensorType]) -> Bundle:
        return self.select(self.template.match(arguments))

    def verify(self) -> tuple[Variant, ...]:
        """Check all indexed bundles and report their compiled resource requirements."""
        plans = []
        for key in self.entries:
            values = dict(zip(self.template.defaults, key))
            plans.append(Variant.from_bundle(values, self.select(values)))
        return tuple(plans)
