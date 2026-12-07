# Read a computed FP32 result through a separate guarded AXI client

This test-only composition combines the unchanged owned sparse MXFP4
compute and result store with the existing narrow-scope guarded AXI
adapter. It uses client 7 for the actual masked compute WRITE and client
8 for a separate AXI READ. It neither changes existing production RTL
nor changes the stock CPU, GPU, DMA, or coherent SoC path.

The lease binds one valid 64-byte result beat. A successful vector uses
the unchanged guard to read, merge, encode, and write only the selected
FP32 words (columns 0, 3, and 6). The directed readback does not use a
C++ memory-array peek as its consumer witness: it expects the separate
real AR/guard/PHY/R path to return all 64 bytes at the programmed
address, including the 52 bytes not selected by the compute store.
The adapter subset is a single aligned, unlocked, full-width INCR read
with an eight-bit AXI ID; the test does not certify general AXI.

The directed first reader obtained its own logical guard slot while the
physical p7 write completion is still owed. The response ledger keeps
p7 and p8 client-local tags separate even when their numeric values
match. The physical WRITE token may be withheld beyond the normal
turnaround. The guard releases matching same-beat dependencies on its
own native completion, not when a consumer accepts the final store
receipt. An observation of client response, controller scheduling,
and the physical model must preserve those different events. A second
ordinary read follows the genuine store receipt and lease release.
A separate true read error must return the matching AXI ID and SLVERR
with zero data, not a successful data result.

This is source-pinned, modeled verification. It does not establish
host coherency, ordering of unrelated beats, performance, physical
memory semantics, or FPGA, silicon, foundry, and stock product behavior.


## Run the directed check

From a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-guarded-result-axi-readback W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-axi-readback.json) records
**152,305 checks in 8,661 cycles**, two successful full-beat
readbacks, and one actual modeled read error. The readback comparison
uses the real R channel, not model backing-array inspection.
