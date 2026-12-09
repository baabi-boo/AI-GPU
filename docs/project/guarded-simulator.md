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

Run both the original and variable-size CLI checks using the same built simulator:

```sh
make wave16-dxa-guarded-sim-sizes-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

Both checks generate their own input files and print their results directories.
To run only the original fixed-width checks, use `wave16-dxa-guarded-sim-test`.

## Input and output

| Input | Exact size | Meaning |
|---|---:|---|
| `A.le128`, `B.le128` | 128 bytes each | Canonical DXA LE128 records. No swizzle is supported. Plain affine records allow ranks one through five, plain im2col is rank five, and raw Snappy, LZ4, and DEFLATE remain rank one. |
| `A.payload`, `B.payload` | 384 bytes each | Independent byte images for the simulator's two read-only source apertures: A at `[0x200, 0x380)`, B at `[0x480, 0x600)`. See [the image builder](#assemble-payload-images). |

For compressed input, set the LE128 compression flag and the matching raw codec,
and set `input_bytes` to the exact raw stream length. The payload image is
still exactly 384 bytes and contains that stream starting at the descriptor's
source byte address within the slot aperture (file offset = source address
minus aperture base). The simulator passes the bytes
to the stock model. The simulator does not decode the stream on the host
and does not provide a framed Snappy, framed LZ4, zlib, or gzip interface. Use [`pack-snappy`,
`pack-lz4`, or `pack-deflate`](guarded-le128-tool.md) to author the matching
descriptor and supply the raw compressed data separately.

```sh
make wave16-dxa-guarded-sim-snappy-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

A result can be 1–36 bytes per selected CTA. For 8-, 16-, and 32-bit
elements, this allows 1–36, 1–18, or 1–9 elements, respectively. The LE128
`expected_bytes` field must equal the product of active extents × element size. Eight-byte
elements cannot start at either fixed local-memory destination. The stock
ingress checks the source span against its aperture; a canonical in-profile
record can still fail that check. For plain records, the modeled stock tensor
mapper interprets signed origins, byte strides, and out-of-bounds fill. Raw
compressed input is a contiguous byte stream instead.

For plain records, use the [host descriptor tool](guarded-le128-tool.md).
The stock mapper advances axis 0 first and writes a dense result.
It interprets each signed origin, each byte stride, and out-of-bounds fill.
The stock source check bounds the full declared shape, not just the elements
selected by the tile. A tile's would-be reads may all fit even when the
descriptor's declared full shape correctly fails admission.

For image-to-column input, the stock engine advances the five output axes
`C, OX, OY, KX, KY` with `C` fastest. The mapper uses the four physical
shape/stride lanes `C, W, H, N`.
The fifth physical shape and stride must be zero in this simulator profile.
The explicit image batch selects `N`; the fourth tile axis is `KX`, not
batch. The stock source bounds include the whole physical image, whether
the tile selects it or not. See [`pack-im2col`](guarded-le128-tool.md).

Use `byte-and-max-a.le128`, `byte-and-max-b.le128`, `a.payload`, and
`b.payload` from the variable-size results to run the 1-byte/36-byte example.

On success, `SUMMARY` describes the batch and modeled handshakes. `INGEST`
and `REPORT` show typed ingest and accepted completion reports. The simulator
checks the two reported byte counts against each requested result size, then
requests real local-memory rows on CTA 0 and CTA 2. From each CTA, it reads
one row for a result up to four bytes and two rows for a longer result.
`READBACK` exposes exactly the bytes committed for each slot and CTA, not
unused bytes from those rows. The CLI does not expose a partial readback set.
The device read count is aggregate PHY activity, not a payload-only count.
A completion B counts the modeled response, not a readback of the completion page.

Exit codes: 0 complete (or help), 2 invalid arguments, input files, or
wire/profile fields, 3 modeled rejection, 4 model fault, and 5 cycle limit.
A rejected batch can keep older accepted work live; rejection is not rollback
or a retry guarantee. No persistent media or reset/reuse contract is implied.

## Verification and limits

