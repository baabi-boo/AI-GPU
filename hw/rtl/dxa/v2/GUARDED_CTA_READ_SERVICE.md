# Reusable opt-in guarded DXA read service

`VX_dxa_v2_guarded_cta_read_service` binds the existing guarded
DXA transfer path to the existing CTA read gate. The production API
provides one descriptor handshake. A common accepted edge starts both
children, and the read gate observes only the real per-CTA and
aggregate completion handshakes inside the composition. Callers do
not supply separate launch or completion signals to the gate. The
composition does not change the two children's state machines or
add a buffer between their existing transfer boundaries.

Bind each physical CTA's DMA master and gated LSU master to the same
exclusively assigned local memory. In particular, a DMA request
transfer must mean a real bank write, not admission to another queue.
Keep that endpoint assignment until the accepted successful aggregate
and explicit tagged release have drained, or until the canceled
failure has drained. Each CTA and aggregate ready input is independent
of LSU or local consumer progress. The composition is not a stock
barrier and does not establish memory isolation when another port can
access the same bank.

The read gate still accepts only one aligned word in a valid rank-one,
unswizzled destination interval, after that CTA's accepted success.
A per-CTA failure denies the read even when all destination bytes
were committed. A matching no-arm preflight failure cancels through
the accepted aggregate. Guard, receiver, dispatcher and read faults
are separate, and never synthesize data or revoke a previously
offered read. Coordinated reset and clean drained endpoint ownership
are required; asynchronous reset across active peers, exact-tag
replay defense, rollback, host visibility and device behavior are
outside this boundary.

## Reproduce the test

```sh
make -j1 wave16-dxa-cta-read-service W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-cta-read-service.json)
records which new HDL top was elaborated with the unchanged stock bank
scoreboard, its five directed cases, and two separate compiled controls.
