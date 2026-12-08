# Failed-pair receipt detachment (P128)

The optional modeled stock profile can detach three receipt-valid bits
belonging to one old, failed group. The real collector clears its own
raw and two selected member capture flags in one checked state change.
It keeps their stored raw and role receipt bodies, including the failed
transfer counts. The underlying group and both abort tombstones remain
leased, and the original route, binder, lender leases, and peer remain
untouched. This is not a group release or a new reservation.

## Earlier payments cannot be substituted

The tile checks its actual original public host payment. The pair's
actual private response must also be withdrawn; the public VALID being
low is not sufficient, and an idle READY may legitimately remain high.
Native/projector leases and outstanding offers are checked within the
actual pair. Both selected endpoint identities must still be retained
in their prior aborted scope. The same-edge check excludes current
physical/control debt, not the expected old failure quarantine.

The new administrative authority requires a genuinely accepted P127
APPLIED receipt, with all four earlier tags and the matching selected
route. A later command pays separately and identifies both windows,
both member sequences, and both epochs. The pair compares its own real
stored descriptor and payload windows, not a copy supplied by the
host. It compares each selected member with its corresponding original raw
count and separately requires the unselected raw count to remain zero. That
integrity comparison stays active even once validity is detached.

## Checked observation

The new receipt comes only after observing the actual empty collector
and its unchanged old group. The lower and upper owners separately
observe the state before payment. A new current fault can prevent ACK
payment without rolling back a previously observed state. An already
offered public receipt is held immutable. No execution restart,
ordinary success retirement, reset, barrier state change, global drain,
subsequent source or phase reuse, timing closure, or hardware
qualification follows from this bounded change.

## Reproduce

From an out-of-tree configured build with the pinned Verilator, run
`make wave16-dxa-stock-failed-pair-receipt-detachment W16_VERILATOR=/path/to/verilator`.
The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-pair-receipt-detachment.json)
separates the mounted runs, the two separately compiled mounted causal
controls, and the isolated coordinator evidence.
