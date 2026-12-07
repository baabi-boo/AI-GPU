# Opt-in guarded DXA-to-CTA service

The service binds the existing DXA HBM reader, direct CTA LMEM adapter,
completion receiver, and typed completion dispatcher. It exposes the
complete parameterized descriptor, one dedicated guarded 64-byte READ
client, direct per-CTA DMA ports, per-CTA held completion and a held
aggregate. Existing stock DXA instructions, barrier endpoints, and
memory-controller instances are not replaced.

## Ownership

The actual engine command acceptance books all three owners on one
cycle. The service does not expose an independently handshaken,
speculative expectation or raw done. It observes the real DXA
expectation, passes the actual terminal to its typed receiver and
directly transfers the receiver's retirement to the dispatcher.
One mailbox can accept while another is backpressured. The next
command is not admitted while a selected CTA result or the final
aggregate is still owed. A DMA commit is the grant of an actual stock
DMA write. It is not a claim that a core has passed a barrier or that
a cached or remote observer sees the data.

The dedicated guard client has at most one unresolved fixed-tag read.
A wrong operation or foreign tag cannot complete it. A foreign response
while a read is owed raises a sticky diagnostic and poisons that read;
the service consumes the genuine matching response before it completes
as an error. A foreign response outside a transaction is diagnosed but
does not create a request or data. The frozen reader cannot consume a
same-cycle reply at request acceptance, so a correctly shaped coincident
reply is held until the request is registered. Both endpoints need
coordinated reset and drain. Duplicate exact reused-tag responses are
not distinguishable on this interface, which has no epoch.

The DMA bridge receives the full logical row. It rejects an
unrepresentable or out-of-aperture endpoint row before narrowing to
the physical DMA address. A failure can leave a previously committed
prefix, which remains separately accounted for each CTA. No rollback,
global memory visibility, or arbitrary stock DMA ownership is claimed.

## Directed scope

The integration checks one noncontiguous rank-five sparse multicast,
one real raw Snappy transfer, one actual matched modeled PHY read
failure after earlier writes, and one actual high-row bridge rejection
without bank aliasing. It keeps the bank memory real in RTL and checks
selected and untouched bytes through the stock LSU ports. Both
independent CTA-delivery orders are driven, and the next command is
offered during the prior held mailbox and held aggregate.

The separate guard-protocol scenario explicitly injects one wrong echo
at the interface while the original modeled PHY response is owed. That
synthetic event is not part of the four ordinary transfer cases and is
not described as a physical media fault.

Physical timing, FPGA and silicon measurements, host cache coherence,
stock barrier qualification, and foundry sign-off are outside this
scope. The frozen HBM path operates against a modeled PHY.


## Reproduce this scoped evidence

From a configured build outside the source tree with pinned Verilator 5.050:

```sh
make wave16-dxa-guarded-cta-service W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-service.json) records
**64,732 checks in 5,047 cycles** for the four normal transfer cases,
and **1,341 checks in 94 cycles** for the separate
wrong-echo scenario. The latter still waits for a genuine matched guard
response after the synthetic event. Both modes run from the same binary.
