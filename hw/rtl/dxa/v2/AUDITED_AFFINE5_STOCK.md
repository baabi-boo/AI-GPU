# Audited uncompressed rank-five stock transfer

P151 adds an **optional** rank-five affine profile to the same audited mounted
logical-RS and RV64 stock pair used for the buffered resident Snappy profile.
It does not change the default accelerator build or add a second stock engine.
The production projection is generated reversibly from the pinned P112 product;
only its name, profile predicate and explanatory comments differ.

## Admission and ownership

The RTL leaf admits bounded, uncompressed byte elements with five active
positive strides, zero origin, no swizzle, and an exact 32- or 48-byte
destination demand under the profile shape limit. The widened last-address
calculation excludes overruns of the selected two-beat 128-byte source lease,
and the local-memory window must hold the complete destination. Stock metadata
fetch validates the actual descriptor again. The profile leaf cannot start a
transaction or qualify a source epoch on its own.

The original c0 upload and its paid response precede the two actual c7 readbacks.
The audit receipt must be accepted before the same epoch can enter stock work.
The existing owned metadata write/read, c6 source path, per-consumer local-memory
acknowledgments and checked scope release are unchanged. A report is not a paid
write, audit read, source read, or stock retirement.

## Reproduce

Configure the RV64 `aigpu-b2-tile` profile in a build directory outside the
source checkout, then run:

```sh
make wave16-dxa-audited-affine5 W16_VERILATOR=/path/to/verilator
```

Use the pinned Verilator 5.050 build and compiler fingerprint accepted by the
P112 stock policy. The gate writes a `summary.json` and raw logs under the
out-of-tree output directory; override it with `W16_DXA_AUDITED_AFFINE5_OUT`.
It checks 29 isolated boundary cases, 195 recorded Verilator inputs (183 tracked,
nine generated and three tool roles), and the native dependency manifests.
It uses the same native model for all three scored cases.
Its mounted build keeps the original diagnostic and disk envelopes; no new
stock warnings are waived. The profile leaf was also synthesized to generic
combinational cells independently of the mounted model.

| Case | Checks | Cycles | Observation |
|---|---:|---:|---|
| Two audited source epochs | 247,526 | 4,659 | B then A, each with 32 real source bytes and 16 fill bytes per stock consumer; two checked group retirements and releases |
| Modeled backing read error | 106,366 | 2,055 | Both readback audits finish; the upper c6 read returns an error and both B consumers keep the same 28 already acknowledged bytes. No group retirement or release |
| One-byte source overrun | 27,685 | 664 | An unaccepted descriptor offer starts no stock work; the four prior upload writes and four audit reads are distinct |

The successful fixture uses shape `(2,2,2,2,2)`, extent `(2,2,2,2,3)`,
strides `(1,3,8,17,40)`, and fill byte `0xe7`. The two selected leases are
`[0x3000,0x3080)` and `[0x3080,0x3100)`. The upper source demand first occurs
at output index 28. The too-wide offer uses an exclusive upper bound one byte
past the same selected lease and remains unaccepted. These results do not show
arbitrary shapes, alias-free strides, or general rank-five throughput.

Exact configured source: [`3afb609`](https://github.com/baabi-boo/AI-GPU/commit/3afb60996d62cad497286f7d9c6f5ceb70a6c33f). See the
[verification record](../../../../docs/project/evidence/b2-wave-16/w16-dxa-audited-affine5.json).
This is pre-silicon, modeled logical RS evidence, not physical HBM,
physical Chipkill, Bitcomp, default runtime enablement, or timing closure.
