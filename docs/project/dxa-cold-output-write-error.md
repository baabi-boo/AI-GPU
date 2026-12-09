# Retire the guard after an actual failed output WRITE

The optional file-fed cold tile can now be built with the existing stock
write-media cleanup parameter. The host keeps the original matched
failed output response and does not start a verify job. It waits for
the later actual stock REVOKED payment before confirming the write
grant closed. An unresolved or timed-out grant is not reported as closed.

The default target, public success-file interface and default stock
guard settings remain unchanged. This explicit modeled case starts with
empty, writable media. It schedules one failure on the destination
write at `0x300`, after the actual command with its original token; it
does not invent a report, preload the source, or discard the three real
earlier source writes. A failed completion never changes backing data.

## Build and reproduce

In a clean out-of-tree RV64 B2 tile build, after `make -C hw`:

```sh
make wave16-dxa-modeled-output-write-error
make wave16-dxa-guarded-cold-client
make wave16-dxa-guarded-cold-output-write-error W16_VERILATOR=/path/to/verilator
```

The last command prints the alternate simulator path and records all
three cases. It runs known-good gzip, the CRC-flipped gzip, and the same
known-good gzip with its actual destination WRITE failure. The default
binary does not accept the alternate `--fail-destination-write` CLI option.
The alternate binary keeps the ordinary one-file behavior when the
option is absent.

## Measured release scope

The configured source is [`4701ee4`](https://github.com/baabi-boo/AI-GPU/commit/4701ee44467a530dc59eeee61fdef0695c1e08c2). The separate PHY model tests
passed 92 checks and the expanded client tests passed 1,173. The two
original file outcomes matched direct P219. On the alternate executable,
the failing write case completed in 830 modeled cycles with
9 host command takes and 6 paid host reports.
Of 4 issued PHY WRITEs, only the three source
writes committed. It paid 28 modeled PHY data completions
including one matched WRITE error and no destination verification READ.
The held export report paid once after 11 samples;
status 4, stock write status 5, zero verified bytes, exit 2, later
write grant closed. The original failure remains a failure.

See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-output-write-error.json). These are fixed-profile
pre-silicon checks, not arbitrary recovery, device performance, physical
HBM, FPGA, silicon, or hosted CI evidence.
