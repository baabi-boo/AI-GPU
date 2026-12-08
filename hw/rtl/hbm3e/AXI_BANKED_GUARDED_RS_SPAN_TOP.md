# Optional AXI traffic and global patrol in one modeled RS memory domain

The existing AXI writer and two-credit reader retain their original
burst validation, address width checks, response ordering, and byte
strobes. This optional composition routes their genuine foreground
requests through the four-lane RS service used by the global span
planner. There is one banked guarded fabric and one trusted format
declaration. The original AXI-to-local-patrol route is unchanged.

Both new host AXI requests and new spans wait for the registered
storage-format mount. The existing half-open widened span bound and
per-lane receipt fields are unchanged. A rejected first declaration
does not admit hidden transactions. It does not stop independent
modeled refresh activity.

The group report is a maintenance result, not a global data fence.
A lane that already owns the same beat for correction withholds a
younger native read until its repair settles. Another lane can pay
a read receipt first without displacing the older AXI R beat. A
separate write can complete on an independent lane. The maintenance
result can be held after it is created without withdrawing a
previously accepted AXI transaction or globally blocking new
unrelated traffic. Each producer's own ready/valid contract remains
in effect.

This route is an opt-in modeled RS memory path, not a claim of
physical Chipkill, default SoC wiring, generalized AXI support,
coherence, or reset recovery. Generated RTL is not counted as
checked-in production code.

## Configured modeled evidence

The [combined AXI and RS patrol path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-top.json) passed **12,971**
checks while mounted and **1,314** when the first format
declaration was rejected. An older read waited for its beat's repair.
A younger guard read and a separate masked write completed while that
repair was owed, without letting the younger AXI response pass the older
one. Later, one new read address and four ordered read responses were
accepted while the completed span result stayed held. The rejected format
accepted neither AXI nor maintenance work; all four lanes still refreshed.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-top W16_VERILATOR=/path/to/verilator
```

The older burst's last response was accepted before the later address
was admitted. The actual uncorrectable read returned zero-data SLVERR.
The three selected lanes' results remained distinct; the genuine
earlier failed result could not publish the aggregate while an
independent repair still owed. Generic Slang/Yosys checks reported
zero structural problems, not measured area or timing.
