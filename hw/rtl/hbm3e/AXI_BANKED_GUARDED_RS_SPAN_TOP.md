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

Directed native evidence is pending.
