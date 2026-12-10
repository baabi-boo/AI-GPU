# Replay guarded codec record reuse

This option connects the two guarded reader lanes to disjoint,
non-repeating lower tag spaces. A reader handshake reserves a tag;
a reply cannot spend that tag until the guard actually accepts its read.
The old local tag is returned to the original reader. The outer record
rearms only after its typed response pays and the transport is drained.
A request that cannot reserve enough tags rejects before any lower read;
exhaustion never silently wraps within one coordinated reset.

Build from a clean out-of-tree RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-de-guarded-record-reuse W16_VERILATOR=/path/to/verilator
make wave16-de-selectable-cold-codec-unit W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-selectable-codec W16_VERILATOR=/path/to/verilator
```

The configured source was [`e6df121`](https://github.com/baabi-boo/AI-GPU/commit/e6df121d376885afabb6093b2af944d0dd22ed1b). In the mounted test, the stock
guard, scheduler and SECDED controller issued 20 reads to a modeled
two-channel PHY. The same record service completed gzip, LZ4, and Snappy
without another reset, and refused an over-budget descriptor without
spending a tag. During a later genuine read, the test substituted one
older tag on the client side of the guard while holding the genuine
newer response. The old head did not create a reader reply; the later
authentic head did. The interrupted record returned protocol status with
zero bytes, and the fault blocked another admission. This was deliberate
tag substitution at the guard client boundary, not a replay at a physical
PHY. A control that allowed the old zero tag failed before that reply
could pay. A separate unit proved that a nonzero error payload cannot
spend debt even with the current tag.

The one-shot P224 product simulator still uses its existing configuration;
all six previous file cases matched their prior results. This milestone
reuses the decompression record service, not the complete cold tensor
job. It does not qualify real memory devices, timing or throughput.
See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-guarded-record-reuse.json).
