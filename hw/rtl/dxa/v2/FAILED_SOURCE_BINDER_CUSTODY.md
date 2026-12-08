# Failed-source binder custody (P126)

The optional profile records FAILED_CUSTODY in the actual binder for
the selected 128-byte source. It keeps the binder active at the same group epoch and
leaves the earlier selected lender lease retained. It does not start a
new bind, release the old loan, clear the selected route, wake the old
execution group or make the source reusable.

## Separate old and new authorities

The binder observes its actual joint bind, including the slot, source
range, source/group epochs and both stored member sequences. The
stall-only offer escrow is not substituted for an actual accepted
source window. It also records the previously owned, actually paid
failed tile result rather than treating any generic PARKED state as
evidence of that failure.

Only an actual accepted P125 APPLIED_RETAINED receipt with the
matching selected scope, original maintenance lineage and real
lender after-state can earn new authorization. The next administrative
command pays separately and matches both older tags and both current
bound role sequences. A held prior receipt, denied prior command,
foreign epoch or mismatched member identity does not authorize apply.

## Actual binder state and acknowledgment

The local binder accepts a new synchronous state update only from its
own old PARKED state at the exact safe current boundary. The expected
historical selected quarantine stays visible after the real change.
The old merged tile fault can include expected historical quarantine;
its unchanged legacy path is not a stand-in for independent current
hard/protocol/transport gates. The exact selected lender, peer and
whole old execution containment remain unchanged on the new path.

The successful lower acknowledgment follows a separate observation
of the actual FAILED_CUSTODY state and retained original active epoch.
The upper coordinator independently verifies that state and exact
still-bound member tuple before paying the lower acknowledgment. A
late current failure can block an otherwise eligible lower
acknowledgment without undoing the observed binder state. An already
offered public typed receipt is held immutable. No state or receipt
here claims reusable capacity, global reader isolation, rollback,
silicon/FPGA behavior, physical HBM qualification or timing closure.

## Reproduce

From an out-of-tree configured build with the pinned Verilator, run
`make wave16-dxa-stock-failed-source-binder-custody W16_VERILATOR=/path/to/verilator`.
See the [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-binder-custody.json)
for the two mounted builds and the separate isolated and causal controls.
