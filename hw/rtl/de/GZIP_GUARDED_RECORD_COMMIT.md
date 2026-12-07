# Guarded publication of one gzip record

This opt-in producer composes the unchanged [fixed-header gzip
envelope](GZIP_FIXED_MEMBER.md) with the existing DXA memory reader
and feeder. It accepts a complete declared frame and exactly one
64-byte output record. The member format is the fixed subset of
[RFC 1952](https://www.rfc-editor.org/rfc/rfc1952.html#section-2.3.1)
documented by that envelope.

## Ownership and completion

The trusted binder supplies aligned, bounded source and destination
grants and keeps them exclusive as required by its callers. The
aligned destination beat must be inside its own grant and disjoint
from the entire source grant. The leaf bounds the widened source
span before emitting a read. This does not make grants global or
grant rights to untrusted hosts.

Accepted provisional bytes remain private. The only path to a
full-strobe destination WRITE is the accepted successful gzip
terminal with the exact record and LAST and no outstanding source
debt. The writer waits for its matching canonical guard response.
Only a clean ACK grants a 64-byte committed count; a media error
grants zero. On source error it drains the accepted byte path and
resets the private feeder and decoder, not the shared guard.
Foreign or malformed replies cannot spend exact debt; scoped RTL
review checked that contract, but the closed native fixture uses
the conforming guard and does not inject malformed response shapes.

Zero credited bytes is not rollback. An absent or permanently
invalid response need not complete. The held receipt is not a
lease manager or a guarantee about reset, coherent observation,
hardware timing or physical persistence. This does not change the
default codec or the stock coherence path.

## Reproduce

From an out-of-tree configured `aigpu-b2-tile` build:

```sh
make wave16-de-gzip-guarded-record-commit W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-de-gzip-guarded-record-commit.json) records **21,359 checks in
2,352 cycles** across eight jobs. It checks three local no-traffic
denials, distinct CRC32 and ISIZE failures after all bytes stage,
a real late source read failure, a real destination write failure,
and success. Source, writer and independent readback are actual
ports of the same guard. The independent reader starts after the
successful receipt transfers and reads the emitted SECDED
codeword committed by the modeled PHY, not a preloaded answer.
