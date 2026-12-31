# SPDX-License-Identifier: Apache-2.0
"""Exact transfers on blocking binary streams, including partial reads and writes."""

from __future__ import annotations

import hashlib

from ..errors import ResourceLimit, check
from .format import DIGEST_BYTES, TransferLimits, require


_CHUNK = 1 << 20


class _Traffic:
    def __init__(self, stream, limits):
        check(isinstance(limits, TransferLimits), "expected transfer limits")
        self.stream = stream
        self.limits = limits
        self.total = 0
        self._hash = hashlib.sha256()

    def check_length(self, count):
        check(0 <= count <= self.limits.wire_bytes - self.total,
              "KV wire byte limit exceeded", ResourceLimit)

    def digest(self):
        return self._hash.digest()


class Source(_Traffic):
    def __init__(self, stream, limits):
        super().__init__(stream, limits)
        check(callable(getattr(stream, "read", None)), "expected a readable binary stream")

    def _chunk(self, count):
        value = self.stream.read(count)
        require(isinstance(value, bytes) and len(value) <= count,
                "expected a bounded binary read")
        return value

    def take(self, count, *, hash_bytes=True):
        self.check_length(count)
        result = bytearray(count)
        offset = 0
        while offset < count:
            data = self._chunk(min(count - offset, _CHUNK))
            require(data, "truncated KV archive")
            result[offset:offset + len(data)] = data
            offset += len(data)
            self.total += len(data)
        if hash_bytes:
            self._hash.update(result)
        return bytes(result)

    def verify(self, *, final=False):
        expected = self.digest()
        actual = self.take(DIGEST_BYTES, hash_bytes=not final)
        require(actual == expected, "KV archive checksum mismatch")
        return expected.hex()

    def require_end(self):
        require(self._chunk(1) == b"", "trailing KV data")


class Target(_Traffic):
    def __init__(self, stream, limits):
        super().__init__(stream, limits)
        check(callable(getattr(stream, "write", None)), "expected a writable binary stream")

    def put(self, data, *, hash_bytes=True):
        self.check_length(len(data))
        pending = memoryview(data)
        while pending:
            head = pending[:_CHUNK]
            n = self.stream.write(head)
            if type(n) is not int or not 0 < n <= len(head):
                raise OSError("KV output did not accept a valid byte count")
            self.total += n
            pending = pending[n:]
        if hash_bytes:
            self._hash.update(data)

    def seal(self, *, final=False):
        value = self.digest()
        self.put(value, hash_bytes=not final)
        return value.hex()
