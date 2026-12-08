# Private RV64 firmware through the guarded transaction barrier

This test-only composition exercises the [stock-local bridge](GUARDED_CTA_TXBAR_BRIDGE.md)
with a real RV64 core and stock instruction decode, warp scheduler,
KMU admission and local memory. A source-bound generator derives the
private core by changing two interfaces: WCTL routing and the local
TXBAR ingress. Its inverse must reproduce the exact checkout core.
The original core file and all checked-in default bindings are unchanged.
Inside the derived fixture, the real legacy source remains visible with
READY held low; the private bridge alone drives the stock local TXBAR.

A real RV64 program claims the [typed mailbox](RV64_CTA_MAILBOX.md),
issues one EXPECT and one ARRIVE, reads the typed terminal through stock
loads, and branches on the error. The clean path issues a real WAIT
with the phase returned by ARRIVE. The scheduler stays stalled while
the instruction and data sinks are receptive. The live guard-backed
terminal enables one actual TXBAR and wake; the same warp fetches its
next instruction and loads its SRAM result. The program then performs
its genuine ACK and drains.

In the separate failure case, a matched modeled memory read error
leaves one actual four-byte committed bank prefix. The same firmware
reports the typed status and prefix without executing WAIT or issuing
a local load. It acknowledges and drains; the failed barrier remains
quarantined and a subsequently offered fresh launch cannot refill it.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-cta-txbar W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-txbar.json) records 23,144 checks
in 1,097 cycles. The active successful WAIT uses phase zero, and the
failure's ARRIVE sees phase one. This is verification of an isolated
rewired instance, not qualification of the present default product
route, system coherence, or physical hardware.
