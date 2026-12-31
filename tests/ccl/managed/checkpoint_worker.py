# SPDX-License-Identifier: Apache-2.0
"""Real child process on either side of a world-size-changing restart."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.store as st
from managed_case import equal, schema, tensors


def save(group, lease, runtime, folder):
    data = tensors()
    placement = m.Placement.partition(schema(data), 3, root=2)
    plan = m.Checkpoint(placement, root=2)
    local = placement.local(group.rank)
    arrays = {key: np.array_split(value, 3)[group.rank]
              for key, value in data.items() if value.ndim and value.shape[0] > group.rank}
    if group.rank == 2:
        arrays["step"] = data["step"]
    args = {}
    if group.rank == plan.root:
        args = {"store": st.Store.create(runtime, folder / "state"), "scratch": lease}
    with local.upload(lease, arrays) as source:
        saved = plan.save(group, source, expected=0, generation=0, label="last", **args)
        return saved.token, saved.receipt


def restore(group, lease, runtime, folder):
    data = tensors()
    placement = m.Placement.partition(schema(data), 2, {"kernel": -1, "bias": 0}, root=0)
    plan = m.Checkpoint(placement, root=0)
    store = st.Store(runtime, folder / "state") if group.rank == 0 else None
    expected = {key: np.array_split(data[key], 2, axis=-1)[group.rank] for key in ("kernel", "bias")}
    if group.rank == 0:
        expected.update({key: data[key] for key in ("step", "gain", "z")})
    with plan.load(group, lease, store=store, revision="last") as loaded:
        equal(expected, loaded.shard.arrays())
        return loaded.token, loaded.delivery.receipt


def main(mode, directory, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    folder = Path(directory)
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            op = {"save": save, "load": restore}[mode]
            token, receipt = op(group, lease, runtime, folder)
            board.audit()
        report = {"token": asdict(token), "calls": len(receipt.stages), "pid": os.getpid(),
                  "sent": receipt.traffic.sent_payload, "received": receipt.traffic.received_payload}
        path = folder / f"report-{mode}-{group.rank}.json"
        path.write_text(json.dumps(report), encoding="ascii")


if __name__ == "__main__":
    main(*sys.argv[1:])
