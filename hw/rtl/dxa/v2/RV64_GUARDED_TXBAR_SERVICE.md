# Reusable private RV64 guarded TXBAR service

This opt-in service combines the [typed mailbox](RV64_CTA_MAILBOX.md),
the [stock-local TXBAR bridge](GUARDED_CTA_TXBAR_BRIDGE.md) and the
[guarded descriptor service](GUARDED_DESCRIPTOR_SERVICE.md). It owns
one private placement and one immutable accepted descriptor at a time.
Matching checked startup fields on the actual trusted KMU stream
bind the real stock core admission and both private leaves. The real
program CLAIM and stock EXPECT precede publication. The service
does not authenticate arbitrary firmware or allocate global resources.

One true P41 aggregate and matching CTA event corroborate the result.
The P53 mailbox and P59 barrier keep their own acceptance obligations. The verified physical selection is warp 0 on local slot 3; the trusted binder is responsible for that placement.
Before releasing the mailbox the binder must certify the exact live
sequence after the real program ACK and actual drain. The component
does not measure core quiescence itself. A successful barrier lease
lasts through the held public result. The outer lease retires only
after actual host acceptance and the nested barrier lease deasserts.

A genuine matched failure reports the already committed diagnostic
prefix without granting a successful TXBAR. The owner can acknowledge
and drain, and the host can accept the failed receipt exactly once,
without permitting reuse of the quarantined barrier. The trusted
integrator must reset the private core/barrier path and transport
together to recover that slot.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-txbar-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-txbar-service.json) records 24,084 checks
in 1,143 cycles through an isolated, source-bound private RV64
fixture. The good program made one actual WAIT and SRAM load; on
a matched modeled error it diagnosed its four-byte committed prefix
without issuing either, then drained. This does not change the
stock core source or the default route, or qualify system
coherence or physical hardware.
