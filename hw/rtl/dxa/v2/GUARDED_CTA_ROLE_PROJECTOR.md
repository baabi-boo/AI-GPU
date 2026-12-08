# Grouped guarded CTA completion and independent recipient results

This opt-in leaf stays on the consumer side of the unchanged
[guarded descriptor service](GUARDED_DESCRIPTOR_SERVICE.md).
One true P41 command uses three logical slots and mask 101.
The projector records at most one actual accepted event per selected
physical slot, binds it to the full group epoch, and reconciles
those prior records with the actual group terminal. It retains one
unmodified original terminal and delivers role records carrying the
same full group epoch on independent channels, not synthetic P41
completions.

Each role's typed result waits only for its own event handoff, if
the source actually dispatched an event. A genuine admitted-child
preflight failure and a genuine early publisher rejection do not
manufacture an event or add an event dependency. The two downstream
roles and original terminal each obey their own backpressure. The
whole group is reusable only after all owed streams are paid.
A projected successful status is distinct from forwarding a real
but suspect event for diagnosis. Contradictory receipts cannot
qualify as typed success or grant typed byte credit.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-guarded-cta-role-projector W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-role-projector.json) records 9,672 checks
in 952 cycles. One live decode delivered 48 bytes to each selected
stock SRAM. Another job held a real slot 0 write while the next
modeled source read already owed its physical return. That matching
return failed; the actual last held slot 0 commit completed before
the engine ended, leaving 32 bytes there and 24 in slot 2. The
unselected stock SRAM remained unchanged. Both directions of
independent downstream completion progress are checked; the two real
P9 source events need not have been accepted on different cycles.
This tests a single failed shared source read, not independently
failed bank media, stock transaction-barrier wake, coherent system
integration, the default hardware route, or a physical device.
