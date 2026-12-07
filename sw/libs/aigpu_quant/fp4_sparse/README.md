# AF4S v1 weight producer and reference decoder

The C++17 API in `af4s.hpp` and the `af4s` CLI pack already-quantized
MXFP4 weight blocks into the project's **AF4S v1** frame. They can also
unpack a frame back to its original planes. This is not a quantizer,
floating-point converter, GGUF container, or NVIDIA Bitcomp implementation.
Numeric values and scale semantics are not interpreted by the tool.

The full wire definition is in the
[AF4S v1 format specification](../../../../hw/rtl/de/FP4_SPARSE_V1.md).

## Input and output planes

For **N** blocks, each with 32 four-bit weight codes:

- The weight file has exactly **16 × N bytes**. Block `i` begins at byte
  `16*i`. Within each byte `j`, its low nibble is logical weight `2*j`
  and its high nibble is weight `2*j+1`.
- The scale file has exactly **N bytes**. Byte `i` is the opaque scale
  for block `i`; there is no block padding or address alignment in a file.
- There are **1–1024 blocks per frame**. Tile larger tensors into separate
  frames. No padding or conversion between weight-element formats is done.
  In particular, code `0x8` is preserved rather than elided as positive zero.

The producer chooses raw, sparse bitmap, or positive-zero mode for each
block. Packed output may be **larger** than its 17-byte-per-block raw
planes: the CLI reports that outcome, and the API exposes
`EncodedFrame::smaller_than_plain()`. Keep the plain transfer path
when the whole AF4S frame does not save space. This choice is the caller's,
not a silent format substitution.

## Standalone usage

From this directory, using a C++17 compiler:

```sh
build=$(mktemp -d)
c++ -std=c++17 -O2 -Wall -Wextra -pedantic af4s.cpp af4s_tool.cpp -o "$build/af4s"

# Ordinary binary files containing the planes described above.
"$build/af4s" pack weights.bin scales.bin "$build/weights.af4s"
"$build/af4s" unpack "$build/weights.af4s" "$build/check.weights" "$build/check.scales"
cmp weights.bin "$build/check.weights"
cmp scales.bin "$build/check.scales"
```

The tool never replaces an existing file. Unpack validates the entire input
and rejects equivalent output paths (such as `out` and `./out`) before
opening either destination. Separate file outputs aren't an atomic pair if an
I/O failure occurs during publication. Choose fresh, distinct destinations.

To use the library directly, compile `af4s.cpp` into your target and
include `af4s.hpp`. The API takes and returns owning byte vectors without
an external codec dependency:

```cpp
#include "af4s.hpp"

using namespace aigpu::quant::af4s;
Planes one{Bytes(16, 0), Bytes{0xff}};
one.weights[0]  = 0x03;  // logical weight 0 = 3
one.weights[6]  = 0x80;  // logical weight 13 = 8 (negative-zero code)
one.weights[15] = 0xf0;  // logical weight 31 = f
EncodedFrame packed = encode(one);
Planes restored = decode(packed.bytes);
```

The exact frame for the example is
`41 46 34 53 01 00 01 00 01 ff 01 20 00 80 83 0f`.
The API rejects inconsistent input planes with `std::invalid_argument`
and malformed frames with `FormatError`. There is no checksum.

## Verification, including the decoder RTL

```sh
python3 tests/test_af4s_roundtrip.py --out-dir "$(mktemp -d)" --verilator /path/to/verilator
```

Without `--verilator`, this runs the C++ API and CLI tests only and records
that hardware comparison did not run. With pinned Verilator 5.050, it also
feeds the **actual CLI-produced frames** to the already-qualified
`VX_de_fp4_sparse` testbench. That test independently checks output weight
bytes, scales, block order, last flags and backpressure. It includes the
literal signed-zero example, mixed modes, and a 1024-block boundary frame.

This is a standalone host utility and leaf-decoder round-trip, not a wired
HBM/DXA/TCU load path. No existing codec selector is enabled by these files.
