# Revoke source permissions after a paid second-read error

P248 is an optional operation on the experimental guarded cold K-pair
tile. It can remove the two source READ permissions after a real media
error while preserving the original failure and its quarantine. A caller
that only wants the diagnosis can stop at the
[P247 read-error report](dxa_second_read_failure.md).

The operation does not close the destination WRITE grant, pay a host
result, retire TMEM or authorize another job. The result has zero verified
bytes. Joint reset is the only exit from the failed generation, even after
both source permissions have been removed. Normal successful runs still
use the P245 retirement witness and the P246 source close.

## Handoff

The top parameter `ENABLE_SECOND_SOURCE_ERROR_REVOKE` defaults to zero
and requires the complete P247 configuration. The original read observer
and paired closer remain separate clocked owners.

1. The source pair finishes all bytes and Guard responses. Its ordinary
   installer has consumed its one opportunity. The post-mux CFG sockets
   are routed to the paired closer, which retains the two installed tags
   and the generation identity in `WAIT_RETIRE`.
2. The read observer sees the matched C3 Guard error, client payment,
   actual C3 permission removal and failed verification payment. Its own
   held receipt must also pay. A stalled report, a requested injection
   or a fault indication by itself cannot authorize the handoff.
3. The observer requires 64 complete, quiet clock samples after payment.
   The existing lease, C2 span `[0x340,0x380)`, two source grants, spent
   data route and zero outstanding debts must remain consistent. A
   collateral fault prevents a clean grant even if ownership later
   appears to recover.
4. The consumer presents `second_source_error_cmd_valid`, `cmd_epoch`,
   `cmd_prepare` and `cmd_tag` with the common `second_source_error_`
   prefix. Acceptance requires READY on the same edge as VALID, the
   registered private permission, original read status 5, full epoch,
   prepare ID and eight-bit source tag, an idle selected route, the
   original tag reservations and no competing normal close. Permission
   alone never starts a disable. An early or malformed command poisons
   this option until reset.
5. After the accepted command the observer continues to check the
   retained identity, lease, grant, source masks, data fence and absence
   of host activity. The closer alone owns the native permissions. The
   observer's first report remains a snapshot from before the transfer.

## Native accounting

`ERROR_CLOSE` reuses the existing CFG issuers. Each sends its original
adapter one full-tag disable with tag `install_tag ^ 8'h3d`, zero enable,
zero READ and WRITE enables, and zero bounds. The outgoing offer must
match the actual post-mux take. A held offer keeps its tag and command
even if an independent fault subsequently blocks fresh offers.

The following two-bit masks use bit 0 for adapter 0 and bit 1 for
adapter 1. They remain observable after the diagnostic pays.

| Signal suffix | Evidence |
| --- | --- |
| `booked` | The native take matched the owner and all disabled fields. |
| `cfg_owed` | A terminal is outstanding or a native take cannot be reconciled. |
| `known` | This slot has no unresolved ambiguity about its ownership. |
| `revoked` | The exact owned native response paid with REVOKED status 1. |

The masks describe different facts. In particular an offered native
response does not remove a permission. A denied response leaves that
slot owed even when the other has paid. A known non-REVOKED response
can settle the transaction without proving removal. The affected slot
loses its known bit and the eventual diagnostic reports a cleanup fault.
A displaced, missing or unowned head cannot be replaced later to invent
a payment. A new fault can prevent an unissued disable. Such a slot
gets no booking or revoke credit. An unresolved take or terminal keeps
the typed response blocked. Neither slot can discharge the other's debt.

## Two observation times

In `ERROR_REPORT` the consumer sees `second_source_error_rsp_valid` and
pays with `second_source_error_rsp_ready`. The snapshot carries the
original identity, packed install and revoke tags, original read status,
booked, known and revoked masks, and a separate cleanup fault. Slot 0
occupies the low byte of each packed tag. The entire packet is stable
under backpressure.

A duplicate C3 return and a replay of the already paid P239 command are
vetoes on the current edge. The read observer also supplies a current
collateral sample exclusively to registers in the closer. This avoids
a feedback path to the CFG handshake. If a new fault coincides with
the final native response, the response still earns its actual credit
and the first published packet records the fault. If a fault arrives
after publication, the held packet stays unchanged. The live
`second_source_error_protocol_fault` becomes sticky independently.
Both indications matter when interpreting a paid response.

`ERROR_SEALED` preserves the quarantine, masks and fault state. No
ordinary close receipt, close ACK, host admission, boot rearm or TMEM
reuse follows. This contract applies to modeled source permissions
inside the experimental tile. The file-driven RTL model has no matching
SimX execution mode, kernel dispatch or hardware timing result. It provides
no physical HBM service, board-level isolation or driver retry protocol.
See the
[focused checks and replay procedure](../project/dxa-cold-second-source-error-revoke.md).
