# DXA v2 owned completion receiver

This opt-in leaf accounts for one accepted DXA command. It consumes the
unchanged engine's expectation and terminal interfaces and produces exactly one
typed result for the accepted owner. It is not connected to the stock
transaction barrier, the legacy ISA path, or the default hardware top.

## Ownership and ordering

The caller gates both sides of the engine command handshake with
`launch_ready`. Only the actual shared launch edge drives `launch_fire`.
The receiver captures the requested tag, CTA mask and per-selected-CTA byte
reservation without prevalidating the descriptor; invalid descriptors must
still reach the engine to obtain a genuine preflight result.

A matching expectation arms the reservation only if the nonzero mask and
nonzero byte count equal those requested and fit the configured capacity.
A matching malformed or repeated expectation poisons the live command but
cannot retire it. An expectation accepted on the same edge as its matching
terminal is an ordering error. A foreign or unowned event is consumed and
sets a sticky diagnostic without replacing the active command or altering a
held result. A wrong-tag terminal is not cancellation; the accepted owner
remains live pending its own terminal.

## Terminal result

| Outcome | Required accepted terminal | Credited bytes |
| --- | --- | --- |
| Success | Armed; exact owner mask and selected counts; clean engine and codec status | Exact committed bytes for selected CTAs |
| Preflight failure | Unarmed matching bad descriptor with original mask and zero counts/status from the codec | None |
| Transfer failure | Armed; recognized transfer error and bounded selected counts, zero for unselected CTAs | Validated committed bytes, including zero or a full count |
| Protocol failure | Any other matching terminal or an already-poisoned command | None |

The recorded engine and codec status are diagnostics; only the typed outcome
authorizes success. Protocol failure reporting zero credit is not rollback.
The entire record is stable until the consumer handshakes, and no replacement
launch can enter while it is held.

A foreign tag is distinguishable from the current tag. A matching replay after
the same tag has been validly reused is not distinguishable: the existing
engine ports carry no epoch. Use a transport known to be drained before reuse,
or carry an epoch in a future protocol. This leaf adds no timeout, replay
recovery, reset recovery, cross-reset guarantee, or consumer barrier binding.
