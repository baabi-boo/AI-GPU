# SPDX-License-Identifier: Apache-2.0
"""Each worker holds disjoint catalog rows and a private stream of labeled examples."""

import json
import os
from pathlib import Path
import sys

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.evaluation as ev
import aigpu_ccl.retrieval as rt
import aigpu_drm as d


def evaluate(group, lease):
    rank = group.rank
    table = emb.Table.balanced(12, 12, group.size).permute([1, 2, 0])
    first, end = table.interval(rank)
    values = np.zeros((end - first, 12), dtype="f4")
    values[np.arange(end - first), np.arange(first, end)] = 1
    # Sources query every row except for the idle worker.
    targets = np.arange(rank, 12, 2, dtype="i4") if rank < 2 else np.empty(0, "i4")
    queries = np.zeros((len(targets), 12), dtype="f4")
    queries[np.arange(len(targets)), targets] = 1
    labels = ev.Judgments.single(targets, cohorts=targets % 2)
    policy = ev.Policy((1, 5, 10), ("even", "odd"))
    evaluator = ev.Evaluator(rt.Index(table, 10, "l2"), policy, capacity=5)
    with table.local(rank).upload(lease, {table.name: values}) as shard:
        return evaluator.run(group, shard, queries, labels, keep=rank == 1)


def main(folder, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            result = evaluate(group, lease)
            board.audit()
        path = folder / f"rank-{group.rank}.json"
        record = {
            "pid": os.getpid(),
            "calls": result.receipt.last,
            "rounds": len(result.rounds),
            "report": result.report.as_dict(),
            "impressions": result.impressions,
            "retained": result.matches is not None,
        }
        path.write_text(json.dumps(record, allow_nan=False), encoding="ascii")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
