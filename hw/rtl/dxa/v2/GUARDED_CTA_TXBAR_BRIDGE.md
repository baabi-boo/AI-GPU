# Guarded CTA completion for the stock local transaction barrier

This opt-in bridge connects a real [guarded descriptor service](GUARDED_DESCRIPTOR_SERVICE.md)
to the unchanged direct stock WCTL, warp-shared and barrier blocks.
The binder reserves one full local barrier address and warp. Its
fresh nonzero epoch is the full P41 tag, independently of one-bit
stock phase. Use a coordinated reset for the bridge, barrier and
transport, and do not reuse an active or quarantined slot.

The stock direct port's acceptance and registered application
are distinct. One matching EXPECT registers one transaction event.
One old-phase ARRIVE has to apply before the successful typed terminal
can be offered. A stable typed-result transfer to the trusted sink
then permits one held stock TXBAR delivery. The actual arbiter can
hold this offer behind a neighboring slot without withdrawing it.
An old-phase WAIT is permitted only after the validated typed success
is paid. No byte count is fed to the stock event decrement.

A matching failure reports its exact diagnostic prefix and never
issues a successful decrement. The single normal ARRIVE can still
apply against the outstanding expectation so an owner can inspect
failure; failed WAIT is not forwarded. The slot stays quarantined
until coordinated reset. The typed-result sink and owner-drained
signal are trusted integration inputs, not inferred from data writes
or faked stock barrier receipts.

```sh
make wave16-dxa-guarded-cta-txbar-bridge W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-txbar-bridge.json) records 5,111 checks in 921
cycles. Three successful generations each delivered one real TXBAR
decrement and one matching nonzero stock warp-unlock mask; one actual modeled late read error kept
four committed bytes and gave zero decrements. The fixture drives
the actual stock WCTL execute interface. It does not execute a full
RV64 core, firmware, or instruction-fetch/decode path, or modify
any default route. There is no physical or coherent-system claim.
