# A held failure receipt for the guarded cold K-pair

The experimental [tile](../../hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_kpair_tile.sv)
can report a failed read of the second result. The report answers a narrow
question. Which transaction failed and what is still owned when its public
verification result is paid?

`ENABLE_SECOND_READ_FAILURE` defaults to zero and requires the complete
[paired source-window configuration](../project/dxa-cold-second-source-windows.md).
The disabled elaboration ties the new outputs to zero. The enabled tile
samples `second_read_failure_enable` with the accepted second verification
command. A new [failure owner](../../hw/rtl/dxa/v2/VX_dxa_v2_second_read_failure_owner.sv)
observes accepted events on existing sockets and drives only diagnostic
outputs. Its consumer cannot grant access, retire storage or arm another job.

## Owners and ordering

All owners below are in [the v2 RTL](../../hw/rtl/dxa/v2/), with the
`VX_dxa_v2_` prefix omitted. Payment means VALID and READY on the same
active edge. Reading a held response does not pay it.

| Owner | Required event and effect |
|---|---|
| `second_stock_lease_authority` | Confirms the fresh stock allocation and prepare ID after the second boot. The retirement owner independently observes native ALLOC and QUERY. |
| `second_source_window_install_owner` | Reserves disjoint low-seven-bit classes for two installs and their disables. Both physical CFG replies must pay the exact read-only installs over `[0x240, 0x300)` before the typed report releases the feeder. |
| `second_source_guard_namespace` | Freezes first-generation history and assigns full eight-bit tags per logical slot. Each request reserves a same-slot response with the identical full tag. A matching low-seven-bit class alone cannot pay it. |
| `second_source_window_pair` | Routes the single second import through both stock adapters. The first input begins at `0x25f` and the rearmed input at `0x240`. The feeder consumes the last byte and its matching terminal. With source traffic drained, the selector hands both CFG sockets to the close owner. |
| `second_source_window_close_owner` | Records the actual installs, spent source identity, complete beat and byte coverage, terminal and independent Guard debts. Its passive witness requires `WAIT_RETIRE`, the same lease, both installs, a quiet owned route and no active fault. |
| `second_result_write_authority` and `second_guarded_result_write_owner` | The authority installs the C2 write-only grant over `[0x340, 0x380)`. The writer pays one guarded beat at address 13 and its typed write result. |
| `second_verify_lane_handoff` and `second_guarded_result_verify_owner` | The handoff owns C3 selection and tag translation. The verifier installs a separate read-only grant over the same span, reads back the result and pays a disable on that socket. Its typed response follows the disable. |
| `second_guarded_result_write_close_owner` | Only healthy read verification allows a separate C2 disable and paid logical close. |
| `second_paid_host_result_owner` | Requires both revokes and the logical close. Holds the actual second packet until the host consumes it. |
| `second_paid_tmem_lease_retire_owner` | Requires the healthy host payment. Fences ingress and observes native DEALLOC, a separate empty QUERY, the lower report and its public report before settled reuse. |

The source closer advances from `WAIT_RETIRE` to `ARMED` only on the healthy
P245 payment. A matching command needs the settled reuse witness, old routes
fenced, empty stock, both CFG routes and a quiet interval. `CLOSE` pins the
same two adapters. Each lane owes its own full-tag response to a canonical
disable with the original install tag XOR `0x3d`. `REPORT` holds the typed
result. Successful payment passes through `SETTLE` to `SEALED`, with a
separate acknowledgement. A fault can park the owner without acknowledgement.
The simulator observes four additional quiet edges on the healthy path.

The [stock window](../../hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv)
updates a physical grant on CFG **response payment**. A request, a held
reply or an idle PHY cannot establish revocation. The board media uses
independent lane and token identities. The simulator matches a read return
to its original accepted physical request before using its error status.

## Failed read

The failure owner records the paid WRITE identity and checks the accepted
C3 command against it, the source witness, the live C2 grant and stock
lease. The data error requires all of the following in order.

1. A read-only C3 install and its response use the read tag XOR `0x40`.
2. The client requests READ at beat 13. The selected outer Guard request
   records its own full post-translation tag.
