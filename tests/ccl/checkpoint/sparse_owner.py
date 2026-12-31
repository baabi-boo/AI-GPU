# SPDX-License-Identifier: Apache-2.0
"""One sparse epoch after an independent CPython process launch."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.embedding as emb
import aigpu_ccl.sparse as sp
import aigpu_drm as d


def step_rows(epoch):
    return np.array([0, epoch, epoch, 4, 5, 6, 2 * epoch, 101, 199, 100, 160], dtype="i4")


def initial():
    return (np.arange(200 * 7).reshape(200, 7) / 1024).astype("f2")


def train(vault, group, lease, epoch):
    rank = group.rank
    table = emb.Table.balanced(200, 7, group.size, dtype="f2")
    table = table.permute(reversed(range(group.size)))
    optimizer = sp.Optimizer(table, sp.Policy(sp.SGD(), rate=.125), padding=0)
    with ExitStack() as refs:
        if epoch == 1:
            local = table.local(rank)
            fields = local.extract({table.name: initial()})
            with local.upload(lease, fields) as seed:
                state = refs.enter_context(optimizer.initialize(group, seed, lease)).state
        else:
            restored = refs.enter_context(vault.restore(group, optimizer, lease, revision=epoch-1))
            state = restored.output
            if state.updates != epoch - 1:
                raise ValueError("lost sparse update history")
        ids = step_rows(epoch)[rank::group.size].copy()
        lookup = optimizer.lookup(group, state, ids)
        gradient = np.full_like(lookup.output, epoch)
        with optimizer.step(group, state, lookup, gradient, lease) as result:
            saved = vault.save(group, optimizer, result.state, expected=epoch-1,
                               label=f"epoch-{epoch}", leader=group.size-1, encoding=v.Encoding(4096))
            verified = vault.verify(group, revision=saved.entry.label, leader=0)
            np.savez(vault.path.parent / f"fields-{rank}.npz", **result.state.inspect())
            return {"identity": result.state.identity.hex(), "range": result.state.interval,
                    "payload": saved.receipt.tensor_totals.payload_bytes,
                    "files": list(verified.local.owners), "updates": result.state.updates}


def main(path, epoch, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    vault = v.Vault(path)
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            record = train(vault, group, lease, epoch)
            board.audit()
        record.update(pid=os.getpid(), calls=session.progress.completed)
        (vault.path.parent / f"report-{group.rank}.json").write_text(json.dumps(record), encoding="ascii")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), sys.argv[3])