The [P173 Snappy proof](evidence/b2-wave-16/w16-dxa-guarded-snappy.json) ran at [`81d4875`](https://github.com/baabi-boo/AI-GPU/commit/81d4875651fca6eaade678d2074cc682477ace18). It checks two raw blocks, a changed input literal, mixed plain and Snappy records, stock span denials, and an actual malformed-copy report with committed counts still visible. The variable-size baseline ran at [`d9df588`](https://github.com/baabi-boo/AI-GPU/commit/d9df5887436d2e01b23c1afcd411914f26148e42); see the [P171 evidence](evidence/b2-wave-16/w16-dxa-guarded-sim-sizes.json).
The P171 variable-size suite passed 493 checks across eight CLI runs, including exact aperture
ends, the four-to-five-byte row boundary, a strided result with out-of-bounds
fill, and a stock span rejection with no device PHY reads or writes. The original CLI
suite still passed 275 checks across seven runs. The storage and completion
helpers passed 398 separate checks. See the [P170 receipt](evidence/b2-wave-16/w16-dxa-guarded-sim.json)
for the historical five-word release; its sealed build verifier applies to
its exact configured source.

The backing store is a bounded, deterministic digital simulator. This is
not host DMA, a deployed runtime, an arbitrary descriptor interpreter,
physical HBM verification, or a bandwidth or timing result.

## Assemble payload images

From the configured build directory on Linux with procfs mounted:

```sh
make wave16-dxa-payload-image
./sw/runtime/dxa-payload-image --slot A --fill-byte 0x6d --segment 0x23d tile.bin > A.payload
./sw/runtime/dxa-payload-image --slot B --segment 0x5f6 block.snappy > B.payload
make wave16-dxa-payload-image-test
```

The tool writes exactly 384 binary bytes to standard output. A addresses
start at `0x200`; B addresses start at `0x480`. The addresses are absolute
within those windows. Supply at least one nonempty regular file.
Segments may touch and may be supplied in any order, but they may not
overlap or extend beyond the selected window. Unused bytes default to
zero. Address and fill values accept decimal or `0x` hexadecimal.
Use paths beginning with `./` for filenames beginning with `--`.

Invalid arguments or segment layouts return 2, and detected storage or
output I/O failures return 3. A closed output pipe may instead terminate
the process with SIGPIPE. No payload bytes are written until all segments
have been validated and read. Avoid editing the input files while the
tool reads them: it pins the file identity, not a snapshot of its contents.
A shell redirect can create or truncate the destination even on failure;
to replace an existing image, use a temporary file and rename on success.

The host-only checks need neither the simulator nor Verilator. The
optional `make wave16-dxa-payload-image-sim-test` exercises both authoring
tools and the stock simulator. These images do not check descriptor
semantics, encode compression, or touch a device.

## Use the opt-in wide profile

From the out-of-tree configured build directory:

```sh
make wave16-dxa-guarded-sim-wide W16_VERILATOR=/path/to/verilator/bin/verilator
./sim/dxa_guarded/dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload
make wave16-dxa-guarded-sim-wide-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

Author each over-36-byte descriptor with `dxa-le128 … --result-limit 96`.
The LE128 record and 384-byte payload formats do not change. The wide
build keeps A/B destination bases at `0x03c` and `0x13c`; the exclusive
destination ends are `0x09c` and `0x19c`. Both the protected ingress and
stock publisher use those static limits. The original simulator and its
stock window still admit at most 36 result bytes. Source windows, allowed
element widths, and the existing no-swizzle rule do not change.

The [source-bound wide proof](evidence/b2-wave-16/w16-dxa-guarded-sim-wide.json)
checks the actual 96-byte plain and 95-byte raw-Snappy result on both
selected CTAs, the original binary's early rejection of the same files,
and protected-ingress rejection of a source span that starts inside its
original window but ends past it. No device demand was issued for that case. This is a modeled profile, not hardware qualification or measured
device performance.

## Inject one modeled payload read error

Append `--model-read-error ADDRESS` after the two descriptor/payload
pairs to exercise the stock error path. For example, with a compatible
wide fixture:

```sh
./sim/dxa_guarded/dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload --model-read-error 0x340
make wave16-dxa-guarded-sim-read-error-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

Give one 64-byte-aligned address in A's `[0x200,0x380)` or B's
`[0x480,0x600)` read-only modeled payload window. Decimal and
`0x` hexadecimal work. The first accepted READ of a populated
matching beat gets a real modeled error completion with the original
token. The injection itself leaves the selected modeled payload bytes
unchanged. An unaligned address or
one outside the payload apertures is rejected before the model runs.

The optional `FAULT` line reports `paid=1` only after the matching
completion is accepted. `paid=0` means it was not observed as paid
(for example, the selected beat was not read). A fault can leave
the stock report's earlier committed byte count intact without
authorizing any final LSU readback. The retained no-option run results
are unchanged, and the default stays at 36 bytes. The help text documents
the new option. The option
works in both simulator binaries; the configured fault fixtures use the
wide profile. It has no path to real hardware.

## Inject one modeled host completion error

Append `--model-completion-error 1`, `2`, `3`, or `4` to select a
one-based response position. Do not combine it with
`--model-read-error`.

```sh
./sim/dxa_guarded/dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload --model-completion-error 2
make wave16-dxa-guarded-sim-completion-error-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

This mode returns SLVERR on one real matched response from the modeled
host completion store. The write address and data must both be accepted;
the response retains its original ID and modeled delay. A failed B does
not install the new diagnostic bytes; an older line, if present, stays
unchanged. The isolated completion-store test verifies this. The optional
`FAULT` line shows how
many selected error responses actually paid, zero or one.

In the measured two-slot fixture, positions 1 and 2 selected A's first
and second accepted B responses. B was staged, but the verified dispatch fence kept
it from starting. At positions 3 and 4,
A had retired and B failed its outer completion. The failed slot still
reported the successful inner CTA work by its original byte counts.
No failed batch exposed a final LSU readback. This is a simulator-only
fault, not a hardware failure or rollback guarantee.

## Exercise modeled SECDED correction and detection

Append one of `--model-ecc-single ADDRESS` or
`--model-ecc-double ADDRESS` after the two descriptor/payload pairs.
Do not combine it with another fault option. The address must be a
64-byte-aligned modeled beat in slot A's `[0x200,0x380)` or B's
`[0x480,0x600)` payload aperture.

```sh
./sim/dxa_guarded/dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload --model-ecc-single 0x340
make wave16-dxa-guarded-sim-ecc-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The option changes only the first accepted, populated matching READ's
returned codeword. It flips one or two fixed data bits in the same
72-bit SECDED lane, preserving the stored word, return token and delay.
The media model does not assert a PHY error for the upset. The optional
`FAULT` line reports the injection as `paid` only on the original
modeled PHY payment. Its `corrected` and `guard_error` fields count
matching accepted stock guard replies for the selected READ beat.

The single-bit run returned byte-identical CTA readbacks. Each double-bit
run raised a paid stock guard error without a PHY error, retained the
original stock completion reports and exposed no final LSU readback.
An unused address armed the option but paid nothing. These are modeled
SECDED checks, not Chipkill, physical HBM or an all-pattern guarantee.
