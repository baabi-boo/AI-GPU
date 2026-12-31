# SPDX-License-Identifier: Apache-2.0
"""Train tied row embeddings for a small graph over separate CPython worker processes."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.sparse as sp
import aigpu_drm as d
import aigpu_drm.store as st


def graph():
    # Multiple edges refer to the same rows. Row 8 is intentionally
    # absent so the restart must preserve cold model data.
    source = np.array([0, 1, 3, 5, 1, 4, 1, 2, 0, 6, 0, 7])
    target = np.array([3, 4, 7, 1, 4, 2, 0, 5, 1, 0, 3, 7])
    truth = np.array([1, -1, 1, .5, .25, 1, .25, 1, -.5, .5, 1, -.5], "f4")
    return source, target, truth


def initial():
    return np.arange(-13, 14, dtype="f4").reshape(9, 3) / 32


def train(group, lease, runtime, folder, mode):
    rank = group.rank
    first = mode == "first"
    table = emb.Table.balanced(9, 3, group.size)
    if not first:
        table = table.permute([1, 0])
    plan = sp.Optimizer(table, sp.Policy(sp.SGD(.5), rate=.125))
    source, target, y = (field[rank::group.size] for field in graph())
    with ExitStack() as refs:
        if first:
            local = table.local(rank)
            fields = local.extract({table.name: initial()})
            with local.upload(lease, fields) as shard:
                active = refs.enter_context(plan.initialize(group, shard, lease))
        else:
            store = st.Store(runtime, folder / "history") if rank == 0 else None
            active = refs.enter_context(plan.restore(group, lease, store=store, revision="epoch"))
        for _ in range(2):
            lhs = plan.lookup(group, active.state, source.copy())
            rhs = plan.lookup(group, active.state, target.copy())
            error = (np.sum(lhs.output * rhs.output, axis=1) - y) / 12
            seeds = [(lhs, error[:, None] * rhs.output), (rhs, error[:, None] * lhs.output)]
            candidate = plan.step_many(group, active.state, seeds, lease, average=False)
            active.close()
            active = refs.enter_context(candidate)
            if active.observation.touched != 8 or not active.observation.applied:
                raise RuntimeError("incomplete sparse training step")
        if first:
            options = {}
            if rank == 1:
                options.update(store=st.Store.create(runtime, folder / "history"), scratch=lease)
            plan.save(group, active.state, root=1, expected=0, label="epoch", **options)
        np.savez(folder / f"{mode}-{rank}.npz", **active.state.inspect())
        return {"interval": active.state.interval, "identity": active.state.identity.hex(),
                "steps": active.state.updates, "pid": os.getpid()}


def main(mode, folder, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            result = train(group, lease, runtime, folder, mode)
            board.audit()
        result["calls"] = session.progress.completed
        path = folder / f"{mode}-{group.rank}.json"
        path.write_text(json.dumps(result), encoding="ascii")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
