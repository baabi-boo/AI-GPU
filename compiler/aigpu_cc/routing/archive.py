# SPDX-License-Identifier: Apache-2.0
"""Reproducible routing deployment with one copy of the source graph and frozen base."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import hashlib

from .. import adapters
from ..adapters.config import _fields
from ..adapters.geometry import projections
from ..adapters.package import _unpack
from ..ir import InvalidIR, Tensor, dumps, loads
from ..ir.codec import MAX_DOCUMENT, decode_json, encode_json
from ..ir.types import check_name, integer
from ..reference import Limits
from ..rv64 import repository
from .layout import BASE, Policy
from .resident import Model


FORMAT = "aigpu.routing.archive.v1"
MANIFEST = "deployment.json"
_FILES = {
    "source.json": MAX_DOCUMENT,
    "routing.json": 8 << 20,
    "base.bin": MAX_DOCUMENT*3//4,
    "slots.bin": 128 << 20,
}
_MAX_EXPANDED = 512 << 20
_MAX_NODES = 262144


def _policy(spec):
    args = dict(_fields(Policy, spec))
    args["limits"] = Limits(**_fields(Limits, args["limits"]))
    return Policy(**args)


def _admit(policy, count):
    """Portable models can tighten the default admission limits, never raise them."""
    ordinary = Policy()
    for name in ("max_slots", "max_table_bytes", "max_indices", "max_nodes", "max_pack_work"):
        if getattr(policy, name) > getattr(ordinary, name):
            raise InvalidIR(f"archive cannot increase {name}")
    for name in Limits.__slots__:
        if getattr(policy.limits, name) > getattr(ordinary.limits, name):
            raise InvalidIR(f"archive cannot increase interpreter {name}")
    integer(count, "adapter packages", 1, policy.max_slots)


def _charge(cost, plan):
    """Bound aggregate revalidation including repeated visits to shared base constants."""
    payload, nodes = cost
    payload += sum(c.type.nbytes for c in plan.original.constants) + plan.parameter_bytes
    if payload > _MAX_EXPANDED:
        raise InvalidIR("aggregate source and parameter volumes exceed the archive limit")
    nodes += sum(len(g.nodes) for g in (plan.original, plan.inference, plan.training, plan.merge))
    if nodes > _MAX_NODES:
        raise InvalidIR("aggregate source and derived graphs exceed the archive node limit")
    return payload, nodes


def load_packages(paths, *, pins=None, policy=Policy()):
    """Read independently packaged slots with optional caller-supplied package identities."""
    if not isinstance(paths, Mapping) or type(policy) is not Policy:
        raise InvalidIR("expected named package directories and a routing policy")
    _admit(policy, len(paths))
    if pins is not None and (not isinstance(pins, Mapping) or set(pins) != set(paths)
                             or not all(type(v) is str for v in pins.values())):
        raise InvalidIR("pin every package digest or none")
    for name in paths:
        if check_name(name, "slot label") == BASE:
            raise InvalidIR("the base label is reserved")
    cost = 0, 0
    banks = {}
    for label in sorted(paths):
        expected = None if pins is None else pins[label]
        bank = adapters.Package.read(paths[label], expected_sha256=expected).bank
        cost = _charge(cost, bank.plan)
        banks[label] = bank
    return banks


def _prepare(model):
    first = next(iter(model.banks.values())).plan
    _admit(model.plan.policy, len(model.banks))
    cost = 0, 0
    slot_bytes = 0
    for bank in model.banks.values():
        if bank.plan.source != first.source:
            raise InvalidIR("a shared-base archive requires identical unfrozen graph sources")
        cost = _charge(cost, bank.plan)
        slot_bytes += bank.plan.parameter_bytes
    if slot_bytes > _FILES["slots.bin"]:
        raise InvalidIR("combined adapter factor volume exceeds the archive limit")
    return first, cost


def _config(model):
    return {
        "recipes": {name: bank.plan.recipe.describe() for name, bank in model.banks.items()},
        "policy": asdict(model.plan.policy),
        "groups": {site: c.name for site, c in model.plan.site_control.items()},
        "reserves": {t.geometry.weight: t.rank for t in model.plan.tables if not t.materialized},
    }


def _bank_data(bank):
    return (bank.values[k].data for k in sorted(bank.values))


def _members(model, first):
    settings = encode_json(_config(model))
    if len(settings) > _FILES["routing.json"]:
        raise InvalidIR("archive recipe declarations exceed their size limit")
    dynamic = sorted(p.geometry.weight for p in first.layers if not p.geometry.constant)
    return {
        "source.json": dumps(first.source),
        "base.bin": b"".join(first.base[k].data for k in dynamic),
        "routing.json": settings,
        "slots.bin": b"".join(data for bank in model.banks.values() for data in _bank_data(bank)),
    }


def _bind(plan, raw, offset):
    stop = offset+plan.parameter_bytes
    if stop > len(raw):
        raise InvalidIR("truncated factor payload")
    tensors = {}
    for key, spec in sorted(plan.parameters.items()):
        tensors[key] = Tensor(spec, raw[offset:offset+spec.nbytes])
        offset += spec.nbytes
    return plan.bind(tensors), stop


def _rebuild(files):
    options = decode_json(files["routing.json"], limit=_FILES["routing.json"])
    if type(options) is not dict or set(options) != {"recipes", "policy", "groups", "reserves"}:
        raise InvalidIR("malformed deployment settings")
    if any(type(options[key]) is not dict for key in options):
        raise InvalidIR("expected object-valued deployment settings")
    policy = _policy(options["policy"])
    records = options["recipes"]
    _admit(policy, len(records))
    source = loads(files["source.json"])
    banks = {}
    frozen = None
    cost = 0, 0
    offset = 0
    raw = files["slots.bin"]
    for label in sorted(records):
        if check_name(label, "slot label") == BASE:
            raise InvalidIR("the base label is reserved")
        try:
            recipe = adapters.Recipe.loads(encode_json(records[label]))
        except (ValueError, RecursionError) as exc:
            raise InvalidIR(f"{label}: invalid adapter recipe") from exc
        if frozen is None:
            types = {p.geometry.weight: p.geometry.base for p in projections(source, recipe)
                     if not p.geometry.constant}
            frozen = _unpack(files["base.bin"], types)
        plan = adapters.Plan(source, recipe, frozen)
        cost = _charge(cost, plan)
        banks[label], offset = _bind(plan, raw, offset)
    if offset != len(raw):
        raise InvalidIR("trailing factor bytes")
    return Model.build(banks, policy=policy, groups=options["groups"], reserves=options["reserves"])


@dataclass(frozen=True, slots=True)
class Archive:
    """The packed tables and graph must be reproducible solely from labeled source data."""

    model: Model = field(repr=False)
    expanded_bytes: int = field(init=False)
    expanded_nodes: int = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.model) is not Model:
            raise InvalidIR("expected an immutable resident adapter model")
        first, (volume, nodes) = _prepare(self.model)
        object.__setattr__(self, "expanded_bytes", volume)
        object.__setattr__(self, "expanded_nodes", nodes)
        manifest = self._manifest(_members(self.model, first))
        object.__setattr__(self, "digest", hashlib.sha256(manifest).hexdigest())

    def describe(self):
        return {
            "model_sha256": self.model.digest,
            "model": self.model.describe(), "plan": self.model.plan.describe(),
            "expanded_bytes": self.expanded_bytes, "expanded_nodes": self.expanded_nodes,
        }

    def _manifest(self, files):
        return repository.manifest_bytes(FORMAT, files, self.describe())

    def write(self, path):
        first = next(iter(self.model.banks.values())).plan
        files = _members(self.model, first)
        metadata = self._manifest(files)
        repository.publish(repository.create(path), files, MANIFEST, metadata)
        return self.digest

    @classmethod
    def read(cls, path, *, expected_sha256=None):
        files, raw, _ = repository.collect(path, MANIFEST, FORMAT, _FILES,
                                            expected_sha256=expected_sha256)
        result = cls(_rebuild(files))
        if result.digest != hashlib.sha256(raw).hexdigest():
            raise InvalidIR("routing archive differs from canonical recompilation")
        return result
