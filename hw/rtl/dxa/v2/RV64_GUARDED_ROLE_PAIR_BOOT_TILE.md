# Opt-in provisioned private RV64 role-pair tile

The five-client `VX_dxa_v2_rv64_guarded_role_pair_hbm_tile` public
interface remains the explicit board-prepared option. Its shell delegates
to one shared fabric with `BOOT_ENABLE=0` and five native HBM clients.
`VX_dxa_v2_rv64_guarded_role_pair_boot_tile` selects `BOOT_ENABLE=1`, adds
one cold-only HBM requester, and replaces the board's media declaration
with the held result of the real guarded boot provisioner (P69). Both
options use the same stock two-role tile, the same private ordinary-D
attachments, and the same underlying controller and actual PHY interface.

## Configuration and input

The board still supplies instruction data/returns, non-D owner and control
proofs, real tagged owner-drain offers, the common reset, and the two
native PHY command/completion links. In the boot variant, `phy_platform_ready`
certifies PHY availability only, never memory contents. The boot stream
visits the entire configured role-0 ordinary-D window, the entire role-1
ordinary-D window, then the static `BOOT_PAYLOAD_WINDOW_BASE/END`. All three
windows must be valid, disjoint, and fit the provisioner's tag-bounded
budget. The two stock mailbox apertures, I path, and DCR interface are
unchanged; this is not a firmware-ROM loader.

In the boot variant a proposed runtime payload grant must be inside the
prepared payload interval. All runtime descriptor grants must be disjoint
from the **entire** prepared payload, even the portion not leased by that
job, as well as from both ordinary-D intervals. Descriptor storage needs
no boot image: the publisher genuinely writes both complete metadata
beats before the stock DXA fetcher uses them. Neither top exposes a
runtime raw-memory bypass. This policy is static within the instance and
does not assert that mutable ordinary data remains equal to its boot image.

## Handoff and the physical witness

Client indices 0, 1, and 2 remain DXA publish, fetch, and payload; 3
and 4 remain private ordinary-D role 0 and role 1. Only the boot build
elaborates client 5 for the provisioner. The native controller, its row
and refresh state, and the reservation table run continuously across the
handoff. No new group is eligible before the boot image has paid every
real WRITE and noncorrected, exact READ, the host has consumed the boot
receipt, and an additional edge has sampled the live mount with no
native RD/WR debt or accepted CAS. `runtime_ready` reports the resulting
memory permission; the existing P66 local/path/identity checks still
control actual `bind_ready`.

The boot build records every accepted native PHY RD/WR command by actual
channel and exact six-bit token, indexed by the controller slot. It
retires a record only on the paid completion for that same channel and
full token, or recognizes the exact same-edge command/completion case
supported by the unchanged controller. Wrong echoes and repeated live
slots are faults, not payments. ACT, PRE, and REF create no completion
debt. `phy_witness_fault` includes the current fault before the clock as
well as the sticky diagnosis, so a wrong current completion cannot unlock
a held successful boot receipt. There is no assumption that all cold
PHY returns are valid, nor that a legitimate cold return is foreign
merely because the runtime has not started. The five-client option keeps
its original idle/seal PHY rule and does not elaborate this witness.

Losing PHY readiness after accepting a boot cannot later be remedied by
simply asserting it again. The independent boot receipt may show the
previous completed work, but late faults block the mount, new runtime
binds, owner seals, and whole-tile reuse. Already offered requests,
genuine debts, raw/member results, and previously authorized internal
work are not withdrawn. Ordinary-D media faults and the original typed
DXA prefix failure remain separate. As before, `rsp_success` alone is
not permission to reuse a group; that requires the actual outer retire.

This mode has no reset-time rollback, same-token replay guarantee after
reuse/reset, shared cache, VM, coherence, alternate/default socket
attachment, or claimed physical board qualification. Recovery coordinates
the reset of all attached producers, the controller, PHY and instruction
transport. The host must start a new full verified image afterward.

## Regression obligations

Re-run the original five-client native workload and its three compiled
mechanism controls on the refactored sources. Their passive path below
the public wrapper moves under `u_fabric`; only observation paths may be
updated, and their behavior checks stay the same. The mutation anchors now
live in the shared fabric, which must be included in the new source digest.

The separate boot native workload must start without the prepared image,
transfer every protected word through client 5, hold an accepted-quality
boot receipt before runtime, prove both real RV64 seed loads and the
actual DXA output from the initialized contents, and exercise native
media faults, same-edge legitimate completions, and an unowned return on
a held receipt. It must test denial when a descriptor overlaps the
prepared payload *outside* the job's submitted subset. Causal controls must
detect opening runtime independently of true mount/qualification, narrowing
metadata protection to the submitted subset, and replacing the full token
witness with a slot- or phase-only check. No preview or source review is
substitute for either exact native qualification.
