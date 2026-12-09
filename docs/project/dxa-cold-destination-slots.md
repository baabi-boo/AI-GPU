# Select a second fixed guarded output slot

The optional cold tile accepts one slot selector on the actual stock AUTH
handshake. Slot 1 is the aligned word at `0x300`, on modeled PHY lane 0.
Slot 2 is the aligned word at `0x340`, on lane 1. These are separate
from the source window. Later output, verification and host result
retain the booked address; changing the inactive selector cannot
redirect an already accepted command. There is no arbitrary address input.

In a clean out-of-tree RV64 `aigpu-b2-tile` build after `make -C hw`:

```sh
make wave16-dxa-cold-slot-unit W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-client
make wave16-dxa-guarded-cold-destination-slots W16_VERILATOR=/path/to/verilator
/path/printed/by/make/dxa-cold-kpair-sim --binary-result --destination-secondary input.gz > result.bin
```

The configured source was [`e3e4bc2`](https://github.com/baabi-boo/AI-GPU/commit/e3e4bc2bd22621fa48c86cb2059b916fd4bb9db6). The three cases use the same binary
and separate one-shot runs; each run books one slot. For each healthy case, only
the selected modeled output word received one paid write and one paid
verification read. Both host results contained the same independent
4-by-4 little-endian signed I32 result. The failed write to slot 2 paid
one error with no committed output, no verification read, no returned
bytes and a real write-grant close. Scoped counters come from actual
pin-model address decoding and matched completions. Driving a different value on the now
inactive secondary selector did not steer the booked transfer.

The normal build ignores the appended selector input and uses slot 1. An independent default
replay matched the preceding ordinary file logs exactly and rejected
the alternate option. The 40 slot checks, 57 per-window PHY checks
and 2,567 caller checks are separate from the mounted cases. This is
not arbitrary-address support, device performance or physical HBM.

See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-destination-slots.json).
