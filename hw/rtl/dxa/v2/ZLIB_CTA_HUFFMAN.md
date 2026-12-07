# Wrapped Huffman frames through the guarded CTA read service

This verification checkpoint uses the unchanged opt-in
`VX_dxa_v2_zlib_cta_read_service` and the existing bench topology: the
real guarded READ client, the zlib envelope and raw DEFLATE decoder,
the real stock banked LMEMs, the typed completion path, and the gated
stock LSU port. The PHY is modeled. The test does not change RTL,
stock/default routing, the public format, or consumer barrier behavior.

The directed run submits a dictionary-free fixed-Huffman zlib member,
a dynamic member with one extra whole raw byte, then the original valid
dynamic member without a shared reset. Both valid members decode to 32
bytes. With the destination 24 bytes into a 32-byte row, each selected
CTA must write an 8-byte head and 24-byte tail to two real rows. The
test compares word values on the stock fixture port and, for authorized
reads, also on the separate gated stock LSU port.

In the middle frame the extra byte `a7` precedes the unchanged,
otherwise correct Adler-32 trailer. The test withholds the fifth actual
guarded media response at byte address `0x340`, beat 13, lane 1 until
all four bank writes are accepted and four independent full stock-bank
readbacks confirm the payload. Physical media acceptance then delivers
the extra byte. The frame must report transfer failure, with source
codec error, zlib raw error and nested raw size error. The recorded
commits are still 32, 0 and 32 bytes across CTAs. Neither queued request
may reach the gated stock LSU. A clean dynamic member afterward must
use it successfully.

The host independently decodes each clean member and sees one unused
raw byte in the malformed body. Host rejection is useful corroboration,
not an oracle for the RTL's internal error number. Native simulation
does not establish read isolation for the separate stock port, rollback
of accepted writes, cache coherence, modeled-to-physical equivalence,
or silicon sign-off.

## Reproduce

In an out-of-tree build configured with `--xlen=64 --profile=aigpu-b2-tile
--osversion=ubuntu/focal`, run:

```sh
make wave16-dxa-zlib-cta-huffman W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-huffman.json) records **42,107 checks
in 3,253 cycles**, the exact inherited front-end diagnostics, and the two
separately compiled controls. The named test has no host libz dependency.
