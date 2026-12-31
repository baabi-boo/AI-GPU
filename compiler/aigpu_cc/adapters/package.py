# SPDX-License-Identifier: Apache-2.0
"""Portable adapter package containing the source, recipe, frozen inputs and factor data."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib

from ..ir import InvalidIR, Tensor, dumps, fingerprint, loads
from ..ir.codec import MAX_DOCUMENT, type_record
from ..rv64 import repository
from .bank import Bank
from .config import MAX_POLICY, Recipe
from .geometry import projections
from .plan import Plan


FORMAT = "aigpu.adapters.package.v1"
MANIFEST = "package.json"
LIMITS = {
    "source.json": MAX_DOCUMENT,
    "adapter.json": MAX_POLICY,
    "frozen.bin": MAX_DOCUMENT*3//4,
    "factors.bin": 128 << 20,
}


def _records(data):
    offset = 0
    rows = {}
    for key in sorted(data):
        value = data[key]
        rows[key] = {
            "type": type_record(value.type), "offset": offset, "bytes": value.type.nbytes,
            "sha256": value.digest(),
        }
        offset += value.type.nbytes
    return rows


def _pack(data, member):
    if sum(t.type.nbytes for t in data.values()) > LIMITS[member]:
        raise InvalidIR(f"{member}: adapter package exceeds size limit")
    return b"".join(data[key].data for key in sorted(data))


def _unpack(raw, types):
    if len(raw) != sum(t.nbytes for t in types.values()):
        raise InvalidIR("packed adapter payload disagrees with inferred types")
    values = {}
    offset = 0
    for name in sorted(types):
        spec = types[name]
        values[name] = Tensor(spec, raw[offset:offset+spec.nbytes])
        offset += spec.nbytes
    return values


@dataclass(frozen=True, slots=True)
class Package:
    """Reproducible deployment source. A package contains no executable device images."""

    bank: Bank = field(repr=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.bank) is not Bank:
            raise InvalidIR("expected an adapter bank")
        manifest = self._manifest(self._members())
        object.__setattr__(self, "digest", hashlib.sha256(manifest).hexdigest())

    @property
    def plan(self):
        return self.bank.plan

    @property
    def dynamic(self):
        return {p.geometry.weight: self.plan.base[p.geometry.weight] for p in self.plan.layers
                if not p.geometry.constant}

    def _members(self):
        return {
            "source.json": dumps(self.plan.source),
            "adapter.json": self.plan.recipe.dumps(),
            "frozen.bin": _pack(self.dynamic, "frozen.bin"),
            "factors.bin": _pack(self.bank.values, "factors.bin"),
        }

    def describe(self):
        return {
            "bank_sha256": self.bank.digest, "plan_sha256": self.plan.digest,
            "base_sha256": fingerprint(self.plan.original),
            "frozen": _records(self.dynamic), "factors": _records(self.bank.values),
        }

    def _manifest(self, members):
        return repository.manifest_bytes(FORMAT, members, self.describe())

    def write(self, path):
        members = self._members()
        manifest = self._manifest(members)
        repository.publish(repository.create(path), members, MANIFEST, manifest)
        return self.digest

    @classmethod
    def read(cls, path, *, expected_sha256=None):
        files, raw, _ = repository.collect(path, MANIFEST, FORMAT, LIMITS,
                                            expected_sha256=expected_sha256)
        source = loads(files["source.json"])
        recipe = Recipe.loads(files["adapter.json"])
        layers = projections(source, recipe)
        needed = {p.geometry.weight: p.geometry.base for p in layers if not p.geometry.constant}
        plan = Plan(source, recipe, _unpack(files["frozen.bin"], needed))
        bank = plan.bind(_unpack(files["factors.bin"], plan.parameters))
        result = cls(bank)
        if result.digest != hashlib.sha256(raw).hexdigest():
            raise InvalidIR("adapter package differs from canonical recompilation")
        return result
