# SPDX-License-Identifier: Apache-2.0
"""Trusted child process for one row owner and source rank."""

from __future__ import annotations

from dataclasses import asdict
import os
from pathlib import Path
import sys
from time import perf_counter_ns

from aigpu_drm import Runtime

from ..group import Group
from ..session import Session
from . import continuity, delivery, exchange, scoring, telemetry


class Member:
    """One independent software board and a fresh private collective session."""

    def __init__(self, group, ticket, study, trainer, lease, vault, resources):
        self.group = group
        self.ticket = ticket
        self.study = study
        self.trainer = trainer
        self.resources = resources
        self.lease = lease
        self.vault = vault
        self.phase = study.phases[ticket.ordinal]
        self.limits = study.limits
        self.recorder = telemetry.Recorder(group.session)
        self.learning = telemetry.Learning(ticket.updates)
        self.scans = scoring.Recorder(ticket.installation)
        self.local = {}
        self.shared = {}
        self.generation = ticket.generation
        self.revision = ticket.expected

    def _start(self):
        options = self.study.model
        settings = {"budget": self.limits.budget, "call": self.limits.call}
        start = perf_counter_ns()
        if self.revision:
            with self.trainer.restore(self.group, self.lease, self.vault, updates=self.ticket.updates,
                                      generation=self.generation, leader=self.phase.leader,
                                      **settings) as result:
                self.recorder.record("restore", result.receipt, start)
                if result.entry.number != self.revision:
                    raise ValueError("launch does not name the latest checkpoint")
                self.local["recovery"] = telemetry.recovery(result.cost)
                return result.output.retain()
        with self.trainer.initialize(self.group, self.lease, seed=options.initial_seed,
                                     radius=options.radius, **settings) as result:
            self.recorder.record("initialize", result.receipt, start)
            if result.state.updates:
                raise RuntimeError("initialization did not reset the cursor")
            return result.state.retain()

    def _observe(self, name, state, expected):
        start = perf_counter_ns()
        fingerprint, receipt = continuity.state(
            self.group, self.trainer, state, expected.state if expected else None, self.limits)
        self.recorder.record(name + "_state", receipt, start)
        start = perf_counter_ns()
        checked = self.trainer.evaluate(
            self.group, state, cutoffs=self.study.cutoffs, capacity=self.study.capacity, keep=True,
            resources=self.resources, budget=self.limits.budget, call=self.limits.call)
        self.recorder.record(name + "_evaluate", checked.receipt, start)
        for batch in checked.result.rounds:
            self.scans.add(name, batch.search)
        start = perf_counter_ns()
        outputs, receipt = continuity.answers(
            self.group, self.trainer, checked, expected.answers if expected else None, self.limits)
        self.recorder.record(name + "_answers", receipt, start)
        self.local[name] = {
            "start": checked.start,
            "stop": checked.stop,
            "products": checked.result.products,
            "impressions": int(checked.result.impressions),
            "rounds": len(checked.result.rounds),
            "context_items": int(checked.encoding.tokens),
            "context_issued": int(checked.encoding.distinct),
            "context_requests": int(checked.encoding.traffic.inbound),
            "context_fetches": int(checked.encoding.owner_rows),
            "context_occurrences": int(checked.encoding.owner_occurrences),
            "candidates_sent": sum(int(item.search.candidates_sent) for item in checked.result.rounds),
            "candidates_received": sum(int(item.search.candidates_received) for item in checked.result.rounds),
            "exposure_bytes": int(checked.result.exposure_bytes),
        }
        self.shared[name] = {
            "boundary": asdict(continuity.Boundary(fingerprint, outputs)),
            "updates": state.updates,
            "quality": checked.report.as_dict(),
        }

    def _save(self, state):
        start = perf_counter_ns()
        saved = self.trainer.save(self.group, state, self.vault, expected=self.revision,
                                  generation=self.generation, leader=self.phase.leader,
                                  encoding=self.study.encoding, budget=self.limits.budget,
                                  call=self.limits.call)
        self.recorder.record("save", saved.receipt, start)
        self.revision += 1
        self.generation += 1
        if (saved.entry.number, saved.entry.generation) != (self.revision, self.generation):
            raise ValueError("unexpected publication sequence")
        self.local["written"] = saved.part.stored
        self.local["cleanup_pending"] = len(saved.deferred)

    def _verify(self):
        start = perf_counter_ns()
        verified = self.vault.verify(self.group, revision=self.revision, generation=self.generation,
                                     leader=self.phase.leader, budget=self.limits.budget,
                                     call=self.limits.call)
        self.recorder.record("verify", verified.receipt, start)
        self.local["verification"] = telemetry.verification(verified)
        self.shared["revision"] = self.revision
        self.shared["generation"] = self.generation
        self.shared["label"] = verified.entry.label
        self.shared["manifest_bytes"] = verified.entry.manifest_bytes
        self.shared["checkpoint_bytes"] = verified.entry.bytes
        self.shared["optimizer_bytes"] = verified.entry.logical
        self.shared["checkpoint_frames"] = verified.frames
        self.shared["compressed_frames"] = verified.compressed_frames

    def _update(self, current):
        start = perf_counter_ns()
        with self.trainer.step(self.group, current, self.lease, resources=self.resources,
                               budget=self.limits.budget, call=self.limits.call) as step:
            self.recorder.record("train", step.receipt, start)
            self.learning.add(step)
            self.scans.add("train", step.activity.search)
            return step.state.retain()

    def run(self):
        current = self._start()
        try:
            self._observe("before", current, self.ticket.boundary)
            if self.phase.updates:
                for _ in range(self.phase.updates):
                    previous, current = current, self._update(current)
                    previous.close()
                self._observe("after", current, None)
                self._save(current)
            self._verify()
        finally:
            current.close()
        self.local["activity"] = self.learning.local.as_dict()
        self.local["cache"] = asdict(self.group.cache)
        self.local["operations"] = self.recorder.finish()
        self.shared["training"] = self.learning.finish()
        self.scans.publish(self.local, self.shared)
        return {
            "rank": self.group.rank,
            "pid": os.getpid(),
            "epoch": self.group.session.epoch,
            "trainer": self.trainer.identity.hex(),
            "interval": self.trainer.table.interval(self.group.rank),
            "agreed": self.shared,
            "local": self.local,
        }


def run(directory, startup, *, child=False):
    ticket, study, trainer = exchange.join(directory)
    if child and ticket.installation is not None:
        # The parent may be emitting a single machine-readable JSON
        # document. Route late native printf output to stderr through
        # process exit, including queued simulator diagnostics.
        os.dup2(2, 1)
    vault = ticket.open()
    runtime = Runtime(os.environ["AIGPU_DRM_LIB"])
    with Session.join(startup) as session, Group(session) as group:
        if session.epoch != ticket.epoch or group.size != trainer.table.size:
            raise ValueError("private session does not match the requested experiment")
        with delivery.resources(study, ticket) as resources, runtime.mock() as board:
            with board.open() as file, file.reserve(study.limits.quota) as lease:
                member = Member(group, ticket, study, trainer, lease, vault, resources)
                record = member.run()
                board.audit()
            board.audit()
        exchange.publish(directory, group.rank, record)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], child=True)
