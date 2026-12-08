# Guarded HBM cold boot provisioning and readback

`VX_hbm3e_guarded_boot_provisioner` consumes one trusted host boot image
through one dedicated native requester of the existing HBM beat guard.
It operates before runtime clients are admitted. It does not mount a
preloaded image, trust a ready bit as proof of content, or expose a raw
physical write bypass. An attachment must supply a real guard/controller
and a common reset. This leaf does not alter or itself instantiate the RV64
tile; a future composition may use scratch role 0, role 1, and shared DXA
payload as the three windows.

## Static footprint and host interface

`WINDOW_BASE[0..2]` and `WINDOW_END[0..2]` are three nonempty disjoint
64-byte-aligned intervals in the 2 GiB physical aperture with exclusive
ends. The host streams all beats in index order: every beat of window 0,
then window 1, then window 2. Window addresses need not be sorted. With
a guard tag width of `W` (3 through 8), their combined length must be at
most `2^(W-1)` beats so no accepted WRITE/READ phase uses a reused client
tag during this session. Invalid static windows prevent admission.

* Accept one nonzero full 32-bit ID at `boot_start_valid && boot_start_ready`.
  Deasserted `transport_ready` before start is a wait, not evidence of safe
  or unsafe stored bytes. There is no second start before reset.
* Each host data handshake supplies that same ID, the exact next aligned
  physical address and one 512-bit value. `boot_next_addr` is meaningful
  when `boot_data_ready` is asserted. An accepted data offer with a wrong
  ID/address terminates the current boot as BAD_STREAM; nothing for it is
  offered to HBM.
* A held result returns the original ID, typed status, trusted committed and
  verified beat counts, and a valid fault address if applicable. The host
  acceptance consumes the receipt. Only a still-qualified OK acceptance
  asserts `boot_mount_fire`; `boot_mounted` is the resulting live permission,
  not a re-openable boot session. A later fatal condition removes the mount
  permission without retroactively changing the result or reopening the
  host data path. A whole-image OK already offered remains immutable even
  if transport is lost while the host holds READY low; in that event its
  acceptance does **not** mount the runtime.

## Owed operations and status

Per beat, the leaf first escrows the exact data then offers a full-strobe
WRITE. Only its matched clean guard terminal advances the committed prefix
and permits a separately tagged same-address READ. The READ has zero write
data/strobes and must return all 512 requested bits equal, without ECC
correction. A clean physical ACK accompanied by an unrelated fatal before
settlement does not add to the **trusted** prefix. For instance, a genuine
WRITE followed by READ mismatch leaves the committed prefix one beat ahead
of the verified prefix. Prefix counters never imply atomic initialization
or absence of physical effects beyond the first fault.

| Status | Meaning |
| --- | --- |
| 0 | Every beat matched its clean WRITE and exact clean READ |
| 1 | Bad ID or address in an accepted host data offer |
| 2 / 3 | Matched WRITE / READ media error |
| 4 | Corrected READ rejected, even if corrected bytes compare equal |
| 5 | Clean READ data differs from the received 512-bit input |
| 6 | Foreign/early tag or operation, or invalid lower terminal shape |
| 7 | Platform transport fault or readiness lost after start |

An accepted guard request creates debt for its full native client tag and
operation. Wrong or early echoes are diagnosed and consumed without paying
that debt. A lower offer already visible stays stable until accepted, even
after a fatal condition. Once this operation is accepted, the leaf waits for
the real matching terminal (or coordinated reset) before issuing a fault
receipt. It never issues the next READ or WRITE after a fatal condition.
The independent quarantine flag exposes the first fault while a real debt may
remain outstanding. A fault without an accepted boot session has no invented
host result. A bad stream reports the offered address; an in-flight failure
reports the owned address; a failure between beats need not have an address.

## Integration and recovery

Training, refresh/scheduling, ECC, and matching PHY tokens are owned by the
attachment, not this leaf. Supply the real link readiness and route its
errors to `transport_fault`. Do not treat all PHY completions during cold
boot as idle: an actual provisioner transaction may be pending even though
all runtime clients are stopped. In a shared fabric, other clients and live
bypasses must be prevented from accessing these windows during preparation.
An exact final receipt does not imply ongoing storage attestation once
ordinary runtime stores are allowed.

Reset coordinates the host endpoint, boot leaf, guard/controller and
physical return path; it does not erase media or retract previously
accepted writes, and provides no indistinguishable equal-token replay
guarantee across reset. Reopening after failure requires a full new proven
session. No physical-board qualification, ongoing integrity scan, general
host I/O, instruction handoff, or default GPU integration is claimed here.

Run from an out-of-tree configured build:

```sh
make wave16-hbm3e-guarded-boot-provisioner W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-boot-provisioner.json) records 12,003
checks in 1,811 cycles. It includes true error and
clean-but-wrong readback through the modeled PHY, explicit acceptance
of a still-held success under current fault without mount, and the
last physical beat of the native aperture. No stock core or physical
media was qualified in this isolated gate.
