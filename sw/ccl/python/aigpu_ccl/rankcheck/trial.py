# SPDX-License-Identifier: Apache-2.0
"""Check a measured trial against its plan, retained revisions and process receipts."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .. import checkpoint as cp
from .. import rankbench
from ..rankbench import results, scoring
from ..rankbench.continuity import digest
from ..rankbench.input import decode, encode
from .archive import fingerprint
from .protocol import Slot
from .statistics import Observation


def _require(condition, what):
    if not condition:
        raise ValueError(f"paired measurement violates {what}")


def _match(row, **expected):
    for key, value in expected.items():
        _require(encode(row[key]) == encode(value), key)


def _catalog(plan, slot, vault):
    checked = vault.audit()
    catalog = checked.catalog
    _require(not checked.orphans, "private vault contents")
    targets = plan.envelope.branch(slot)
    _require(len(catalog.entries) == len(targets), "retention count")
    _require(catalog.policy == plan.envelope.retention(slot), "retention policy")
    _require(catalog.generation == targets[-1].generation, "final generation")
    if plan.origin:
        _require(catalog.entries[0] == plan.origin.entry, "preserved restart")
    for target, entry in zip(targets, catalog.entries, strict=True):
        target.check(entry)
    return catalog


def _record(point, trainer, study, trained):
    manifest = point.inspect()
    expected = cp.Schema.optimizer(trainer.optimizer)
    manifest.schema.check(expected)
    if trained:
        _require(manifest.schema.signature() == expected.signature(), "stored owner cuts")
        _require(manifest.encoding == study.encoding, "checkpoint encoding")
    return manifest


def _counts(entries):
    for count in entries.values():
        _require(type(count) is int and count >= 0, "unsigned integer count")


def _workers(phase, row):
    """Validate rank order and fields omitted by the aggregate measurements."""
    pids = set()
    owners = row["workers"]
    _require(len(owners) == len(phase.owners), "rank count")
    _require(type(row["elapsed_ns"]) is int and row["elapsed_ns"] >= 0, "job duration")
    for rank, member in enumerate(owners):
        _match(member, rank=rank)
        pid = member["pid"]
        _require(type(pid) is int and pid > 0 and pid not in pids, "worker identity")
        pids.add(pid)
        for field in ("activity", "cache", "before"):
            _counts(member[field])
        if phase.updates:
            _counts(member["after"])
        for operation in member["operations"].values():
            _counts(operation["wall"])
            _counts(operation["traffic"])
            _counts({key: operation[key] for key in ("first", "calls", "native_ns",
                                                      "signature_bytes")})
    if phase.updates:
        training = row["training"]
        digest(training["digest"])
        _counts(training["counts"])
        for name in ("first", "last"):
            event = training[name]
            _require(0 <= event["loss"] and 0 <= event["norm"] <= training["max_gradient_norm"],
                     "training observation")
            _require(0 <= event["clip_factor"] <= 1, "gradient scaling")
        _require(0 <= training["clipped_batches"] <= phase.updates, "clipped batch count")
    return owners


def _validate_phase(plan, slot, study, phase, row, vault, catalog, point, previous):
    trainer = study.trainer(plan.corpus, phase.ordinal)
    owners = _workers(phase, row)
    scoring.validate(study, phase, owners, row)
    entry = point.entry
    _match(row, epoch=slot.epoch + phase.ordinal, revision=entry.number,
           generation=entry.generation, earliest=catalog.earliest,
           retained_bytes=sum(part.bytes for part in catalog.entries if part.number <= entry.number),
           label=trainer.label(phase.next_update), manifest_bytes=entry.manifest_bytes,
           optimizer_bytes=entry.logical, checkpoint_bytes=entry.bytes)
    expected = ()
    if phase.first_update:
        source = entry.number - int(bool(phase.updates))
        expected = vault.estimate(trainer.optimizer.layout.storage, revision=source,
                                  generation=catalog.generation)
    manifest = _record(point, trainer, study, phase.updates)
    files = results._files(phase, owners, manifest, row, expected)
    activity = results._training(phase, trainer, owners, row["training"])
    _match(row, files=files, owner_activity=activity, **results._operations(phase, owners))
    before = results._evaluation("before", phase, owners, row["before"], trainer,
                                 phase.first_update, study.cutoffs)
    if previous is not None:
        _require(before == previous, "restart continuity")
    if not phase.updates:
        return before
    return results._evaluation("after", phase, owners, row["after"], trainer,
                               phase.next_update, study.cutoffs)


def _trajectory(rows):
    """Digest only control, update and quality observations, excluding ownership and timing."""
    steps = [{"before": row["before"], "after": row.get("after"), "training": row["training"]}
             for row in rows]
    return fingerprint(encode(steps))


@dataclass(frozen=True, slots=True)
class Trial:
    slot: Slot
    vault: cp.Vault
    points: tuple[cp.Point, ...]
    phases: list
    measurements: tuple
    observation: Observation
    trajectory: str

    def describe(self):
        tip = self.points[-1].entry
        return {
            "slot": asdict(self.slot), "vault": self.slot.name,
            "vault_id": self.vault.identity.hex(), "trajectory": self.trajectory,
            "revision": tip.number, "generation": tip.generation,
            "checkpoint_bytes": sum(item.entry.bytes for item in self.points),
            "metrics": self.observation.as_dict(),
        }


def verify(plan, slot, path, text):
    """Re-derive totals from owner activity and check every retained record."""
    advice = plan.advice
    study = advice.proposed if slot.optimized else advice.baseline
    program = advice.prediction if slot.optimized else advice.original
    vault = cp.Vault(path)
    catalog = _catalog(plan, slot, vault)
    points = tuple(vault.snapshot(item.number, generation=catalog.generation)
                   for item in catalog.entries)
    report = decode(text)
    rows = report["phases"]
    _require(len(rows) == len(program.phases), "phase count")
    cursor = 0 if plan.origin else -1
    previous = plan.origin.boundary if plan.origin else None
    for row, phase in zip(rows, program.phases, strict=True):
        cursor += int(bool(phase.updates))
        previous = _validate_phase(plan, slot, study, phase, row, vault, catalog, points[cursor],
                                   previous)
    _require(cursor == len(points) - 1, "publication count")
    result = results.assemble(study, program, vault, rows, report["summary"]["elapsed_ns"])
    _require(result.json() == text, "canonical report or summary totals")
    _require(isinstance(previous, rankbench.Boundary) and result.boundary == previous,
             "final boundary")
    measured = advice.measure(result, optimized=slot.optimized)
    observation = Observation.collect(report, measured)
    return Trial(slot, vault, points, rows, measured, observation, _trajectory(rows))
