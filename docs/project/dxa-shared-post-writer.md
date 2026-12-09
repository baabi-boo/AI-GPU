# Shared POST writer and booked AXI-Lite return

The optional mounted board uses one tracked composition of the existing physical
writer and existing depth-one booked owner. It has no additional state. The
caller still owns scope and request-kind authority. Prospective lane selection
steers the allowed request; only the saved lane steers physical response
readiness and the returned events after a real book. Raw idle, taken, and
result remain available as inputs to the surrounding quiet and rearm logic.

Twenty-four prior mounted cases retain their exact stdout. In the additional
case, eight samples present eager wrong-lane READY while the original fifth
scoped low-word B is held. No second warm command is accepted. Its real owner
then pays that same B once and both original retirements complete. The distinct
compiled inverse selects response READY with the prospective lane instead,
and fails at cycle 5087 before an incorrect payment. The complete set covers
25 simulated cases, 2,646,081 checks and 108,472 cycles. The separate narrow
cold CLI reproduces seven executions, 275 checks and 24 baseline files; this
new optional composition is not enabled there. The fixed wrapper still uses
the repaired common writer.

The common writer's old reduction-to-literal-X check made BVALID unpayable in
the pinned generic synthesis, despite behaving as intended in simulation.
Using explicit binary parity outcomes preserves the intended four-state
predicate (only an entirely known BRESP is admitted). The separate mapping
gate drives real reset, book, AW/W, taken, held B and pay edges through both
the fixed wrapper and the scoped writer. It checks 148 properties across eight concrete bounded low-word traces, one
for each combination of writer entry point and binary response and sees each archived pre-fix profile fail
at the held response. This is a bounded generic writer check, not proof of whole-board synthesis,
a particular physical implementation, or hardware qualification. In
particular, P206 did not repair the separate warm handoff and checked-ingress paths.
P207 later adds isolated checks for both; see [the follow-up repair guide](dxa-mapped-ingress-chain.md).
The combined route is not qualified as a mapped board.

After configuring the B2 RV64 profile out of tree and preparing `hw`:

```sh
make wave16-dxa-shared-post-writer W16_VERILATOR=/path/to/verilator W16_P195_IVERILOG=/path/to/iverilog
make wave16-dxa-scoped-writer-mapped-b W16_BMAP_YOSYS=/path/to/yosys
```

Named measured source: [`bd82023`](https://github.com/baabi-boo/AI-GPU/commit/bd820236793fac37c6ffa6e59acc8664d9ce6bc6). See the [evidence record](evidence/b2-wave-16/w16-dxa-shared-post-writer.json).
