# DXA/TMA v2 endpoint

This is an opt-in, one-command-at-a-time RTL endpoint. `VX_dxa_v2_engine`
presents byte-addressed memory and an external codec bus. `VX_dxa_v2_top`
adds a private `VX_de_top` codec. `VX_dxa_v2_hbm` also adapts native HBM
beats and formats CTA-local bank-row stores. All ready/valid transfers are on
the rising edge of the same clock. Producers hold valid and payload through
backpressure; responders produce one response for each accepted request.

## Descriptor and barrier

- `cmd_tag` identifies the launch; `cmd_cta_mask` selects cluster-local
  **endpoint IDs**, not warp numbers. It must be nonzero. The endpoint
  accepts one descriptor until its terminal response has transferred.
- A normal transfer walks rank 1–5 with dimension 0 fastest. For each
  element, the source byte address is `source_base + sum((origin[d] +
  index[d]) * strides[d])`. Each active axis has a nonzero shape and
  extent. Origin is signed and one bit wider than the shape. Axes outside
  rank are ignored. Strides are unsigned byte strides and may be zero.
  Any out-of-bounds coordinate supplies the low element bytes of
  `cmd_oob_fill` without a read. If all coordinates are in bounds but
  the element exceeds the global address width, the transfer fails
  without issuing that read.
- `cmd_elem_log2` encodes 1, 2, 4 or 8 bytes. Command destination addresses
  are CTA-relative and naturally aligned. Destination elements pack
  densely in traversal order before swizzle. The same element goes to
  every selected CTA, in increasing endpoint-ID order, without rereading
  the source for every CTA.
- Im2col requires rank 5. Logical tile axes are channel, output X,
  output Y, kernel X, kernel Y. Source axes are channel, input X,
  input Y, batch. Input X is `out_x * step_x + kernel_x * dilation_x -
  pad_x`, and Y is analogous. Step and dilation are positive. Batch is
  fixed by the descriptor. Signed origins adjust the logical positions
  before conversion; negative mapped coordinates select out-of-bounds
  fill.
- Swizzle 0 is linear. Modes 1–3 use 32, 64 or 128-byte rows made of
  16-byte atoms. Within a row, the atom index is XORed with the low
  bits of the row number; byte position within an atom is unchanged.
  The base must align to the row and the allocation must cover a
  rounded-up final row. Unwritten bytes in that row are untouched.
- `cmd_expected_bytes` must equal the extent product times element
  size **per selected CTA**. The product and padded destination span
  are checked before `expect_valid` offers a barrier arm. The tagged
  `expect_*` handshake precedes any read or store. Invalid descriptors
  never arm. Each successful receiver commit, and only a commit,
  increases that receiver's `done_bytes` count. On success all selected
  counts equal the armed value, and unselected counts are zero.
  The terminal notice reports tag, mask, counts and status; it is not
  a warp arrival instruction. A controller binding this interface must
  handle successful and failed terminal notifications, not just success.

## Memory and codec edges

The generic GMEM port issues byte addresses with `gmem_req_size` equal to
log2(bytes). A normal tensor access may be unaligned. Response byte 0 is bits
7:0 and contains the byte at the exact requested address, even when unaligned.
`VX_dxa_v2_hbm_read` uses one full native read when possible or two consecutive
full reads across a beat boundary, and stitches the bytes low-first. Upper
unused result bytes are zero. It validates the full span against both address
widths before truncating. Native HBM defaults to 512-bit beats, 25-bit beat
addresses and reserved read tag `0xd0`; bind the native write bit and write data
to zero. A shared arbiter must reserve the tag and return only the bridge's
own responses. No write or write strobe is carried on this HBM port.
Corrected HBM data is used and reported via `hbm_corrected_pulse` once per
successful DXA read; an uncorrectable or transport error in either beat
fails the whole element without a destination store.

