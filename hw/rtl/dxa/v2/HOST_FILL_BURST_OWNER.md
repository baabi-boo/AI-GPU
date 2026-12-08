# Optional mounted two-beat protected host upload

This composition uses the original mounted AXI bulk writer and the same
guarded RS memory fabric, with a new burst owner following real sampled
edges. It does not connect stock tensor execution yet. The prior single-beat
host upload, legacy routes, and ordinary AXI response ownership do not
change.

The fixed 128-byte source reservation is aligned and disjoint from the
protected metadata pair. The owner accepts one prior trusted arm and
observes its exact public two-beat, unlocked, aligned, full-beat INCR
address. It records the two public W records separately. Only a sampled
full-byte record with the expected WLAST permits a matching capture for
its next source beat. The zero-extended whole address and explicit
physical-beat permit matter; a local ID or control edge alone never pays a
second beat. An older accepted same-numbered B remains associated with the
earlier writer transaction.

Each qualifying capture must resolve the exact routed WRITE and matching
typed native return. A normal accepted original B is insufficient without both
good returns. The observed write mask and paid prefix distinguish 0 before payment,
64 after lower-only payment, and 128 after both writes. Local denial keeps original AXI response shape.
A write permit already exposed for an accepted old W does not withdraw
under a later fault. New authorization and source reuse are blocked when
ownership is unsafe. Overlapping trusted span offers are refused; overlapping scalar writes
are locally rejected. Reads remain on the unchanged paths. This is not a
global coherency or isolation claim.

Only both paid WRITE credits plus the accepted original OKAY allow a
stable per-epoch source loan. One real accepted consumer receives it. A
separate exact release acceptance followed by its checked edge restores
authorization for a greater epoch. The source allocation can remain
reserved or parked without any consumer loan. This does not promise replay
resistance across same numeric tags, reset recovery, atomic rollback,
arbitrary burst shapes or physical memory qualification.

## Configured modeled evidence

The [protected two-beat host upload](../../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-burst-top.json) passed
**6,254** mounted checks. An older same-ID AXI B did not pay a
newly armed upload. The two selected full writes earned separate real
modeled returns. An independent read and a local scalar write rejection
settled while the first selected write still owed its return. Both new
beats were read back while the selected true AXI B was held. Only after
accepting that B could the consumer take the loan. A separate checked
release allowed a strictly newer arm.

The upper zero-strobe case passed **2,366** checks: its original
OKAY B did not award a second write credit. The upper media-error case
passed **3,286** checks: the genuine failed upper write yielded
the original SLVERR B. Each retained the genuinely paid 64-byte lower
prefix without lending the allocation or rolling back the lower write.
The rejected-first format passed **915** checks with no
accepted host demand, and actual refresh on all four modeled lanes.
This checkpoint covers the opt-in protected upload and external loan,
not stock decoding, arbitrary bursts or physical memory.

Generic structural elaboration reported zero problems in this modeled scope.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-u64-fill-burst-top W16_VERILATOR=/path/to/verilator
```
