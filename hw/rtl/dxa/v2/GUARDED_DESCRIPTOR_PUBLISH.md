# Guarded publication into device-memory DXA descriptors

The opt-in publisher captures a typed descriptor and trusted execution
context. It serializes the P32 version-1 little-endian format, not a
host struct's representation. The transport installs a canonical lower
64-byte beat, then a canonical upper 64-byte beat through a dedicated
guard WRITE client. No metadata READ or DXA command is available from
that publication until both real matched WRITE acknowledgments succeed.
A media error prevents handoff. An acknowledged prefix is not an undo
log, visibility barrier, or proof that a failed beat stayed unchanged.

## Distinct interfaces and ownership

1. Trusted ingress authorizes one exclusive metadata slot. Its complete
   128-byte span must fit the aligned metadata aperture and not overlap
   the trusted payload aperture. The caller provides a metadata-only
   allocation disjoint from every other live payload and excludes other
   writers to the slot. This is a caller contract, not enforced by all
   other guard clients.
2. The publisher accepts two real matching write results in order. It
   holds the exact unchanged P32 fetch offer until accepted. The metadata
   allocation is not released for reuse until the matching accepted
   typed P32 terminal; this is distinct from guard debt. A held public
   publication receipt additionally prevents this leaf from accepting
   another submission.
3. P32 rereads the stored device bytes using its real guard READ client
   and stays the authority for physical tensor/payload and destination
   bounds. It may reject a perfectly canonical record after both writes
   have been acknowledged. Only a success already accepted by the
   unchanged CTA child can yield the publication success status.
4. The trusted binder keeps the payload and CTA assignments through
   actual downstream aggregate acceptance. It must not treat the
   publisher or P32 successful receipt as transfer completion.
   The unchanged child remains independently responsible for completion.

The public receipt reports the trusted acknowledged write prefix
separately from the raw typed fetch result. A poisoned protocol may
undercount writes that physically occurred; never infer their absence
from that prefix. A protocol
diagnostic does not undo a child handshake that has already occurred:
if the diagnostic carries an actual accepted P32 result, the binder
must still preserve the child context and observe its real completion.
Do not use the public status alone as permission to resubmit.

The metadata slot assumption protects these two reads, not unrelated
agents. No stock DCR, VMM translation, hosted governance, hardware
qualification, atomic two-beat snapshot, external replay protection,
or rollback is implied. A production binder must reset/flush the
joined endpoints consistently; a malformed partner that never sends
the matching legal terminal is not recovered by a synthetic result.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-dxa-guarded-descriptor-publish W16_VERILATOR=/path/to/verilator
```

The [exact verification receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor-publish.json) records
**68,398 checks in 4,982 cycles** with true shared-guard traffic,
two modeled PHY lanes, actual stock CTA SRAM writes and readbacks,
and an independent byte/codeword oracle. It distinguishes physical
model acknowledgment, fetch result, and CTA aggregate.
