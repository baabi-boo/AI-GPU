# Opt-in CTA-local read after accepted DXA success

The gate observes the accepted launch of one guarded DXA job and each
typed per-CTA completion on a fixed physical CTA port. A successful
receipt can authorize one aligned eight-byte LSU read for that CTA.
Neither an offered completion, a completed bank write, nor a matching
byte count constitutes permission. Each selected CTA operates
independently. A peer's held event or a held aggregate does not delay
an already accepted and valid local completion.

Bind the launch to the real shared service admission. Feed the gate
event and aggregate pulses only on the existing ready/valid transfers;
do not derive those endpoints' ready signals from the gate. The binder
must supply the true descriptor and keep its endpoint mapping exclusive
for the owned job. The gate accepts a whole aligned word only inside
the bounded rank-one, unswizzled destination interval; it checks the
full address before narrowing it to a stock LSU word address. Other
shapes do not authorize a read from a byte count alone.

The selected CTA gate port offers a mask-one, read-only transaction and
keeps it stable until the actual stock LSU accepts it. Only a matching
registered stock LSU result with the exact tag and scalar mask completes
the actual read. The consumer holds that real result at the stock port
when backpressured. If the port delivers a contradictory result after
admission, it cannot settle the matching debt. The physical result is
never substituted with local data.

Local denials are independent held receipts with zero data: no matching
job or selected CTA (1), unusable span (2), typed failure or matching
preflight cancellation (3), inconsistent protocol (4), and prior
use of that CTA's read budget (5). Transfer failure blocks the read
even when every byte has been written. Preflight failure does not have
a per-CTA notification; only its accepted matching aggregate cancels a
waiting read. A nonconforming owned aggregate quarantines future work,
but cannot revoke an already offered stock request. Successful reuse
requires the accepted aggregate, explicit matching release, and drained
reads and receipts. A failed job can close after its owed receipts drain.

## Scoped reproduction

```sh
make -j1 wave16-dxa-cta-read-gate W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-cta-read-gate.json)
covers five jobs using the guarded source, real typed retirement and
three independent stock bank units. The modeled PHY provides literal
encoded media. Actual sink block 0 serves gate reads; separate stock
block 1 seeds the fixture, checks canaries and examines committed bytes
after errors. This does not claim exclusive control of all memory
accesses, a stock barrier instruction, arbitrary descriptor coverage,
malformed LSU behavior in this composed bench, stale exact-tag replay
protection, rollback, host visibility, or physical hardware validation.
