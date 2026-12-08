# Paid stock DXA barrier discard (P120)

This optional pre-silicon profile addresses the local stock barrier debt left
by an authentic projected media failure. It does not make a failed job reusable.
The existing default stock path and the historical audited profile are unchanged.

## Scope and dataflow

The prior stock flow makes a local barrier EXPECT before consuming a protected
source. Its real error path drains the role without an ordinary WAIT or TXBAR
completion. Sending an ordinary TXBAR completion to clear the abandoned event
would change phase and generate an unlock. Neither is allowed here.

- Bind provenance only at a real original paired-tile bind. Save the group
  epoch, two private member sequences and the two admitted phases.
- Pay only the exact original unsuccessful host record for a published
  transfer with the expected projected media error and matching raw terminal.
  The original stock path has already consumed both matching member
  completions before it offers that original group record. An offered and
  stalled public record is not paid.
- Accept a role seal solely on the exact tagged original owner drain, after
  the original program ACK and relevant stock transport drain. Neither
  generic quiescence nor the peer seal can mint that role's ticket.
- Forward the newly minted typed discard to the actual role-local
  scheduler/WSU/bar barrier, using explicit named production connections.
  Physical role 0 owns fixed slot 3 and physical role 2 owns fixed slot 5
  in this mounted model. The original WCTL and TXBAR arbitration has
  priority. An idle actual read is followed by an idle selected apply edge.
- Apply only to a valid previously stored exact slot and phase with one event,
  zero arrival count and no waiting warps. Clear only the original state RAM
  word; never write the phase port, queue an unlock, or wake a warp. A held
  typed ACK reports the results of the actual paid state edge. No ACK envelope
  or probe by itself is a RAM write.
- Keep the per-role receipt independently stable until accepted. A later
  loss of trusted scope does not erase an irrevocable offered transaction.
  Before apply it suppresses the physical write and yields a typed no-write
  refusal. Once the actual write has paid, the earned success receipt stays
  stable through later scope loss. No synthetic success is substituted.

Successful stock jobs continue to use original TXBAR/WAKE and group retirement.
Taking a P120 receipt does not free the failed group, the boot lease, the source
loan, or the selected guard scope. It does not roll back prior LMEM commits.
No new default boot behavior, general-purpose timeout handling, coordinated
in-field recovery, target frequency, silicon, or physical HBM claim is made.

## Reproduce the mounted check

From an out-of-tree configured build, with the pinned Verilator, run
`make wave16-dxa-stock-failure-discard W16_VERILATOR=/path/to/verilator`.
The recipe regenerates the exact stock fixture and optional stock dispatch,
checks frozen diagnostics and dependencies, links a fresh model, and checks
all four native modes against the separately built oracle output. The
[release evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-failure-discard.json)
also records the isolated controller and lower stock-barrier checks and the
two causal controls. On the isolated lower fixture, a later ordinary WCTL
EXPECT/ARRIVE/WAIT and TXBAR advances the same slot and wakes only the
newly waiting warp. That is not a second stock DXA job or source recovery.
