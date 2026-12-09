# Replay checked raw LZ4 and Snappy records

The two optional, fixed cold-tile profiles accept raw LZ4 blocks or raw
Snappy blocks, respectively. The decoded record is exactly 128 bytes.
A known decoded CRC32 is supplied separately as eight hexadecimal digits.
It checks corruption, not the identity or trustworthiness of the sender.

The record owner pays the actual guarded input and decoder receipts before
publishing either tensor-memory row. Raw provenance is reported separately
from gzip. The old gzip mode stays the default. The typed host API rejects
a descriptor naming a different codec before starting the model. The CLI
does not detect a file's codec; use the matching executable. The two raw
profiles run as separate executables, not a dynamically switching engine.

In a clean out-of-tree RV64 `aigpu-b2-tile` build after `make -C hw`:

```sh
make wave16-de-verified-raw-unit W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-client
make wave16-dxa-guarded-cold-lz4 W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-snappy W16_VERILATOR=/path/to/verilator
/path/printed/by/make/dxa-cold-kpair-sim --binary-result --expected-crc32 EIGHT_HEX_DIGITS block.raw > result.bin
```

The configured source was [`25d28de`](https://github.com/baabi-boo/AI-GPU/commit/25d28de32d1f9caa6373fd95e0c7b024fbd26ad6). The healthy encoded blocks were
50 bytes (LZ4) and 54 bytes (Snappy), spanning the first guarded input
word boundary. They produced the same 64 bytes as independent signed
matrix arithmetic. Typed receipts distinguish decoded CRC failures
(codec status 4 with a successful raw decoder) from truncation (codec
status 2 and a failed raw decoder). Both negative cases produced zero
qualified tensor rows or paid store acknowledgments, accepted no later
commands, and emitted no result bytes. The baseline gzip replay matched
the prior release's two file-case logs byte for byte.

The standalone decoder, guarded-reader and caller checks are separate
from the full modeled cases. These are fixed-profile pre-silicon results,
not arbitrary block size, vendor Bitcomp, memory throughput or hardware
qualification. See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-checked-raw-cold-records.json).
