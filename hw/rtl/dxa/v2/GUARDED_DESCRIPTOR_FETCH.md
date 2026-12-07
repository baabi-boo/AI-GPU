# Guarded device-memory descriptor fetch

This opt-in producer reads a fixed, versioned tensor record from two
whole, consecutive HBM beats. It then offers a command to the unchanged
guarded CTA transfer service. A dedicated guarded metadata client reads
only the record; the CTA child uses a distinct guarded payload client.
A successful fetch receipt means that the downstream command was accepted,
not that a CTA write or aggregate completion was accepted.

## Record format

Integer fields are little endian. Byte zero is the least significant
byte of metadata beat zero. The descriptor start is aligned to 64 bytes.
The trusted binder provides the descriptor address and bounded metadata
window separately from the payload and destination windows. It also
provides the command tag, selected CTA mask, and local destination base.
Untrusted descriptor bytes cannot select those grants, identity, or CTAs.
A trusted LMEM interval authorizes enabled byte lanes, not a guarantee
that all underlying row addresses are private.

| Bytes | Encoding |
| --- | --- |
| 0–3 | ASCII magic `DXA2` |
| 4 | Version 1 |
| 5 | Rank 1–5 |
| 6 | Element-size logarithm 0–3 |
| 7 | Bits 1:0 swizzle, bit 2 im2col, bit 3 decompress, bits 5:4 codec; bits 7:6 zero |
| 8–15 | Unsigned physical payload address |
| 16–25 | Five unsigned 16-bit shape entries |
| 26–35 | Five unsigned 16-bit extent entries |
| 36–55 | Five canonical signed 32-bit encoded origins |
| 56–85 | Five unsigned 48-bit byte strides |
| 86–93 | 64-bit out-of-bounds fill |
| 94–97 | Unsigned expected output byte count |
| 98–101 | Unsigned encoded input byte count |
| 102–115 | Seven unsigned 16-bit batch, step, dilation and padding fields |
| 116–127 | Reserved, all zero |

The bound on uncompressed reads is conservative: the binder authorizes
the entire underlying tensor, not only the touched tile. For nonnegative
strides the exclusive physical bound is the source plus the sum of each
physical (shape−1) times its stride, plus one element. An im2col kernel
axis does not become an additional independent physical stride. Compressed
input is bounded by its declared encoded byte count; output is bounded
independently. Both HBM windows enclose complete normalized guard beats,
and all sums must be compared at full width before any address truncation.
The destination bound rounds expected bytes up to the swizzle group.
The frozen child independently requires its actual validated extent
product to equal expected bytes before accessing payload or DMA. Child
validation and child delivery therefore still belong to its typed receipts.

## Fetch receipt

The typed status is 0 for downstream acceptance, 1 for invalid trusted
context before fetch, 2 for a real matched metadata error, 3 for an
invalid record, 4 for a payload or destination span outside its bound,
and 5 for a protocol error resolved at the genuine outstanding terminal.
The prefix count represents accepted clean metadata beats, not payload
or DMA progress. The corrected flag is meaningful on successful
acceptance and aggregates both metadata replies.

## Ownership and use limitations

Only a real accepted READ creates an owed metadata response. An unrelated
envelope cannot settle it, and a failing upper beat cannot provide the
descriptor needed to launch. A held child command or held fetch receipt
must retain identity. The caller must not mutate the record during both
reads and must preserve the trusted payload and endpoint assignments through actual
child aggregate acceptance. Changing an HBM window after an individual
native reply is not equivalent to ending the CTA job. Coordinated reset and flush remain necessary.
This interface does not establish atomic two-beat snapshots, generation-
independent replay protection, coherent stock routing or device-level evidence.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-dxa-guarded-descriptor W16_VERILATOR=/path/to/verilator
```

The [source-bound verification](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor.json) records **64,808
checks in 4,977 cycles**, six cases, 10 metadata reads, 41 payload reads
and 390 stock-path readbacks (including six held readbacks). It binds
the real stock LMEM banks, exact inherited warning signatures and modeled
PHY, not the default/stock descriptor route or hardware qualification.
The directed cases do not separately establish compressed, im2col,
nonzero-swizzle, metadata correction, or equal-tag replay behavior.
