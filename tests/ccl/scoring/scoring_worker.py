# SPDX-License-Identifier: Apache-2.0
"""Train on host, checkpoint and resume on a selected per-process owner engine."""

from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import unittest

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import checkpoint, embedding, owner, ranker, retrieval, sparse
import aigpu_drm as d
from managed_case import equal


CALL = c.Call(tag=412, timeout_ms=420000)


def compare(case, actual, expected):
    for field in ("counts", "ids", "scores"):
        values = getattr(actual, field)
        baseline = getattr(expected, field)
        case.assertEqual((values.shape, values.dtype), (baseline.shape, baseline.dtype))
        case.assertEqual(values.tobytes(), baseline.tobytes())


def engine(backend, rank):
    if backend == "host":
        return owner.Engine.host(os.environ["AIGPU_OWNER_LIBRARY"])
    if backend == "simx":
        return owner.Engine.simx(os.environ["AIGPU_OWNER_SIMX"], os.environ["AIGPU_OWNER_IMAGE"],
                                 block_threads=(2, 4)[rank])
    raise ValueError("unsupported scoring worker mode")


def model():
    events = [[1, 4, 2, 1], [3, 2, 0, 4, 1], [0, 1, 2, 4, 3]]
    examples = ranker.Sessions.from_sequences(events, 6, holdout=1)
    options = ranker.Options(ranker.Context(2, .5), batch_size=4, negatives=2, seed=31)
    table = embedding.Table.split((2, 4), 4, dtype="float16").permute((1, 0))
    optimizer = sparse.Optimizer(table, sparse.Policy(sparse.AdamW(amsgrad=True), rate=.07),
                                 padding=5)
    return ranker.Trainer(optimizer, examples, options)


def run(group, lease, vault, backend):
    case = unittest.TestCase()
    rank = group.rank
    trial = model()
    with ExitStack() as stack:
        own = stack.enter_context
        initial = own(trial.initialize(group, lease, seed=571, call=CALL))
        with engine("host", rank) as primary:
            first = ranker.Resources(scorer=retrieval.Scorer(primary, verify=True))
            warm = own(trial.step(group, initial.state, lease, resources=first, call=CALL))
        case.assertEqual(warm.activity.search.execution.group.backend, "host")
        entry = trial.save(group, warm.state, vault, expected=0, call=CALL).entry
        case.assertEqual(entry.label, trial.label(1))

        # A complete independent default Python update from the
        # original state, including optimizer moments and row clocks.
        expected = own(trial.step(group, warm.state, lease, call=CALL))
        holdout = trial.evaluate(group, expected.state, cutoffs=(1, 3), keep=True, call=CALL)
        ids = np.array([rank, 4, 0], dtype="i4")
        offsets = np.array([0, 3], dtype="i4")
        rec = trial.recommend(group, expected.state, ids, offsets, k=3, explain=True, call=CALL)
        queries = np.array([[0., 1., -1., rank], [0., 0., 0., 0.]], dtype="f4")
        baseline = retrieval.Index(trial.table, 3, "cosine", padding=5)
        cosine = baseline.evaluate(group, expected.state, queries, call=CALL)
        case.assertIsNone(expected.activity.search.execution)

        recovery = own(trial.restore(group, lease, vault, updates=1, call=CALL))
        case.assertEqual(recovery.entry, entry)
        equal(warm.state.inspect(), recovery.output.inspect())
        scoring = own(engine(backend, rank))
        policy = retrieval.Scorer(scoring, fit=True, verify=True)
        resources = ranker.Resources(scorer=policy)
        update = own(trial.step(group, recovery.output, lease, resources=resources, call=CALL))
        case.assertEqual(update.counts, expected.counts)
        case.assertEqual(update.mean, expected.mean)
        case.assertEqual(update.local.tobytes(), expected.local.tobytes())
        case.assertEqual(update.observation, expected.observation)
        case.assertEqual(update.state.updates, 2)
        equal(expected.state.inspect(), update.state.inspect())
        compare(case, update.negatives, expected.negatives)
        scores = trial.evaluate(group, update.state, cutoffs=(1, 3), keep=True, call=CALL,
                                resources=resources)
        case.assertEqual(scores.report, holdout.report)
        compare(case, scores.matches, holdout.matches)
        predictions = trial.recommend(group, update.state, ids, offsets, k=3, explain=True,
                                      resources=resources, call=CALL)
        compare(case, predictions.matches, rec.matches)
        np.testing.assert_array_equal(predictions.attributions.contributions,
                                      rec.attributions.contributions)
        normalized = retrieval.Index(trial.table, 3, "cosine", padding=5, scorer=policy)
        checked = retrieval.Batches(normalized).search(group, update.state, queries, call=CALL)
        compare(case, checked.matches, cosine.matches)
        case.assertEqual(len(checked.rounds), 1)
        case.assertGreater(checked.rounds[0].execution.receipt.norm_products, 0)
        works = [update.activity.search, scores.result.rounds[0].search,
                 predictions.search, checked.rounds[0]]
        case.assertEqual(len(scores.result.rounds), 1)
        local = retrieval.Profile.summarize(works)
        global_values = retrieval.Profile.summarize(works, group=True)
        case.assertEqual(scores.result.profile(), works[1].execution.local)
        case.assertEqual(scores.result.profile(group=True), works[1].execution.group)
        return {
            "pid": os.getpid(), "epoch": entry.number, "updates": update.state.updates,
            "local": asdict(local), "global": asdict(global_values), "compared": local.compared,
            "operations": checked.receipt.last, "score": scores.report.as_dict(),
        }


def main(folder, backend, startup):
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    vault = checkpoint.Vault(folder / "vault")
    with c.Session.join(startup) as session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as opened, opened.reserve() as lease:
            summary = run(group, lease, vault, backend)
            board.audit()
        path = folder / f"worker-{group.rank}.json"
        path.write_text(json.dumps(summary, allow_nan=False), encoding="ascii")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
