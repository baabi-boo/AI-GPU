# Tagged HBM codeword port

`VX_hbm3e_codeword_port` is an opt-in, one-transaction codec front end. It does not change the existing HBM native controller, guarded top, AXI, or any default system binding.

| Static `ECC_FORMAT` and `storage_format` | `DATA_BITS` | On-media layout |
| --- | --- | --- |
| 0, default: `SECDED_72_64_V1` | Positive multiples of 64 | Each consecutive 64-bit lane is one extended Hamming (72,64) code in the corresponding 72-bit lane, including its final whole-lane parity bit. |
| 1, explicit: `SYMBOL_RS_36_32X2_V1` | 512 only | Bytes 0–63 are the data in order, followed by four alternating even/odd parity pairs; two shortened RS(36,32) interleaves. |

These formats are **not interchangeable** even though both use 576 bits when `DATA_BITS=512`. The format is a constant output, not a bit in storage or a per-request choice. A memory owner must independently verify region provisioning and format before opening its data. The port neither detects the format from contents nor reinterprets/transcodes the other format. Unsupported parameter combinations take no requests, report reserved constant format 3, and fail simulation setup. There is no fallback, warm format switch, or migration in this unit.

On `req_valid && req_ready`, `req_decode=0` encodes `req_data` while ignoring `req_code`; `req_decode=1` always attempts correcting decode of `req_code`, ignoring `req_data`. A terminal `rsp_valid && rsp_ready` echoes the exact accepted direction and tag. Successful encode returns the original raw data and the new code with clear status. A clean or corrected decode returns the reconstructed data and exact corresponding codeword; `rsp_corrected` identifies a correction. If any lane rejects the decode, `rsp_error=1`, both payloads are zero, and correction is not reported. The source and sink hold their tuples while stalled. No new request is accepted until the preceding response has transferred. Coordinated reset cancels an unretired codec job; it is not a memory rollback.

The error envelope is exactly the selected leaf's. SECDED corrects one bit and detects two in an affected lane. Symbol correcting mode repairs one erroneous symbol per interleave and rejects two or three in either when neither exceeds three. There is no claim for syndromes outside those envelopes. This port has no device-lane mapping, transport error source, completion tokens, storage controller, implicit scrub, or physical write acknowledgment; the corrected code is a candidate value, not a write. It supplies neither a physical Chipkill nor a controller integration qualification.

## Verification

```sh
python3 hw/dv/hbm_de/run_hbm3e_codeword_port.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

The strict asserted test elaborates each valid configuration using only its selected codec leaf, including 128-bit SECDED. It checks independent literal media codewords, preloaded and subsequently stored-byte reads, single-position repairs, whole-beat rejection, reset, and tag/payload stability with a waiting subsequent request. Generic Yosys mapping is for this wrapper and codec only. SAT checks that invalid configurations still cannot accept requests with assertions disabled. The optional mutation must reject retagging a live response from a request that was valid but not ready.
