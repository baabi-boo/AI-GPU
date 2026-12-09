# Standalone guarded DXA simulator

The opt-in simulator runs one two-descriptor batch through the guarded DXA
host client and modeled RTL using files you provide. It does not use the
standard runtime or change the default device or build backend.

## Build and run

Configure an out-of-tree B2 build with RV64. Use Verilator 5.050 and a C++17
compiler. Run these commands from a fresh build directory:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-dxa-guarded-sim W16_VERILATOR=/path/to/verilator/bin/verilator
./sim/dxa_guarded/dxa-guarded-sim A.le128 A.payload B.le128 B.payload
```

When switching Verilator installations, run `make -C sim/dxa_guarded clean`
before rebuilding; changing the tool path alone does not clear the cache.

The test target generates its own files, makes seven CLI invocations,
checks their outputs, and prints the scoped results directory:

```sh
make wave16-dxa-guarded-sim-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

## Input and output

| Input | Exact size | Meaning |
|---|---:|---|
| `A.le128`, `B.le128` | 128 bytes each | Canonical DXA LE128 records. Each must describe a rank-one uncompressed result of five 32-bit elements, without swizzle or im2col. |
| `A.payload`, `B.payload` | 384 bytes each | Independent byte images for the simulator's two read-only payload apertures: A at `[0x200, 0x380)`, B at `[0x480, 0x600)`. |

The CLI checks file lengths and canonical wire/profile fields before starting
the model. The stock RTL still checks spans against the guarded windows.
Use the proof target's `a.le128`, `b.le128`, `a0.payload`, and `b0.payload`
as working examples. The files `a1.payload` and `b1.payload` exercise the same
descriptors with different input bytes.

On success, `SUMMARY` describes the batch and actual modeled handshakes.
`INGEST` and `REPORT` describe typed ingest and accepted completion
reports. `READBACK` shows the 20 result bytes read through the modeled LSU
for each slot on CTA 0 and CTA 2. With the proof descriptors these equal
bytes 61 through 80 inclusive in the corresponding input image. The device
read count is aggregate PHY activity, not a payload-only count. A completion
B counts the modeled response, not a readback of the completion page.

Exit codes: 0 complete (or help), 2 invalid arguments, input files, or
wire/profile fields, 3 modeled rejection, 4 model fault, and 5 cycle limit.
A rejected batch can keep older accepted work live; rejection is not rollback
or a retry guarantee. No persistent media or reset/reuse contract is implied.

## Verification and limits

The configured source is [`8c9b6a7`](https://github.com/baabi-boo/AI-GPU/commit/8c9b6a7e7a9fa981c7e5f534d12a49b288faa9c9). See the [machine-readable evidence](evidence/b2-wave-16/w16-dxa-guarded-sim.json).
The native proof ran two successful 969-cycle batches and a 318-cycle
modeled negative: B had a canonical record but an out-of-window span.
B was rejected after its two clean host-metadata beats; A remained staged.
There were no device-side PHY reads or writes, completion Bs, or LSU row reads. The four other CLI runs exercised
pre-model input failures and help. In total, the CLI proof passed 275
checks; 398 additional helper checks covered 17 cases separately.

The backing store is a bounded, deterministic digital simulator. This is
not host DMA, a deployed runtime, an arbitrary descriptor interpreter, a
physical HBM verification, or a bandwidth or timing result.
