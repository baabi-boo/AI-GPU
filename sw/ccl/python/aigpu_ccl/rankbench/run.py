# SPDX-License-Identifier: Apache-2.0
"""Local process orchestration with explicit restart barriers and durable cursor checks."""

from __future__ import annotations

from dataclasses import asdict
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from aigpu_drm import Runtime

from .. import _transport
from .._util import instance, integer
from ..checkpoint import Conflict, Retention, Schema, Vault
from ..launcher import Job
from ..sparse.layout import LIMIT
from . import delivery, exchange, results
from .continuity import Boundary
from .input import serialize
from .planning import plan


def status(vault, *, audit=False):
    """Observe retained revisions. The optional audit verifies each retained owner file."""
    instance(vault, Vault, "vault")
    if type(audit) is not bool:
        raise TypeError("audit must be a bool")
    checked = vault.audit() if audit else None
    catalog = checked.catalog if checked else vault.catalog()
    revisions = []
    for item in catalog.entries:
        revisions.append({
            "revision": item.number, "generation": item.generation, "label": item.label,
            "kind": item.kind, "ranks": item.ranks, "timestamp_ns": item.timestamp_ns,
            "owners": list(item.parts()), "stored": item.bytes, "logical": item.logical,
            "manifest": item.manifest_bytes,
        })
    result = {"vault_id": vault.identity.hex(), "generation": catalog.generation,
              "earliest": catalog.earliest, "latest": catalog.latest, "bytes": catalog.bytes,
              "retention": asdict(catalog.policy), "revisions": revisions}
    if checked is not None:
        result["audit"] = {
            "files": checked.files, "logical": checked.logical, "frames": checked.frames,
            "compressed": checked.compressed, "orphan_bytes": checked.orphan_bytes,
            "orphans": len(checked.orphans),
        }
    return result


def _environment(study):
    """Require requested backends up front so a missing library cannot create an empty vault."""
    for name in ("AIGPU_CCL_LIBRARY", "AIGPU_DRM_LIB"):
        if not os.environ.get(name):
            raise ValueError(f"set {name} to a configured shared library")
    _transport.library(os.environ["AIGPU_CCL_LIBRARY"])
    Runtime(os.environ["AIGPU_DRM_LIB"])
    return delivery.preflight(study)


def _expected(ticket, trainer, vault):
    catalog = vault.catalog()
    catalog.guard(ticket.generation)
    if catalog.latest != ticket.expected:
        raise Conflict("unexpected checkpoint tip")
    if not ticket.expected:
        return ()
    label = trainer.label(ticket.updates)
    if catalog.lookup().label != label:
        raise Conflict("checkpoint tip does not match the requested training recipe and cursor")
    previous = vault.inspect(label, generation=ticket.generation)
    previous.schema.check(Schema.optimizer(trainer.optimizer))
    return vault.estimate(trainer.optimizer.layout.storage, revision=label, generation=ticket.generation)


def _ticket(directory, trainer, program, stage, vault, revision, generation, epoch, previous,
            installations):
    if trainer.identity.hex() != program.trainer_id:
        raise ValueError("trainer identity changed after planning")
    receipt = None if stage.scoring is None else installations[stage.scoring.policy.backend]
    ticket = exchange.Ticket(stage.ordinal, epoch, stage.first_update, revision, generation,
                             str(vault.path), vault.identity.hex(), program.trainer_id,
                             program.corpus_id, program.sessions, program.events, previous, receipt)
    return ticket, exchange.launch(directory, ticket)


def _report(settings, directory, ticket, stage, trainer, vault, expected):
    workers = delivery.workers(directory, ticket, len(stage.owners))
    limits = settings.limits
    with Job.launch(workers, ticket.epoch, socket_bytes=limits.socket_bytes) as job:
        completed = job.wait(limits.phase_ms).check()
    return results.group(directory, ticket, stage, completed, settings, trainer, vault, expected)


class Interrupted(RuntimeError):
    """An unsuccessful group may already have published a durable revision.

    The catalog must be checked before resubmission. The observation
    here is best effort and can itself fail after an I/O error.
    """

    def __init__(self, stage, trainer, vault, cause):
        self.ordinal = stage.ordinal
        self.before = stage.first_update
        self.after = stage.next_update
        self.label = trainer.label(stage.next_update)
        try:
            self.catalog = vault.catalog()
            tip = self.catalog.latest
            generation = self.catalog.generation
            detail = f"observed revision {tip}, generation {generation}"
            if tip and self.catalog.lookup().label == self.label:
                detail += f", matching update {self.after}"
        except (ValueError, RuntimeError, OSError):
            self.catalog = None
            detail = "checkpoint catalog unavailable"
        super().__init__(f"phase {stage.ordinal} failed ({cause}), {detail}")


def _execute(study, corpus, vault, program, epoch, catalog, previous, installations):
    started = perf_counter_ns()
    entries = []
    revision, serial = catalog.latest, catalog.generation
    with TemporaryDirectory(prefix="aigpu-rankbench-") as tmp:
        directory = Path(tmp).absolute()
        exchange.stage(directory, study, corpus)
        for stage in program.phases:
            trainer = study.trainer(corpus, stage.ordinal)
            ticket, work = _ticket(directory, trainer, program, stage, vault, revision, serial,
                                   epoch + stage.ordinal, previous, installations)
            expected = _expected(ticket, trainer, vault)
            try:
                data = _report(study, work, ticket, stage, trainer, vault, expected)
            except Exception as error:
                raise Interrupted(stage, trainer, vault, error) from error
            revision, serial = data["revision"], data["generation"]
            latest = data.get("after", data["before"])
            previous = Boundary(**latest["boundary"])
            entries.append(data)
    return results.assemble(study, program, vault, entries, perf_counter_ns() - started)


def _preflight(study, corpus, updates, epoch):
    program = plan(study, corpus, updates=updates)
    first = integer(epoch, "first epoch", LIMIT - len(program.phases) + 1, 1)
    serialize(study)
    return program, first, _environment(study)


def run(study, corpus, path, *, retention=Retention(), epoch=1):
    """Create a new private vault and execute the full sequence of groups."""
    program, first, installations = _preflight(study, corpus, 0, epoch)
    vault = Vault.create(path, policy=retention)
    return _execute(study, corpus, vault, program, first, vault.catalog(), None, installations)


def resume(study, corpus, vault, *, updates, generation, boundary=None, epoch=1):
    """Continue at an exact observed tip, optionally checking a previous full bit observation.

    Zero updates allow initialization only in an empty directory
    left behind by an interrupted first group. There is no rewind.
    """
    instance(vault, Vault, "vault")
    if boundary is not None:
        instance(boundary, Boundary, "boundary")
    serial = integer(generation, "repository generation", LIMIT)
    program, first, installations = _preflight(study, corpus, updates, epoch)
    catalog = vault.catalog()
    catalog.guard(serial)
    if bool(catalog.latest) != bool(program.first_update):
        raise Conflict("only an empty repository can start at update zero")
    if not catalog.latest and boundary is not None:
        raise ValueError("cannot compare a previous observation in an empty checkpoint repository")
    return _execute(study, corpus, vault, program, first, catalog, boundary, installations)
