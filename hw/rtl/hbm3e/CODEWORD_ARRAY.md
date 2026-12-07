# Opt-in two-channel HBM codeword array

`VX_hbm3e_codeword_array` routes one host stream to two independent
instances of the [single-channel codeword path](CODEWORD_CHANNEL.md).
It adds no memory cells, scheduling policy, codec algorithm, media-completion
engine, or payload queue. Both children use the same static `ECC_FORMAT`:
0 (default SECDED) or 1 (explicit RS symbol format). The backing stores
must be independently provisioned in that one format. The matching
576-bit widths do not imply on-media compatibility. There is no runtime
selection, detection, or conversion of stored contents.

## Host and modeled media contract

- This is the **25-bit native beat** layout: `{row[14:0], bank[2:0],
  col[5:0], channel}`. Even addresses map to channel 0, odd to channel 1;
  each child receives exactly bits 24 through 1. Data beats are 512 bits,
  with no byte strobes or sub-beat accesses. This does not wire into the
  native controller or its existing default paths.
- The selected ready child accepts one request on `req_valid && req_ready`.
  Each child can own at most one request. The two host tags must be distinct
  while live; a duplicate is backpressured even when the other child is
  empty. Ownership ends **only** at `rsp_valid && rsp_ready` at this top,
  not at CAS, acknowledgment, or arbitration selection. A duplicate can
  be accepted after that handshake, not on the same edge.
- Responses may reorder across children. If both are ready when selection
  is free, choose the channel after the last successful host transfer;
  channel 0 is first after reset. Falling back to the only ready child
  does not wait for the preferred child. Once any response is exposed
  and stalled, its selection and full tuple are held until the host
  accepts it. The other child can finish and hold its own response
  independently. A peer already pending at retirement is offered next.
  No unbounded progress is promised with an indefinitely stalled host
  or PHY. Tags, data, direction, correction flags, and errors all come
  from the selected child.
- Commands and completions are **each lane's** interface. The parent
  grants no cross-channel ordering, coherence, migration, AXI behavior,
  or scrub. One lane's command or completion stall need not stop its peer.
  WRITE acknowledgment is owned by the backing sink, not inferred from
  command issue. The PHY tokens here are **8 bits per lane** and can be
  identical across lanes; return the token and direction only on the
  originating port. The explicit `phy_cpl_write` and these token semantics
  differ from the legacy native controller's PHY interface. This is not a
  drop-in PHY or default controller replacement.
- Coordinated reset clears both reservations and the response selector.
  Flush both modeled media return streams as with the single-channel
  contract. The media contents and static format are not reset, and reset
  does not roll back an already committed write. Per-lane transport
  diagnostics, refresh, token-wrap assumptions, and ECC status semantics
  retain the children's documented bounds.

## Verification

```sh
python3 -B hw/dv/hbm_de/run_hbm3e_codeword_array.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

Each pinned Verilator run instantiates two actual channel/scheduler/codec
paths and only its selected codec type. The sink keeps two separately
provisioned maps. It validates issued encoded bytes against independent
literals, stores those **actual** bytes on successful matching write
acknowledgments, and returns bytes read from the corresponding map. The
asserted scoreboard checks isolated interleaved stores and readbacks,
overlapping operations and same-token returns on different media ports,
peer retirement while an offered CAS is physically stalled, both
round-robin preferences, a late preferred result behind a held response,
cross-channel duplicate tags, distinct error/correction status, and
coordinated reset with two live transactions. Generic synthesis and live
RTL mutations are checks of this opt-in model boundary only. They do not
qualify a physical HBM device, PHY, system binding, timing, or throughput.
