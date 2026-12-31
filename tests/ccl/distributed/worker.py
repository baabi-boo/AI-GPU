# SPDX-License-Identifier: Apache-2.0
"""Trusted child for process transport and rank-local expert tests."""

from pathlib import Path
import signal
import sys

import numpy as np

import aigpu_ccl as ccl


def exchange(session):
    rank = session.rank
    if session.epoch != 191 or Path.cwd().name != str(rank):
        raise RuntimeError("incorrect process assignment")
    # The source data differs on each process. Include a zero row
    # source and distinct output column counts on the other ranks.
    with ccl.Group(session) as group:
        shard = np.full((2, rank), rank + 1, dtype=np.float32)
        full = group.all_gather(shard)
        partials = np.full(full.output.shape, rank + 1, dtype=np.float32)
        reduced = group.reduce_scatter(partials, full.request.lengths)
        counts = [(rank + target * 2) % 3 for target in range(group.size)]
        packed = np.arange(sum(counts) * 3, dtype=np.float32).reshape(-1, 3) + rank * 100
        rows = group.all_to_all_v(packed, counts)
        back = group.all_to_all_v(rows.output, [row[rank] for row in rows.request.lengths])
        np.testing.assert_array_equal(back.output, packed)
        split = session.split(192, rank % 2)
        with split.child as child, ccl.Group(child) as partition:
            subtotal = partition.all_reduce(np.array([rank], dtype=np.float32))
            if subtotal.output[0] != sum(split.members):
                raise RuntimeError("incorrect subgroup total")
        np.savez("rank.npz", gathered=full.output, reduced=reduced.output,
                 dispatch=rows.output, count=session.progress.completed)
        session.barrier()


def main():
    mode, literal, startup = sys.argv[1:]
    if literal != "$HOME; [x] *":
        raise RuntimeError("literal arguments changed")
    with ccl.Session.join(startup) as session:
        if mode == "normal":
            exchange(session)
        elif mode == "mesh":
            layout = ccl.MeshLayout(("tensor",), (3,), [2, 0, 1])
            with ccl.ProcessMesh(session, layout, 600) as mesh:
                line = mesh["tensor"]
                count = line.session.rank
                value = np.full((count + 1, 5), count, dtype=np.float32)
                src = ccl.ShardMap.split((6, 5), 0, [1, 2, 3])
                dst = ccl.ShardMap.root((5, 6), 3, 1)
                move = ccl.Redistribution(src, dst, [1, 0])
                result = move.run(line.group, value)
                head = ccl.Vocabulary(line.group, (1, 2, 3))
                predictions = head.top_k(value.T.copy(), 2)
                np.testing.assert_array_equal(predictions.ids, np.tile([3, 4], (5, 1)))
                if session.rank == 0:
                    np.save("gathered.npy", result.output)
        elif mode == "experts":
            rank = session.rank
            ids = np.array([[rank % 2]], dtype=np.int32)
            gates = np.ones((1, 1), dtype=np.float32)
            rows = np.full((1, 3), rank + 1, dtype=np.float32)
            with ccl.Group(session) as group:
                plan = ccl.ExpertProgram.prepare(group, [1, 2], ids, gates, capacity=1)

                def expert(index, values):
                    if rank != index + 1:
                        raise RuntimeError("misrouted expert")
                    return values * (index + 1)

                result = plan.run(rows, expert)
                np.save(f"result-{rank}.npy", result.output)
        elif mode == "failure":
            if session.rank == 0:
                return 43
            signal.pause()
        elif mode == "holding":
            signal.pause()
        elif mode == "tiny":
            session.barrier()
        else:
            raise ValueError("unexpected child mode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
