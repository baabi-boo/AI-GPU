# SPDX-License-Identifier: Apache-2.0
"""Cooperating Linux readers and writers for one private checkpoint directory."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
import re
import stat

from . import catalog
from .catalog import CommitUncertain, Corrupt

INDEX = "catalog.agt"
_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_WRITE = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC
_RECORD = re.compile(r"r[0-9a-f]{16}-g[0-9a-f]{16}\.agt")
_TEMP = re.compile(r"\.publishing-[0-9a-f]{32}")
_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class Orphan:
    """An unreferenced regular file matching the store's private naming scheme."""

    name: str
    bytes: int
    temporary: bool


class Directory:
    """Borrow a directory descriptor while holding a shared or exclusive lock."""

    def __init__(self, fd):
        self.fd = fd

    def read(self, name, cap, *, exact=None):
        try:
            fd = os.open(name, _READ, dir_fd=self.fd)
        except FileNotFoundError as error:
            raise Corrupt(f"required file is missing: {name}") from error
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise Corrupt(f"expected a regular file: {name}")
            size = before.st_size
            if size < 0 or size > cap or (exact is not None and size != exact):
                raise Corrupt(f"invalid size for {name}")
            result = bytearray(size)
            with memoryview(result) as view:
                at = 0
                while at < size:
                    copied = os.readv(fd, [view[at:at + _CHUNK]])
                    if copied == 0:
                        raise Corrupt(f"short read of {name}")
                    at += copied
            if os.read(fd, 1) or os.fstat(fd).st_size != size:
                raise Corrupt(f"size of {name} changed during read")
            return bytes(result)
        finally:
            os.close(fd)

    def catalog(self):
        return catalog.decode(self.read(INDEX, catalog.MAX_CATALOG))

    def _stage(self, data):
        name = ".publishing-" + os.urandom(16).hex()
        fd = os.open(name, _WRITE, 0o600, dir_fd=self.fd)
        try:
            with memoryview(data) as view:
                pos = 0
                while pos < len(view):
                    count = os.write(fd, view[pos:pos + _CHUNK])
                    if not count:
                        raise OSError("short write of staged checkpoint")
                    pos += count
            os.fsync(fd)
        finally:
            os.close(fd)
        return name

    def prepare(self, entry, archive):
        """Install the immutable payload at its new generation-specific name."""
        if len(archive) != entry.bytes:
            raise ValueError("unexpected wire size during publication")
        staged = self._stage(archive)
        # Retrying after interruption can reuse this generation. No
        # committed record points at a name in a future generation.
        os.replace(staged, entry.filename, src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def publish(self, state):
        """Install the authoritative index only after all new records are durable."""
        staged = self._stage(catalog.encode(state))
        os.fsync(self.fd)
        os.replace(staged, INDEX, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        try:
            os.fsync(self.fd)
        except OSError as error:
            raise CommitUncertain(state, error) from error

    def unreferenced(self, state):
        live = {entry.filename for entry in state.entries}
        candidates = []
        with os.scandir(self.fd) as listing:
            for item in listing:
                if item.name in live:
                    continue
                temporary = bool(_TEMP.fullmatch(item.name))
                if not temporary and not _RECORD.fullmatch(item.name):
                    continue
                info = item.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    candidates.append(Orphan(item.name, info.st_size, temporary))
        return tuple(sorted(candidates, key=lambda item: item.name))

    def release(self, previous, state):
        """Best-effort cleanup only after a successful catalog commit.

        A cleanup failure leaves a reclaimable orphan. The new catalog is
        already durable, so reporting a failed publication would be wrong.
        """
        keep = {item.filename for item in state.entries}
        retained = []
        for item in previous.entries:
            if item.filename not in keep:
                try:
                    os.unlink(item.filename, dir_fd=self.fd)
                except FileNotFoundError:
                    continue
                except OSError:
                    retained.append(item.filename)
        return tuple(retained)

    def collect(self, entries):
        """Remove a scanned set of orphans while still holding the writer lock."""
        if not entries:
            return
        # A previous writer may have stopped just after renaming the
        # catalog. Ensure that rename is durable before retiring records.
        os.fsync(self.fd)
        for item in entries:
            os.unlink(item.name, dir_fd=self.fd)
        os.fsync(self.fd)


@contextmanager
def locked(path, *, exclusive=False, identity=None):
    """Use a fresh open file description, including between threads in one process."""
    fd = os.open(path, _DIR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        current = os.fstat(fd)
        if identity is not None and (current.st_dev, current.st_ino) != identity:
            raise OSError("checkpoint directory changed since opening")
        yield Directory(fd)
    finally:
        os.close(fd)
