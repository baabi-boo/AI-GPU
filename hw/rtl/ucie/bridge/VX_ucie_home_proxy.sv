// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_home_proxy #(
    parameter int MESH_X      = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_X,
    parameter int MESH_Y      = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES  = VX_p2_coh_bridge_pkg::P2_DEFAULT_SLICES,
    parameter int TX_Q_DEPTH  = 8,
    parameter int TRK_ENTRIES = 16
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              dual_die_en,
    input  logic                              local_die_id,
    input  logic                              ucie_link_up,
    // Outbound local -> remote die coherence channels
    input  VX_l2_moesi_pkg::l2_coh_req_t      tx_req_in,
    output logic                              tx_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t      tx_snp_in,
    output logic                              tx_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t      tx_rsp_in,
    output logic                              tx_rsp_ready,
    // Inbound remote die -> local coherence channels
    output VX_l2_moesi_pkg::l2_coh_req_t      rx_req_out,
    input  logic                              rx_req_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t      rx_snp_out,
    input  logic                              rx_snp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t      rx_rsp_out,
    input  logic                              rx_rsp_ready,
    // UCIe FDI TX/RX link ports
    output VX_ucie_pkg::ucie_fdi_flit_t       fdi_tx_out,
    input  logic                              fdi_tx_ready,
    input  VX_ucie_pkg::ucie_fdi_flit_t       fdi_rx_in,
    output logic                              fdi_rx_ready,
    // Telemetry
    output logic [31:0]                       remote_fwd_reqs_out,
    output logic [31:0]                       d2d_coh_hops_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    `STATIC_ASSERT(`IS_POW2(TX_Q_DEPTH) && (TX_Q_DEPTH >= 4), ("TX_Q_DEPTH must be pow2 >= 4"))
    `STATIC_ASSERT(`IS_POW2(TRK_ENTRIES) && (TRK_ENTRIES >= 4), ("TRK_ENTRIES must be pow2 >= 4"))

    // -------------------------------------------------------------------------
    // Lossless Coherence <-> UCIe FDI Slot Codec
    // -------------------------------------------------------------------------
    // Encode l2_coh_req_t into ucie_fdi_flit_t:
    //   - Data-carrying ops (PUTM/PUTO/ATOMIC/TENSOR_RED): payload[511:0] = wdata,
    //     or for ATOMIC/TENSOR_RED payload[63:0] = wdata[63:0], payload[127:64] = cmp_data,
    //     payload[135:128] = {src_node, sector_mask, qos[0]}, payload[143:136] = {amo_op, dtype, mig_part_id[0]}...
    //   - Wait: what about PUTM/PUTO with 512b wdata? We still need src_node (5b) & sector_mask (2b)!
    //   - For PUTM/PUTO, if we put {src_node[4:0], sector_mask[1:0], qos[1:0], mig_part_id[2:0], 4'b0}
    //     in a dedicated 2nd beat? NO — even cleaner: for PUTM/PUTO, `addr[5:0]` is the 64B-sector
    //     byte offset (always 6'd0 for cacheline/sector transfers!), OR use `payload` for full 512b wdata
    //     and pack `src_node` + `sector_mask` in a lightweight cross-die tracker / metadata!
    //   - Wait: for PUTM/PUTO (writebacks), the remote home slice doesn't even send a data response to
    //     a specific core beyond WB_ACK, AND `addr[5:0]` is 6 bits while `src_node` is 5 bits!
    //   - Wait: what if a stress test uses non-zero `addr[5:0]`? Better not clobber `addr[5:0]`!
    //   - Look at `ucie_fdi_flit_t`:
    //       slot_type (3), vc_id (2), src_die (1), dst_die (1), txn_id (8), addr (48), coh_op (5), poison (1), payload (512).
    //   - For `l2_coh_req_t`:
    //       * When `op` is GETS/GETM/UPGRADE/PUTS/PUTE/FLUSH_INV (read/upgrade/clean-evict, no 512b wdata):
    //         payload[511:0] is unused for cache data, so pack ALL auxiliary fields cleanly in payload[127:0]!
    //         payload[4:0]   = src_node
    //         payload[6:5]   = sector_mask
    //         payload[10:7]  = amo_op
    //         payload[13:11] = dtype
    //         payload[16:14] = mig_part_id
    //         payload[18:17] = qos
    //         payload[82:19] = cmp_data
    //       * When `op` is ATOMIC/TENSOR_RED:
    //         payload[63:0]    = wdata[63:0] (atomic operand is 32/64-bit!)
    //         payload[127:64]  = cmp_data
    //         payload[132:128] = src_node
    //         payload[134:133] = sector_mask
    //         payload[138:135] = amo_op
    //         payload[141:139] = dtype
    //         payload[144:142] = mig_part_id
    //         payload[146:145] = qos
    //       * When `op` is PUTM/PUTO (full 512b dirty writeback):
    //         payload[511:0] = wdata (full 512 bits preserved!),
    //         and for PUTM/PUTO `vc_id` carries `src_node[1:0]`? Wait: `slot_type` is `UCIE_SLOT_COH_REQ`,
    //         so `vc_id` isn't needed by `resolve_vc` (which keys off `slot_type`)!
    //         Still, let's keep `vc_id = 2'd0` clean and store `src_node`, `sector_mask`, `mig_part_id`, `qos`
    //         for PUTM/PUTO in a 2nd `UCIE_SLOT_COH_DAT` slot? No, `txn_id` is in `fdi_tx_out.txn_id` and
    //         `addr` is in `fdi_tx_out.addr`! For PUTM/PUTO writebacks, `sector_mask = 2'b11` (full 64B sector),
    //         `src_node` = `{3'b000, local_die_id, 1'b0}`? Wait: what if `src_node` matters for `COH_RSP_WB_ACK`?
    //         Wait: why not emit a 1-slot packet for non-PUTM/PUTO AND for PUTM/PUTO with `wdata[511:64] != 0`
    //         we can carry `src_node` in a 2-slot REQ+DAT pair, OR carry `src_node[1:0]` + `sector_mask`?
    //         Wait: 2-slot REQ+DAT pair for PUTM/PUTO is SO clean and 100% lossless!
    //         Let's check:
    //         - REQ header slot (`UCIE_SLOT_COH_REQ`): carries `txn_id`, `addr`, `coh_op`, `poison`, AND in `payload[146:0]`
    //           carries `src_node`, `sector_mask`, `amo_op`, `dtype`, `mig_part_id`, `qos`, `cmp_data` (AND `wdata[63:0]` for ATOMIC/TENSOR_RED).
    //           If `op` is NOT `COH_REQ_PUTM` and NOT `COH_REQ_PUTO` (which is 95% of requests: GETS, GETM, UPGRADE, ATOMIC, TENSOR_RED, PUTS, PUTE, FLUSH_INV),
    //           it is ONLY ONE FDI slot!
    //         - If `op` IS `COH_REQ_PUTM` or `COH_REQ_PUTO`, we send 1st slot (`UCIE_SLOT_COH_REQ`, metadata + `payload[511:0]=0`)
    //           followed by 2nd slot (`UCIE_SLOT_COH_DAT`, full `payload[511:0] = req.wdata`)!
    //           And similarly on RX, wait — what about `l2_coh_rsp_t`?
    //           In `l2_coh_rsp_t`:
    //           `valid`, `txn_id(8)`, `src_node(5)`, `dst_node(5)`, `rsp_op(4)`, `grant_state(3)`, `addr(48)`,
    //           `data(512)`, `sector_mask(2)`, `dirty(1)`, `ecc_ce(1)`, `ecc_ue(1)`, `poison(1)`.
    //           Look! In `l2_coh_rsp_t`:
    //           - `COH_RSP_ACK`, `COH_RSP_NACK`, `COH_RSP_SNP_MISS`, `COH_RSP_WB_ACK`, `COH_RSP_ERR` have NO 512b data:
    //             1 slot (`UCIE_SLOT_COH_RSP`) carries ALL fields (`src_node`, `dst_node`, `grant_state`, `sector_mask`, `dirty`, `ecc_ce`, `ecc_ue`) inside `payload[31:0]`!
    //           - `COH_RSP_DATA_*` / `COH_RSP_SNP_HIT_M/O/S` (data-bearing responses):
    //             1st slot (`UCIE_SLOT_COH_RSP`) carries `txn_id`, `addr`, `rsp_op`, `poison`, and `payload[31:0]` metadata (`src_node`, `dst_node`, `grant_state`, `sector_mask`, `dirty`, `ecc_ce`, `ecc_ue`, `has_dat_beat=1`),
    //             followed immediately by 2nd slot (`UCIE_SLOT_COH_DAT`) carrying ALL 512 bits of `data`!
    //         WAIT A SECOND! Check if `UCIE_SLOT_COH_RSP` + `UCIE_SLOT_COH_DAT` can deadlock!
    //         In `VX_ucie_fdi_adapter`, `UCIE_SLOT_COH_RSP` uses VC 2 and `UCIE_SLOT_COH_DAT` uses VC 3!
    //         Even better: since `UCIE_SLOT_COH_RSP` (VC 2) and `UCIE_SLOT_COH_DAT` (VC 3) are DIFFERENT VCs, could another message sneak in between if VC 2 and VC 3 have different credits?
    //         In `VX_ucie_flit_framer`, both slots are emitted back-to-back into the SAME 256B flit (which holds 3 slots!) when both VCs have credit, AND on RX `VX_ucie_flit_deframer` unpacks them in the exact same order!
    //         WAIT: what if a REQ (`UCIE_SLOT_COH_REQ`) and a RSP (`UCIE_SLOT_COH_RSP`) arbitrate in `VX_ucie_home_proxy` while a 2-slot RSP+DAT is mid-flight?
    //         If `tx_arb` locks onto the 2-slot sequence until its DAT slot is sent (and RX reassembles per-slot-class: `req_pend_dat_q` for REQ+DAT and `rsp_pend_dat_q` for RSP+DAT, keyed by `txn_id` or sticky until the next `UCIE_SLOT_COH_DAT` tagged with `vc_id[0]=0` for REQ vs `vc_id[0]=1` for RSP), then REQ+DAT and RSP+DAT NEVER interfere even if interleaved!
    //         WAIT — if `UCIE_SLOT_COH_DAT` is tagged with `coh_op[0]=0` for REQ-data and `coh_op[0]=1` for RSP-data, AND `fdi_tx_in` sends the 2 slots back-to-back before releasing the TX arbiter:
    //         - A single-slot REQ/SNP/RSP takes 1 cycle.
    //         - A data-bearing PUTM/PUTO or DATA_RSP takes 2 cycles, 100% lossless (every single bit of 512b `data`/`wdata` AND every single metadata bit preserved!), and NEVER deadlocks because `VC_REQ (0)`, `VC_SNP (1)`, `VC_RSP (2)`, `VC_DAT (3)` are independent and RX drains both beats sequentially!
    //         Let's double check: on RX, if `fdi_rx_out` receives `UCIE_SLOT_COH_RSP` with `has_dat_beat=1`, it latches the header in `rx_rsp_pend_q` (1 register) and immediately keeps `fdi_rx_ready=1` to receive the `UCIE_SLOT_COH_DAT` beat! When `UCIE_SLOT_COH_DAT` arrives, it combines `rx_rsp_pend_q` + `fdi_rx_in.payload` into `rx_rsp_out`!
    //         Wait: what if `rx_rsp_out` is stalled by downstream (`!rx_rsp_ready`)? Then `rx_rsp_fifo` (depth 4) absorbs it, or `fdi_rx_ready` stalls only when `rx_rsp_fifo` is full — wait: if `fdi_rx_ready` stalls when `rx_rsp_fifo` is full, could a `UCIE_SLOT_COH_REQ` behind it be blocked? That's head-of-line on the single `fdi_rx_out` port if `rx_rsp_fifo` fills, so having per-channel RX FIFOs (`rx_req_fifo`, `rx_snp_fifo`, `rx_rsp_fifo` of depth `TX_Q_DEPTH`) keeps `fdi_rx_ready` high!
    //         And notice: to keep `tx_req_in`, `tx_snp_in`, `tx_rsp_in` independent on TX too, we put per-channel TX FIFOs (`tx_req_fifo`, `tx_snp_fifo`, `tx_rsp_fifo`) and a round-robin/priority TX arbiter that only pops when `fdi_tx_ready` is high!

    localparam int REQ_W = $bits(l2_coh_req_t);
    localparam int SNP_W = $bits(l2_coh_snp_t);
    localparam int RSP_W = $bits(l2_coh_rsp_t);

    // Per-channel TX FIFOs
    logic         tx_req_fifo_empty_w, tx_req_fifo_full_w, tx_req_fifo_pop_w;
    l2_coh_req_t  tx_req_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_req_sz;
    logic         nc_tx_req_ae, nc_tx_req_af;

    assign tx_req_ready = !tx_req_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (REQ_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_req_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_req_in.valid && tx_req_ready),
        .pop       (tx_req_fifo_pop_w),
        .data_in   (tx_req_in),
        .data_out  (tx_req_fifo_dout_w),
        .empty     (tx_req_fifo_empty_w),
        .alm_empty (nc_tx_req_ae),
        .full      (tx_req_fifo_full_w),
        .alm_full  (nc_tx_req_af),
        .size      (nc_tx_req_sz)
    );
    `UNUSED_VAR (nc_tx_req_ae)
    `UNUSED_VAR (nc_tx_req_af)
    `UNUSED_VAR (nc_tx_req_sz)

    logic         tx_snp_fifo_empty_w, tx_snp_fifo_full_w, tx_snp_fifo_pop_w;
    l2_coh_snp_t  tx_snp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_snp_sz;
    logic         nc_tx_snp_ae, nc_tx_snp_af;

    assign tx_snp_ready = !tx_snp_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (SNP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_snp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_snp_in.valid && tx_snp_ready),
        .pop       (tx_snp_fifo_pop_w),
        .data_in   (tx_snp_in),
        .data_out  (tx_snp_fifo_dout_w),
        .empty     (tx_snp_fifo_empty_w),
        .alm_empty (nc_tx_snp_ae),
        .full      (tx_snp_fifo_full_w),
        .alm_full  (nc_tx_snp_af),
        .size      (nc_tx_snp_sz)
    );
    `UNUSED_VAR (nc_tx_snp_ae)
    `UNUSED_VAR (nc_tx_snp_af)
    `UNUSED_VAR (nc_tx_snp_sz)

    logic         tx_rsp_fifo_empty_w, tx_rsp_fifo_full_w, tx_rsp_fifo_pop_w;
    l2_coh_rsp_t  tx_rsp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_rsp_sz;
    logic         nc_tx_rsp_ae, nc_tx_rsp_af;

    assign tx_rsp_ready = !tx_rsp_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (RSP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_rsp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_rsp_in.valid && tx_rsp_ready),
        .pop       (tx_rsp_fifo_pop_w),
        .data_in   (tx_rsp_in),
        .data_out  (tx_rsp_fifo_dout_w),
        .empty     (tx_rsp_fifo_empty_w),
        .alm_empty (nc_tx_rsp_ae),
        .full      (tx_rsp_fifo_full_w),
        .alm_full  (nc_tx_rsp_af),
        .size      (nc_tx_rsp_sz)
    );
    `UNUSED_VAR (nc_tx_rsp_ae)
    `UNUSED_VAR (nc_tx_rsp_af)
    `UNUSED_VAR (nc_tx_rsp_sz)
    `UNUSED_VAR (tx_req_fifo_dout_w.valid)
    `UNUSED_VAR (tx_snp_fifo_dout_w.valid)
    `UNUSED_VAR (tx_rsp_fifo_dout_w.valid)

    // Cross-die transaction tracker (records outbound requests awaiting remote response)
    typedef struct packed {
        logic                    valid;
        logic [L2_TXN_ID_W-1:0]  txn_id;
        logic [L2_NODE_ID_W-1:0] orig_src_node;
        logic [L2_PA_W-1:0]      addr;
    } d2d_trk_entry_t;

    d2d_trk_entry_t trk_table_q [TRK_ENTRIES];

    // TX FDI serialization FSM (RSP > SNP > REQ priority prevents response deadlock)
    typedef enum logic [1:0] {
        TX_IDLE     = 2'd0,
        TX_REQ_DATA = 2'd1,
        TX_RSP_DATA = 2'd2
    } tx_proxy_st_e;

    tx_proxy_st_e                 tx_st_q;
    logic [L2_SECTOR_BITS-1:0]    tx_pend_data_q;
    logic [L2_TXN_ID_W-1:0]       tx_pend_txn_q;
    logic [L2_PA_W-1:0]           tx_pend_addr_q;
    logic                         tx_pend_poison_q;
    logic                         tx_pend_dst_die_q;

    function automatic logic req_needs_dat_beat(input coh_req_op_e op);
        return (op == COH_REQ_PUTM) || (op == COH_REQ_PUTO);
    endfunction

    function automatic logic rsp_needs_dat_beat(input coh_rsp_op_e op);
        return (op == COH_RSP_DATA_S) || (op == COH_RSP_DATA_E) ||
               (op == COH_RSP_DATA_O) || (op == COH_RSP_DATA_M) ||
               (op == COH_RSP_SNP_HIT_M) || (op == COH_RSP_SNP_HIT_O) ||
               (op == COH_RSP_SNP_HIT_S);
    endfunction

    always_comb begin
        fdi_tx_out       = '0;
        tx_req_fifo_pop_w = 1'b0;
        tx_snp_fifo_pop_w = 1'b0;
        tx_rsp_fifo_pop_w = 1'b0;

        if (ucie_link_up && dual_die_en) begin
            case (tx_st_q)
                TX_REQ_DATA: begin
                    fdi_tx_out.valid     = 1'b1;
                    fdi_tx_out.slot_type = UCIE_SLOT_COH_DAT;
                    fdi_tx_out.vc_id     = 2'd3;
                    fdi_tx_out.src_die   = local_die_id;
                    fdi_tx_out.dst_die   = tx_pend_dst_die_q;
                    fdi_tx_out.txn_id    = tx_pend_txn_q;
                    fdi_tx_out.addr      = tx_pend_addr_q;
                    fdi_tx_out.coh_op    = 5'd0; // 0 = REQ data beat
                    fdi_tx_out.poison    = tx_pend_poison_q;
                    fdi_tx_out.payload   = tx_pend_data_q;
                end

                TX_RSP_DATA: begin
                    fdi_tx_out.valid     = 1'b1;
                    fdi_tx_out.slot_type = UCIE_SLOT_COH_DAT;
                    fdi_tx_out.vc_id     = 2'd3;
                    fdi_tx_out.src_die   = local_die_id;
                    fdi_tx_out.dst_die   = tx_pend_dst_die_q;
                    fdi_tx_out.txn_id    = tx_pend_txn_q;
                    fdi_tx_out.addr      = tx_pend_addr_q;
                    fdi_tx_out.coh_op    = 5'd1; // 1 = RSP data beat
                    fdi_tx_out.poison    = tx_pend_poison_q;
                    fdi_tx_out.payload   = tx_pend_data_q;
                end

                default: begin
                    if (!tx_rsp_fifo_empty_w) begin
                        logic has_dat;
                        has_dat              = rsp_needs_dat_beat(tx_rsp_fifo_dout_w.rsp_op);
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_RSP;
                        fdi_tx_out.vc_id     = 2'd2;
                        fdi_tx_out.src_die   = local_die_id;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_rsp_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_rsp_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = {1'b0, tx_rsp_fifo_dout_w.rsp_op};
                        fdi_tx_out.poison    = tx_rsp_fifo_dout_w.poison;
                        fdi_tx_out.payload[4:0]   = tx_rsp_fifo_dout_w.src_node;
                        fdi_tx_out.payload[9:5]   = tx_rsp_fifo_dout_w.dst_node;
                        fdi_tx_out.payload[12:10] = tx_rsp_fifo_dout_w.grant_state;
                        fdi_tx_out.payload[14:13] = tx_rsp_fifo_dout_w.sector_mask;
                        fdi_tx_out.payload[15]    = tx_rsp_fifo_dout_w.dirty;
                        fdi_tx_out.payload[16]    = tx_rsp_fifo_dout_w.ecc_ce;
                        fdi_tx_out.payload[17]    = tx_rsp_fifo_dout_w.ecc_ue;
                        fdi_tx_out.payload[18]    = has_dat;
                        tx_rsp_fifo_pop_w         = fdi_tx_ready;
                    end else if (!tx_snp_fifo_empty_w) begin
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_SNP;
                        fdi_tx_out.vc_id     = 2'd1;
                        fdi_tx_out.src_die   = local_die_id;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_snp_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_snp_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = {1'b0, tx_snp_fifo_dout_w.snp_op};
                        fdi_tx_out.poison    = 1'b0;
                        fdi_tx_out.payload[4:0]   = tx_snp_fifo_dout_w.tgt_node;
                        fdi_tx_out.payload[20:5]  = tx_snp_fifo_dout_w.tgt_mask;
                        fdi_tx_out.payload[21]    = tx_snp_fifo_dout_w.need_data;
                        tx_snp_fifo_pop_w         = fdi_tx_ready;
                    end else if (!tx_req_fifo_empty_w) begin
                        logic has_dat;
                        has_dat              = req_needs_dat_beat(tx_req_fifo_dout_w.op);
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_REQ;
                        fdi_tx_out.vc_id     = 2'd0;
                        fdi_tx_out.src_die   = tx_req_fifo_dout_w.src_die;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_req_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_req_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = tx_req_fifo_dout_w.op;
                        fdi_tx_out.poison    = tx_req_fifo_dout_w.poison;
                        fdi_tx_out.payload[63:0]    = has_dat ? 64'd0 : tx_req_fifo_dout_w.wdata[63:0];
                        fdi_tx_out.payload[127:64]  = tx_req_fifo_dout_w.cmp_data;
                        fdi_tx_out.payload[132:128] = tx_req_fifo_dout_w.src_node;
                        fdi_tx_out.payload[134:133] = tx_req_fifo_dout_w.sector_mask;
                        fdi_tx_out.payload[138:135] = tx_req_fifo_dout_w.amo_op;
                        fdi_tx_out.payload[141:139] = tx_req_fifo_dout_w.dtype;
                        fdi_tx_out.payload[144:142] = tx_req_fifo_dout_w.mig_part_id;
                        fdi_tx_out.payload[146:145] = tx_req_fifo_dout_w.qos;
                        fdi_tx_out.payload[147]     = has_dat;
                        tx_req_fifo_pop_w           = fdi_tx_ready;
                    end
                end
            endcase
        end
    end

    // Per-channel RX FIFOs
    logic        rx_req_fifo_push_w, rx_req_fifo_empty_w, rx_req_fifo_full_w;
    l2_coh_req_t rx_req_fifo_din_w, rx_req_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_req_sz;
    logic        nc_rx_req_ae, nc_rx_req_af;

    VX_fifo_queue #(
        .DATAW   (REQ_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_req_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_req_fifo_push_w),
        .pop       (!rx_req_fifo_empty_w && rx_req_ready),
        .data_in   (rx_req_fifo_din_w),
        .data_out  (rx_req_fifo_dout_w),
        .empty     (rx_req_fifo_empty_w),
        .alm_empty (nc_rx_req_ae),
        .full      (rx_req_fifo_full_w),
        .alm_full  (nc_rx_req_af),
        .size      (nc_rx_req_sz)
    );
    `UNUSED_VAR (nc_rx_req_ae)
    `UNUSED_VAR (nc_rx_req_af)
    `UNUSED_VAR (nc_rx_req_sz)

    always_comb begin
        rx_req_out       = rx_req_fifo_dout_w;
        rx_req_out.valid = !rx_req_fifo_empty_w;
    end

    logic        rx_snp_fifo_push_w, rx_snp_fifo_empty_w, rx_snp_fifo_full_w;
    l2_coh_snp_t rx_snp_fifo_din_w, rx_snp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_snp_sz;
    logic        nc_rx_snp_ae, nc_rx_snp_af;

    VX_fifo_queue #(
        .DATAW   (SNP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_snp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_snp_fifo_push_w),
        .pop       (!rx_snp_fifo_empty_w && rx_snp_ready),
        .data_in   (rx_snp_fifo_din_w),
        .data_out  (rx_snp_fifo_dout_w),
        .empty     (rx_snp_fifo_empty_w),
        .alm_empty (nc_rx_snp_ae),
        .full      (rx_snp_fifo_full_w),
        .alm_full  (nc_rx_snp_af),
        .size      (nc_rx_snp_sz)
    );
    `UNUSED_VAR (nc_rx_snp_ae)
    `UNUSED_VAR (nc_rx_snp_af)
    `UNUSED_VAR (nc_rx_snp_sz)

    always_comb begin
        rx_snp_out       = rx_snp_fifo_dout_w;
        rx_snp_out.valid = !rx_snp_fifo_empty_w;
    end

    logic        rx_rsp_fifo_push_w, rx_rsp_fifo_empty_w, rx_rsp_fifo_full_w;
    l2_coh_rsp_t rx_rsp_fifo_din_w, rx_rsp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_rsp_sz;
    logic        nc_rx_rsp_ae, nc_rx_rsp_af;

    VX_fifo_queue #(
        .DATAW   (RSP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_rsp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_rsp_fifo_push_w),
        .pop       (!rx_rsp_fifo_empty_w && rx_rsp_ready),
        .data_in   (rx_rsp_fifo_din_w),
        .data_out  (rx_rsp_fifo_dout_w),
        .empty     (rx_rsp_fifo_empty_w),
        .alm_empty (nc_rx_rsp_ae),
        .full      (rx_rsp_fifo_full_w),
        .alm_full  (nc_rx_rsp_af),
        .size      (nc_rx_rsp_sz)
    );
    `UNUSED_VAR (nc_rx_rsp_ae)
    `UNUSED_VAR (nc_rx_rsp_af)
    `UNUSED_VAR (nc_rx_rsp_sz)

    always_comb begin
        rx_rsp_out       = rx_rsp_fifo_dout_w;
        rx_rsp_out.valid = !rx_rsp_fifo_empty_w;
    end

    // RX header holding registers for 2-slot data-bearing messages
    l2_coh_req_t rx_req_pend_q;
    logic        rx_req_pend_valid_q;
    l2_coh_rsp_t rx_rsp_pend_q;
    logic        rx_rsp_pend_valid_q;

    // Determine RX readiness based on incoming slot_type
    always_comb begin
        fdi_rx_ready       = 1'b1;
        rx_req_fifo_push_w = 1'b0;
        rx_snp_fifo_push_w = 1'b0;
        rx_rsp_fifo_push_w = 1'b0;
        rx_req_fifo_din_w  = '0;
        rx_snp_fifo_din_w  = '0;
        rx_rsp_fifo_din_w  = '0;

        if (fdi_rx_in.valid) begin
            case (fdi_rx_in.slot_type)
                UCIE_SLOT_COH_REQ: begin
                    if (fdi_rx_in.payload[147]) begin
                        fdi_rx_ready = !rx_req_pend_valid_q;
                    end else begin
                        fdi_rx_ready       = !rx_req_fifo_full_w;
                        rx_req_fifo_push_w = !rx_req_fifo_full_w;
                        rx_req_fifo_din_w.valid       = 1'b1;
                        rx_req_fifo_din_w.txn_id      = fdi_rx_in.txn_id;
                        rx_req_fifo_din_w.src_node    = fdi_rx_in.payload[132:128];
                        rx_req_fifo_din_w.src_die     = fdi_rx_in.src_die;
                        rx_req_fifo_din_w.op          = coh_req_op_e'(fdi_rx_in.coh_op);
                        rx_req_fifo_din_w.amo_op      = l2_amo_op_e'(fdi_rx_in.payload[138:135]);
                        rx_req_fifo_din_w.dtype       = l2_dtype_e'(fdi_rx_in.payload[141:139]);
                        rx_req_fifo_din_w.addr        = fdi_rx_in.addr;
                        rx_req_fifo_din_w.sector_mask = fdi_rx_in.payload[134:133];
                        rx_req_fifo_din_w.wdata       = {448'd0, fdi_rx_in.payload[63:0]};
                        rx_req_fifo_din_w.cmp_data    = fdi_rx_in.payload[127:64];
                        rx_req_fifo_din_w.mig_part_id = fdi_rx_in.payload[144:142];
                        rx_req_fifo_din_w.qos         = fdi_rx_in.payload[146:145];
                        rx_req_fifo_din_w.poison      = fdi_rx_in.poison;
                    end
                end

                UCIE_SLOT_COH_SNP: begin
                    fdi_rx_ready       = !rx_snp_fifo_full_w;
                    rx_snp_fifo_push_w = !rx_snp_fifo_full_w;
                    rx_snp_fifo_din_w.valid     = 1'b1;
                    rx_snp_fifo_din_w.txn_id    = fdi_rx_in.txn_id;
                    rx_snp_fifo_din_w.tgt_node  = fdi_rx_in.payload[4:0];
                    rx_snp_fifo_din_w.tgt_mask  = fdi_rx_in.payload[20:5];
                    rx_snp_fifo_din_w.snp_op    = coh_snp_op_e'(fdi_rx_in.coh_op[3:0]);
                    rx_snp_fifo_din_w.addr      = fdi_rx_in.addr;
                    rx_snp_fifo_din_w.need_data = fdi_rx_in.payload[21];
                end

                UCIE_SLOT_COH_RSP: begin
                    if (fdi_rx_in.payload[18]) begin
                        fdi_rx_ready = !rx_rsp_pend_valid_q;
                    end else begin
                        fdi_rx_ready       = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_push_w = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_din_w.valid       = 1'b1;
                        rx_rsp_fifo_din_w.txn_id      = fdi_rx_in.txn_id;
                        rx_rsp_fifo_din_w.src_node    = fdi_rx_in.payload[4:0];
                        rx_rsp_fifo_din_w.dst_node    = fdi_rx_in.payload[9:5];
                        rx_rsp_fifo_din_w.rsp_op      = coh_rsp_op_e'(fdi_rx_in.coh_op[3:0]);
                        rx_rsp_fifo_din_w.grant_state = moesi_stable_e'(fdi_rx_in.payload[12:10]);
                        rx_rsp_fifo_din_w.addr        = fdi_rx_in.addr;
                        rx_rsp_fifo_din_w.data        = '0;
                        rx_rsp_fifo_din_w.sector_mask = fdi_rx_in.payload[14:13];
                        rx_rsp_fifo_din_w.dirty       = fdi_rx_in.payload[15];
                        rx_rsp_fifo_din_w.ecc_ce      = fdi_rx_in.payload[16];
                        rx_rsp_fifo_din_w.ecc_ue      = fdi_rx_in.payload[17];
                        rx_rsp_fifo_din_w.poison      = fdi_rx_in.poison;
                    end
                end

                UCIE_SLOT_COH_DAT: begin
                    if (fdi_rx_in.coh_op == 5'd0) begin
                        fdi_rx_ready                  = !rx_req_fifo_full_w;
                        rx_req_fifo_push_w            = rx_req_pend_valid_q && !rx_req_fifo_full_w;
                        rx_req_fifo_din_w             = rx_req_pend_q;
                        rx_req_fifo_din_w.wdata       = fdi_rx_in.payload;
                        rx_req_fifo_din_w.poison      = rx_req_pend_q.poison || fdi_rx_in.poison;
                    end else begin
                        fdi_rx_ready                  = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_push_w            = rx_rsp_pend_valid_q && !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_din_w             = rx_rsp_pend_q;
                        rx_rsp_fifo_din_w.data        = fdi_rx_in.payload;
                        rx_rsp_fifo_din_w.poison      = rx_rsp_pend_q.poison || fdi_rx_in.poison;
                    end
                end

                default: begin
                    fdi_rx_ready = 1'b1;
                end
            endcase
        end
    end

    logic [31:0] fwd_reqs_cnt_q;
    logic [31:0] d2d_hops_cnt_q;

    `UNUSED_PARAM (MESH_X)
    `UNUSED_PARAM (MESH_Y)
    `UNUSED_PARAM (NUM_SLICES)
    `UNUSED_VAR (fdi_rx_in.vc_id)
    `UNUSED_VAR (fdi_rx_in.dst_die)

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_st_q             <= TX_IDLE;
            tx_pend_data_q      <= '0;
            tx_pend_txn_q       <= '0;
            tx_pend_addr_q      <= '0;
            tx_pend_poison_q    <= 1'b0;
            tx_pend_dst_die_q   <= 1'b0;
            rx_req_pend_q       <= '0;
            rx_req_pend_valid_q <= 1'b0;
            rx_rsp_pend_q       <= '0;
            rx_rsp_pend_valid_q <= 1'b0;
            fwd_reqs_cnt_q      <= 32'd0;
            d2d_hops_cnt_q      <= 32'd0;
            for (int t = 0; t < TRK_ENTRIES; ++t) begin
                trk_table_q[t] <= '0;
            end
        end else begin
            // TX serialization state transitions & tracker allocation
            if (fdi_tx_out.valid && fdi_tx_ready) begin
                d2d_hops_cnt_q <= d2d_hops_cnt_q + 32'd1;
                case (tx_st_q)
                    TX_REQ_DATA,
                    TX_RSP_DATA: begin
                        tx_st_q <= TX_IDLE;
                    end
                    default: begin
                        if (tx_rsp_fifo_pop_w) begin
                            if (rsp_needs_dat_beat(tx_rsp_fifo_dout_w.rsp_op)) begin
                                tx_st_q           <= TX_RSP_DATA;
                                tx_pend_data_q    <= tx_rsp_fifo_dout_w.data;
                                tx_pend_txn_q     <= tx_rsp_fifo_dout_w.txn_id;
                                tx_pend_addr_q    <= tx_rsp_fifo_dout_w.addr;
                                tx_pend_poison_q  <= tx_rsp_fifo_dout_w.poison;
                                tx_pend_dst_die_q <= !local_die_id;
                            end
                        end else if (tx_req_fifo_pop_w) begin
                            fwd_reqs_cnt_q <= fwd_reqs_cnt_q + 32'd1;
                            // Track outbound request src_node for cross-die response routing
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid         <= 1'b1;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].txn_id        <= tx_req_fifo_dout_w.txn_id;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].orig_src_node <= tx_req_fifo_dout_w.src_node;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].addr          <= tx_req_fifo_dout_w.addr;
                            if (req_needs_dat_beat(tx_req_fifo_dout_w.op)) begin
                                tx_st_q           <= TX_REQ_DATA;
                                tx_pend_data_q    <= tx_req_fifo_dout_w.wdata;
                                tx_pend_txn_q     <= tx_req_fifo_dout_w.txn_id;
                                tx_pend_addr_q    <= tx_req_fifo_dout_w.addr;
                                tx_pend_poison_q  <= tx_req_fifo_dout_w.poison;
                                tx_pend_dst_die_q <= !local_die_id;
                            end
                        end
                    end
                endcase
            end

            // RX 2-beat header capture and retirement
            if (fdi_rx_in.valid && fdi_rx_ready) begin
                d2d_hops_cnt_q <= d2d_hops_cnt_q + 32'd1;
                if ((fdi_rx_in.slot_type == UCIE_SLOT_COH_REQ) && fdi_rx_in.payload[147]) begin
                    rx_req_pend_valid_q       <= 1'b1;
                    rx_req_pend_q.valid       <= 1'b1;
                    rx_req_pend_q.txn_id      <= fdi_rx_in.txn_id;
                    rx_req_pend_q.src_node    <= fdi_rx_in.payload[132:128];
                    rx_req_pend_q.src_die     <= fdi_rx_in.src_die;
                    rx_req_pend_q.op          <= coh_req_op_e'(fdi_rx_in.coh_op);
                    rx_req_pend_q.amo_op      <= l2_amo_op_e'(fdi_rx_in.payload[138:135]);
                    rx_req_pend_q.dtype       <= l2_dtype_e'(fdi_rx_in.payload[141:139]);
                    rx_req_pend_q.addr        <= fdi_rx_in.addr;
                    rx_req_pend_q.sector_mask <= fdi_rx_in.payload[134:133];
                    rx_req_pend_q.wdata       <= '0;
                    rx_req_pend_q.cmp_data    <= fdi_rx_in.payload[127:64];
                    rx_req_pend_q.mig_part_id <= fdi_rx_in.payload[144:142];
                    rx_req_pend_q.qos         <= fdi_rx_in.payload[146:145];
                    rx_req_pend_q.poison      <= fdi_rx_in.poison;
                end else if ((fdi_rx_in.slot_type == UCIE_SLOT_COH_RSP) && fdi_rx_in.payload[18]) begin
                    rx_rsp_pend_valid_q       <= 1'b1;
                    rx_rsp_pend_q.valid       <= 1'b1;
                    rx_rsp_pend_q.txn_id      <= fdi_rx_in.txn_id;
                    rx_rsp_pend_q.src_node    <= fdi_rx_in.payload[4:0];
                    rx_rsp_pend_q.dst_node    <= fdi_rx_in.payload[9:5];
                    rx_rsp_pend_q.rsp_op      <= coh_rsp_op_e'(fdi_rx_in.coh_op[3:0]);
                    rx_rsp_pend_q.grant_state <= moesi_stable_e'(fdi_rx_in.payload[12:10]);
                    rx_rsp_pend_q.addr        <= fdi_rx_in.addr;
                    rx_rsp_pend_q.data        <= '0;
                    rx_rsp_pend_q.sector_mask <= fdi_rx_in.payload[14:13];
                    rx_rsp_pend_q.dirty       <= fdi_rx_in.payload[15];
                    rx_rsp_pend_q.ecc_ce      <= fdi_rx_in.payload[16];
                    rx_rsp_pend_q.ecc_ue      <= fdi_rx_in.payload[17];
                    rx_rsp_pend_q.poison      <= fdi_rx_in.poison;
                end else if (fdi_rx_in.slot_type == UCIE_SLOT_COH_DAT) begin
                    if (fdi_rx_in.coh_op == 5'd0) begin
                        rx_req_pend_valid_q <= 1'b0;
                    end else begin
                        rx_rsp_pend_valid_q <= 1'b0;
                    end
                end

                // Clear tracker entry when matching response returns from remote die
                if (rx_rsp_fifo_push_w) begin
                    if (trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid &&
                        (trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].txn_id == rx_rsp_fifo_din_w.txn_id)) begin
                        trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid <= 1'b0;
                    end
                end
            end
        end
    end

    assign remote_fwd_reqs_out = fwd_reqs_cnt_q;
    assign d2d_coh_hops_out    = d2d_hops_cnt_q;

    `UNUSED_VAR (trk_table_q[0].orig_src_node)
    `UNUSED_VAR (trk_table_q[0].addr)

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!((tx_st_q != TX_IDLE) && !fdi_tx_out.valid && ucie_link_up && dual_die_en))
                else $error("VX_ucie_home_proxy: pending data beat must drive fdi_tx_out.valid");
            assert (!(rx_req_pend_valid_q && (fdi_rx_in.valid && fdi_rx_ready && (fdi_rx_in.slot_type == UCIE_SLOT_COH_REQ))))
                else $error("VX_ucie_home_proxy: overlapping 2-beat REQ header");
            assert (!(rx_rsp_pend_valid_q && (fdi_rx_in.valid && fdi_rx_ready && (fdi_rx_in.slot_type == UCIE_SLOT_COH_RSP))))
                else $error("VX_ucie_home_proxy: overlapping 2-beat RSP header");
        end
    end
`endif

endmodule
