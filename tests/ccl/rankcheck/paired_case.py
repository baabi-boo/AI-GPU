# SPDX-License-Identifier: Apache-2.0
"""Shared corpus, portable recipes and private test directories."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_ccl import checkpoint, rankbench as b, ranker, rankplan as p, sparse

SEQUENCES = (
    (1, 3, 7, 4, 3, 7),
    (3, 1, 11, 3, 2, 12, 0, 1),
    (1, 30, 7, 0, 1, 2),
    (3, 4, 1, 2, 3, 7, 7),
)
SESSIONS = ranker.Sessions.from_sequences(SEQUENCES, rows=31, holdout=2)
STUDY = b.Study(
    b.Model(31, 7, "float16", padding=5, holdout=2, initial_seed=8),
    (b.Phase(2, 2, (28, 3)), b.Phase(3, 1, (1, 0, 30), (2, 0, 1), leader=1), b.Phase(1, 0)),
    ranker.Options(ranker.Context(4, .85), batch_size=4, seed=17, negatives=3),
    sparse.Policy(sparse.AdamW(amsgrad=True), rate=.03, clip=.05),
    encoding=checkpoint.Encoding(frame=4096), cutoffs=(1, 3, 6), capacity=3, block_rows=5)
SMALL = replace(STUDY, phases=(b.Phase(1, 1),))
POLICY = p.Policy(
    reorder=True, grain=3, slack_bps=0,
    workers=((p.Worker(rate=1), p.Worker(rate=2)), None, None))


class Work(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "study"
        self.sessions = self.root / "chronological data.txt"
        self.sessions.write_text("\n".join(" ".join(map(str, ids)) for ids in SEQUENCES))
