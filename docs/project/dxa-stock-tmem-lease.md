# Acquire the guarded export's local tensor-memory lease

The optional, exclusive K-pair endpoint mounts the existing stock TMEM
implementation. It offers one setup operation for region 1, warp 2, base
column 0, 64 columns and 32 rows, with no swizzle or second buffer. It
does not expose allocation commands to a peer, nor deallocate, retry,
flip, reclaim or rearm a job. Its host setup cookie is not the export
or import epoch.

The lease owner takes a genuine stock ALLOC request and observes its
one-cycle registered reply, without adding a lower response READY.
It takes a distinct QUERY and checks the exact region, owner and
granule map from that reply. The public setup report holds its exact
fields until accepted. Only a healthy acceptance of that report makes
the already allocated modeled region available to the client. A later
fault is reported separately and
does not retract a previously held lower request or already owed
data return. In particular, a late fault can leave an already offered
report unchanged while denying the live lease.

This replaces the P159 fixture's testbench-only region-table probe
in the mounted export service. All native store/load returns and
the genuine full-write commit sideband retain their existing paths.
The mounted run passed five cases (48,987 checks, 4,470 cycles).
In each, a legal import waited through real ALLOC and QUERY and
eleven held setup samples before the report paid. The old transfer
counts, original error states and true guarded-window closures are
still checked. The separate actual-stock allocator harness performed
69 checks across seven cases, including a real overlap rejection
using a test-only peer. That collision is not normally reachable
in the exclusive mounted topology. Independently compiled controls
failed when QUERY evidence or public setup acceptance was bypassed.
A generic mapped check verified 51 bounded observations of the
lease owner only. This is not a physical memory or timing result.

Replay at exact source [`a0d6a8b`](https://github.com/baabi-boo/AI-GPU/commit/a0d6a8ba8691602b4a8cd6ea798954a8af1b2382) in a separate configured RV64 B2
tile build:

```sh
make wave16-dxa-stock-tmem-lease W16_VERILATOR=/path/to/verilator
make wave16-dxa-stock-tmem-lease-owner W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
```

The [machine-readable receipt](evidence/b2-wave-16/w16-dxa-stock-tmem-lease.json) binds the source, tools, and
outputs. Replay older mounted profiles at their measured sources.
