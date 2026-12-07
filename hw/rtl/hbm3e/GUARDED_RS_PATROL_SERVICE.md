# Shared guarded RS patrol and foreground memory

This opt-in service connects two ordinary typed READ/WRITE endpoints
and the unchanged [bounded patrol](GUARDED_SCRUB_PATROL.md) to one
[guarded stored-codeword path](CODEWORD_GUARDED_TOP.md). The foreground
ports cannot issue the raw scrub operation. Their callers own
address authorization; this top does not enforce per-client ranges.
The trusted maintenance run is explicit and finite. A foreground offer is a hint to delay
new patrol work, not a cancellation of any request already owed.

A trusted owner declares the stored format once after coordinated
reset. Matching RS opens the service on a later cycle; a mismatch
leaves its memory admission closed until reset. This does not
detect how existing bytes were encoded or perform conversion.
An AXI adapter outside the service may buffer a request while
admission is closed. Refresh remains possible without a data CAS.

The fixture uses two stock AXI bridge instances and one real shared
encoded backing model. An actual repair write waits for its matched
media acknowledgment. A younger same-beat read that reached the
guard cannot offer a native read before that terminal, while an
disjoint byte-strobed write and a subsequent read can
complete. After the true repair terminal, the queued same-beat
read checks the acknowledged stored codeword and sees no further correction. A true repair write
error takes priority over an accepted STOP; the reported cursor
and failed address retain that beat, with zero repair credit and
no automatic retry in the fixture. No failed-beat probe is made.

## Reproduce

```sh
make wave16-hbm3e-guarded-rs-patrol-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-rs-patrol-service.json) records **3,022 checks in
613 cycles**, six modeled PHY reads, three writes, and two modeled
commits. The independent RS reference uses logical alternating
byte interleaves, not a physical device-interleaving contract.
There is no default route, cache-coherent SoC integration, physical
Chipkill qualification, live format conversion, or rollback claim.
