# SPDX-License-Identifier: Apache-2.0
"""Immutable resident models and atomic bank publication for concurrent serving."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
from threading import Lock
from types import MappingProxyType

from ..adapters import Bank
from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from .layout import validate_banks
from .packing import pack
from .plan import Plan


@dataclass(frozen=True, slots=True, init=False)
class Model:
    """One packed image. Requests retain a strong reference through execution."""

    plan: Plan = field(repr=False)
    banks: Mapping[str, Bank] = field(repr=False)
    parameters: Mapping[str, Tensor] = field(repr=False)
    packing_work: int
    digest: str

    def __init__(self, plan, banks):
        if type(plan) is not Plan:
            raise InvalidIR("expected a compiled routing plan")
        ordered = validate_banks(banks, plan.policy)
        data, work = pack(plan, ordered)
        object.__setattr__(self, "plan", plan)
        object.__setattr__(self, "banks", MappingProxyType(ordered))
        object.__setattr__(self, "parameters", MappingProxyType(data))
        object.__setattr__(self, "packing_work", work)
        key = hashlib.sha256(encode_json(self.describe())).hexdigest()
        object.__setattr__(self, "digest", key)

    @classmethod
    def build(cls, banks, **options):
        """Construct a new static layout and bind the initial named adapter set."""
        return cls(Plan(banks, **options), banks)

    def request(self, arguments, routes):
        from .request import Request
        return Request(self, arguments, routes)

    def specialized(self):
        """Embed the table inputs, leaving only source operands and routing indices."""
        return self.plan.graph.specialize(self.parameters)

    def replace(self, updates):
        """Prepare a replacement without changing existing payloads or graph identities."""
        if not isinstance(updates, Mapping) or not updates or not set(updates) <= self.banks.keys():
            raise InvalidIR("replace one or more existing non-base labels")
        return Model(self.plan, {**self.banks, **updates})

    def describe(self):
        return {
            "format": "aigpu.routing.model.v1", "plan_sha256": self.plan.digest,
            "bank_sha256": {label: bank.digest for label, bank in self.banks.items()},
            "table_sha256": {key: tensor.digest() for key, tensor in self.parameters.items()},
            "packing_work": self.packing_work, "packed_bytes": self.plan.table_bytes,
            "source_factor_bytes": sum(bank.plan.parameter_bytes for bank in self.banks.values()),
        }

    def write_tables(self, directory, *, max_shard_bytes=2 << 30):
        """Export table ports separately for reuse across multiple request inputs."""
        from ..frontend import write_checkpoint
        metadata = {"plan_sha256": self.plan.digest, "model_sha256": self.digest}
        return write_checkpoint(directory, self.parameters, max_shard_bytes=max_shard_bytes,
                                metadata=metadata)


@dataclass(frozen=True, slots=True)
class Revision:
    generation: int
    model: Model = field(repr=False)

    def describe(self):
        return {"generation": self.generation, "model_sha256": self.model.digest}


class StaleRevision(RuntimeError):
    """A prepared publication lost its race with another writer."""


class Registry:
    """Compare-and-swap complete slot sets. No lock is held during packing or inference.

    The revision instance identifies a particular publication, even
    when the same bank contents have subsequently been restored.
    """

    __slots__ = ("_lock", "_current")

    def __init__(self, model):
        if type(model) is not Model:
            raise InvalidIR("expected a checked resident model")
        self._lock = Lock()
        self._current = Revision(0, model)

    def read(self):
        with self._lock:
            return self._current

    def publish(self, previous, replacement):
        if (type(previous) is not Revision or type(replacement) is not Model
                or type(previous.model) is not Model or replacement.plan is not previous.model.plan):
            raise InvalidIR("replacement must preserve the existing compiled plan")
        with self._lock:
            if self._current is not previous:
                raise StaleRevision("adapter revision changed before publication")
            self._current = Revision(previous.generation+1, replacement)
            return self._current

    def replace(self, previous, updates):
        if self.read() is not previous:
            raise StaleRevision("adapter revision changed before packing")
        return self.publish(previous, previous.model.replace(updates))
