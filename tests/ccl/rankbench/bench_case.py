# SPDX-License-Identifier: Apache-2.0
"""Small real workloads for fresh CPython rank groups."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_ccl import checkpoint as v, rankbench as b, ranker as r, sparse as s


SESSIONS = (
    [1, 7, 3, 8, 2],
    [2, 3, 4, 9],
    [6, 13, 1, 5],
    [9, 9, 1, 1],
)
CORPUS = r.Sessions.from_sequences(SESSIONS, 15)
STUDY = b.Study(
    b.Model(15, 7, "float16", padding=0, initial_seed=9),
    (b.Phase(2, 3), b.Phase(4, 2, (5, 3, 0, 7), (2, 0, 3, 1), 3), b.Phase(3, 0)),
    r.Options(r.Context(3, .75), batch_size=4, negatives=3, seed=2),
    s.Policy(s.AdamW(amsgrad=True), rate=.08, clip=.02),
    cutoffs=(1, 3, 6),
    capacity=3,
    block_rows=5,
    encoding=v.Encoding(4096),
    limits=b.Limits(socket_bytes=4096),
)


class Directory(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base / "vault"

    def prepare(self, study=STUDY):
        self.config = self.base / "experiment.json"
        self.data = self.base / "user sessions.txt"
        self.config.write_text(b.serialize(study), encoding="ascii")
        lines = [" ".join(map(str, row)) for row in SESSIONS]
        self.data.write_text("\n".join(lines), encoding="ascii")
