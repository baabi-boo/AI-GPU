# Two outstanding guarded DXA narrow reads

The optional reader accepts tagged 1/2/4/8-byte reads into two
independent slots. Each slot uses the unchanged single-read DXA
bridge and a dedicated typed client of the same HBM beat guard.
The slots can finish independently at the memory boundary, but
only the oldest accepted host request can return a result. Caller
tags are opaque and retained with their own slots. A held result
does not admit a full-queue recycle on its eventual transfer edge.

The old bridge still computes the widened last byte, rejects
out-of-aperture ranges, stitches a read across a beat boundary
little-endian, and zeroes the unused high bytes. Correction is
reported on a successful read; a failure in either physical
portion yields a zero-data, uncorrected error. The wrapper accepts
only a registered, currently owed, canonical response from the
slot's dedicated guard client. It can diagnose and poison an
outstanding slot without spending that physical debt; a later
matching result is still required. There is no missing-response
timeout or guarantee against identical-tag replay.

This is not an address allocator, a cache, speculative prefetch
for another context, or a global grant. The trusted binder owns
payload authorization and coordinates reset with the actual guard.
The standard DXA route is unchanged. Modeled lane overlap is not
physical latency, bandwidth or device qualification.

## Reproduce

```sh
make wave16-dxa-v2-hbm-two-slot-read W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-hbm-two-slot-read.json) records **2,090 checks
in 177 cycles**. A younger actual child result stayed available
for ten samples while the older physical return was still owed;
the host accepted neither out of order. The fixture also checked
cross-beat assembly, real first- and second-beat errors, correction
and a non-media aperture rejection.
