# Create and inspect DXA input records

The optional `dxa-le128` host tool creates descriptor files for the
[guarded DXA simulator](guarded-simulator.md). The tool works on host files
and does not access a GPU, DMA, or physical device.

## Build and use

From an out-of-tree B2 build directory:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-dxa-le128-tool
./sw/runtime/dxa-le128 pack --source 0x23f --shape 4 --extent 6 \
  --element-bits 16 --origin -1 --stride 3 --fill 0x6d52 > A.le128
./sw/runtime/dxa-le128 pack --source 0x5dc --shape 9 --extent 9 \
  --element-bits 32 > B.le128
./sw/runtime/dxa-le128 inspect A.le128
```

The host target uses a C++17 compiler and the existing LE128 codec. It
does not require Verilator. `pack` writes one 128-byte binary record to stdout
after validation. Use fresh filenames: shell redirection can overwrite an
existing file before command-line validation runs. Source, shape, extent,
and element bit width are required. Numeric fields accept decimal and `0x`
hexadecimal. Only origin may be negative. Origin and fill default to zero;
stride defaults to element size in bytes. An explicit zero stride repeats
the addressed value for in-bounds elements.

The authoring subset is rank one, uncompressed, 8-, 16-, or 32-bit elements,
and up to 36 result bytes. `inspect` validates the exact file length and
canonical LE128 fields before printing them. It does not guarantee that a
record fits a simulator slot or its source aperture. The stock modeled
ingress still decides whether a source span is allowed.

## Test the full path

```sh
make wave16-dxa-le128-tool-test
make wave16-dxa-le128-tool-sim-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The standalone host test passed 78 checks across 16 invocations. The
round-trip test repeats those tool cases and adds two actual simulator
invocations, for 143 checks across 18 processes. The healthy case read
12 and 36 committed bytes from each selected CTA using records emitted
by `pack`. The second case emitted a canonical record but the stock
model rejected its span, with no device PHY reads or writes, completion
Bs, or LSU row reads in that case. A separate C++ unit passed 189 checks
across 64 cases.

The configured source is [`3ed36e2`](https://github.com/baabi-boo/AI-GPU/commit/3ed36e245d381665a488cedd1632d1525688503f). See the [P172 evidence](evidence/b2-wave-16/w16-dxa-le128-tool.json).
The proof covers Linux host authoring and the modeled simulator. It is
not a physical GPU, performance, DMA, or Windows qualification claim.
