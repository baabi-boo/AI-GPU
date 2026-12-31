# SPDX-License-Identifier: Apache-2.0
"""Construct one local CCL socket row from a PyTorch rendezvous Store."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import timedelta
import os
import socket
import struct
import time

import aigpu_ccl as ccl
import torch.distributed as dist

from .settings import Settings, check, number


_ENTRY = struct.Struct("<IIIIQ16s")
_HELLO = struct.Struct("<IIIIQQ")
_MAGIC = 0x31474342
_PEER = struct.Struct("=iII")


class _Deadline:
    def __init__(self, duration, cancel):
        self._end = time.monotonic() + duration.total_seconds()
        self._cancel = cancel

    def remaining(self):
        if self._cancel is not None and self._cancel.is_set():
            raise RuntimeError("B2 rendezvous aborted")
        seconds = self._end - time.monotonic()
        if seconds <= 0.:
            raise TimeoutError("B2 local rank rendezvous timed out")
        return seconds

    def wait(self, store, keys):
        if self._cancel is None:
            store.wait(keys, timedelta(seconds=self.remaining()))
            return
        # A blocking Store.wait can serialize other pending channels
        # sharing this Store. Only use it for collective construction.
        while not store.check(keys):
            self._cancel.wait(min(.005, self.remaining()))

    def accept(self, listener):
        while True:
            timeout = self.remaining()
            listener.settimeout(timeout if self._cancel is None else min(.1, timeout))
            try:
                return listener.accept()[0]
            except TimeoutError:
                continue


def _listener_id(random):
    return b"\0aigpu.ccl." + random.hex().encode("ascii")


def _validate_peer(endpoint, expected):
    peer = endpoint.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEER.size)
    pid, uid, _ = _PEER.unpack(peer)
    check(pid == expected and uid == os.geteuid(), "nonlocal or mismatched worker identity")


def _entry(value, rank, size):
    check(len(value) == _ENTRY.size, "bad local rendezvous record size")
    magic, index, count, pid, epoch, name = _ENTRY.unpack(value)
    check(magic == _MAGIC and index == rank and size == count and pid and epoch,
          "incompatible process group rendezvous")
    return pid, epoch, _listener_id(name)


def _receive(peer, deadline):
    result = bytearray()
    while len(result) < _HELLO.size:
        peer.settimeout(deadline.remaining())
        block = peer.recv(_HELLO.size - len(result))
        if not block:
            raise ConnectionError("peer exited during local rendezvous")
        result.extend(block)
    return _HELLO.unpack(result)


def _connect(stack, rank, entries, listener, deadline):
    sockets = [None] * len(entries)
    me = entries[rank][1]
    for i in range(rank):
        pid, epoch, address = entries[i]
        conn = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        conn.settimeout(deadline.remaining())
        conn.connect(address)
        _validate_peer(conn, pid)
        conn.sendall(_HELLO.pack(_MAGIC, rank, i, len(entries), me, epoch))
        sockets[i] = conn
    for _ in range(rank + 1, len(entries)):
        conn = stack.enter_context(deadline.accept(listener))
        magic, origin, target, count, remote, epoch = _receive(conn, deadline)
        check(magic == _MAGIC and target == rank and count == len(entries)
              and rank < origin < len(entries) and sockets[origin] is None,
              "duplicate or malformed process group connection")
        _validate_peer(conn, entries[origin][0])
        check(remote == entries[origin][1] and epoch == me, "stale process group connection")
        sockets[origin] = conn
    for endpoint in sockets:
        if endpoint is not None:
            endpoint.setblocking(True)
    return tuple(-1 if peer is None else peer.fileno() for peer in sockets)


def connect(store, rank, size, settings=Settings(), *, cancel=None):
    """Open private Linux stream sockets for trusted ranks on the same host.

    The Store carries endpoint advertisements only. CCL duplicates the
    connected descriptors, and all Python-owned descriptors close before
    returning. Use a fresh Store prefix for each new group.
    """
    check(isinstance(store, dist.Store), "expected a PyTorch rendezvous Store")
    number(size, "world size", 1, 128)
    number(rank, "group rank", 0, size - 1)
    check(isinstance(settings, Settings), "expected collective Settings")
    deadline = _Deadline(settings.timeout, cancel)
    keys = [f"b2/local/v1/{i}" for i in range(size)]
    nonce = int.from_bytes(os.urandom(8), "little") or 1
    name = os.urandom(16)
    with ExitStack() as stack:
        server = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        server.bind(_listener_id(name))
        server.listen(size)
        entry = _ENTRY.pack(_MAGIC, rank, size, os.getpid(), nonce, name)
        store.set(keys[rank], entry)
        deadline.wait(store, keys)
        entries = tuple(_entry(store.get(key), i, size) for i, key in enumerate(keys))
        check(entries[rank] == (os.getpid(), nonce, _listener_id(name)), "duplicate worker rank")
        descriptors = _connect(stack, rank, entries, server, deadline)
        session = ccl.Session.attach(rank, descriptors, entries[0][1], limits=settings.limits,
                                     library=settings.library)
    try:
        call = ccl.Call(timeout_ms=max(1, int(deadline.remaining() * 1000)))
        session.barrier(call=call)
        return session
    except BaseException:
        session.close()
        raise
