# Checked host descriptor intake into the guarded queue

This optional QID0 composition adds a dedicated read-only host AXI port
ahead of the existing trusted staging path. Its binder selects two fixed
128-byte metadata slots starting at `0x8000`; an accepted ingest command
supplies only the full ticket, epoch, and caller tag. Trusted activation
and held slot authority are external obligations. A fixed RID is not
authentication, protection against arbitrary host writers, or an atomic
snapshot promise. Metadata host addresses are separate from the stock
device descriptor locations and host completion addresses.

The reader turns the original P32 metadata requests into at most one
owed AXI read at a time, lower then upper. Each real AR has LEN 0, SIZE 6,
INCR, and the fixed full ID. An exact matching OKAY R with LAST supplies
that guard reply. Matching non-OKAY supplies an error with zero data; a
failed lower read does not offer an upper read. A physically consumed wrong
RID or missing LAST does not pay the logical read or create a guard reply
or a typed ingest report. It parks the reader until coordinated reset.
The unchanged P32 validator checks the LE128 fields and bounds even when
both AXI reads are clean.

A real accepted stage is required before any P163 qualified high-half
doorbell can dispatch. The ingest report carries the result of actual
staging or typed denial; it is not CTA completion. In the positive bench
both held ingest reports were paid before the stock low/high doorbell,
but ingest-report READY is not a production doorbell gate. The unchanged
queue still requires the genuine stock service and completion path to
retire each staged entry.

| Fresh mounted scenario | Checks | Observed result |
|---|---:|---|
| Two distinct valid host records | 15,673 | Four host AR/R, two real stages and dispatches, 20 modeled CTA0/2 writes and 27 independent LSU reads |
| Matched upper SLVERR | 1,267 | Typed denial, one qualified metadata beat, no stage |
| Matched lower SLVERR | 1,153 | Typed denial, zero qualified metadata beats, no upper AR offer |
| Wrong full RID on the second R | 1,215 | Raw AXI beat taken, logical debt unpaid; no report or stage |
| Missing LAST on the second R | 1,215 | Raw AXI beat taken; no report or stage |
| Clean reads, bad descriptor span | 1,295 | Original validator returned typed span denial |
| Clean reads, nonzero reserved byte | 1,282 | Original validator returned typed record denial |

All six denials caused zero descriptor-owned CTA or PHY work. The
independent LSU setup writes are not included in that statement.
The host fixture models serial immutable records between reads; host
coherence, physical persistence, measured isolation, runtime/IOMMU,
PCIe, bandwidth, reset recovery and hardware qualification are not
established. The stock device guard, CTA, LSU and completion writer
remain the actual modeled back end, not a substitute host readback.

The isolated reader fixture passed **429** pin-level checks across
13 scenarios, separate from the **23,100** mounted total. Generic
Slang/Yosys structural checks cover only the reader leaf. The mounted
translator accepts exactly five inherited stock diagnostic bodies, not
a broad warning waiver.

Run `make wave16-host-descriptor-ingress` from an out-of-tree RV64
`aigpu-b2-tile` build with pinned Verilator 5.050. The independent
fixture is `make wave16-host-descriptor-ingress-reader-unit`.
Configured source: [`1ca611d`](https://github.com/baabi-boo/AI-GPU/commit/1ca611ddb55b3ce243329bf8ee1ac4ffdb332a30). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-host-descriptor-ingress.json).
