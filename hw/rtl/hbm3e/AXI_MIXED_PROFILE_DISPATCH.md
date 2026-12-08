# Mixed-profile host ingress for the isolated mounted RS1 model

This opt-in wrapper presents one host-facing port over the existing guarded
bulk and scalar host engines. It projects the previous split host wrapper
without changing the two engines, shared backing, or default wiring. The
shared address and data wires are broadcast; one selected profile receives
the handshake. The registered media declaration must open the existing
mount before fresh transactions. This is a pre-silicon model, not a new
AXI generation or a hardware interface qualification.

## Accepted profiles and ownership

* The tested bulk profile is the existing aligned 64-byte beat INCR path.
  The tested scalar profile is the existing aligned 64-bit, single-beat
  path, including the existing byte-masked read-modify-write behavior.
  SIZE 3 selects the scalar validator; other sizes go to the bulk
  validator. Selection does not make invalid attributes admissible.
  The old engines, not the dispatcher, decide the original typed rejects.
* The joint public/private AW handshake owns a single write until the
  original B is accepted. Forwarded W traffic pays only that owner's
  remaining LEN+1 credits; there is no pre-AW W handshake. The original
  write ownership and complete ID remain in force even when B is offered and
  the host withholds BREADY. A subsequent AW cannot take on that same
  retirement edge.
* Reads have two bulk reservations and one scalar reservation. The whole
  public ID must be free, including across profiles; that ID stays owned
  through the original accepted final R, with no same-edge reacquisition.
  LEN+1 credits and exact LAST position govern accepted beats, including
  local rejection trains. The selected real R's payload is stable under
  backpressure even if a different eligible real port arrives later.
* At the dispatcher boundary, a private R or B head refused as invalid
  cannot become payable when an earlier address or data handshake later
  changes the credit state. This direction/profile is parked until
  coordinated reset; an unrelated invalid head does not cancel an already
  offered valid peer or held older address. A sticky protocol fault
  prevents fresh routing but is not a recovery promise. There is no
  authentication of equal-tag replays or guarantee of escaping a broken
  selected peer.

## Measured modeled behavior

The [mixed-profile host ingress](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-top.json) passed **25,582**
checks across two modeled cases. In the **23,850**-check mounted
case, a younger scalar read returned while two original bulk reads held
three already accepted physical-model CAS operations. A held scalar
result stayed unchanged through eight samples with a real bulk result
eligible. A scalar request with the same full ID as the earlier bulk
request could not take until after the bulk final response was accepted.

The original scalar B remained held while a subsequent bulk AW/W was
blocked over 65 observations. The scalar readback still returned, and
the following bulk AW took only after actual B retirement. The modeled
backing observed 11 READs and three WRITEs, including physical-model
readbacks confirming untouched bytes following the masked scalar write.
Three locally rejected read beats and one locally rejected write result
did not reach the backing. The **1,732**-check cold case
accepted only the wrong first format declaration, not host work, and
observed one refresh on each modeled lane. Dispatcher unit tests,
including the two directed invalid-head boundaries, are separate.

This receipt does not qualify arbitrary AXI burst/lock modes, physical
HBM or timing/throughput, coherence, replay protection, error recovery,
or a change to any default SoC build. The mounted modes did not inject
native media faults or exercise a new active span path.


```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-mixed-top W16_VERILATOR=/path/to/verilator
```
