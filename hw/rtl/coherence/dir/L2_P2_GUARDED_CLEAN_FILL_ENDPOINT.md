# Optional clean L2 reads on mounted guarded memory

This endpoint uses the original frozen L2 slice for its directory, SLC
data, lookup and response. It connects only that slice's qualifying
backing **reads** to an independently owned typed record slot on the
mounted P97 RS memory path. It neither changes the cache implementation
nor attaches modern write receipts to the legacy fill pipe. The other
typed memory slot represents an independent modeled peer, not another
coherent requester of the same cache line.

The configured endpoint owns a single fixed request source, partition
and contiguous cache window. Only the aligned **lower 64-byte sector**
of a 128-byte line may enter the old cache, with sector mask `01`.
The window contains at most one full 128-byte line per available set. This avoids
claiming arbitrary 128-byte lines or exercising replacement of dirty
entries. A widened exclusive-end check precedes address projection.
An unsupported but admitted address receives a held local error with
its original address and transaction ID and a separate local-reject
bit. Media that never mounted grants no slot at all.

The wrapper captures one original request and keeps it owned until its
outward response accepts. A lower read is a debt only after the real
frozen request and typed memory agree on acceptance. A lower typed return can settle only that outstanding address and ID
when the frozen cache accepts it. A modeled read failure keeps
zero data and error/poison and cannot become a successful fill.
An unexpected write, snoop or foreign response earns no credit;
subsequent work may park until coordinated reset. This is not a
fault-recovery or posted-write protocol.

The endpoint does not qualify both line sectors, a cache cluster,
dirty writeback, coherent invalidations, the default routing,
physical HBM, throughput or reset recovery.

## Configured modeled evidence

The [clean L2 read through guarded memory](../../../../docs/project/evidence/b2-wave-16/w16-l2-p2-guarded-clean-fill-top.json) passed
**5,123** mounted checks. A real frozen cache miss waited for its
original physical read return while the separate typed peer completed.
The matching result fed one genuine cache-bank fill and its acknowledgment.
The original DATA_E reply stayed held. The same address under a different
transaction ID then read the actual cached bank and returned DATA_S
without another backing read. A second genuine modeled memory read failed
and produced the original poisoned cache result without a fill.
Three unsupported addresses returned tagged local errors without touching
the cache or memory. The rejected-first format passed **1,131**
checks with no application traffic and refresh on all four lanes. The
scope is the aligned lower 64-byte sector and one read-only requester.
It does not change legacy writeback, default routing, or physical gates.

Generic structural elaboration reported zero problems for this configured clean-read model. The old cache remains unchanged and the tests do not qualify the other line sector.

```sh
make wave16-l2-p2-guarded-clean-fill-top W16_VERILATOR=/path/to/verilator
```
