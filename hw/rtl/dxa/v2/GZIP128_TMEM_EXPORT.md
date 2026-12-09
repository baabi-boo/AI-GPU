# Optional guarded modeled export of the checked signed K16 result

The export owner consumes the original P160 typed row-4 read receipt. Its
only data source is that accepted stock read, not a cached tensor array
result. The aligned 64-byte output must have separate writable authority
and cannot overlap the entire accepted compressed source aperture. The
mounted example starts at address `0x300`, next to the exclusive source
end at `0x300`, with no overlap.

The original row write retirement must precede booking the output grant.
The write-only third window client opens only after its actual stock
configuration and public authorization receipts are both accepted.
The export then owns the joint read and export claim, holding outstanding
obligations across the relevant backpressure. A matching good read yields
eight little-endian pairs of signed I32 cells. The real stock-window client
offers one 512-bit WRITE with all byte strobes; a matching actual native
and modeled PHY terminal pays the downstream debt. Only the qualified
successful client terminal can authorize 64 verified-by-write bytes in
the held public result.

| Configured scenario | Checks | Destination output | Public outcome |
|---|---:|---|---|
| Checked signed result | 7,265 | One native and one corresponding PHY write | 64 verified-by-write bytes |
| Corrupt gzip trailer | 4,654 | No destination write or authorization | No export receipt |
| Clean but unequal stock TMEM read | 6,937 | No destination write | `ROW4_MISMATCH`, zero verified bytes |
| Matched modeled PHY media error | 7,265 | One actual attempted and completed write operation | `WRITE_MEDIA`, zero verified bytes |

The bench independently checks the full stock-window client offer and
terminal, the native write, and the modeled PHY write's SECDED payload
and matching completion. It does not count a separate shared-guard slot
handshake and does not assert physical storage or post-write HBM readback.
The clean mismatch mode substitutes only the selected stock TMEM read
decoder operand with an independently re-encoded wrong word, without
altering the stored row or making an ECC error. The media mode is a
matched actual modeled PHY completion error, not a fabricated upper-layer
terminal or a promise of rollback.

The source-native and source-PHY tallies represent the same 21 source
reads at two boundaries, not 42 requests. Isolated checks: grant
106, result owner 327 across 17 scenarios.
This optional verification mount does not change the default profile.
No physical qualification, hardware persistence, timing, throughput,
automatic repair or rollback is asserted.

Run `make wave16-gzip128-tmem-export` from the out-of-tree RV64
`aigpu-b2-tile` configuration with pinned Verilator 5.050. Optional pin-only
targets are `wave16-gzip128-tmem-export-grant-unit` and
`wave16-gzip128-tmem-export-owner-unit`.
Configured source: [`cd53942`](https://github.com/baabi-boo/AI-GPU/commit/cd539424c03e85dae7e70ff2c2de750ca802b8d1). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-gzip128-tmem-export.json).
