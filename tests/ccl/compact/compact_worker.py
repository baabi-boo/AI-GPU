# SPDX-License-Identifier: Apache-2.0
"""Run one owner with its own process, simulator, managed snapshot and socket rank."""

from contextlib import ExitStack
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import sys
import unittest

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, retrieval as r, sparse
import aigpu_drm as d
from managed_case import equal
from retrieval_case import filters
from scoring_worker import CALL, compare, engine


def search(group, state, base, primary):
    rank = group.rank
    case = unittest.TestCase()
    matrix = np.array([[1., 0., -3., 2.], [0., .25, -.125, 0.], [2., -3., 4., -5.]], "f4")
    query = matrix[rank:]
    denied = filters([[0, 2, 5], [6], []] if rank == 0 else [[2], []])
    reference = base.evaluate(group, state, query, exclude=denied, call=CALL)
    encoded = c.encode(query, np.uint16)
    index = replace(base, scorer=r.Scorer(primary, verify=True, compact=True, queries="bf16"))
    packed = r.Packing(r.Batches(index))
    simx = primary.backend == "simx"
    upload = 172 + 8 * rank if simx else 0
    download = 3 * (40 + 2 * 16) if simx else 0
    links = r.Links(gather=32, upload=upload, download=download)
    limits = r.Limits(links=links)
    result = packed.search(group, state, encoded, exclude=denied, limits=limits, call=CALL)
    compare(case, result.matches, reference.matches)
    case.assertEqual(result.context, state.identity)
    case.assertEqual(tuple(choice.accepted.size for choice in result.choices), (2, 3))
    case.assertEqual(result.profile().compared, 10)
    case.assertEqual(result.volume.gather, 64)
    if simx:
        case.assertEqual(result.volume.upload, 300 + 16 * rank)
        case.assertEqual(result.volume.saved_upload, 88 + 16 * rank)
        case.assertEqual(result.volume.download, 360)
        # One byte less in either direction narrows this same second
        # interval, independently of its array and product ceilings.
        counts = np.array([2, 1, 0, 0, 0], dtype="u4")
        for key in ("upload", "download"):
            clipped = replace(links, **{key: getattr(links, key) - 1})
            short = packed.propose(rank, (3, 2), lengths=counts, position=2,
                                   limits=r.Limits(links=clipped))
            case.assertEqual(short.size, 2)
    else:
        case.assertEqual(result.volume.device, 0)
    return result


def train(group, lease, state, optimizer, base, primary, own):
    rank = group.rank
    raw = np.array([[1, -2, 0, 3], [-9, 1, -1, 0], [0, 1, 0, -1]], dtype="i1")[rank:]
    labels = np.array([1, 3, 6], dtype="i4")[rank:]
    plain = replace(base, metric="dot")
    reference = plain.train(group, state, raw.astype("f4"), labels, call=CALL)
    direct = replace(plain, scorer=r.Scorer(primary, verify=True, compact=True, queries="i8"))
    learned = direct.train(group, state, raw, labels, call=CALL)
    case = unittest.TestCase()
    compare(case, reference.matches, learned.matches)
    case.assertEqual(learned.objective.mean, reference.objective.mean)
    case.assertEqual(learned.objective.queries.tobytes(), reference.objective.queries.tobytes())
    a = own(optimizer.step(group, state, *reference.pair, lease, call=CALL))
    b = own(optimizer.step(group, state, *learned.pair, lease, call=CALL))
    equal(a.state.inspect(), b.state.inspect())
    case.assertEqual(a.state.updates, 1)
    case.assertEqual(learned.work.volume.gather, 60)
    return learned


def run(group, lease, backend):
    rank = group.rank
    table = embedding.Table.split((4, 3), 4, dtype=np.float16).permute((1, 0))
    table_data = np.arange(28).reshape(7, 4).astype("f2") / np.float16(32)
    table_data[:, 1] *= -1
    local = table.local(rank)
    options = sparse.Policy(sparse.AdamW(amsgrad=True), rate=.02)
    optimizer = sparse.Optimizer(table, options, padding=2)
    plan = r.Index(table, 2, metric="cosine", padding=2, block_rows=4)
    with ExitStack() as lifetime:
        own = lifetime.enter_context
        shard = own(local.upload(lease, local.extract({table.name: table_data})))
        state = own(optimizer.initialize(group, shard, lease, call=CALL)).state
        primary = own(engine(backend, rank))
        selected = search(group, state, plan, primary)
        learned = train(group, lease, state, optimizer, plan, primary, own)
        records = (*selected.rounds, learned.work)
        volume = r.Volume.summarize(records)
        profile = r.Profile.summarize(records, group=True)
        return {
            "rank": rank, "pid": os.getpid(), "planning": selected.planning_bytes,
            "profile": asdict(profile), "volume": asdict(volume),
            "loss": learned.objective.mean, "passes": selected.passes,
        }


def main(root, backend, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            observed = run(group, lease, backend)
            board.audit()
        text = json.dumps(observed, sort_keys=True, allow_nan=False)
        (root / f"rank-{group.rank}.json").write_text(text, encoding="ascii")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
