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

The plain `pack` command authors uncompressed rank-one records with 8-, 16-, or 32-bit elements,
and up to 36 result bytes. `inspect` validates the exact file length and
canonical LE128 fields before printing them. It does not guarantee that a
record fits a simulator slot or its source aperture. The stock modeled
ingress still decides whether a source span is allowed.

## Author a raw Snappy descriptor

```sh
./sw/runtime/dxa-le128 pack-snappy --source 0x23f --extent 12 \
  --element-bits 16 --input-bytes 9 > A.le128
```

This writes one 128-byte rank-one descriptor for a nine-byte raw Snappy
block and a 24-byte decoded result. The command does not open, compress,
or check the payload, and does not take plain affine options. It derives
the output size from extent and element width. Put the already-compressed
block at the specified source offset in the separate 384-byte input image.
See the [simulator input rules](guarded-simulator.md) for the source apertures.
The stock model still decides whether the complete declared source span fits.

```sh
make wave16-dxa-le128-snappy-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P174 receipt](evidence/b2-wave-16/w16-dxa-le128-snappy-tool.json) binds the fresh source [`d32d9f6`](https://github.com/baabi-boo/AI-GPU/commit/d32d9f63fa1d2500268646c49fec86068480b3cc) to 150
checks across 12 CLI invocations (nine host-tool and three simulator
processes), including actual modeled readback, a
rejected source span, and a genuine malformed-copy report. An independent
C++ suite passed 80 checks across 34 cases for the new authoring command.
The existing plain CLI and C++ regression suites still pass.

## Author a raw LZ4 descriptor

```sh
./sw/runtime/dxa-le128 pack-lz4 --source 0x23c --extent 12 \
  --element-bits 16 --input-bytes 12 > A.le128
