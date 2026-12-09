# Generation-local descriptor drain ledger

Only the optional RV64 B2 verification board mounts this synthesizable
observer. The ordinary stock datapath and its authority stay unchanged;
no ledger output drives stock acceptance, backpressure, or retirement. It begins tracking only when the original cold
activation or a genuine paid successor activation fires with a clean
actual frontier. The visible offer of an activation result is not enough.

A booked page covers exactly two consecutive 64-byte tickets on a
128-byte base. Both ends are checked at full precision before accepting
either. On each true ingress take, the checker matches the complete ticket
against the booked interval and captures job epoch and tag. Separate metadata AR and R transfers, the actual stage
take, checked ingress payment, stock dispatch take, original host report,
and the real stock retirement are individually observed. A final pointer
alone cannot authenticate the preceding job. The recorded predecessor
certificate remains available while the next pair is running, but cannot
substitute for its new earned clean drain.

A real matched service or transport failure is preserved as a separately
attributed result, not silently treated as a good reusable retirement.
Cold and warm modeled tests and isolated wider ticket arithmetic must be
reported separately. The follow-on third-page integration still needs
actual reseed, stock POST and host routing for tickets 320 and 384. No
physical HBM or performance claim is made.

## Measured scope

From the measured source [`9f5de82`](https://github.com/baabi-boo/AI-GPU/commit/9f5de8271d597dcfc5ee891ffa7ca9b2edaa61d9), configure a separate
RV64 B2 build, generate its standard hardware configuration, and run
`make wave16-dxa-generation-ledger W16_VERILATOR=/path/to/pinned/bin/verilator`.
The [receipt](evidence/b2-wave-16/w16-dxa-generation-ledger.json) distinguishes four modeled processes, an independent
asserted native fixture, and generic synthesis of the isolated ledger.
Older exact proof targets should be run at their cited measured checkouts;
their build recipes are part of the pinned evidence.

| Modeled case | Stock retired tail | Ledger’s clean sealed tail | Ledger disposition |
| --- | ---: | ---: | ---: |
| Both pages healthy | 256 | 256 | No fault |
| Failed replacement media write | 128 | 128 | No new generation armed |
| First warm job's original completion-write B error | 128 | 128 | Attributed original host failure |
| Retire observation hidden from the ledger only | 256 | 128 | Missing witness faults ledger, not stock |

The healthy preceding seal was retained during 768 sampled warm edges.
Under the genuine completion-write failure the ledger records an
attributed failed payment, not a second copy of the job's detailed
service report. In the retire-observation control even both real warm
jobs still retire normally; it demonstrates that final stock tails
cannot grant a seal missing an authentic accepted event. The old seal
after failed replacement is held history, not proof of an active old
read window or permission to reuse that page. The observer's current
drain predicate is a relative local certificate, not a complete
page, transport, or device authorization.

The first isolated scope requires a genesis from-epoch of zero. Later
ones require the actual matching prior epoch, prior clean drain and exact
quiescent end. The native fixture checks 320 and 384 at a base of 256,
and rejects an aligned base whose second ticket would overflow. This
is isolated arithmetic and typed edge coverage, not an actual third
page mounted through the stock control path.
