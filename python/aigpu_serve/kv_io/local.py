# SPDX-License-Identifier: Apache-2.0
"""Local trusted-directory publication and restore of portable KV snapshots."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

from ..errors import ResourceLimit, boolean, check
from .format import TransferLimits, require
from .stream import Reader, send


def _path(value):
    check(isinstance(value, (str, Path)), "expected a local archive path")
    path = Path(value)
    check(path.name not in ("", ".", ".."), "invalid archive filename")
    return path.absolute()


def _sync_parent(path):
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, cache, name, *, identity, length=None, compression=0, limits=TransferLimits(),
         replace=False, durable=False):
    """Publish by atomic link (create only) or explicit replacement.

    The parent directory belongs to the caller and must be trusted and
    local. A failed directory fsync after publication can leave a complete
    file visible with unknown crash durability. The source is never spilled.
    """
    path = _path(path)
    boolean(replace, "replace archive")
    boolean(durable, "sync archive")
    if replace and os.path.lexists(path):
        check(stat.S_ISREG(path.lstat().st_mode), "can replace only regular KV archives")
    output = NamedTemporaryFile(dir=path.parent, prefix=".aigpu-kv-", suffix=".partial", delete=False)
    tmp = Path(output.name)
    try:
        with output:
            receipt = send(output, cache, name, identity=identity, length=length,
                           compression=compression, limits=limits)
            output.flush()
            if durable:
                os.fsync(output.fileno())
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
            tmp.unlink()
        if durable:
            _sync_parent(path)
        return receipt
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def open_archive(path, *, limits=TransferLimits(), expected_digest=None):
    """Open a single regular file for bounded streaming, keeping its descriptor pinned."""
    check(isinstance(limits, TransferLimits), "expected transfer limits")
    fd = os.open(_path(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode), "expected a regular KV archive")
        check(info.st_size <= limits.wire_bytes, "KV file exceeds wire byte limit", ResourceLimit)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield Reader(stream, limits=limits, expected_digest=expected_digest)
    finally:
        os.close(fd)


def load(path, cache, name, *, identity, namespace, prompt=None, limits=TransferLimits(),
         expected_digest=None):
    """Restore one complete record and return its validated receipt."""
    with open_archive(path, limits=limits, expected_digest=expected_digest) as reader:
        return reader.restore(cache, name, identity=identity, namespace=namespace, prompt=prompt)
