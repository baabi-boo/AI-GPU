# Optional protected upload readback

The mounted audited fill variant adds an independent c4 read-only client to the
existing two-slot protected fill path. It does not change the original public
write response, raw lender, stock decoder/compute pipeline, or default GPU.

For each selected slot it snapshots exactly the two full 64-byte payloads
accepted at the final c0 protected WRITE handshake under the live original
AW/window, not the software descriptor or external input alone. Capture does
not itself pay either original write. Qualification cannot start until the
original lender reports a matching live full epoch, both original clean WRITE
payments, the original public bulk B handshake paid, prepared, and not quarantined. Original
public/scalar readback, a held original B, and an exposed audit receipt each
provide no new qualification.

The c4 audit serializes lower then upper as separate full-beat protected reads.
The older accepted request must receive its matching canonical return; an early
or malformed held head cannot later pay it. A lower typed/value failure does
not issue the upper read. If the lower matched and upper failed, the report can
describe a 64-byte clean prefix, but never grants a partial loan. Corrected data
is rejected even if the returned value equals the snapshot; the audit never
writes a correction or repairs media. Exact clean equality of both returned
beats, followed by acceptance of the held report with the selected ownership
still healthy, mints the selected epoch proof. A fault that arrives after an OK
report is already held does not mutate that held tuple; it can veto any new
proof at the acceptance edge.

The audited bind requires both that retained proof for the exact epoch and the
unchanged raw lender's real bind-ready decision. An already qualified epoch is
retained until the original checked release; unrelated later audit-only
diagnostics are not a global revocation or a license to withdraw a held lender
offer. The original ownership contract must prevent outside writes/loans while
the source is exclusively held. Readback proves the observed modeled value, not
authenticated snapshots, atomicity across unrelated agents, a real PHY, real
coherence guarantees, universal stale-tag recovery, external throughput, or
stock execution.

## Measured verification

The [protected upload readback](../../../../docs/project/evidence/b2-wave-16/w16-hbm3e-audited-fill-pair.json) passed
**113,311** native checks over five mounted model runs.
For each admitted audit, both original WRITE payments and acceptance
of the original public bulk B came first. The separate guarded client
then paid two dedicated c4 READs. With the original bind offered and the consumer ready,
a held audit result could not make a source available. In the clean run,
accepting the results allowed the original loans and checked releases;
A completed its readback while B still owed a lower physical-model WRITE.

A clean but different stored upper B word, encoded independently by the
memory fixture, and an actual modeled upper B audit READ error both left a
64-byte audit match prefix and no B loan or release. A separately injected
original upper WRITE error prevented B audit admission altogether. A still
completed its own audit and release in those failure cases. The first
unsupported format declaration handshook as a declaration, but did not
open memory. The held tested requests were refused and each modeled lane
refreshed once. Separately, **567**
isolated boundary checks passed. These are optional modeled upload and loan
results, not stock execution, default-route qualification, or physical memory evidence.

```sh
make wave16-hbm3e-audited-fill-pair W16_VERILATOR=/path/to/verilator
```
