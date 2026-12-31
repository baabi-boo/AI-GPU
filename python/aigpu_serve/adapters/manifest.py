# SPDX-License-Identifier: Apache-2.0
"""Local adapter files and public model aliases for a single decoder endpoint."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import re
from threading import Lock
from types import MappingProxyType

from ..config import ModelConfig, read_object
from ..errors import (Closed, Conflict, InvalidModel, InvalidRequest, NotFound,
                      ResourceLimit, check, identifier, integer)
from .catalog import AdapterBank, Publication, Reference, Selection
from .factors import AdapterLimits, Blend
from .peft import load_peft


def model_id(value):
    identifier(value, "model ID", 128)
    check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]*", value)
          and all(part not in ("", ".", "..") for part in value.split("/")),
          "invalid model ID")
    return value


def _object(value, required, optional=()):
    check(isinstance(value, dict), "expected an adapter manifest object", InvalidModel)
    missing = set(required) - value.keys()
    extra = value.keys() - required - set(optional)
    check(not missing, f"missing field {min(missing, default='')}", InvalidModel)
    check(not extra, f"unrecognized field {min(extra, default='')!r}", InvalidModel)


@dataclass(frozen=True, slots=True)
class FileSpec:
    name: str
    path: Path
    fingerprint: str | None

    @classmethod
    def parse(cls, root, name, description):
        identifier(name, "private adapter id", 128)
        _object(description, {"directory"}, {"fingerprint"})
        raw = identifier(description["directory"], "adapter directory", 4096)
        relative = Path(raw)
        check(not relative.is_absolute() and ".." not in relative.parts,
              "adapter directory must be relative to the manifest", InvalidModel)
        path = (root / relative).resolve(strict=True)
        check(path.is_relative_to(root) and path.is_dir(), "invalid local adapter directory", InvalidModel)
        fingerprint = description.get("fingerprint")
        if "fingerprint" in description:
            check(isinstance(fingerprint, str) and re.fullmatch("[0-9a-f]{64}", fingerprint),
                  "invalid adapter fingerprint", InvalidModel)
        return cls(name, path, fingerprint)


@dataclass(frozen=True, slots=True)
class Budget:
    slots: int = 32
    resident_bytes: int = 2 << 30
    max_bindings: int = 4096
    limits: AdapterLimits = AdapterLimits()

    @classmethod
    def parse(cls, raw):
        _object(raw, set(), {"slots", "resident_bytes", "max_bindings", "limits"})
        limits = raw.get("limits", {})
        _object(limits, set(), set(AdapterLimits.__slots__))
        return cls(integer(raw.get("slots", 32), "adapter slots", 1, 1 << 20),
                   integer(raw.get("resident_bytes", 2 << 30), "bank budget", 1, 1 << 40),
                   integer(raw.get("max_bindings", 4096), "maximum adapter bindings", 1, 1 << 24),
                   AdapterLimits(**limits))


def _models(table, base, names, limit):
    check(isinstance(table, dict) and len(table) <= 1024, "invalid adapter model table", InvalidModel)
    used = set()
    selections = {}
    for alias, raw in table.items():
        model_id(alias)
        check(alias != base, "adapter shadows the base model", InvalidModel)
        check(isinstance(raw, list) and 1 <= len(raw) <= limit, "invalid alias mixture", InvalidModel)
        parts = []
        for part in raw:
            _object(part, {"adapter"}, {"coefficient"})
            term = Reference(part["adapter"], part.get("coefficient", 1.))
            check(term.name in names, f"alias {alias} refers to an unknown adapter", InvalidModel)
            used.add(term.name)
            parts.append(term)
        selections[alias] = Selection(tuple(parts))
    check(used == names, "manifest has unused adapters", InvalidModel)
    return MappingProxyType(selections)


@dataclass(frozen=True, slots=True)
class Manifest:
    budget: Budget
    base_model: str | None
    files: tuple[FileSpec, ...]
    aliases: MappingProxyType

    @classmethod
    def read(cls, path, base):
        try:
            root = Path(path).parent.resolve(strict=True)
            data = read_object(path)
            _object(data, {"version", "adapters", "models"}, {"budget", "base_model"})
            integer(data["version"], "manifest version", 1, 1)
            budget = Budget.parse(data.get("budget", {}))
            expected = data.get("base_model")
            if "base_model" in data:
                identifier(expected, "expected base model name", 2048)
            entries = data["adapters"]
            check(isinstance(entries, dict), "expected a map of local adapter IDs", InvalidModel)
            check(len(entries) <= budget.slots, "catalog exceeds slot count", ResourceLimit)
            aliases = _models(data["models"], base, set(entries), budget.limits.max_mix)
            files = tuple(FileSpec.parse(root, key, entries[key]) for key in sorted(entries))
            return cls(budget, expected, files, aliases)
        except (InvalidRequest, OSError, RuntimeError) as exc:
            raise InvalidModel(f"invalid adapter manifest: {exc}") from exc

    def load(self, config):
        """Check the staged set against the resident limit before publication."""
        staging = {}
        total = 0
        for entry in self.files:
            remaining = self.budget.resident_bytes - total
            check(remaining > 0, "no room for another adapter", ResourceLimit)
            limits = self.budget.limits
            bounded = replace(limits, max_bytes=min(limits.max_bytes, remaining))
            adapter = load_peft(entry.path, config, base_model=self.base_model, limits=bounded)
            # The smallest live projection needs one FP32 rank row plus
            # one output value. Reject unusable replacements before commit.
            check(4 * (adapter.rank + 1) <= limits.workspace,
                  "insufficient workspace for an adapter projection", ResourceLimit)
            if entry.fingerprint is not None:
                check(adapter.fingerprint == entry.fingerprint, "adapter fingerprint mismatch", InvalidModel)
            total += adapter.nbytes
            staging[entry.name] = adapter
        return staging


@dataclass(frozen=True, slots=True)
class Reload:
    generation: int
    added: int
    replaced: int
    removed: int
    reused: int
    models: tuple[str, ...]


class LocalModels:
    """One manifest owner. Readers access versioned aliases while weights load.

    Writers serialize file reads to bound staging cost. Alias publication
    holds a different lock for only the final compare-and-swap. A reader
    can finish a plan against the old generation, but cannot mix versions.
    """

    def __init__(self, path, base, config):
        check(isinstance(config, ModelConfig), "expected a model configuration")
        self.base = model_id(base)
        self.path = Path(path).absolute()
        self._lock = Lock()
        self._writer = Lock()
        self._closed = False
        self._generation = 0
        self._aliases = {}
        self._revisions = {}
        self._config = config
        manifest = Manifest.read(self.path, self.base)
        self._budget = manifest.budget
        self._expected = manifest.base_model
        self._bank = AdapterBank(config, base_model=self._expected, slots=self._budget.slots,
                                 byte_limit=self._budget.resident_bytes,
                                 max_bindings=self._budget.max_bindings, limits=self._budget.limits)
        self._install(manifest)

    @property
    def bank(self):
        """Borrow this bank for engine admission. Only the manifest owns publications."""
        return self._bank

    @property
    def generation(self):
        with self._lock:
            return self._generation

    def __copy__(self):
        raise TypeError("model manifest owns a live adapter bank")

    def __deepcopy__(self, memo):
        return self.__copy__()

    def _ensure(self):
        check(not self._closed, "model catalog closed", Closed)

    def _install(self, manifest):
        check(manifest.budget == self._budget, "changing adapter budgets requires restart", InvalidModel)
        check(manifest.base_model == self._expected, "changing the base model requires restart", InvalidModel)
        staged = manifest.load(self._config)
        # Materialize each alias once before changing any visible version.
        # Check coefficients against the actual rank-dependent scaling.
        for selection in manifest.aliases.values():
            Blend(((staged[t.name], t.coefficient) for t in selection.terms), limits=self._budget.limits)
        with self._lock:
            self._ensure()
            old = self._revisions
            check(old == {r.name: r for r in self._bank.list()},
                  "manifest does not own all bank revisions", Conflict)
            removed = old.keys() - staged.keys()
            revisions = {name: old[name] for name, data in staged.items()
                         if name in old and data.fingerprint == old[name].fingerprint}
            reused = len(revisions)
            changes = [Publication(key, None, old[key].version) for key in sorted(removed)]
            for name, data in staged.items():
                if name not in revisions:
                    previous = old[name].version if name in old else 0
                    changes.append(Publication(name, data, previous))
            if changes:
                updated = self._bank.commit(changes)
                revisions.update((r.name, r) for r in updated if r is not None)
            added = len(staged.keys() - old.keys())
            self._revisions = revisions
            self._aliases = manifest.aliases
            self._generation += 1
            return Reload(self._generation, added, len(staged) - added - reused, len(removed), reused,
                          tuple(sorted(self._aliases)))

    def reload(self):
        """Load the full local manifest. Failures preserve every published alias."""
        with self._writer:
            with self._lock:
                self._ensure()
            return self._install(Manifest.read(self.path, self.base))

    def resolve(self, model):
        check(isinstance(model, str), "missing model ID")
        with self._lock:
            self._ensure()
            if model == self.base:
                return None
            entry = self._aliases.get(model)
            check(entry is not None, "unknown model", NotFound)
            # Version the plan here. A replacement before the model worker
            # accepts a queued plan must fail closed instead of using new data.
            return Selection(tuple(self._revisions[t.name].reference(coefficient=t.coefficient)
                                   for t in entry.terms))

    def names(self):
        with self._lock:
            self._ensure()
            return (self.base, *sorted(self._aliases))

    def summary(self):
        """Local diagnostics, never disclosing checkpoint paths or factor values."""
        with self._lock:
            self._ensure()
            snapshot = self._bank.snapshot()
            return {
                "generation": self._generation,
                "resident_bytes": snapshot.resident_bytes,
                "resident_limit": self._budget.resident_bytes,
                "retired_bytes": snapshot.retired_bytes,
                "slots": self._budget.slots,
                "adapters": snapshot.visible,
                "models": [
                    {"id": name, "terms": len(self._aliases[name].terms),
                     "versions": [self._revisions[t.name].version for t in self._aliases[name].terms]}
                    for name in sorted(self._aliases)
                ],
            }

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._aliases = {}
                self._revisions.clear()
                self._bank.close()

    def __enter__(self):
        with self._lock:
            self._ensure()
        return self

    def __exit__(self, *exc):
        self.close()
