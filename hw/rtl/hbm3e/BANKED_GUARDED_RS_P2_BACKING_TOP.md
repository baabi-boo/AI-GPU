# Optional packed slice records on a mounted guarded RS array

This checkpoint is an opt-in adapter at the modeled memory boundary. It
does not replace the default backing path or wire a new response into an
existing coherent slice. Its request and response records use the exact
tracked P2 package types; the caller also owns a separate ready signal for
each input and output. A caller must accept an explicit response to every
request, including writes. The original Wave 15 back end does not have
that mixed-consumer contract: its writeback side already retires requests
and the existing response path belongs to read fills. The types are shared,
not interchangeable completion behavior.

Each installed slice owns an immutable partition and an aligned,
nonempty, non-overlapping half-open byte window. An accepted request uses
the original 48-bit byte address and a 49-bit exclusive end for legality
before projecting to a 26-bit beat. This allows the full beat below
4 GiB; an alias above that boundary is not equal. Misalignment,
foreign partition, poison or an out-of-window accepted request emits
a single held error with the original address and local transaction ID,
zero data and poison, without lower work. Invalid window configuration
or closed media gives no new credits.

Each slice has its own serialized live slot and lower client context.
Distinct slices may independently use the same opaque 8-bit local ID.
The outgoing write preserves the full 64-bit byte mask; a zero mask
receives the true lower logical no-op without a physical write. A read
sends canonical zero write fields. A return can retire an owed lower
operation only with the same client, direction and complete tag, and
a canonical result shape. Observed malformed or unowned returns are
not extra credits. The original held outer record is never replaced
by a younger result; its own acceptance is the release point.

A trusted directed RS span can coexist on the same four modeled lanes.
A same-beat foreground update waits behind older real repair work; it
does not fence unrelated slices or disjoint beats. Snapshot coherence,
posted-write fitting of the old route, replay after tag reuse, partial
reset recovery, broad partition isolation, hardware timing and physical
memory qualification are outside this checkpoint.

## Configured modeled evidence

The [packed slice-facing RS adapter](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-p2-backing-top.json) passed
**11,426** mounted checks. Two slices accepted the same local ID
independently. A peer completed while an older actual repair held the
last legal 64-byte beat below 4 GiB; the corresponding masked write
waited, then read and updated the repaired word. Exact upper and lower
readbacks confirmed the merged and unchanged bytes. Five locally invalid
records returned their original address and ID, with zero data and
error/poison and no lower operation. A zero-mask write was a genuine
logical no-op. A separate uncorrectable word and a matched modeled
transport error both returned error/poison without a rewrite.
The rejected-first format passed **1,254** checks with no
accepted records or data operations and real refresh on all four lanes.
This opt-in path shares packed record types with P2, not the legacy
fill-only response path or a physical-memory qualification.

Generic structural elaboration reported zero problems in the configured two-slice model. Four- and eight-slice configured geometry passed lint only; the native evidence is two slices.

```sh
make wave16-hbm3e-banked-guarded-rs-p2-backing-top W16_VERILATOR=/path/to/verilator
```
