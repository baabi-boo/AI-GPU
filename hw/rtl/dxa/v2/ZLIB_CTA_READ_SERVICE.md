# Opt-in checksum-to-CTA read composition

`VX_dxa_v2_zlib_cta_read_service` binds the existing guarded zlib
bank-write path and typed CTA read gate. Its two unchanged children
accept one actual shared command, and the gate sees only real accepted
per-CTA and aggregate completions. The gate does not infer permission
from decoder progress, committed byte counts, or an offered result.

The service is contiguous by construction, with rank one and no
swizzle for the included read gate. Map each corresponding DMA and
LSU port to the same exclusive physical CTA bank assignment. A
transfer on the DMA port must be the actual bank write. Keep that
mapping through the held success and tagged release, or through
the matching failure's fully drained cancellations. Do not couple
the real CTA or aggregate acceptance to local LSU progress.

The fixture uses an independent stock block to verify provisional
bytes in the bank while the real checksum read is owed. That port is
not part of gate permission. A readable bad Adler result cancels both
gated reads without a real gated LSU offer, even though actual bytes
are already present. A matching no-arm source-window rejection
cancels only after real aggregate acceptance. A known successful
CTA may read its own aligned word while its peer's event is held; the
registered response and explicit release respect actual backpressure.

```sh
make -j1 wave16-dxa-zlib-cta-read-service W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-read-service.json)
records the actual modeled-PHY and real bank observations. An Adler
checksum is not cryptographic authentication. This gate does not
isolate memory from other ports, undo writes, change the default
command path, implement a stock barrier, or establish physical
device results.
