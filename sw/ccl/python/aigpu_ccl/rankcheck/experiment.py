# SPDX-License-Identifier: Apache-2.0
"""Sequential, process-isolated execution and independent offline record validation."""

from __future__ import annotations

from pathlib import Path

from .. import rankbench, rankplan
from ..rankbench.run import _environment
from . import archive, trial
from .compare import Collector
from .planning import plan, reconstruct
from .protocol import Protocol


class Interrupted(RuntimeError):
    """A private archive can contain durable checkpoints despite a failed measurement."""

    def __init__(self, directory, stage, completed, error):
        self.directory = directory
        self.stage = stage
        self.completed = tuple(completed)
        super().__init__(f"experiment failed at {stage} in {directory} ({error})")


def _launch(prepared, start, slot, path):
    study = prepared.advice.proposed if slot.optimized else prepared.advice.baseline
    retention = prepared.envelope.retention(slot)
    if start is None:
        return rankbench.run(study, prepared.corpus, path, retention=retention, epoch=slot.epoch)
    copied = start.point.branch(path, policy=retention)
    return rankbench.resume(study, prepared.corpus, copied.vault, updates=start.updates,
                            generation=copied.tip.generation, boundary=start.boundary,
                            epoch=slot.epoch)


def _pairs(prepared, ledger, produce, start=None):
    collector = Collector(prepared, ledger)
    completed = []
    stage = "experiment plan"
    try:
        if produce:
            ledger.store(archive.PLAN, prepared.json())
        trials = []
        for slot in prepared.envelope.slots:
            path = ledger.root / slot.name
            name = slot.name + ".json"
            if produce:
                stage = f"execution {slot.name}"
                document = _launch(prepared, start, slot, path).json()
                stage = f"receipt {slot.name}"
                ledger.store(name, document)
            else:
                document = ledger.load(name)
            stage = f"verification {slot.name}"
            trials.append(trial.verify(prepared, slot, path, document))
            del document
            completed.append(slot)
            if slot.position:
                stage = f"comparison {slot.index}"
                collector.add(*trials)
                trials.clear()
        stage = "summary"
        return collector.finish()
    except Exception as error:
        if produce:
            raise Interrupted(ledger.root, stage, completed, error) from error
        raise


def execute(prepared, directory, start):
    prepared.check(start)
    directory = Path(directory).absolute()
    if start is not None:
        if directory.parent.resolve(strict=True).is_relative_to(start.point.vault.path.resolve()):
            raise ValueError("output must be outside the source vault")
    _environment(prepared.advice.baseline)
    ledger = archive.Writer(directory, prepared.protocol)
    return _pairs(prepared, ledger, True, start)


def run(study, corpus, directory, *, policy=rankplan.Policy(), start=None, protocol=Protocol()):
    """Preflight and execute an experiment against a rankplan recommendation."""
    prepared = plan(study, corpus, policy=policy, start=start, protocol=protocol)
    return execute(prepared, directory, start)


def audit(directory, sessions, *, expected=None):
    """Recompute an archive report. No process group or original restart source is needed.

    Supply the same Sessions object or a text file with the original
    sequences. An optional pinned digest belongs to the completed
    Report.json() string, before any trailing command line newline.
    """
    try:
        ledger = archive.Reader(directory, expected)
        prepared = reconstruct(ledger.load(archive.PLAN), sessions)
        ledger.limit(prepared.protocol)
        return _pairs(prepared, ledger, False)
    except (IndexError, KeyError, TypeError, AttributeError, ZeroDivisionError) as error:
        raise ValueError(f"malformed paired experiment record ({error})") from error
