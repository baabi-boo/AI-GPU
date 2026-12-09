# Protected banked descriptor intake

This optional profile connects the existing checked descriptor reader
to a dedicated stock read-only AXI window and a four-lane stock guarded
SECDED metadata backing. The original queue, device descriptor
publication, CTA/LSU payload path and stock host completion writer
remain unchanged. The device payload memory and the metadata backing
are separate modeled domains.

The trusted boot command supplies an epoch only. Four separately
accepted seed offers then supply the ordered 64-byte descriptor
lines at `0x8000`, `0x8040`, `0x8080`, and `0x80c0`.
The source must preserve the authorized bytes; addresses and native
tags are not chosen by an untrusted host record. The writer's actual
installed configuration precedes any seed. The controller requires a
real matching terminal for each full-strobe stock write, then a
separately paid read-only configuration and a real opened read window.
In the positive run the stock window was already open while its
successful activation report was held, but fresh P164 ingress remained
closed until that report was accepted.
The old writer cannot issue further seeds in this epoch. The trusted
external binder and coordinated reset boundary remain explicit.

The four consecutive beats map to lanes 0–3 at the same lane-local
beat. The fixture independently checks each actual emitted SECDED
codeword and stores those observed bytes only on its matched successful
physical-model completion. Reads return the stored codeword through
the stock native/PHY, window, AXI and original checked P164/LE128 path.
Each transaction observed at multiple layers is counted once as an
operation; the test-check count is not a traffic or throughput figure.

| Fresh mounted case | Checks | Result |
|---|---:|---|
| Paid provisioning and two valid descriptors | 21,037 | Four true writes and four true modeled reads across all lanes; two real dispatches, 20 CTA0/2 writes, and 27 independent LSU reads |
| Matched third seed-write media error | 2,314 | Three actual writer terminals, two committed lines, no read configuration or descriptor AR |
| Matched upper metadata read media error | 4,143 | Four paid seeds; one good lower beat, then typed P164 denial and no stage |

The media-error cases are actual matched modeled PHY error responses
from the appropriate stock client, not a substituted upper error
flag. Earlier writes may remain; no rollback is implied. The checks
establish pre-silicon optional configuration, not physical HBM
persistence, deployment, host coherence, traffic performance,
reset recovery, CDC, or foundry qualification.

The independent seed-owner pin fixture passed **865**
checks across **14** scenarios; those checks are not
part of the **27,494** mounted total. Slang/Yosys generic structural
checks cover only the seed owner. The mounted translator recognizes
five exact inherited stock diagnostic bodies, not a broad waiver.

Run `make wave16-banked-descriptor-queue` in an out-of-tree RV64
`aigpu-b2-tile` build with pinned Verilator 5.050. The separate fixture
is `make wave16-banked-descriptor-queue-seed-unit`.
Configured source: [`473811a`](https://github.com/baabi-boo/AI-GPU/commit/473811ad3c207d7b2b34c4285e9ee60691985ac1). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-banked-descriptor-queue.json).
