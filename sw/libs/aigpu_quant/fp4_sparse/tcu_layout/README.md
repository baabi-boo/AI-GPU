# AF4S B planes to stock MXFP4 metadata

This opt-in C++17 host helper builds the **B** scale buffer for the stock
`sgemm_tcu_wg_mx` MXFP4 → FP32 path under `aigpu-b2-tile`: eight threads,
`WGMMA_NRC=8`, an eight-column B tile, and 32 logical K elements per tile.
It is not a general TCU layout selector, quantizer, A-plane packer, or a
change to AF4S, the stock loader, or the kernel ABI.

## Buffer contract

The caller supplies `BShape{N, K_logical}` with positive multiples of
eight columns and 32 K elements, respectively. There must be at most
1,024 AF4S blocks, exactly `N*(K_logical/32)` scales, and exactly 16 weight
bytes for every block. AF4S carries no shape or matrix orientation, so the
producer and consumer must agree on this order:

- Block `n*(K_logical/32)+kb` covers column `n`, K elements `32*kb..32*kb+31`.
- The weight plane already is the stock column-major `B_addr` byte buffer.
  Its low nibble is the earlier K weight; the helper does not copy, unpack,
  or modify it. The kernel argument `K` is **packed bytes** (`K_logical/2`),
  unlike the helper's `logical_k` field.
- The raw AF4S scale plane is **not** `MX_B_addr`. The helper emits B scale
  tiles in increasing column tile, then increasing K tile order. Each tile
  has eight 32-bit words. Its first eight scale bytes fill words 0 and 1,
  lowest byte first, in increasing local column order. Words 2–7 are zero.
  Each scale byte, including `0xff`, is stored without interpretation.

These correspond to the [stock host packer](../../../../../tests/regression/sgemm_tcu_wg_mx/main.cpp)
and the [kernel's B/load strides](../../../../../tests/regression/sgemm_tcu_wg_mx/kernel.cpp).
For M16/N16/K64 there are 512 B bytes, 32 raw scale bytes, and four 32-byte
metadata tiles (128 total bytes). M does not change the B buffer.

## Use

Compile `mxfp4_b_layout.cpp` with your host caller; link the separate
`../af4s.cpp` only if the caller also needs AF4S encode/decode.

```cpp
#include "mxfp4_b_layout.hpp"

using namespace aigpu::quant::af4s;
const auto planes = decode(frame);  // Valid AF4S v1 file bytes.
const auto words = tcu_layout::pack_mxfp4_b_metadata(planes, {16, 64});
const auto mx_b_bytes = tcu_layout::metadata_to_le_bytes(words);
```

Use the unchanged `planes.weights` for B. The numeric `words` match the
stock packer's `uint32_t` entries; use `mx_b_bytes` for a portable
little-endian upload into the existing aligned metadata buffer. Buffer
allocation, transfer completion and visibility remain the caller's
responsibility; this helper neither launches a kernel nor publishes data.

## CPU-only verification

```sh
python3 test_mxfp4_b_layout.py --out-dir "$(mktemp -d)"
```

Requires a host C++17 compiler with GNU-compatible section garbage
collection and the project's ordinary out-of-tree configure prerequisites.
The test builds the actual stock host source in the configured profile,
retains its B scale packer, and drops the stock runtime entry point; no
device library is linked. It checks all 128 bytes of an independent
M16/N16/K64 fixture, actual AF4S plane decode and stock nibble ordering,
and compares all 645 divisible single-frame shapes against the stock
packer. It also checks shape and plane-length rejection. This is host
layout evidence only, not a TCU, simulator, DMA, or hardware run.
