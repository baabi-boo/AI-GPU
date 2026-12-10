# Replay the second stock tensor-memory lease

This optional mounted profile observes successful paid stock closure for
the original job and payment of the fresh boot proof. Only then does it
allow one distinct, newer prepare cookie through the original stock
allocator. The proof ties the paid response to the exact new cookie and
boot, checks the real ALLOC and QUERY receipt, and confirms that the
public stock lease is live. The allocator can have booked the region while
the report is being held; that is not the same as host lease confirmation.
A held response alone cannot confirm the lease.

In a clean out-of-tree RV64 aigpu-b2-tile configuration:

```sh
make -C hw
make wave16-dxa-second-stock-lease-authority W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-second-stock-lease W16_VERILATOR=/path/to/verilator
```

The configured source was [`7c28e11`](https://github.com/baabi-boo/AI-GPU/commit/7c28e115bd2739dd2a0d7065f51b6af6b38c8e07). The focused authority ran 23
checks across four cases; the separate real stock allocator run completed
27 checks with two allocations, one paid free, and three paid queries.
The focused runs directly check early and stale setup refusal; mounted
file fixtures submit the new setup only after observing the paid boot.
The mounted gzip, LZ4, and Snappy cases each preserved the original
64-byte result, held the new stock response for eleven samples, then
paid and confirmed it. The three malformed inputs retained their original
failure and did not advance to another lease through the observed
boundary. Boot-only, source-only, lease-only, selectable, and default
profiles were replayed under the same exact source.

This is a pre-silicon lease-only proof. It does not reopen the importer,
compute, or result authority; it does not establish a reusable full job,
physical-memory erasure, or hardware qualification.
See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-stock-lease.json).
