# AF4S to MXFP4 staging planes

`VX_de_fp4_plane_store` is a separate, opt-in weight-load endpoint. It instantiates the unchanged [`VX_de_fp4_sparse` AF4S decoder](FP4_SPARSE_V1.md) and translates each decoded block to two destination writes. This interface does not modify a raw DE selector or wire a TCU, HBM interface, or SoC consumer.

## Destination layout

For `N` AF4S blocks, reserve two private byte ranges in one destination aperture:

| Plane | Start | Byte count | Block `i` |
| --- | --- | --- | --- |
| Packed weights | `req_weight_base` (16-byte aligned) | `16*N` | write 16 bytes at `req_weight_base + 16*i` |
| Scale bytes | `req_scale_base` (any byte alignment) | `N` | write one byte at `req_scale_base + i` |

The exclusive endpoints may touch, but the ranges must not overlap or exceed the `ADDR_BITS`-wide byte aperture. The caller is responsible for allocating and protecting the two ranges. Within a weight write, byte `j` is `weight_wr_data[8*j+:8]` and contains logical weight `2*j` in its low nibble, weight `2*j+1` in its high nibble. No padding, repacking, numeric interpretation, sign-bit change, or scale filtering occurs. In particular, nibble `0x8` and scale `0xff` remain exact bit patterns; preserving them does not interpret either as a numeric result.

## Command and completion

1. Send the compressed byte count, block count, and bases on `req_valid && req_ready`. The same accepted command starts the decoder only if the destination ranges are valid. Send compressed bytes in order on `in_valid && in_ready`. The default block-count limit is the decoder's 1,024.
2. Two ready/valid write ports independently offer the current block, each with its own byte address, block index, last marker, and data. Either can accept and acknowledge this block while the other is stalled. There is one buffered block, so later block writes wait until both current writes settle. An offer is held stable until accepted.
3. A write port's `*_cpl_valid && *_cpl_ready` indicates that an already accepted, or same-cycle accepting, write has reached a terminal destination result. The handshake for a write request is **not** evidence that the write has committed. Each sink owes one honest ordered completion per accepted request and must not send unsolicited or stale completions. Both sinks and this endpoint must share cancellation/reset and flush old completions before reuse; there are no completion tags.
4. A successful `rsp_valid && rsp_ready` with `rsp_error == 0` authorizes the caller to publish the staged planes. It is sent only after exact decoder success and all writes have completed successfully. The response gives the exact `rsp_blocks`, `rsp_weight_bytes`, and `rsp_scale_bytes`. Until then, the caller must keep the data private. A failure may leave physical writes in private staging, so discard or reclaim the whole pair; this module does not roll back destination memory or itself publish to a consumer.

| `rsp_error` | Meaning |
| --- | --- |
| 0 | Complete frame and both complete planes |
| 1–3 | Original AF4S decoder status: malformed body, size/count mismatch, or rejected compressed descriptor |
| 4 | Destination range rejected before any bytes are taken (takes priority on command admission) |
| 5 | One or both destination writes failed, with otherwise successful AF4S decode |
| 6 | Defensive decoded/stored block-count mismatch after an otherwise successful command |

Failure responses carry zero lengths. Once any destination write has failed, settle the current pair without revoking an offered write, discard later decoded blocks, and drain the decoder to its terminal status. A late compressed-frame error takes precedence over a destination write error. If an upstream source cannot supply the remaining promised bytes, use a coordinated reset instead of waiting for a response. Reset abandons the entire command without publication.

## Verification

Run from the checkout with pinned Verilator 5.050 and the project's Yosys:

```sh
python3 hw/dv/hbm_de/run_de_fp4_plane_store.py \
  --out-dir "$(mktemp -d)" --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

The C++ destination model independently verifies and commits both ordered planes against the frozen literal/random AF4S corpus. Directed cases exercise either plane completing first while its sibling stalls, delayed final acknowledgment, same-cycle write/completion, input drain without publication on malformed input, destination errors, disjoint/overflowing endpoints, and reset cancellation. The optional live negative controls must reject a premature result and a modified scale bit. This is asserted RTL simulation and generic synthesis, not numeric TCU or physical memory qualification.
