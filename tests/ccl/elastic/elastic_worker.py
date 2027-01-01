# SPDX-License-Identifier: Apache-2.0
"""Exercise a two-to-three-to-two sparse training rotation in four independent processes."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as e
import aigpu_ccl.embedding as emb
import aigpu_ccl.sparse as sp
import aigpu_drm as d


def team(workers):
    table = emb.Table.balanced(13, 3, len(workers), dtype="f2")
    return e.Cohort(sp.Optimizer(table, sp.Policy(sp.SGD(), rate=.125), padding=5), workers)


def initialize(run, lease):
    if run.group is None:
        return None
    plan = run.cohort.optimizer
    local = plan.table.local(run.rank)
    first, end = plan.table.interval(run.rank)
    values = np.arange(first * 3, end * 3, dtype="f2").reshape(-1, 3)
    with local.upload(lease, {plan.table.name: values}) as source:
        with plan.initialize(run.group, source, lease) as step:
            return step.state.retain()


def train(run, state, lease, number):
    active = run.group
    if active is None:
        return None
    rows = np.array([i for i in range(13) if i != 11], "i8")
    local = rows[active.rank::active.size].copy()
    plan = run.cohort.optimizer
    tape = plan.lookup(active, state, local)
    seeds = np.full_like(tape.output, number)
    with plan.step(active, state, tape, seeds, lease) as step:
        if step.observation.touched != 11 or step.state.updates != number:
            raise RuntimeError("incorrect sparse counters across worker rotation")
        return step.state.retain()


def exercise(group, lease):
    start = team((2, 0))
    with e.Run(group, start, 400) as run, ExitStack() as refs:
        state = initialize(run, lease)
        if state is not None:
            refs.enter_context(state)
        seen = state is not None
        total = 0
        for number, after in enumerate((team((3, 2, 0)), team((3, 0)), None), 1):
            new = train(run, state, lease, number)
            if new is not None:
                refs.enter_context(new)
                state.close()
                seen = True
            state = new
            if after is not None:
                move = run.cohort.transition(after, limits=e.Limits(window=64))
                target = lease if run.worker in after.workers else None
                change = refs.enter_context(run.advance(move, state, target))
                if change.handoff:
                    total += change.handoff.receipt.traffic.sent_payload
                if state is not None:
                    state.close()
                state = change.state
        digest = None
        if state is not None:
            np.savez("final.npz", **state.inspect())
            digest = state.identity.hex()
        return {"pid": os.getpid(), "epoch": run.epoch, "calls": group.session.progress.completed,
                "bytes": total, "standby": not seen, "digest": digest}


def main(startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            record = exercise(group, lease)
            board.audit()
    Path("receipt.json").write_text(json.dumps(record), encoding="ascii")


if __name__ == "__main__":
    main(sys.argv[1])
