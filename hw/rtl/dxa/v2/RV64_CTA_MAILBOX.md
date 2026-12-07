# A private typed completion mailbox for a stock RV64 CTA

This optional mailbox serves an explicit, serialized, uncached
core-side binding. It does not reserve a shared MMIO address,
change legacy DXA instructions or barriers, or submit a hardware
transfer itself. The binder owns the actual core/KMU admission and
qualified drain. It supplies a fresh nonzero sequence and routes
only the selected core. This is not authentication of arbitrary
firmware or old messages across reused sequences.

The request uses the genuine stock memory-bus shape. Five low
64-bit words in 32-byte cells hold the claimant operation, result
sequence, result status and byte count, ACK, and version. A valid
ordinary LD must request all eight low bytes. Reads return the
exact accepted request tag and remain stable if held. Stores are
posted, not acknowledged by a fabricated LSU result. An invalid
read returns a neutral value without giving receipt credit.

A valid matching CPU claim admits the provider handoff. A typed
result stays with that sequence; the CPU must accept both the
sequence and status reads before its matching posted ACK can
be accepted. The provider acknowledgment can then be held and
the lease remains live until the binder sees the old core and
transport drained. ACK, by itself, cannot recycle the core.

## Reproduce

```sh
make wave16-dxa-rv64-cta-mailbox W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-cta-mailbox.json) records **11,548 checks in
727 cycles** with an isolated stock one-core RV64 configuration.
The same instruction image runs for two successive stock KMU
launches. Both use actual tagged instruction and ordinary LSU
transfers. The fixture, not a real HBM provider, supplies success
or a typed failure after real direct writes to the stock LMEM
banks. The successful kernel reads LMEM; the failed kernel never
issues a local load. In each case the response to the real terminal instruction
fetch is withheld after the provider accepts the correct ACK, so
the old owner is still live until the instruction and core drain.
This is not a claim about the actual HBM-to-LMEM provider, a shared
memory map, default routing, or physical hardware.
