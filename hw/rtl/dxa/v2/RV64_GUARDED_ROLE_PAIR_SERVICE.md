# Two private stock RV64 roles for one guarded CTA group

The opt-in pair service composes one [guarded descriptor
service](GUARDED_DESCRIPTOR_SERVICE.md), one [role
projector](GUARDED_CTA_ROLE_PROJECTOR.md), and two [private stock
endpoints](RV64_GUARDED_ROLE_TXBAR_ENDPOINT.md). Logical role 0 maps
permanently to physical slot 0 and role 1 to slot 2. Slot 1 is inert.
The local memory ports use the actual configured 32-byte stock DMA
row geometry. Each endpoint has its own KMU, mailbox, WCTL, TXBAR,
LMEM interface, and exact private startup sequence.

One host bind atomically starts both private leases and captures the
common immutable descriptor. The common native P41 publication
requires both real local claims and both applied stock EXPECTs.
The common epoch never substitutes for either member sequence.
A publication offer may be held but is not withdrawn. Each endpoint
uses its own typed result and stock WAIT/TXBAR without waiting for
the other member's firmware. Accepting one member receipt does not
retire the other member or the common grant.

A held host result keeps the original provider terminal alongside
both immutable member receipts. Each receipt already requires its
own tagged program ACK, trusted drain certificate and real private
mailbox release. The host taking the success receipt is not itself
reclaim: a subsequent exact-epoch internal commit retires both
members on one edge. A shared modeled source failure can produce
different committed prefixes. The two private failures do not wake
either core, and the failed group cannot be refilled through ordinary
retirement. If a local member breaks before any accepted common
publication, there is no genuine peer or raw completion to report.
Coordinated reset, after taking old transport out of circulation,
is the only defined recovery from quarantine.

This verification fixture attaches two physically separate derived
stock RV64 core instances. It holds each straggler in turn on its
actual tagged private mailbox sequence-load return, after both had
claimed the group. It does not demonstrate opposed KMU admission or
CLAIM ordering. The isolated generated-core fixture is not a default
core/socket route. Drain certificates and physical grants are trusted
inputs; no physical, global memory-coherence, or foundry result follows.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-role-pair-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-service.json) records 53,478
checks in 2,535 cycles and 18
stock SRAM readbacks across the two selected slots. The fixture observes
each actual service write's full configured DMA row address. It uses
independent private direct DMA reads to verify selected SRAM content;
the reported full-row probe mask is a fixture property, not a returned
stock DMA field. No third SRAM was bound or probed.
