# Failed-source lender custody (P125)

The optional failure path moves one actual selected 128-byte lender
from LOANED to terminal FAILED_HELD. This withdraws its prepared
projection. The old lease, exact epoch/window, original paid full
WRITE mask and B-payment history, selected failure context, and peer lender
are retained. It does not free capacity, rearm the source, retire the
old stock group, or mean that any healthy release occurred.

## Distinct boundary authorizations

An accepted exact P124 OK result is the predecessor, not a held VALID.
All six masks must indicate the original two issued and paid WRITEs,
confirmed WRITEs, and issued, paid and verified READs. Full masks
with a typed UNSAFE result are not permission. The subsequent
explicit administrative command separately names this maintenance
receipt and the same selected slot, source/group epochs, base and end.

The optional controller holds both actual lender images. It then
rechecks current scope and independent hard diagnostics before one
joint synchronous storage apply to the specific selected lender.
The old binder-induced selected transport quarantine is expected,
not a waiver for a real current protocol/transport fault. This is a
bounded selected failure cut, not a global reader drain or timing,
visibility, hardware, or isolation qualification.

## Observation and containment

Only the actual selected lender changes: its prepared and LOANED
projections fall, FAILED_HELD rises, and its original W/B history,
epoch and active lease do not change. Peer lender state cannot supply
credit for the selected operation. A delayed matched lower receipt
is earned by the real after-state, then independently checked against
both saved images. The outward typed result is held immutable once
offered. Before an outward receipt is offered, a current hard fault or
mismatched lower acknowledgment can prevent the lower acknowledgment
from being accepted and park the administrative owner. This does not
undo an earlier actual state change.

No ordinary lender release, loan acquisition, source rearm, stock
restart, execution wake, selector clear or group retirement is
authorized by this transition. Recovering a usable new allocation
would need its own scoped proof through every domain that still holds
the old failed identity.

## Reproduce

From an out-of-tree configured build with the pinned Verilator, run
`make wave16-dxa-stock-failed-source-lender-custody W16_VERILATOR=/path/to/verilator`.
See the [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-lender-custody.json)
for the two mounted builds, isolated owner scope, and separate controls.
