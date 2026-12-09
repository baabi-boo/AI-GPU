# Optional signed INT8 K16 tile from two TMEM rows

The consumer owns one exclusive resident job. It captures two separately
tagged load receipts, in order, before offering any compute. Only two
clean full-row loads allow the stock INT8 array to perform K0 and K1
with the same descriptor. The first contribution is non-final. Only the
genuine final I32 result can be published, and the receipt remains held
until accepted.

The mounted fixture acquires a real TMEM allocation, writes both operand
rows through the stock store interface, and confirms every bank commit
and both original store acknowledgments. Its publication input is a
fixture attestation after that evidence, not a production DXA or
decompressor publication path. All bank transfers described here are modeled.

| Configured fixture | Checks | Modeled cycles | Stock loads | K steps and matching writebacks | Final stock result |
|---|---:|---:|---:|---:|---:|
| Healthy signed K16 | 1,045 | 153 | 2 | 2 | 1 |
| Selected upper-row ECC error | 857 | 103 | 2 | 0 | 0 |

The healthy tile is independently scored across all 16 I32 cells. The
separate ECC case changes only a read decoder operand at bank 2, word 48
in a verification-only source variant. It does not change stored memory
or generate an error flag at the consumer. The real returned upper
ECC error reaches a typed zero-tile load failure and starts no array work.
The isolated owner also passed 161 pin-level checks; they do not qualify
mounted fault recovery, a physical device, or a timing target.

From an out-of-tree RV64 `aigpu-b2-tile` configuration, run
`make wave16-tmem-i8-kpair` with pinned Verilator 5.050.
The isolated owner entry point is `make wave16-tmem-i8-kpair-owner-unit`.
Configured source: [`96b7239`](https://github.com/baabi-boo/AI-GPU/commit/96b723905d30dda040aa1d9d7bb63d3dc770b215). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-tmem-i8-kpair.json).
