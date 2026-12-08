# Optional paired protected host uploads on one mounted array

This composition retains the existing single serial AXI writer and the existing
mounted memory. It gives that writer two independently owned fixed 128-byte
source reservations, each with its own disjoint descriptor reservation. It
does not issue two public AW transactions at once. It allows one accepted or
held source loan to remain owned while the writer fills the other source.

The new coordinator records the actual accepted AW and whether the corresponding
fixed source is slot A, slot B, or neither. The serial writer retains the
address transaction through its original B acceptance, even when an offered
next AW reuses the same numeric AXI ID. Each unchanged per-slot fill owner
must observe its own prior arm, exact supported W records, matching real
native WRITE credits and original accepted B before it can lend. The
coordinator does not infer the owner from instantaneous readiness.

The c0 and c3 exchange stages reuse the two existing window policies.
The c0 qualifying capture belongs only to a matching selected source. For
payments, observe the actual final c0 guard after both policies, never an
intermediate local result. The scalar exchange has no source-write permit;
its normal reads are unchanged. Before the existing maintenance endpoint
accepts a span, the pair compares the complete offered span against all
four reservations, not just a budget-clipped prefix.

A genuine matched upper write failure belongs only to its slot. A local
quarantine, held loan, or invalid local release does not settle or revoke
its peer’s independent authority. Actual common transport integrity is
separate and is not inferred merely from one slot’s failed business result.
A real accepted loan still needs its own matching checked release before
reuse. The model does not assert global memory isolation, cross-reset stale
tag recovery, atomic rollback, arbitrary burst support, stock execution,
default integration, or actual HBM timing.

## Configured modeled evidence

The [two-resident protected host upload](../../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-pair-top.json) passed
**16,285 checks across 557 modeled cycles**. One real serial AXI writer
kept its first accepted AW through its original B acceptance while a peer
offered a later AW with the same numeric ID. Each slot paid its own two
final guard WRITE credits, not intermediate filter events. One source
remained loaned while its peer completed and took a separate checked
release. Four genuine modeled readbacks also checked the backing data.
In this mounted case, accepted local scalar errors did not reach the media
guard, and repeated samples of a single offered overlapping span showed
it was not accepted.

The matched upper-B physical WRITE media error passed **14,172 checks
across 487 modeled cycles**. Three of four physical WRITE attempts paid
cleanly. B returned its original AXI error, kept exactly the acknowledged
lower 64-byte prefix without granting a loan, and stayed parked while
the independent accepted A loan completed its checked release. Four
modeled readbacks checked prior data, including the unchanged B upper
beat. This does not establish general rollback. The cold case passed
**1,823 checks across 64 modeled cycles**: the first wrong-format
declaration itself was accepted, no host data or lease edge was accepted,
and all four modeled lanes refreshed. This opt-in path does not claim
concurrent AW acceptance, stock execution, default integration, or
physical HBM qualification.


```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-u64-fill-pair-top W16_VERILATOR=/path/to/verilator
```
