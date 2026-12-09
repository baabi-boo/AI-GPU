# Trusted two-slot guarded descriptor queue

This optional QID0 profile adds a protected, trusted staging path to the
unchanged AXI-Lite low/high doorbell, single guarded descriptor service
and stock completion writer. It does not add an untrusted CP ring opcode,
change the default command processor, or establish a general MMIO ABI.

A staged record is not a grant or dispatch. The protected metadata,
payload and local-memory assignments are fixed for the two slots; the
trusted activation pin and exact completion aperture are independent of
the stock queue enables. An end ticket advances in aligned 64-byte
increments, without wrap. The low-half CSR alone never posts an offer.
A changed registered tail must not outrun the one-cycle-aged contiguous
staging frontier, so even a stage accepted on the physical high-half
commit edge cannot credit that doorbell. Stock AXI-Lite ignores byte
strobes: acceptance of a partial write is detected separately and
parks this queue before that tail can qualify.

The original guarded service accepts one true request at a time and
joins descriptor publication and any actually admitted CTA child. It
pays its own P34 lease before enqueuing stock completion. The **outer
queue slot**, not the released inner lease, remains live while the
writer sends its two ordered lines. The passive observer attributes
both actual B handshakes to the old full ticket and epoch. The first B,
writer enqueue, or low 32-bit sequence mirror cannot release a slot.
After a matched pair the typed host report keeps its original result
until actually accepted. Two good B responses can retire a genuine
typed descriptor rejection as progress; this does not turn rejection
into transfer success. A matched transport error leaves the queue
parked even after its typed failure report is accepted. An unattributable
B produces no host terminal or reuse. Hard park and unsupported local
clear do not retract already offered dispatch or manufacture release.

| Fresh mounted scenario | Checks | Observed outcome |
|---|---:|---|
| Two staged descriptors with one accepted child | 11,373 | A: paid success and ten real modeled CTA0/2 LMEM writes; B: fetched bad span, no child, typed failed progress |
| Matched second completion B reports error | 5,900 | Old host transport failure paid; both slots still retained; no younger dispatch |
| Wrong ID on accepted second completion B | 5,705 | Raw writer consumes B; observer issues no attributed report; old and younger slots retained |
| Accepted partial high-half AXI-Lite write | 1,046 | Stock decodes OKAY, but no qualified tail, dispatch, or descriptor-owned CTA/PHY work |

The normal run independently checked 27 actual modeled LSU row reads,
including CTA1 canaries. The host-memory fixture sampled the actual
accepted WDATA and compared two reused model cells; this is not a
host AXI readback or a physical-memory persistence claim. The metadata
fixture checks different issued addresses but reuses its two cells by
ordinal. No external arbitration, rollback, reset recovery, measured
timing, full-wave sign-off, or hardware qualification is claimed.

The independent exact stage-owner fixture passed 583 checks across 13
pin-level scenarios; it is not part of the 24,024 mounted total. Generic
Slang/Yosys structural checks cover only the separate stage and host
owners. The mounted translator recognizes five exact inherited stock
diagnostic bodies, not a global warning waiver or a warning-free stock
claim.

Run `make wave16-guarded-descriptor-queue` in an out-of-tree RV64
`aigpu-b2-tile` configuration with pinned Verilator 5.050. For the
separate stage fixture, use `make wave16-guarded-descriptor-queue-stage-unit`.
Configured source: [`10f3e92`](https://github.com/baabi-boo/AI-GPU/commit/10f3e928312eefc2abda55e88ecfd5e30710942b). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-guarded-descriptor-queue.json).
