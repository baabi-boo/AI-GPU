# Opt-in HBM codeword channel

`VX_hbm3e_codeword_channel` connects the published scheduler and tagged
codeword port to one modeled pseudo-channel. It has no dependency on the
multichannel native controller, and it is not a replacement for, or enabled
in, any existing GPU, AXI, guarded, or DMA configuration. The channel stores
no media locally. The external command sink owns the encoded backing memory
and reports the real terminal transfer acknowledgments.

## Contract

- One full 512-bit host beat can be outstanding. A request handshakes on
  `req_valid && req_ready`. The beat address is `{row[14:0], bank[2:0],
  col[5:0]}`, not a byte address. Writes supply all 64 bytes; reads
  ignore the request data. There are no partial writes or implicit rewrites.
  The same 8-bit host tag and direction return, even if ingress changes.
  The host must hold all request fields until acceptance. The channel holds
  its response fields until `rsp_valid && rsp_ready`; only then may
  another request be accepted.
- Format 0 is the default SECDED media contract. Format 1 is the explicit
  symbol-interleaved RS media contract. The exact incompatible 576-bit
  layouts are specified in [Tagged HBM codeword port](CODEWORD_PORT.md).
  The constant `storage_format` is not a bit in each beat. Provision one
  known format for the entire modeled channel before admission. This block
  neither guesses from the bits nor reformats storage. The host cannot
  select a mode dynamically. Formats other than 0 and 1 cannot take a
  transaction and are rejected by the codec during simulation setup.
- The scheduler owns ACT (0), PRE (1), RD (2), WR (3), and per-bank REF (4).
  A command is issued **only** on `phy_cmd_valid && phy_cmd_ready`;
  all valid command fields are stable while blocked. Maintenance needs no
  completion and carries neither a data token nor write bytes. WRITE uses
  the finished encoded 72 bytes as `phy_cmd_wcode`. A READ returns encoded
  bytes as `phy_cpl_rcode`; those bytes, not a forwarded host copy, enter
  the decoder. All scheduling timings are the existing scheduler defaults.
- The sink returns exactly one `phy_cpl_valid && phy_cpl_ready` per
  accepted RD or WR. Echo direction and the command's independent 8-bit
  token. A first return may coincide with a handshaken CAS, but not with a
  stalled, unaccepted offer. WR success requires this acknowledgment, not
  codec success or command issue. A write response has zero data and
  `rsp_corrected=0`. Clean or successfully repaired reads return all
  64 bytes, with the repair flag only for the latter. Transport or
  uncorrectable-read errors return zero data and clear the repair flag.
  This wrapper inherits the codec's documented correction/detection
  envelope. A corrected read does not write back.
- An unmatched, wrong-direction, early or duplicate acknowledgment sets
  sticky `phy_protocol_fault`. It cannot complete the current transfer
  or release its reservation. Outstanding, already scheduled traffic
  waits for and drains the trusted completion, even after that diagnostic.
  An operation not yet terminal when a known channel fault is sampled
  fails; newly accepted work on a faulted channel gets a local error
  without CAS. Scheduler `refresh_overdue` is also a sticky
  data-integrity fault. A result already made valid is never retroactively
  modified by either fault. There is no invented timeout acknowledgment
  if genuine media completion never arrives.
- Tokens wrap after 256 accepted host requests. The sink must never deliver
  a stale return when the same token can be live again. Reset must be
  coordinated across the upstream and media endpoint: cancel offers and
  flush old returns. It does not erase or roll back backing writes, even
  those that committed before a poisoned or canceled host response.
  Outstanding canceled payloads in the test are intentionally discarded
  by the model, not inferred to have been rolled back by RTL.

## Verification

```sh
python3 -B hw/dv/hbm_de/run_hbm3e_codeword_channel.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

The two asserted simulations each elaborate with **only** their selected
codec leaf. They independently preload literal media bytes, verify all
bytes of issued writes against fixed golden encodings, commit **actual**
command payloads in the modeled store only at a genuine write
acknowledgment, and return bytes read from that store. Coverage includes
normal committed readback, delayed and same-edge acknowledgments, clean
and repaired reads, uncorrectable and transport errors, no read-triggered
rewrite, held commands and responses, reset, contradictory returns, and
actual scheduler refresh service and overdue behavior. The optional live
mutants must fail the scoreboard when a write retires at command issue or
a stalled CAS accepts a premature echo. Generic gate synthesis is for
this serialized prototype only. The evidence supplies no physical
DRAM/PHY, device mapping, physical fault-tolerance, system timing,
throughput, or multichannel-default qualification.
