# Replay the selectable cold codec model

Profile 3 adds a typed codec to the cold IMPORT descriptor. It binds the
chosen producer when the request is accepted and keeps that ownership
through the guarded source and decoder reply. Gzip retains its wrapped
checksum. Raw LZ4 and Snappy require the independently supplied CRC32
of the expected decoded 128 bytes; this is not authentication.

Use a clean out-of-tree RV64 `aigpu-b2-tile` build after `make -C hw`:

```sh
make wave16-de-selectable-cold-codec-unit W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-selectable-codec W16_VERILATOR=/path/to/verilator
/path/to/dxa-cold-kpair-sim --codec gzip --binary-result record.gz > result.bin
/path/to/dxa-cold-kpair-sim --codec lz4 --binary-result --expected-crc32 EIGHT_HEX_DIGITS record.lz4 > result.bin
/path/to/dxa-cold-kpair-sim --codec snappy --binary-result --expected-crc32 EIGHT_HEX_DIGITS record.snappy > result.bin
```

The configured source was [`c2c6614`](https://github.com/baabi-boo/AI-GPU/commit/c2c6614f2eccfe200de23f2af2700eb936315e11). One selectable ELF tested each format in a
separate run with coordinated reset. All three well-formed inputs produced
the same 64 bytes as independent integer arithmetic. A gzip checksum
failure, a syntax-valid LZ4 block with changed data, and a truncated Snappy
block reached their distinct failure reports without releasing bytes or
paying a tensor store. Four invalid CLI argument combinations never entered
the model. This does not demonstrate multiple jobs per reset, simultaneous
decoding, or auto-detection of the file format.

The focused bench directly exercised a single late orphan on the selected
guard port while the genuine gzip or LZ4 terminal was due. With an abstract
lower guard, the selected transport still paid, the protected packet did
not expose any record bytes, and the fault remained visible after route
retirement. The intentional control without the fix did expose bytes and
failed the check. That edge case was not injected on a physical PHY.

The original default and two fixed codec profiles were separately rebuilt
and replayed. These are pre-silicon results, not physical throughput or
memory qualification. See [the machine-readable receipt](evidence/b2-wave-16/w16-dxa-selectable-cold-codec-record.json).
