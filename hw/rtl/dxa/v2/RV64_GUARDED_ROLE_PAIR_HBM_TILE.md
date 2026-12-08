# Opt-in RV64 guarded-role pair with ordinary HBM data

`VX_dxa_v2_rv64_guarded_role_pair_hbm_tile` places the ordinary-D links of
two independent private RV64 roles on the same `VX_hbm3e_guarded_top` as
their grouped DXA service. It composes the unchanged guarded-role pair tile
(P66) and two unchanged ordinary-D endpoints (P67). The guard, controller,
scheduler, and SECDED path are unchanged. There is no external ordinary-D bus,
external ordinary-D retirement bit, or extra live HBM client in this variant.

| Guard client | Sole attachment | Scope |
| --- | --- | --- |
| 0 | DXA publisher | Canonical two metadata-beat writes |
| 1 | DXA fetcher | Matching metadata reads |
| 2 | DXA payload | Guarded descriptor-authorized reads |
| 3 | Ordinary-D role 0 | Statically granted physical word reads/stores |
| 4 | Ordinary-D role 1 | A separate static physical word grant |

Each D child retains its native request port, full stock tag, and ownership
until its actual response. A masked store uses the shared guard's beat
reservation and read/modify/write path. No architectural D response is
fabricated for a posted store; the per-role commit pulse denotes its
matching clean final native write return, not the initial masked read or
the LSU's upstream store acceptance.

## Binding and board boundary

The controller has two channels, 25-bit physical beat numbers, and 64-byte
data beats. Every grant uses an aligned half-open physical byte interval with
an exclusive end at most `0x80000000`. Configure the two ordinary windows
before elaboration; they must be disjoint and lie above the stock I/O
aperture. At bind, the tile refuses malformed ranges, pairwise overlaps among
all four D/metadata/payload windows, and metadata records whose full,
widened 128-byte span does not fit. Adjacent ranges may meet. An invalid
candidate has `bind_ranges_ok=0` and does not handshake or configure either
KMU; the host can present a corrected candidate. The original P66 identity,
address and startup checks and the existing descriptor span validation still
apply. No extra bridge gates the native payloads once they are offered.

The board supplies the exact external instruction image and stock instruction
responses, all non-D owner attestations and the two full, tagged owner proofs,
and the exact native two-channel PHY command/completion protocol. On cold boot,
the board must provision valid media/codewords and instruction data, complete
initialization, and remove prior transports/echoes before raising
`board_media_ready`. There is no host media provisioning, live raw-memory
bypass, allocator, or I-fetch-over-HBM path here. The board must not mutate
live grants or access them through a separate path. Example private D windows
are `[0x30000,0x30400)` and `[0x31000,0x31400)`; the private mailbox stays
in the stock I/O aperture. The earlier P66 ordinary witnesses at `0x9100`
and `0x9110` are I/O-class accesses, not legal D-memory in this variant.

## Completion and containment

`ordinary_ingress_empty` is only the visible pre-cache path indication.
A lane's qualified ordinary retirement comes from its own
`ordinary_owner_drained` and current memory health; it cannot be attested
by the board or provided by the peer. The original instruction, control, DMA,
and identity proofs remain required. The exact local stock DCR D fence pays
after prior genuine D debts; the actual stock I flush still has to return
through the external I path. This is not a shared cache or system fence.

An ordinary fault is reported on that lane's independently held P67 fault
interface (status 1 bad shape, 2 outside, 3 media, 4 protocol). Stock D has no
architectural error bit: a suspect read or fence parks rather than returning
fake data or success. An ordinary fault, guard/PHY protocol or refresh fault,
unsolicited PHY completion at global idle/seal, or loss of media readiness
after accepting a boot, quarantines the outer scope until coordinated reset.
One healthy sealed lane is not penalized by legitimate lower completions
for its still-live peer. Quarantine blocks new binds, owner seals and outer
retirement, and new TXBAR authorization; it does not withdraw a held TXBAR,
an accepted transport operation, or an offered raw/member result. Healthy
in-flight sibling work may still settle in its own existing scope.

DXA client media errors are still interpreted by P41 and P66: the raw
publication/aggregate and role prefixes are delivered unmodified if the
owners settle, and failed DXA does not get a successful WAIT/TXBAR. An
ordinary failure is a separate diagnostic, and may park firmware before
it can produce a group result. `rsp_success` describes the original DXA
receipt, not permission to reuse the tile. Only the outer
`group_retire_fire` closes a successful group. A later fault cannot undo
a privately accepted operation or already paid internal result/retirement,
even when the outer lease remains sealed against reuse.

Reset must cover the core pair, D endpoints, guard/controller, and board
transports together; it clears protocol state, not committed media. This
source does not promise rollback, stale same-token rejection, coherence,
ordinary AMO/IO or architectural fence coverage, VM, a default socket
route, bitstream timing or physical HBM qualification.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-role-pair-hbm-tile W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-hbm-tile.json) records 94,803
checks in 3,904 cycles. The exact native test covers all
five real guard routes, two kind-specific ordinary media failures, a
separate DXA media failure, and owner drain with two different lead
cores. Already accepted lower transport/boot may finish after a fatal
observation; newly qualified ownership or reuse is denied. Neither
scope claims a rollback, generic traffic stop, stock default route, or
physical memory qualification.
