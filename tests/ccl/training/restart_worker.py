# SPDX-License-Identifier: Apache-2.0
"""One actual local least-squares optimizer process before or after a coordinated restart."""

from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.training as tr
import aigpu_drm as d
import aigpu_drm.store as st
from managed_case import schema


def dataset():
    # Each microbatch is divisible by two and three. Every process
    # owns different rows after the restart at a different world size.
    generator = np.random.default_rng(517)
    x = generator.normal(size=(6, 12, 4)).astype("f4")
    truth = generator.normal(size=(4, 2)).astype("f4")
    target = (x @ truth + .5).astype("f4")
    return x, target


def initial():
    return {"bias": np.zeros(2, "f4"), "kernel": np.zeros((4, 2), "f4")}


def gradients(data, batch, weights, rank, world):
    x, target = data
    rows = slice(rank, None, world)
    values = x[batch, rows]
    errors = values @ weights["kernel"] + weights["bias"] - target[batch, rows]
    return {"bias": np.mean(errors, axis=0), "kernel": (values.T @ errors) / len(values)}


def train(group, lease, runtime, folder, mode):
    rank = group.rank
    begin = mode == "begin"
    current_size = 3 if begin else 2
    data = dataset()
    dense = initial()
    axes = {"kernel": 0 if begin else 1, "bias": 0}
    model = m.Placement.partition(schema(dense), current_size, axes)
    plan = tr.Optimizer(model, tr.Parameters(tr.SGD(.5), .125), accumulation=2, ema=.75)
    with ExitStack() as refs:
        if begin:
            local = model.local(rank)
            values = local.extract(dense)
            inputs = refs.enter_context(local.upload(lease, values))
            result = refs.enter_context(plan.initialize(group, inputs, lease))
            selected = range(3)
        else:
            store = st.Store(runtime, folder / "state") if rank == 0 else None
            result = refs.enter_context(plan.restore(group, lease, store=store, revision="partial"))
            if result.clock.pending != 1 or result.clock.updates != 1:
                raise RuntimeError("checkpoint did not preserve partial window")
            selected = range(3, 6)
        for batch in selected:
            grad = gradients(data, batch, result.weights.arrays(), rank, current_size)
            with plan.gradient(rank).upload(lease, grad) as source:
                next_result = plan.step(group, result.state, source, lease)
            result.close()
            result = refs.enter_context(next_result)
        if begin:
            args = {}
            if rank == 2:
                args.update(store=st.Store.create(runtime, folder / "state"), scratch=lease)
            plan.save(group, result.state, expected=0, label="partial", root=2, **args)
        result_path = folder / f"{mode}-{rank}.npz"
        np.savez(result_path, **result.weights.arrays())
        return result.clock, result.state.identity


def main(mode, directory, startup):
    folder = Path(directory)
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            clock, identity = train(group, lease, runtime, folder, mode)
            board.audit()
        report = {"pid": os.getpid(), "clock": asdict(clock), "identity": identity.hex(),
                  "calls": session.progress.completed}
        path = folder / f"result-{mode}-{group.rank}.json"
        path.write_text(json.dumps(report), encoding="ascii")


if __name__ == "__main__":
    main(*sys.argv[1:])