3. The matching Guard reply pays an uncorrected error with a zero payload.
   Quarantine becomes sticky. The client separately pays operation READ,
   the original read tag, status 5 and no data.
4. A canonical C3 disable uses the read tag XOR `0x20`. Its matching
   response pays status 1. This removes only C3 read permission.
5. The public verification response pays with the original epoch, prepare
   ID, descriptor, write and read tags, destination, status 5 on the read,
   the three paid operations and zero verified bytes. A simultaneous
   protocol fault can change the public status from 1 to 3 while the
   diagnostic keeps the original media error and marks `cleanup_fault`.

`second_read_failure_verify_owed[3:0]` exposes the outstanding Guard,
client, CFG and public verification payments, respectively. A malformed
head against an in-flight reservation parks the observer with the last
proven debt. An additional Guard return **after** the matched error enters
the stock adapter with no Guard debt. The observer records the extra
fault while preserving simultaneous client, disable and verification
payments. Unknown READY on the public verification or diagnostic port
holds the packet. A permanently denied predecessor can prevent the
terminal indefinitely. There is no timeout-based release.

The shared PHY can legitimately be busy on C3. While it is busy, the
spent source identity stays visible independently of the data fence.
The observer checks source epoch, prepare ID, full source tag, grants and
debts throughout verification. A transient loss of scope invalidates
ownership even if all evidence recovers before the terminal. The data
fence itself still requires shared PHY idle.

The first sample of `second_read_failure_rsp_valid` is one edge after the
public payment. The payload stays fixed across stalls. The only payment
is that valid response with `second_read_failure_rsp_ready` asserted. The
owner then remains sealed. Its protocol-fault output can latch a later
fault without rewriting the original snapshot.

| Field group | Meaning at a clean diagnostic handoff |
|---|---|
| `epoch prepare_id source_tag desc write_tag read_tag dst op read_status` | The matched identity, destination `0x340`, READ 0 and media status 5. |
| `installed revoked cfg_owed guard_owed verify_owed` | Two proven source installs, zero source revokes and no unresolved lower payment. The diagnostic payment is independent. |
| `data_fenced read_revoked write_grant_live host_visible tmem_live` | Spent data route, revoked C3 read permission, retained C2 write permission, no second host packet, live stock lease. |
| `reuse reset_required ownership_known cleanup_fault` | No reuse, coordinated reset required, exact ownership observed, no additional fault. |

If scope or fence evidence is missing, `ownership_known=0` invalidates
release inferences. Unknown mask inputs conservatively supply no proven
installs or revokes and all bits owed for an unknown debt vector. A live
allocation can retain logical publication and writer authority. No physical
erasure, source disable, C2 disable, TMEM retirement or third boot follows
this failure.

## Consumer and reset

The [simulator](../../sim/common/dxa_cold_kpair/dxa_cold_kpair_sim_runner.cpp)
injects the error at the second destination and separately checks modeled
PHY, source, write and verification evidence. It samples the new terminal
for eleven stalled edges, pays once, then holds READY for 64 additional
edges and rejects a duplicate or renewed data activity. The diagnostic
is printed only to stderr. The existing command and report counters cover
the original interface. The new record carries its own payment count.

With a denied consumer the simulator watches 128 stalled samples, records
`paid=0 timeout=1` with the terminal still owned and exits with a protocol
fault. With a cleanly paid diagnostic the original device failure remains.
An additional fault leads to a protocol failure with the original error
and a separate sticky fault record. All three paths return zero binary
bytes. These bounds concern the terminal after
public verification payment. They impose no progress guarantee on earlier
Guard, CFG or client responders.

Two adversarial controls hold a retired result-row command on its actual
input pins. The row owner denies the command and faults. The public C2
grant goes low without a lower disable. During a stalled verification
this is part of the published diagnostic, with `ownership_known=0` and
`cleanup_fault=1`. During a stalled diagnostic the original payload stays
fixed. The separate fault record names the later observation and reports
current grant visibility, physical write revoke, lease and reuse evidence.

The harness starts each process with fresh media and resets both endpoint
scopes together for four clocks with the platform disabled and no job or
report acceptance. Reset of one owner while an older responder can still
deliver data is outside this protocol. The feature has no stock processor
dispatch or architectural timing-model integration.
