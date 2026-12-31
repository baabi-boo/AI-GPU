# SPDX-License-Identifier: Apache-2.0
"""Typed retention, graph capture and isolated edits over a native checkpoint journal."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass

from .._base import checked, number
from ..device import Runtime
from ..images import Revision
from . import wire
from .archive import Change, Snapshot
from .bundle import Bundle
from .schema import Schema


@dataclass(frozen=True, slots=True)
class Export:
    """The revision describes native bytes. Archive includes the outer typed envelope."""

    revision: Revision
    archive: bytes

    def decode(self, runtime, *, limits=None):
        """Decode and cross-check the exported native revision metadata."""
        if self.revision.dependency:
            with Change.decode(runtime, self.archive, limits=limits) as change:
                info = change.info
                if info.result_checksum != self.revision.checksum or info.archive_bytes != self.revision.bytes:
                    raise ValueError("change does not agree with exported revision")
                return change.retain()
        with Snapshot.decode(runtime, self.archive, limits=limits) as snapshot:
            info = snapshot.info()
            if (info.checksum != self.revision.checksum or info.archive_bytes != self.revision.bytes
                    or info.archive_bytes != self.revision.expanded_bytes):
                raise ValueError("snapshot does not agree with exported revision")
            return snapshot.retain()


class History:
    """One logical schema across retained checkpoints, deltas and deferred graph captures."""

    def __init__(self, runtime, schema, *, retention=None):
        self._schema = checked(schema, Schema)
        self._journal = checked(runtime, Runtime).journal(retention)

    @property
    def schema(self):
        return self._schema

    def retain(self):
        result = object.__new__(type(self))
        result._schema = self._schema
        result._journal = self._journal.retain()
        return result

    def __copy__(self):
        return self.retain()

    @property
    def closed(self):
        return self._journal.closed

    def close(self):
        self._journal.close()

    def __enter__(self):
        self._journal.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def append(self, snapshot, *, expected=None):
        """Publish a compatible snapshot subject to an optional latest-revision guard."""
        self._schema.require_same(checked(snapshot, Snapshot).schema)
        with snapshot.native() as image:
            return self._journal.append(image, expected=expected)

    def capture(self, bundle, *, expected=None, versions=None, limits=None):
        """Check storage version guards at capture, and history revision at commit."""
        self._schema.require_same(checked(bundle, Bundle).schema)
        with bundle.snapshot(expected=versions, limits=limits) as snapshot:
            return self.append(snapshot, expected=expected)

    def apply(self, change, *, expected):
        """Publish a delta only against the indicated latest revision."""
        self._schema.require_same(checked(change, Change).schema)
        with change.native() as delta:
            return self._journal.apply(delta, expected=expected)

    def log(self):
        return self._journal.history()

    def read(self, revision=0):
        with self._journal.read(revision) as image:
            return Snapshot(self._schema, image)

    def export(self, revision=0):
        """Return a stored delta or full record, preserving its native dependency."""
        with self._journal.record(revision) as item:
            entry = item.info
            kind = wire.Kind.DELTA if entry.dependency else wire.Kind.IMAGE
            return Export(entry, wire.encode(kind, self._schema, item.encode()))

    def compact(self, revision=0):
        """Drop earlier records and promote the selected record to a full checkpoint."""
        self._journal.compact(revision)

    def command(self, bridge, bundle, *, expected=None, versions=None):
        """Capture at graph dispatch, after applying the same schema and version rules."""
        self._schema.require_same(checked(bundle, Bundle).schema)
        with bundle.bindings(versions) as bindings:
            return self._journal.command(bridge, bindings, expected=expected)

    def edit(self, file, *, revision=0, **restore):
        """Restore an independent checkout, preserving read-only and sealed storage.

        The default checks out the latest observed revision. Concurrent
        pruning can invalidate it before checkout, which raises an error
        instead of silently starting an edit against a later revision.
        """
        with self.retain() as owner:
            selected = number(revision, "revision") or owner.log().latest
            if not selected:
                raise ValueError("cannot edit an empty history")
            with owner.read(selected) as image, image.restore(file, **restore) as bundle:
                return Edit(owner, selected, bundle)


class Edit:
    """An explicit optimistic edit. Closing without commit leaves history unchanged.

    A checkout may have multiple owners of its data. Committing publishes
    a coherent snapshot. Later changes to retained aliases affect only
    that checkout and cannot change the committed revision.
    """

    def __init__(self, history, base, bundle):
        self._base = number(base, "base revision", minimum=1)
        checked(history, History).schema.require_same(checked(bundle, Bundle).schema)
        with ExitStack() as refs:
            self._owner = refs.enter_context(history.retain())
            self._bundle = refs.enter_context(bundle.retain())
            refs.pop_all()

    def __enter__(self):
        self._owner.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._owner.close()
        self._bundle.close()

    @property
    def closed(self):
        return self._owner.closed

    def retain(self):
        return type(self)(self._owner, self._base, self._bundle)

    def __copy__(self):
        return self.retain()

    @property
    def base(self):
        return self._base

    def bundle(self):
        return self._bundle.retain()

    def at(self, name):
        return self._bundle.at(name)

    def commit(self, *, versions=None, limits=None):
        """Publish only if base is still latest. Repeated commits race the same guard."""
        return self._owner.capture(self._bundle, expected=self._base, versions=versions, limits=limits)
