# Optional guarded gzip128 to INT8 K16

The guarded read-ahead source and fixed gzip core provide a single
checked 128-byte record. The import owner waits for the matching paid
source/codec result, validates all 128 bytes are staged and then
separately owns two serial full-width tensor-memory stores. This
optional composition requires a dedicated plain region 1, warp 2
allocation, with no competing writers or remapping.

| Record bytes | Store row | Stock word in banks 0–7 |
|---:|---:|---:|
| 0–63 | 3 | 24 |
| 64–127 | 6 | 48 |

Each row needs eight independent matching bank commits and its own
accepted stock store acknowledgment. A failed upper store cannot
qualify the whole record and does not undo the lower store. The compute
owner opens only after an accepted clean import result and matching
epoch. The existing signed consumer waits for both real loads before
offering ordered K0 and K1; it returns the original signed I32 tile.
This is not an output writeback/export or default pipeline change.

| Configured scenario | Checks | Modeled cycles | Paid PHY reads | Stock stores/loads | K steps | Final tile |
|---|---:|---:|---:|---:|---:|---:|
| Checked gzip128 → signed K16 | 3,244 | 736 | 21 | 2/2 | 2 | 1 |
| Actual corrupt gzip trailer | 2,288 | 608 | 21 | 0/0 | 0 | 0 |

Both cases deliver genuine guarded source reads over three distinct
backing beats, including repeated narrow requests. Healthy output is
independently scored across all 16 I32 cells. For the rejection case
only the input trailer changes; source bytes are read and paid, the
real gzip CRC check denies the record, and no tensor-memory store,
load or array offer occurs. Separate pin-level testing passed 315 checks
in 14 scenarios, including incomplete/foreign bank evidence and owed
store retirement. Those do not establish mounted fault recovery,
physical hardware, foundry signoff, or performance.

From an out-of-tree RV64 `aigpu-b2-tile` configure, run
`make wave16-guarded-gzip128-tmem-kpair` with pinned Verilator 5.050.
The isolated target is `make wave16-gzip128-import-owner-unit`.
Configured source: [`325b0c8`](https://github.com/baabi-boo/AI-GPU/commit/325b0c8355bc12354ab76c408fd8c7e427af2713). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-guarded-gzip128-tmem-kpair.json).
