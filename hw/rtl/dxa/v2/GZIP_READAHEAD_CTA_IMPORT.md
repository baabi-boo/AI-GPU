# Checked read-ahead gzip import to CTA local memory

This optional composition accepts one trusted context at a time.
It checks the full 64-byte, four-byte-aligned LMEM interval against the
caller-owned target window and the mapped stock rows before
starting the [guarded gzip store](../../de/GZIP_READAHEAD_STORE.md).
The store still checks source and HBM destination grants.

The [existing guarded CTA service](GUARDED_CTA_SERVICE.md) gets a
linear rank-one request for sixteen four-byte elements only after
a genuine, accepted store receipt confirms the matched 64-byte
writeback. The service reads the stored HBM bytes through its own
guarded client. Neither the host-facing wrapper nor the test routes
the verifier's record directly to LMEM.

The lease remains live through the accepted CTA aggregate and the
accepted host result. Its HBM commit count is separate from each
recipient's delivered byte count. For example, a true later media
error may produce a CTA failure while the HBM count stays 64 and
the already accepted LMEM byte strobes stay in effect. Nothing is
rolled back. Per-CTA mailboxes remain separate from the aggregate.

## Reproduce

```sh
make wave16-dxa-gzip-readahead-cta-import W16_VERILATOR=/path/to/verilator
```

The [exact modeled receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-cta-import.json) records **30,989
checks in 2,445 cycles**, including distinct readable CRC failure,
failed modeled PHY write, true third payload-read failure, complete
delivery and local overrun. The partial job made four four-byte
stock bank writes across the two selected CTAs; the successful job
made 32. Ordinary stock reads confirm the data and adjacent sentinels. The
unselected CTA remains unchanged. This does not exercise arbitrary
tensor layouts, an architectural barrier route, default dispatch
or physical hardware.
