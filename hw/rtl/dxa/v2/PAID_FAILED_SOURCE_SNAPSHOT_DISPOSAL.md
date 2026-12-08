# Paid failed-source snapshot disposal (P122)

The optional stock profile invalidates cached read authority for one
selected failed source. A snapshot is a local cached copy of already-read
data, not the source itself. Only its validity mask changes here. The
selected source, failed group and sticky original media outcome remain
owned and fenced. The modeled backing bytes are unchanged.

## Required commits in order

- First observe the actual matching, previously ordered upper protected
  READ error returned to the original scope. The lower copy was previously
  filled by a real clean READ, so the live before-mask is exactly `01`.
  The old failed client response and transport must still drain in their
  own original order. A late error flag or a fabricated raw status does
  not stand in for the accepted original terminal.
- Then observe the actual accepted P121 paired-execution-abort result for
  the same group and both member identities. An offered/stalled result
  does not authorize clearing the snapshot.
- Hold one exact selected slot/epoch/window request independently of
  READY. Evaluate both the current sealed execution scope and live
  source/transport conditions again at the actual disposal edge. The
  real selected cache validity bit clears only when both gates permit
  the exact operation; a current order/control/transport fault does
  not turn a held offer into write authority.
- Independently observe the registered actual `01` to `00` outcome and
  present the held snapshot-only receipt. A later hard fault can park a
  lower acknowledgment before it is paid; an already offered valid
  public result is not withdrawn.

No descriptor/source is reopened, erased or released. The ordinary
healthy scope-close interface, default path and earlier named profiles
remain independent. A separate live selected DCR offer was refused on an
otherwise eligible invalidation edge; the real tile diagnosed it, and
the combined current/latched fence retained mask `01`. This does not
show that the latched diagnosis alone caused the lasting fence or claim
qualification of physical HBM.

## Reproduce

From an out-of-tree configured build with the pinned Verilator, run
`make wave16-dxa-stock-snapshot-disposal W16_VERILATOR=/path/to/verilator`.
See the [release evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-snapshot-disposal.json)
for the exact repeated mounted checks, separate current-control probe,
compiled causal controls, and isolated owner/lower tests.
