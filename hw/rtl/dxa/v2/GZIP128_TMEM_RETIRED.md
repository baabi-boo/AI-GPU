# Optional signed K16 tile writeback and readback

This opt-in path retains the complete epoch-qualified K16 receipt, including
both stock loads, both ordered array contributions and the real final tile.
Only an accepted good tile can start a destination store. The result uses
plain tensor-memory row 4, word 32, in the same exclusive modeled allocation
as input rows 3 and 6. Each of the eight full-width output words contains
two row-major I32 cells. The destination store retires only after its
matching stock ACK and all eight distinct full-write commit observations.
A separately authorized stock read can only start after the public good
write receipt is accepted. Its outbound result can never substitute cached
compute data for an actual returned stock word.

The router gives the original importer the first two stores and the
compute consumer both original loads, with independent one-way handovers
after the corresponding paid receipts. Later faults do not return a held
route to its original owner. A failed or incomplete store is not rolled
back and cannot authorize an output read.

| Configured scenario | Checks | Modeled cycles | Stock stores/loads | Result |
|---|---:|---:|---:|---|
| Healthy signed tile | 5,244 | 800 | 3/3 | All 16 I32 cells match |
| Clean but unequal stock read | 5,244 | 800 | 3/3 | Typed mismatch, zero public data |
| Actual corrupt gzip trailer | 3,496 | 608 | 0/0 | No tile or output operations |

The mismatch case reversibly substitutes a valid re-encoded word at the
selected actual bank 2 / word 32 read decoder operand. Stored SRAM still
contains the correct word. The original third stock load pays OK with no ECC
event and one unequal word. The public result reports `READ_MISMATCH` rather than
returning data. That is a verification control, not a general integrity or
recovery claim. The genuine corrupt-gzip case completes source traffic but
issues no destination stores, loads, array work or writeback/read receipts.
Both isolated units separately pass: routing 87, owner 358 in 18 cases.
These are bounded models, not physical qualification, throughput results,
a default change, or HBM result export.

From an out-of-tree RV64 `aigpu-b2-tile` configure, run
`make wave16-gzip128-tmem-retired` with pinned Verilator 5.050.
Pin-level targets: `wave16-gzip128-tmem-retire-route-unit` and
`wave16-gzip128-tmem-retire-owner-unit`.
Configured source: [`33895f3`](https://github.com/baabi-boo/AI-GPU/commit/33895f33bedb68d3bbb5c844880ace5c41451e62). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-gzip128-tmem-retired.json).
