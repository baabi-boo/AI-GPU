# Two optional slice-facing ports on guarded RS backing

`VX_hbm3e_rs_slice_backing_port` translates one 64-byte-aligned request
into the typed foreground interface of the existing
[guarded RS patrol service](GUARDED_RS_PATROL_SERVICE.md). Each instance owns
one outstanding request, a fixed trusted partition, and one aligned
physical window. It validates the original 48-bit address and widened
exclusive end against both that window and the 31-bit modeled aperture
before projecting the beat index. A read forwards canonical zero write data
and strobes; a write preserves all byte strobes, including logical no-ops.

A locally invalid request completes with its original ID and address,
zero data, and error and poison, without a lower request. An accepted
lower request can settle only with a matching operation, tag, and canonical
shape. A corrected successful write is meaningful only after an earlier
nonzero partial write; a full or zero mask cannot report correction.
A malformed or unowned return does not settle the request. A genuine
completion stays stable under backpressure, and the port cannot reuse
its slot until that outer completion is accepted.

Two separate instances may share one guarded RS array and finite patrol.
Port-local IDs are isolated by separate ports. The existing lower guard
serializes an overlapping foreground update behind older repair debt;
it does not globally serialize disjoint reads.

```sh
make wave16-hbm3e-rs-slice-backing-port W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-rs-slice-backing-port.json) records 6,528 checks in 644
cycles, nine genuine modeled PHY operations, and two modeled commits.
Two equal local IDs came back in different order on different ports.
Five malformed or out-of-window requests caused no lower offers.
A real same-beat repair preceded the subsequent masked update; a
disjoint read finished while the repair was held, and final readback
checked the exact merged data. A separate matched modeled read error
returned the original request tuple with zero data, error and poison.
These are modeled-memory checks, not qualification of a physical device
or integration into the coherent slice, default product route, or
unbounded scrubbing.
