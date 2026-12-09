# Optional coherent P2 same-address repair check

This modeled check uses the existing partitioned route and repair policy
unchanged. An independent oracle supplies one corrupted codeword for
`[0x2480, 0x24c0)`. The existing scrub path reads and corrects it and
issues a full corrective WRITE. The model keeps the exact PHY completion
token outstanding and writes the replacement data only on that payment.

Before that payment, the original same-address coherent request is
accepted into the real lane guard. A separate coherent peer returns
normally, while the target has not even offered its native READ. The
target does not issue until after the matching native WRITE return.
Once issued, the target refills with the repaired data and its second
access hits warm without another backing transaction. Both target
responses occur while the original repaired patrol report is held.

| Modeled checks | Modeled cycles | Native reads | Modeled PHY reads | Corrective PHY writes | Coherent replies |
|---:|---:|---:|---:|---:|---:|
| 5,054 | 575 | 3 | 3 | 1 | 3 |

The native and PHY columns count the same reads at different boundaries.
The one corrective WRITE is likewise accounted for at both boundaries.
The fixture hold and wait counts in the evidence are not timing promises.
There is no claim of physical memory behavior, hardware fault recovery,
or modification to default routing.

From an out-of-tree RV64 `aigpu-b2-tile` configuration, run
`make wave16-p2-guarded-rs-repair` with pinned Verilator 5.050.
Configured source: [`78a00df`](https://github.com/baabi-boo/AI-GPU/commit/78a00df955dfc67caa84ff60c9c202d0c2ff17bc). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-repair.json).
