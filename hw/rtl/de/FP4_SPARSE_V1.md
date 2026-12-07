# AF4S v1: project-native MXFP4 weight blocks

AF4S is a small **AI-GPU-specific lossless storage encoding** for already
quantized blocks. This is not NVIDIA Bitcomp, GGUF, or an interchange
container specified by OCP. NVIDIA describes [Bitcomp as proprietary](https://docs.nvidia.com/cuda/nvcomp/index.html).
The numeric fields AF4S preserves are drawn from
[OCP MicroXcaling MXFP4](https://www.opencompute.org/documents/ocp-microxcaling-mx-specification-v1-1-0/):
32 E2M1 four-bit weights and one UE8M0 scale per block. The decoder does not
interpret the scale or quantize, reorder, normalize, or dequantize the weights.
All 16 nibble patterns and all 256 scale byte patterns are preserved,
including the signed-zero nibble `0x8` and scale `0xff`. Preserving a
pattern does not declare it a usable finite scale.

## Wire grammar

All units below are eight-bit octets. A frame is one header followed by
exactly the declared number of block records, with no terminator or padding
between records.

| Offset | Meaning |
| --- | --- |
| 0–3 | ASCII `AF4S`, bytes `41 46 34 53` |
| 4 | Version `01` |
| 5 | Reserved flags, must be `00` |
| 6–7 | Number of blocks, little-endian unsigned 16-bit; nonzero and at most `MAX_BLOCKS` (default 1024) |

A block header is a mode byte and the exact scale byte. The mode determines
what follows:

| Mode | Record payload after mode and scale | Total bytes per record |
| --- | --- | --- |
| `00` (raw) | Sixteen packed weight bytes. Logical weight `2*i` is the low nibble of byte `i`; weight `2*i+1` is its high nibble. | 18 |
| `01` (sparse) | Little-endian 32-bit presence bitmap; bit `i` corresponds to weight `i`. Then values for set bits in ascending index order, packed low nibble first. A set-bit value must not be `0`; unset slots decode to `0x0`. An odd value count must use a zero high nibble in the last byte. The set-bit count is 1–22. | `6 + ceil(popcount/2)` |
| `02` (zero) | Nothing. All 32 nibbles decode to `0x0`, and the scale is still preserved. | 2 |

All other modes, reserved flag settings, or versions are malformed. Mode 1
does **not** elide numerical negative zero. Mode 0 may preserve any block;
a software encoder can choose zero for all-positive-zero, sparse for 1–22
nonzero bit patterns and raw otherwise. The 22-value cutoff guarantees a
strictly smaller sparse record than the raw record. AF4S adds a frame header
and a per-block mode; a dense frame can be larger than the existing
17-byte-per-block payload, so software should retain the uncompressed route
when the entire AF4S frame does not reduce byte count.

Example sparse frame (one block, scale `ff`, logical positions 0=`3`,
13=`8`, 31=`f`, every other slot `0`):

```text
41 46 34 53 01 00 01 00   01 ff 01 20 00 80 83 0f
```

AF4S v1 contains no checksum, authentication, external dictionary or
implicit padding. It rejects malformed syntax and inconsistent lengths,
not every possible corruption of otherwise legal wire values.

## RTL transaction contract

`VX_de_fp4_sparse` is an independent leaf. It **does not** modify
`VX_de_top`, the previous DE descriptor, or its unsupported selector 3.

1. `req_valid && req_ready` accepts the exact frame byte count and expected
   number of output blocks. Acceptable descriptor byte range is
   `8 + 2*N .. 8 + 18*N` for an allowed nonzero `N`; a bad descriptor
   completes without reading payload. Only one descriptor is in flight.
2. Feed bytes with `in_valid/in_ready`. A descriptor with a bounded,
   malformed body drains precisely its promised input bytes before reporting
   failure. The source must explicitly reset the job after upstream failure
   if those remaining bytes cannot be supplied.
3. Receive ordered `{block_index, block_scale, block_weights, block_last}`
   with `block_valid/block_ready`. Nibble `i` is bits `4*i+3:4*i` of
   the 128-bit weight payload. Output and response are held under backpressure.
   No failed record is emitted. Earlier blocks may have been emitted before
   a later failure and must be treated as provisional until final success.
4. Return `rsp_error` via `rsp_valid/rsp_ready`: 0 exact success, 1
   malformed/truncated body, 2 header count mismatch or trailing payload,
   3 bad descriptor (not consumed). Reset abandons any pending transaction.

The first planned integration is a separate versioned native weight-load
command. It explicitly selects AF4S, reads compressed bytes through the
shared HBM path, and routes decoded 128-bit weights and the exact scale
byte to separate TCU data/scale staging. Publish the two planes only after
the successful AF4S response and completed destination writes. The
current DXA raw-codec byte destination, 5D layout/swizzle and published DE
selector are unchanged. No claims about TCU numeric qualification, actual
compression on model weights, PHY performance or physical HBM are made
from this isolated leaf.

## Verification

```sh
python3 hw/dv/hbm_de/run_de_fp4_sparse.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

A separate Python encoder and scalar golden decoder generate the corpus.
The C++ scoreboard checks every emitted nibble, scale, index and last flag
under backpressure, plus descriptor rejection, truncated/malformed data,
reset abandonment, exact input accounting and output/response holds.
