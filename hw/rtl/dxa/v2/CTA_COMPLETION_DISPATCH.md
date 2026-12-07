# DXA v2 local CTA completion delivery

The opt-in dispatcher tracks a single accepted DXA command and distributes the
status-aware receiver's result to the CTAs that were actually armed. It is not
a stock transaction-barrier adapter, does not convert bytes to events, and is
not part of the default engine or ISA path.

The caller gates the shared command handshake so the engine, completion
receiver, and dispatcher agree on one accepted launch. The dispatcher observes
the unchanged expectation handshake. One legal matching expectation captures
the recipient mask and byte reservation. A malformed, duplicate, or concurrent
matching expectation poisons the command, without inventing a terminal or
changing a previously captured recipient mask. A foreign packet diagnoses a
protocol fault without replacing the owner.

A matching terminal is still required. A preflight rejection has no CTA
recipients. For an armed command, checked success delivers the exact committed
count for each selected CTA. A transfer failure stays a failure even when all
counts are full. Valid bounded counts accompany a transfer failure; a protocol
failure delivers zero credit to the prior recipient mask, if any. This is not
rollback or a guarantee that affected memory is unchanged.

Each selected CTA has an independent ready/valid channel and receives one
typed result. Backpressure on one recipient cannot prevent another
handshake. A held recipient's payload stays stable. The aggregate record
becomes valid only after every intended event handshakes; its notified mask
is meaningful only with aggregate valid. No new launch is accepted until
the aggregate result transfers.

The existing interfaces do not carry an epoch. A delayed packet with a
different tag can be rejected but a matching replay after same-tag reuse is
not distinguishable without an externally established drain or an epoch.
This leaf adds no timeout, cancellation, reset recovery, or global visibility.
