# Opt-in production stock RV64 guarded-role island

A named build can generate the byte-pinned stock-core veneer outside the
repository. The generator changes four exact connection sites, verifies the
derived artifact, and inverses those changes to recover every stock source
byte. Its receipt names the original stock pin and the exact generated
artifact. Neither the generated stock core nor the generated verification
fixture is checked in or counted as new production code.

The island connects this veneer to the real [mailbox
aperture](RV64_MAILBOX_APERTURE.md). Every ordinary D-side port and original
tag remains separate from the typed private P53 path. Stock I, DCR, native
KMU admission and LMEM DMA remain genuine interfaces. The captured local
WCTL, direct stock phase response and TXBAR do not cross a clock or add an
arbitration cycle. The design is deliberately one same-clock non-VM RV64
world with local architectural core ID zero and stock memory geometry.

Local ingress empty is separate from downstream retirement. The caller
must withhold each current-owner ordinary, I, DMA, and command
attestation until its downstream work has actually settled, then keep
it valid for the qualified owner transfer. A stock pending DCR
operation can exist outside core busy or instantaneous bus visibility.
These levels must include that pending operation where appropriate, not
depend on the island's eventual seal. Passive I and DMA counts are not
independent tag authentication. The outer guarded service, not this island,
owns the actual P53 ACK and the exact tagged drain and lease.

Unsupported global WCTL is visibly refused before the local stock path.
Legacy instruction requests and legacy TXBAR each expose actual source
telemetry with READY low. That is not an architectural trap, and does not
undo or prevent the stock masked LMEM write that provoked the legacy
completion detector. The supported guarded DMA connection does not use
legacy completion attributes. The qualified native configuration has zero
L1 link latency: the core does not use the reported local path-empty input
to start DCR flush in that configuration. Nonzero-latency elaboration is
not a native flush-launch qualification.

This is an opt-in production building block, not a default socket or
shared cache/coherence integration, physical hardware, or a qualified
two-island production tile.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-role-island W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-island.json) records 28,891
checks in 1,444 cycles, including two managed firmware runs
and separately reset diagnostics for unsupported stock activity. Guarded
and ordinary backing are modeled, not physical-device measurements.
