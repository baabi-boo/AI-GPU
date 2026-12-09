# Guarded host batch submission

The optional C++17 `vortex::dxa::guarded_batch::Session` is a one-shot
host state machine for the fixed, two-slot P165 modeled queue. It
uses the [LE128 codec](DXA_LE128.md) to copy and encode both records
before any offer. It binds tickets 64 and 128 to each caller's nonzero
epoch and tag. Neither caller buffers nor raw device sequence registers
own a result.

The session requires an exclusive, externally trusted QID0 binding
after coordinated reset. The transport owner configures the existing queue
and protected apertures. The session neither configures those authorities
nor accesses hardware directly. An adapter must pass only actual accepted
offers, typed response handshakes, and the registered activation
observation. Do not call a receipt method when only VALID is asserted.
For P165 seed offers, wait for READY (independent of VALID) before starting
a seed. This lets an earlier paid failure stop the younger seed without
withdrawing an already offered transfer.

1. Accept boot and supply the four software-encoded 64-byte seed beats as
   stock writes are paid. Require the matching typed boot receipt with all
   four paid bits and both installed configurations, then separately
   observe registered activation.
2. Accept the two matching stage receipts in order. Each successful one
   must report two metadata beats and paid staging. A typed denial in the
   second slot leaves the earlier staged slot intact and sends no doorbell.
3. Send full-strobe LO (`0x120`, value 128), then HI (`0x124`, value 0).
   Address and data acceptance and each actual AXI-Lite B payment are
   separate. Accept only the two matching typed host completion headers.
   The low sequence mirror, raw B, and reports that are still held are not
   interchangeable with accepted completion.

The public completion summary carries the full identity, overall success,
and both BRESPs; it does not carry the full per-CTA service payload.
`Phase::finished` means both attributed summaries were accepted with clean
BRESPs. It does not imply execution success or independently verify
hardware reuse after a late fault. A matched transport error retains its
failure summary and parks. Ambiguous outcomes, unsolicited events, and
transport loss do not create an accepted completion. The session does not
retry, roll back, reset the queue, or authorize reuse. Construct a new
session only after actual coordinated reset.

From a new configured build, opt in explicitly:

```sh
make -C sw/runtime dxa-guarded-batch
make -C sw/runtime dxa-guarded-batch-install DXA_BATCH_INSTALLDIR=/absolute/private/prefix
```

Include `dxa_guarded_batch.h` and use the installed include directory.
Link `libvortex-dxa-guarded-batch.a` before `libvortex-dxa-le128.a`.
Default runtime targets, backends, and ordinary installs are untouched.

| Fresh modeled case | Checks | Observed stock behavior |
|---|---:|---|
| Two valid descriptors | 21,096 | Four protected writes and four matching reads; two stages and dispatches, 20 CTA writes, 27 independent LSU reads, four completion Bs and two paid summaries |
| Matched third seed media failure | 2,306 | Three writes reached matched terminal, two lines committed, and no reader configuration, metadata read, or dispatch |
| Matched second-slot upper metadata media error | 5,397 | Actual fourth metadata read failed; first stage retained, no LO/HI, dispatch or completion |
| Wire-valid second slot with bad source span | 5,413 | Four clean metadata reads; original P32 denied slot B, first stage retained, no LO/HI, dispatch or completion |
| Matched second completion B error | 11,618 | Actual A service ran and paid typed transport failure, both slots retained; no younger dispatch |

The independent host fixture passed **2,055** checks across **40**
scenarios, separate from the **45,830** modeled checks. The named test
builds and links both freshly installed archives, re-elaborates the
unchanged P165 board, and observes actual stock boundaries with modeled
storage for the metadata and payload. It does not establish deployment,
PCIe, host coherence, hardware grants, physical HBM, recovery, or timing.

Run `make wave16-dxa-guarded-batch W16_VERILATOR=/absolute/path/to/verilator`
from a fresh out-of-tree RV64 `aigpu-b2-tile` build of the exact configured
source linked below, with pinned Verilator 5.050.
Configured source: [`d1ce266`](https://github.com/baabi-boo/AI-GPU/commit/d1ce26698bf5245c4f5bdd08064ff3511ca9c578). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-batch.json).