The generic LMEM port writes the low requested bytes of a 64-bit word to
the selected CTA byte address. `VX_dxa_v2_lmem_store` packs this as a
power-of-two bank-row write: row is byte address divided by row size, strb
bit 0 and data bits 7:0 refer to row byte 0, and bytes outside strb are
zero. At most one row is outstanding. **Accepting the row at an ingress
queue is not completion.** Return `cta_commit_valid` with target ID and
error only when the destination accepted the store into its banks, or
after a terminal error; hold it until `cta_commit_ready`. The adapter checks
the ID. A direct `VX_lmem_unit` port can produce a commit token from its actual
DMA write handshake, which drives bank writes in that cycle. If buffered
by a switch or fabric, create the token at the bank endpoint and route it
back; do not use intermediate ready.

When `cmd_decompress` is set, the source is a contiguous raw frame and the
destination is the dense extent-defined tile, optionally swizzled and
multicast. Source shape/origin/strides are ignored; im2col is not legal.
`cmd_input_bytes` is the exact nonzero compressed length; `cmd_codec` is
forwarded to the codec. The feeder reads aligned 1/2/4/8-byte parts
without passing the declared frame end, streams each part low-byte first,
and groups decompressed bytes into elements in that order. Success requires
the correct final-byte marker, exact input and output lengths, successful
codec result and every destination commit. `de_reset` is for a dedicated codec:
it resets that codec on abort while outstanding source memory transactions
drain. Do not connect it to a codec serving unrelated work.

`done_status`: 0 success, 1 bad descriptor, 2 normal source address overflow,
3 source memory error, 4 destination error, 5 codec error, 6 codec length/end
mismatch. `done_codec_status` retains an observed codec status. On any error
already-committed bytes are **not rolled back**: a failed transfer may report
partial counts. Consumers must not use the output as a completed tile unless
the terminal status is 0. The block provides no memory isolation or undo log.

## Scope and verification

The existing register/ISA-driven `VX_dxa_core` and legacy warp-local SMEM
replay remain unchanged. This endpoint has no direct dependency on them
and is not selected by existing kernels or descriptors. Full product
integration needs a descriptor/command producer, coherent native HBM
arbitration, actual CTA-to-LMEM routing and barrier/event delivery. Neither
the codec binding nor a native RTL test with modeled PHY/CTA endpoints
establishes physical HBM operation, inter-die coherence or silicon
performance.

`tb_dxa_v2.cpp` exercises the DXA and codec. `tb_dxa_v2_hbm_top.sv` /
`tb_dxa_v2_hbm.cpp` instantiate the actual native HBM scheduler/controller,
SECDED and DXA together with modeled physical memory and CTA bank
endpoints. The native PHY model supplies an independently coded ECC
payload; it is not a JEDEC PHY. The integrated oracle verifies raw LZ4,
Snappy and DEFLATE. The Snappy frame spans two HBM channels; output crosses
CTA bank rows and exercises an overlapping copy. It checks the exact bytes
at each selected endpoint and that all other addresses remain untouched.

Run the exact standalone and native RTL scoreboards from the source root:

```sh
python3 hw/dv/hbm_de/run_dxa_v2.py --out-dir ../dxa-run \
  --verilator /path/to/verilator --yosys /path/to/slang-enabled/yosys
```

The runner requires pinned Verilator 5.050, an empty out-of-tree
directory, and the reviewed legacy source baseline in Git. It checks
exact single result records, hashes all source inputs before and after
test execution, guards the unchanged legacy RTL and host ABI, maps
the standalone engine to generic gates, and runs an integrated
structural synthesis check while preserving the codec history memory.
A private RTL mutation flips the held HBM response byte and must trip
the actual stability assertion; the unmodified baseline must retire
the response after six stalled clocks.

The opt-in [owned completion receiver](COMPLETION_RECEIVER.md) verifies exact
committed-byte counts before issuing a held success or failure record. It
is not wired into the stock barrier or default engine path.

The opt-in [local CTA completion dispatcher](CTA_COMPLETION_DISPATCH.md)
delivers typed status to each armed CTA independently, then holds an aggregate
result. It is not a stock transaction-barrier binding.
