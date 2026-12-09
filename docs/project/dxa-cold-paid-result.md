# Receive the paid result from the optional cold tile

This opt-in profile exposes one 64-byte packet carrying the actual guarded
verification READ data. A packet is withheld until the original clean verify
report is taken, its read window has closed, and the later exact stock
write-window revoke has paid. It carries the epoch, descriptor, export and
verify tags, and fixed destination. It is not a raw backing-store access or
a new way to authorize a write. No default result-data port is enabled.

In a clean out-of-tree RV64 `aigpu-b2-tile` build after `make -C hw`:

```sh
make wave16-dxa-paid-result-latch W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-client
make wave16-dxa-guarded-cold-paid-result W16_VERILATOR=/path/to/verilator
/path/printed/by/make/dxa-cold-kpair-sim --binary-result input.gz > result.bin
```

Binary mode sends only the accepted result bytes to stdout and writes status
to stderr. For the fixed test layout, the output is a 4-by-4 row-major array
of little-endian signed 32-bit accumulators. A failed job emits no payload
bytes; a shell redirect may still create an empty output file. A separately
built default profile reproduced both earlier file-case logs exactly and
refused the opt-in binary payload option.

The configured source is [`7d0029c`](https://github.com/baabi-boo/AI-GPU/commit/7d0029cf455e09749e9b666219a8ac048abc1736). The ordinary gzip matched an
independent calculation on all 16 words after one paid packet and 11 held
samples. The bad CRC and matching failed destination WRITE emitted no bytes.
The source-driven latch tests separately exercised held payload stability,
early or foreign closures, and reset; those are not additional mounted
cases. This is pre-silicon evidence for one fixed K-pair modeled job, not
arbitrary GPU workloads, throughput, or physical hardware qualification.

See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-paid-result.json).
