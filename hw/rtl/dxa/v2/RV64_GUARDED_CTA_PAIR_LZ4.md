# Raw LZ4 through the paired guarded CTA service

This verification-only target exercises the unchanged
[paired RV64 CTA service](RV64_GUARDED_CTA_PAIR_SERVICE.md), guarded
metadata/data path, actual raw LZ4 decoder, and two selected stock
local-memory banks. The stock programs have genuine private mailboxes
and acknowledge their results independently. The third bank only
receives its initialization and audit accesses, not transfer writes.

One valid rank-one raw LZ4 record emits 48 bytes from 30 compressed bytes:
eight literals, an overlapping 24-byte copy, and 16 further literals.
Both stock programs read the real copied motif and one distinct
literal tail value, then store those values at private output addresses.
The other record begins with a different valid prefix. Its second
modeled data beat is held until both banks have committed their first
32 bytes. That beat returns without a memory error. The decoder then
reports invalid distance (raw status 3). Both programs receive typed
decode error 5 and a diagnostic 32-byte prefix, skip LMEM reads, and
perform their actual matching acknowledgments. A later row audit checks
the retained prefix, both unchanged suffixes and the unselected bank.

```sh
make wave16-dxa-rv64-guarded-cta-pair-lz4 W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-lz4.json) binds 34,927 checks
in 1,786 cycles, 17 clean modeled memory completions, and the
typed outputs. This is specifically raw LZ4 conformance, not a
physical PHY result, a gzip-wrapper check, validation of another codec,
coherent integration, or the default hardware route.
