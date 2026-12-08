# Rank-five raw Snappy on the stock RV64 role pair

This optional verification target keeps the stock paired execution,
boot, memory arbitration, descriptor, decoder, transfer, and role
barrier sources fixed. It derives a separate fixture from the pinned
P72 projection. P72 already exercises raw LZ4 under the real role
barriers. The added vectors use raw Snappy with a trusted input
length, not framed Snappy, compressed im2col, or a new decoder
implementation.

A known literal/copy/literal sequence has 48 independently specified
decoded bytes. Its five extents are 2 × 2 × 2 × 2 × 3; it
targets physical recipient bits 0 and 2. The expected selected
LMEM bytes cover 0x160–0x17f and 0x190–0x19f, with no write into
the swizzled gap. Independent stock loads witness the selected
words at 0x160 and 0x190. Observing exact writes into both
recipients is not equivalent to reading back all committed bytes.

A second authorized raw stream contains a first copy at distance
zero, before any output, with a declared length that covers the
tail. Its modeled backing is clean: a decoder error is not an
instruction or memory-transport error. The relevant proof is that
the actual input drain and typed failure reach both real roles,
without tensor output, a stale success, or borrower reuse. Ordinary
diagnostic stores and role acknowledgments do not count as tensor
writes or a successful group retirement.

## Configured modeled evidence

The [stock-role Snappy verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-snappy.json) passed **132,744 checks**.
The rank-five raw stream produced 48 bytes and committed exact
swizzled writes to each selected stock bank. Both roles woke on
their real barriers and each executed an independently checked
load. The second job used clean modeled memory but contained an
invalid zero-distance copy. It paid the declared input tail,
reported a real typed error, and produced no tensor writes, wakes,
or successful group retirement. No production logic changed.

```sh
make wave16-dxa-rv64-guarded-role-pair-exec-snappy W16_VERILATOR=/path/to/verilator
```

The matching receipts are based on the real stock paired interface
and two deterministic raw packets. This check does not cover the
remaining formats or make a physical device claim.
