# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_ccl import rankbench as bench, ranker, rankplan, sparse


ITEMS = (
    (1, 1, 1, 1, 2, 4, 1),
    (1, 2, 3, 1, 2, 15, 1),
    (0, 3, 1, 1),
    (15, 3, 12, 0, 2, 1, 0, 2),
)
DATA = ranker.Sessions.from_sequences(ITEMS, 17, holdout=2)
STUDY = bench.Study(
    bench.Model(17, 5, "float16", padding=6, holdout=2),
    (bench.Phase(2, 3), bench.Phase(3, 1, (12, 5, 0), (2, 0, 1), leader=2), bench.Phase(2, 0)),
    ranker.Options(ranker.Context(3, .8), batch_size=5, seed=8, negatives=3),
    sparse.Policy(sparse.AdamW(), rate=.01),
    cutoffs=(1, 4, 9), capacity=3, block_rows=4, limits=bench.Limits(socket_bytes=4096))
POLICY = rankplan.Policy(
    reorder=True, slack_bps=100,
    workers=(None, (rankplan.Worker(0), rankplan.Worker(11, 2), rankplan.Worker(15, 1)), None))


class WorkingDirectory(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.vault = self.folder / "checkpoints"

    def prepare(self):
        self.study = self.folder / "study.json"
        self.policy = self.folder / "policy.json"
        self.items = self.folder / "my sessions.txt"
        self.study.write_text(bench.serialize(STUDY))
        self.policy.write_text(POLICY.json())
        self.items.write_text("\n".join(" ".join(map(str, row)) for row in ITEMS))
