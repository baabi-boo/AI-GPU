# P93: two live AXI read IDs on one guarded RS1 fabric

This opt-in experimental integration keeps the P92 AXI writer, true four-lane RS1 mount, native requests, and global span interface. Foreground client 0 writes; clients 1 and 2 are separate ordered P74 read-ahead engines, with their full existing lower tags and actual returned direction. Router clients 3–6 remain local lane patrol clients. Mount must be registered before a host or lower read command can enter. The default product, existing P92 transport, physical contracts, and fixed AXI shape are unchanged.

Each slot retains its exact AXI ID until the matching host RLAST acceptance. A duplicate live ID is blocked even on the old RLAST edge, and an occupied slot is not combinationally reused. A competing distinct ID can enter a genuinely empty slot without waiting for the other slot's RLAST; a third live read cannot. R selects only an actual child receipt, changes preference only on a paid response beat, and pins slot/ID/data/status/LAST under public backpressure. Reader tags are local to a foreground client, not globally unique. Data and errors remain in per-ID order; a younger distinct ID may complete while an older one is held. Neither writer completions nor global span receipts arbitrate the R channel. A held result is not permission to report a separate future RX handshake.

The protected memory integration does not add coherence, fence semantics, PHY/JEDEC qualification, arbitrary reorder depth, or a second write slot. Order involving simultaneous traffic is limited to this explicit contract, rather than silently changing applications that use the older top. No sizing, area, frequency or throughput promise follows from generic structural elaboration.


## Configured modeled evidence

The [two-read AXI/RS span path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-read-pair-top.json) passed **17,993**
checks while mounted and **1,509** when the first format
declaration was rejected. A younger distinct ID returned a real R beat
while two older PHY reads remained owed. With its final response held,
a real preferred contender could not replace it. A third distinct AR
waited for capacity, and a matching ID waited through the old accepted
RLAST even with a spare reader. An independent masked write completed while the older final PHY read
still owed. All four AR, six R and the B handshake paid while the already
completed span's result stayed held. The rejected
format accepted neither AXI nor maintenance work; all four lanes refreshed.

The two lower engines can generate the same local tag without aliasing
because each owns a distinct lower guard frontend client. The reuse request
returned a known uncorrectable beat as zero-data SLVERR after actual
memory completion. Modeled reads and writes were verified against an
independent codeword and byte-mask model. Generic Slang/Yosys checking
reported zero structural problems, not measured area or timing.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-read-pair-top W16_VERILATOR=/path/to/verilator
```
