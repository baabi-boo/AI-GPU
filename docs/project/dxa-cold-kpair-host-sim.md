# Run a file through the optional guarded cold tile

P219 connects an experimental C++ one-shot host and an ordinary binary file
to the actual P218 Verilated product top. It starts with empty, writable
modeled memory. The host sends public commands and original ready/valid
handshakes; it cannot preload backing media, write tensor rows directly or
bypass the guards. There is no change to default hardware or host dispatch.

## Build and replay

Use a clean checkout, a separate build directory, Python 3, a C++17 compiler
and the pinned Verilator 5.050 toolchain. From the build directory:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make -C hw
make wave16-dxa-guarded-cold-client
make wave16-dxa-guarded-cold-host-sim-check W16_VERILATOR=/path/to/verilator
```

The last target prints the executable's path and stores command receipts,
the 102 explicit RTL inputs, 108 actual opens, and both fixture logs in its
out-of-tree evidence directory. Use `wave16-dxa-guarded-cold-host-sim` to
build without fixture execution. Call the printed binary with one gzip
file, up to 161 bytes. This fixed A/B K-pair tile expects the modeled
128-byte input layout; this is not an arbitrary gzip or tensor frontend.

## What the replay verified

The configured source is [`f3562e6`](https://github.com/baabi-boo/AI-GPU/commit/f3562e6b8e82654b1c6230ee71b4ca5d259a1d9c). The 492 focused actor checks are
separate from the two file cases and from production LOC. The fixture uses
one stock 151-byte gzip member; the negative changes one actual CRC trailer
bit and runs through the same executable.

| Case | Cycles | Host command takes / paid reports | Paid modeled PHY data operations | Result |
|---|---:|---:|---:|---|
| Valid gzip | 904 | 10 / 7 | 4 writes + 25 reads | 64 bytes verified; write grant closed; exit 0 |
| CRC reject | 687 | 6 / 3 | 3 writes + 24 reads | import/decompression/gzip status 1/2/5; no compute, destination export or write close; exit 2 |

Counts are committed after the sampled rising edge. Both cases drained
the modeled media. Setup and boot reports were held for 11 samples in each
case; the valid verification report was held for 11 samples while the
write grant stayed live. Only paid typed receipt fields and the later
write-close witness qualify success. Host failures return exit 1 and
report timeout or undrained state when applicable; no assertion is made
that arbitrary failures can drain a stalled endpoint.

The executable reports verification, not raw result bytes or measured
throughput. It is an opt-in fixed-profile, single-job, pre-silicon model,
not a GPU driver, physical HBM link, FPGA/silicon result or hosted CI claim.
See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-kpair-host-sim.json).
