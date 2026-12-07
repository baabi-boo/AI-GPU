# Aligned 64-bit AXI access through the guarded HBM endpoint

The opt-in scalar front end connects a single client to the existing
512-bit HBM guard. Its 512-bit AXI data bus uses the original byte
lanes. It supports one unlocked, naturally aligned 8-byte INCR beat
per successful command. The old full-beat AXI adapter and the default
GPU path are unchanged. This is not a general AXI compliance claim.

## Address and byte lanes

Validation uses the full byte address and a widened exclusive end
before reducing it to the 25-bit physical beat key. At the default
geometry, `0x7ffffff8` is the final valid aligned word. An address
outside the 31-bit byte aperture cannot alias a valid low beat.
The addressed eight-byte lane alone may enable WSTRB. A valid zero
mask needs no media transfer. An invalid lane mask cannot trigger a
guard request. The existing HBM guard owns the read-modify-write and
re-encodes the merged full beat. A successful read exposes only the
selected word in its original 512-bit lane.

## Ownership and failure

AW and W are accepted separately, including one W beat held before
AW. An early W cannot authorize a write. Beyond the supported single
beat, error responses honor accepted descriptors' declared lengths:
rejected writes consume the declared number of W handshakes, and
rejected reads emit that number of zero-data error beats with RLAST
only on the final beat. Early WLAST cannot end the reject drain.
This does not provide a timeout for a master that withholds beats.

An offered guard tuple is held until accepted. The bridge credits
an operation only on the matching accepted guard response. B and R
retain their own IDs, status and data until accepted; a completed
write's held B does not prevent a separately owned read. Unmatched
replies do not settle a live debt, and fixed-width tags are not
replay protection across a reset or tag wrap. Backing media errors
are errors, not evidence of rollback or unchanged data.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-hbm3e-axi-scalar W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-scalar.json) records **1,634 checks in
261 cycles** through a real guard and controller, with two modeled PHY
lanes. The test preserves 60 unchanged bytes in a masked lane-6 write
and reads the result back before taking the held B response. It also
reads the last legal word in lane 7, rejects a separate high-address
alias probe, drains an unsupported three-beat write and read, and
propagates two matched media errors. It does not measure physical data
persistence, concurrent guard clients, round-robin contention, or all
unsupported AXI shapes.