```

As with `pack-snappy`, this writes only a 128-byte descriptor. The example
describes a 12-byte raw LZ4 block that decodes to 24 bytes. Supply the raw
block separately; a framed LZ4 file is not accepted by this profile.
The stock model decides whether the declared source span fits and validates
the block when it runs.

```sh
make wave16-dxa-le128-lz4-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P175 evidence](evidence/b2-wave-16/w16-dxa-le128-lz4-tool.json) binds [`6263438`](https://github.com/baabi-boo/AI-GPU/commit/6263438fe503b95b2dca61c559963950c01b43e3) to **183** checks across
six host-tool and four simulator processes and **44** separate C++ checks.
The malformed LZ4 case reported a format error after 32 committed bytes
per selected CTA; the same valid LZ4 bytes labeled Snappy reported a size
error with no committed bytes for that slot. Neither failed batch exposed
LSU readback. The proof scope is modeled, not a hardware qualification.

## Author a raw DEFLATE descriptor

```sh
./sw/runtime/dxa-le128 pack-deflate --source 0x23e --extent 12 \
  --element-bits 16 --input-bytes 10 > A.le128
```

This describes a ten-byte raw DEFLATE stream and a 24-byte decoded result.
Supply the already-compressed stream separately in the simulator image.
Do not include a zlib or gzip wrapper. The authoring command does not read,
compress, or check the payload, and it does not authorize a source span.

```sh
make wave16-dxa-le128-deflate-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P176 evidence](evidence/b2-wave-16/w16-dxa-le128-deflate-tool.json) binds [`3069b0d`](https://github.com/baabi-boo/AI-GPU/commit/3069b0d99e4721e3292af097448e26e155588e39) to 218 checks across 12
CLI processes (seven host-tool and five simulator processes) and 42
separate C++ checks across 29 cases. Modeled readback covered fixed Huffman
and a two-block stored stream. A mismatched second-block LEN/NLEN pair
reported eight committed bytes per selected CTA, a truncated stream
reported 32, and the zlib-wrapped case reported zero for the rejected slot.
These failure reports were not readbacks. The proof does not qualify
physical hardware, all valid DEFLATE streams, or every wrapped format.

## Author a plain rank-two tile

```sh
./sw/runtime/dxa-le128 pack-affine2 --source 0x22a --element-bits 16 \
  --shape0 3 --extent0 4 --stride0 3 --origin0 -1 \
  --shape1 3 --extent1 3 --stride1 21 --origin1 1 --fill 0x9bde > A.le128
```

Both shapes, extents, and byte strides are explicit. Origins and fill default
to zero; a zero stride repeats an address for in-bounds coordinates along
that axis. Rank-two output
is dense with axis 0 fastest, and `extent0 × extent1 × element_bytes` must fit
the same 1–36-byte result limit. The stock source check uses the *full*
physical shape. This authoring mode is plain only; the three raw compression
commands still create rank-one records.

```sh
make wave16-dxa-le128-affine2-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P177 evidence](evidence/b2-wave-16/w16-dxa-le128-affine2-tool.json) binds [`8e466a8`](https://github.com/baabi-boo/AI-GPU/commit/8e466a826d9eff0eeda46abb57703c2b6ba97da3) to 230 checks in
11 CLI processes and 49 separate C++ checks across 33 cases.
Modeled readback covered both a 24/36-byte pair and a mixed 6/4-byte pair.
The rejected B descriptor differed by one source byte: its tile accesses
would fit, but its full physical shape did not. This is optional modeled
execution, not a physical GPU or bandwidth result.

## Author one to five plain affine axes

```sh
./sw/runtime/dxa-le128 pack-affine --source 0x23d --element-bits 8 --fill 0xe3 \
  --axis 3:2:1:-1 --axis 2:2:4 --axis 2:2:8 --axis 2:2:16 --axis 2:2:32 > A.le128
```

Each `--axis` is `shape:extent:stride[:origin]`. Repeat it in axis order;
axis 0 advances first in the decoded tile. Every stride is a byte count and
must be explicit. Origin defaults to zero, and an explicit zero stride
repeats a source address only for in-bounds coordinates. The result limit
is 1–36 bytes across the active extents. The stock path still bounds the
complete declared physical shape, even when only part of it is selected.
The existing plain rank-one, plain rank-two, and raw compression commands
remain available; compression stays rank one.

```sh
make wave16-dxa-le128-affine-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P178 evidence](evidence/b2-wave-16/w16-dxa-le128-affine-tool.json) binds [`720c96e`](https://github.com/baabi-boo/AI-GPU/commit/720c96e06000c85b0b96211ad3e3d135ea01f7d3) to 258 checks
across 11 CLI processes (eight host-tool and three simulator
processes) and 67 separate C++ checks across 46 cases. Modeled CTA readback
matched the expected bytes for ranks three through five; a
separate rank-one case checked byte equality to the existing plain authoring
command. The modeled stock ingress, not the authoring tool, denied a full
shape whose exclusive end exceeded the window by one byte.

## Author an image-to-column tile

```sh
./sw/runtime/dxa-le128 pack-im2col --source 0x218 --element-bits 8 \
  --axis 2:2:1 --axis 4:2:3:1 --axis 5:2:13 \
  --axis 2:2:71:-1 --axis 0:2:0 \
  --batch 1 --step 2:3 --dilation 1:2 --pad 2:1 --fill 0xe7 > A.le128
```

Supply five `--axis` entries. The extents and origins describe tile axes
`C, OX, OY, KX, KY`; the first four shapes and byte strides describe physical
storage `C, W, H, N`. The fifth physical shape and stride must be zero.
Batch selects physical `N`; step, dilation, and padding are X:Y pairs.
Out-of-image points take the low element bytes of the fill value. This
bounded profile is uncompressed and does not use swizzle; the output
remains limited to 36 bytes. The authoring tool does not check the source
image or window; actual stock ingress checks the full declared shape.

```sh
make wave16-dxa-le128-im2col-roundtrip-test W16_VERILATOR=/path/to/verilator/bin/verilator
```

The [P179 evidence](evidence/b2-wave-16/w16-dxa-le128-im2col-tool.json) binds [`c8d6028`](https://github.com/baabi-boo/AI-GPU/commit/c8d602832bf58e98b444ad7aa2d3aabd42aa7471) to 295 checks in
10 CLI processes and 53 separate C++ checks across 36
cases. Changing only A's declared batch changed A's modeled CTA readback
without changing either input image or B's readback. A one-byte full-shape
overflow was rejected by stock ingress; the standalone profile rejected
a nonzero dummy shape before starting the model.

## Choose the opt-in wide result limit

All `pack` verbs accept `--result-limit 96` for the [optional wide
simulator](guarded-simulator.md#use-the-opt-in-wide-profile).
Omitting the option, or choosing `--result-limit 36`, retains the
36-byte authoring limit. This choice does not appear in the canonical
record, authorize a source span, or select the wide simulator build.

## Build the separate payload images

The descriptor tool emits one 128-byte metadata record, not a payload.
Use [the payload image builder](guarded-simulator.md#assemble-payload-images)
to place plain or already-compressed bytes at the descriptor's absolute
source address in the selected slot. The builder does not compress input
or validate the descriptor's source length or encoding.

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

The P172 plain tool's configured source is [`3ed36e2`](https://github.com/baabi-boo/AI-GPU/commit/3ed36e245d381665a488cedd1632d1525688503f). See the [P172 evidence](evidence/b2-wave-16/w16-dxa-le128-tool.json).
The proof covers Linux host authoring and the modeled simulator. It is
not a physical GPU, performance, DMA, or Windows qualification claim.
