# SPDX-License-Identifier: Apache-2.0
"""Private launch directory and parent/worker receipts for one local experiment."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .._util import instance, integer
from ..checkpoint import Vault
from ..ranker import Sessions
from ..sparse.layout import LIMIT
from .continuity import Boundary, digest
from .delivery import Installation
from .input import decode, encode, load, read, serialize
from .settings import MAX_PHASES

MAX_REPORT = 1 << 20
MAX_TICKET = 64 << 10


@dataclass(frozen=True, slots=True)
class Ticket:
    """Bind the exact corpus, repository identity, input revision and worker group."""

    ordinal: int
    epoch: int
    updates: int
    expected: int
    generation: int
    directory: str
    vault_id: str
    trainer_id: str
    corpus_id: str
    sessions: int
    events: int
    boundary: Boundary | None
    installation: Installation | None = None

    def __post_init__(self):
        integer(self.ordinal, "phase ordinal", MAX_PHASES - 1)
        integer(self.epoch, "session epoch", LIMIT, 1)
        integer(self.updates, "updates", LIMIT)
        integer(self.expected, "revision", LIMIT)
        integer(self.generation, "generation", LIMIT, self.expected)
        if bool(self.expected) != bool(self.updates):
            raise ValueError("inconsistent updates and checkpoint revision")
        if self.boundary is not None and not self.expected:
            raise ValueError("only a restart can specify a previous boundary")
        if not Path(self.directory).is_absolute():
            raise ValueError("expected an absolute vault path")
        digest(self.vault_id)
        digest(self.trainer_id)
        digest(self.corpus_id)
        integer(self.sessions, "sessions", 1 << 31, 1)
        integer(self.events, "events", 1 << 31, self.sessions)
        if self.installation is not None:
            instance(self.installation, Installation, "owner deployment")

    def open(self):
        vault = Vault(self.directory)
        if vault.identity.hex() != self.vault_id:
            raise ValueError("checkpoint repository changed before startup")
        return vault


def stage(path, study, corpus):
    """Freeze the parsed corpus once. Children never reopen caller-supplied text."""
    (path / "study.json").write_text(serialize(study), encoding="ascii")
    corpus.items.tofile(path / "items.u32")
    corpus.offsets.tofile(path / "offsets.u32")


def _array(path, length):
    with path.open("rb") as source:
        raw = np.fromfile(source, dtype="<u4", count=length)
        if raw.size != length or source.read(1):
            raise ValueError("incomplete or oversized private session data")
    return raw


def launch(path, ticket):
    directory = path / f"group-{ticket.ordinal}"
    directory.mkdir(mode=0o700)
    data = encode(asdict(ticket))
    if len(data) > MAX_TICKET:
        raise ValueError("launch description exceeds private record size")
    (directory / "ticket.json").write_text(data, encoding="ascii")
    return directory


def join(directory):
    """Recheck the immutable input and the arithmetic recipe before any collective call."""
    fields = decode(read(directory / "ticket.json", MAX_TICKET))
    if fields["boundary"] is not None:
        fields["boundary"] = Boundary(**fields["boundary"])
    if fields.get("installation") is not None:
        fields["installation"] = Installation(**fields["installation"])
    ticket = Ticket(**fields)
    source = directory.parent
    study = load(source / "study.json")
    model = study.model
    limit = study.limits.corpus_bytes
    if 4 * (ticket.events + 2 * ticket.sessions + 1) > limit:
        raise ValueError("staged corpus exceeds the byte limit")
    items = _array(source / "items.u32", ticket.events)
    offsets = _array(source / "offsets.u32", ticket.sessions + 1)
    corpus = Sessions(items, offsets, model.rows, holdout=model.holdout, minimum=model.minimum,
                      max_bytes=limit)
    if corpus.fingerprint.hex() != ticket.corpus_id:
        raise ValueError("staged session data changed before launch")
    trainer = study.trainer(corpus, ticket.ordinal)
    if trainer.identity.hex() != ticket.trainer_id:
        raise ValueError("training recipe changed before launch")
    return ticket, study, trainer


def publish(directory, rank, data):
    value = encode(data)
    if len(value) > MAX_REPORT:
        raise ValueError("worker report exceeds the byte limit")
    with (directory / f"owner-{rank}.json").open("x", encoding="ascii") as target:
        target.write(value)


def collect(directory, rank):
    return decode(read(directory / f"owner-{rank}.json", MAX_REPORT))
