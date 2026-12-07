# Opt-in masked MXFP4 K32 tile execution

This owner accepts one leased AF4S B tile request and one column mask for one
K32 block. It captures packed A, raw A scale, caller identity and the selected
FP32 seeds on the real reader transfer. The publication's job identity comes
from the actual shared launch handshake. A zero mask is a local rejection;
it cannot issue reader traffic. Lease release has priority while idle and is
blocked from actual command acceptance through consumption of the terminal.

Exactly one matching successful reader reply enters the unchanged compact
prefetch. The original prefetch stores the entire packed B tile and its raw
scales. The owner keeps that head valid across earlier columns without
consuming it. It issues selected columns in ascending order to one unchanged
serial accumulator, giving each column its original FP32 seed from the
owner's bank. The actual final selected serial issue pops the prefetch;
the serial accumulator already owns that packet. The owner records each
actual rounded result and its own sticky arithmetic flags separately.
The prefetch's C fields are unused in this composition.

The public vector is valid only after the last accepted serial result. It
has one bit identifying each selected column, one FP32 word and sticky flag
vector for each selected column, and zeroes in all unselected slots.
Backpressure keeps the whole response stable. A correction indication is
tile-wide and separate from numeric flags. A matching reader error bypasses
prefetch and arithmetic and returns zero result fields; a protocol anomaly
cannot consume an unrelated owner's debt. There is no same-edge refill on
response acceptance, no reset/replay recovery guarantee, and no stock
default replacement.

The directed test compares real modeled reader traffic for a full-mask
operation and the same eight columns submitted as separate one-hot operations
on the same compiled model. It checks all published result bits against the
same independently constructed operands and FP32 reference. This establishes modeled request counts, not hardware timing, throughput, a fused
K32 dot product, or a multi-K matrix pipeline.


## Run the directed verification

In a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-masked-tile-execute W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-masked-tile-execute.json)
records 9 accepted and matched reader transactions for the full mask,
versus 72 for eight one-hot submissions of the same inputs to the same
implementation. It compares the 32 actual group FP32 and flag results
and all eight terminal columns. Sparse-mask correction is a tile diagnostic.
Zero mask issues no reader traffic; the matching final-read error runs no
arithmetic. The two compiled controls fail one input-ownership oracle by
different causal edits: premature real prefetch pop and wrong column seed.
External early and foreign reader echoes are assertion/static scope, not
driven cases in this bench.
