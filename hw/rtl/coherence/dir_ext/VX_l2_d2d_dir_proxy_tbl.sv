// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_d2d_dir_proxy_tbl #(
    parameter int PROXY_ENTRIES = 16,
    parameter int EPOCH_W       = 8,
    parameter int TIMEOUT_DEF   = 512
) (
    input  logic                                     clk,
    input  logic                                     reset,
    input  logic                                     dual_die_en,
    input  logic                                     local_die_id,
    input  logic [11:0]                              d2d_timeout_cfg,
    // Cross-die coherence transaction issue / registration
    input  logic                                     proxy_alloc_valid,
    output logic                                     proxy_alloc_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]  proxy_alloc_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      proxy_alloc_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e             proxy_alloc_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] proxy_alloc_src_node,
    input  logic [7:0]                               proxy_alloc_rmt_mask,
    input  logic                                     proxy_alloc_need_data,
    output logic [EPOCH_W-1:0]                       proxy_alloc_epoch_id,
    // Cross-die snoop response / invalidation ack matching
    input  logic                                     rmt_rsp_valid,
    output logic                                     rmt_rsp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t             rmt_rsp,
    // Matched completion output back to slice directory FSM
    output logic                                     proxy_done_valid,
    input  logic                                     proxy_done_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]  proxy_done_txn_id,
    output logic [EPOCH_W-1:0]                       proxy_done_epoch_id,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      proxy_done_addr,
    output logic                                     proxy_done_has_data,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] proxy_done_data,
    output logic                                     proxy_done_dirty,
    output logic                                     proxy_done_err,
    output logic                                     proxy_done_poison,
    // Fence / Barrier epoch drain interface
    input  logic                                     fence_req_valid,
    output logic                                     fence_req_ready,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] fence_src_node,
    output logic                                     fence_ack_valid,
    input  logic                                     fence_ack_ready,
    output logic [EPOCH_W-1:0]                       fence_ack_epoch_id,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] fence_ack_node,
    // Proxy status, drain gating & telemetry outputs
    output logic                                     d2d_fence_busy,
    output logic                                     d2d_proxy_full,
    output logic                                     d2d_line_hazard_stall,
    output logic [4:0]                               d2d_active_cnt_out,
    output logic [EPOCH_W-1:0]                       d2d_cur_epoch_out,
    output logic                                     d2d_timeout_alert_out,
    output logic [31:0]                              d2d_allocs_cnt_out,
    output logic [31:0]                              d2d_completions_cnt_out,
    output logic [31:0]                              d2d_fences_cnt_out,
    output logic [31:0]                              d2d_timeouts_cnt_out,
    output logic [31:0]                              d2d_orphans_cnt_out,
    output logic [31:0]                              d2d_nacks_cnt_out,
    output logic [31:0]                              d2d_hazard_stalls_cnt_out
);

    import VX_l2_moesi_pkg::*;

    localparam int PTR_W = (PROXY_ENTRIES > 1) ? $clog2(PROXY_ENTRIES) : 1;
    localparam int TAG_W = L2_PA_W - 7;

    `STATIC_ASSERT(PROXY_ENTRIES >= 4 && `IS_POW2(PROXY_ENTRIES), ("PROXY_ENTRIES must be power of 2 >= 4"))
    `STATIC_ASSERT(EPOCH_W == 8, ("EPOCH_W must equal 8"))

    typedef struct packed {
        logic                      valid;
        logic                      done_pending;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [EPOCH_W-1:0]        epoch_id;
        logic [TAG_W-1:0]          line_tag;
        coh_req_op_e               orig_op;
        logic [L2_NODE_ID_W-1:0]   src_node;
        logic [7:0]                rmt_ack_pend;
        logic [7:0]                rmt_ack_rcvd;
        logic                      need_data;
        logic                      data_rcvd;
        logic [L2_SECTOR_BITS-1:0] data_buf;
        logic                      dirty_seen;
        logic                      err_seen;
        logic                      poison_seen;
        logic                      nack_seen;
        logic [11:0]               age_cnt;
    } d2d_proxy_entry_t;

    function automatic logic [2:0] node_to_die_local_idx(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:3]};
        return guard_zero ? 3'd0 : nid[2:0];
    endfunction

    function automatic logic node_is_remote(
        input logic [L2_NODE_ID_W-1:0] nid,
        input logic                    loc_die
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4], nid[2:0]};
        return guard_zero ? 1'b0 : (nid[3] != loc_die);
    endfunction

    function automatic logic [TAG_W-1:0] addr_to_tag(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[6:0]};
        return guard_zero ? '0 : addr[L2_PA_W-1:7];
    endfunction

    function automatic logic [L2_PA_W-1:0] tag_to_addr(
        input logic [TAG_W-1:0] t
    );
        return {t, 7'd0};
    endfunction

    // Check whether epoch A is at or before barrier epoch B (modular 8-bit comparison)
    function automatic logic epoch_le(
        input logic [EPOCH_W-1:0] a,
        input logic [EPOCH_W-1:0] b
    );
        logic [EPOCH_W-1:0] diff;
        diff = b - a;
        return !diff[EPOCH_W-1];
    endfunction

    `UNUSED_VAR (rmt_rsp.dst_node)
    `UNUSED_VAR (rmt_rsp.grant_state)
    `UNUSED_VAR (rmt_rsp.sector_mask)
    `UNUSED_VAR (rmt_rsp.ecc_ce)

    // -------------------------------------------------------------------------
    // Proxy Table, Epoch Counter & Fence Barrier State
    // -------------------------------------------------------------------------
    d2d_proxy_entry_t tbl_r [PROXY_ENTRIES-1:0];
    logic [EPOCH_W-1:0] cur_epoch_r;
    logic [PTR_W-1:0]   done_rr_ptr_r;

    logic                    fence_active_r;
    logic [EPOCH_W-1:0]      fence_target_epoch_r;
    logic [L2_NODE_ID_W-1:0] fence_node_r;
    logic                    fence_ack_valid_r;
    logic [EPOCH_W-1:0]      fence_ack_epoch_r;
    logic [L2_NODE_ID_W-1:0] fence_ack_node_r;

    // Telemetry & timeout registers
    logic               timeout_alert_r;
    logic [31:0]        allocs_cnt_r;
    logic [31:0]        completions_cnt_r;
    logic [31:0]        fences_cnt_r;
    logic [31:0]        timeouts_cnt_r;
    logic [31:0]        orphans_cnt_r;
    logic [31:0]        nacks_cnt_r;
    logic [31:0]        hazard_stalls_cnt_r;

    logic [11:0] eff_timeout_w;
    assign eff_timeout_w = (d2d_timeout_cfg != 12'd0) ? d2d_timeout_cfg : 12'(TIMEOUT_DEF);

    // -------------------------------------------------------------------------
    // Combinational Slot Search, Line-Hazard Check & Fence Drain Detection
    // -------------------------------------------------------------------------
    logic             free_found_w;
    logic [PTR_W-1:0] free_idx_w;
    logic [4:0]       active_cnt_w;
    logic             fence_drained_w;
    logic             line_hazard_w;

    logic             done_found_w;
    logic [PTR_W-1:0] done_idx_w;

    logic             rsp_match_found_w;
    logic [PTR_W-1:0] rsp_match_idx_w;

    logic [TAG_W-1:0] alloc_tag_w;
    logic [TAG_W-1:0] rmt_rsp_tag_w;
    assign alloc_tag_w   = addr_to_tag(proxy_alloc_addr);
    assign rmt_rsp_tag_w = addr_to_tag(rmt_rsp.addr);

    always_comb begin
        free_found_w      = 1'b0;
        free_idx_w        = '0;
        active_cnt_w      = 5'd0;
        fence_drained_w   = 1'b1;
        line_hazard_w     = 1'b0;
        done_found_w      = 1'b0;
        done_idx_w        = '0;
        rsp_match_found_w = 1'b0;
        rsp_match_idx_w   = '0;

        for (int i = 0; i < PROXY_ENTRIES; ++i) begin
            if (tbl_r[i].valid) begin
                active_cnt_w = active_cnt_w + 5'd1;
                if (proxy_alloc_valid && (tbl_r[i].line_tag == alloc_tag_w)) begin
                    line_hazard_w = 1'b1;
                end
                if (fence_active_r && epoch_le(tbl_r[i].epoch_id, fence_target_epoch_r)) begin
                    fence_drained_w = 1'b0;
                end
                if (!tbl_r[i].done_pending && rmt_rsp_valid && rmt_rsp.valid &&
                    ((tbl_r[i].txn_id == rmt_rsp.txn_id) || (tbl_r[i].line_tag == rmt_rsp_tag_w)) &&
                    !rsp_match_found_w) begin
                    rsp_match_found_w = 1'b1;
                    rsp_match_idx_w   = PTR_W'(i);
                end
            end else if (!free_found_w) begin
                free_found_w = 1'b1;
                free_idx_w   = PTR_W'(i);
            end
        end

        // Round-robin search for completed proxy entries ready to drain
        for (int off = 0; off < PROXY_ENTRIES; ++off) begin
            logic [PTR_W-1:0] idx;
            idx = PTR_W'((int'(done_rr_ptr_r) + off) % PROXY_ENTRIES);
            if (tbl_r[idx].valid && tbl_r[idx].done_pending && !done_found_w) begin
                done_found_w = 1'b1;
                done_idx_w   = idx;
            end
        end
    end

    // Fence drain and same-line hazard both gate new cross-die allocations
    assign proxy_alloc_ready = dual_die_en && free_found_w && !fence_active_r && !line_hazard_w;
    assign rmt_rsp_ready     = 1'b1;
    assign fence_req_ready   = (!fence_active_r) && ((!fence_ack_valid_r) || fence_ack_ready);

    // -------------------------------------------------------------------------
    // Sequential State Update: Allocate, Response Match, Drain, Fence & Timeout
    // -------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < PROXY_ENTRIES; ++i) begin
                tbl_r[i] <= '0;
            end
            cur_epoch_r          <= 8'd1;
            done_rr_ptr_r        <= '0;
            fence_active_r       <= 1'b0;
            fence_target_epoch_r <= 8'd0;
            fence_node_r         <= '0;
            fence_ack_valid_r    <= 1'b0;
            fence_ack_epoch_r    <= 8'd0;
            fence_ack_node_r     <= '0;
            timeout_alert_r      <= 1'b0;
            allocs_cnt_r         <= 32'd0;
            completions_cnt_r    <= 32'd0;
            fences_cnt_r         <= 32'd0;
            timeouts_cnt_r       <= 32'd0;
            orphans_cnt_r        <= 32'd0;
            nacks_cnt_r          <= 32'd0;
            hazard_stalls_cnt_r  <= 32'd0;
        end else begin
            if (fence_ack_valid_r && fence_ack_ready) begin
                fence_ack_valid_r <= 1'b0;
            end

            if (dual_die_en && proxy_alloc_valid && line_hazard_w) begin
                hazard_stalls_cnt_r <= hazard_stalls_cnt_r + 32'd1;
            end

            for (int i = 0; i < PROXY_ENTRIES; ++i) begin
                if (tbl_r[i].valid && !tbl_r[i].done_pending) begin
                    if (tbl_r[i].age_cnt >= eff_timeout_w) begin
                        tbl_r[i].done_pending <= 1'b1;
                        tbl_r[i].err_seen     <= 1'b1;
                        timeout_alert_r       <= 1'b1;
                        timeouts_cnt_r        <= timeouts_cnt_r + 32'd1;
                    end else begin
                        tbl_r[i].age_cnt <= tbl_r[i].age_cnt + 12'd1;
                    end
                end
            end

            if (rmt_rsp_valid && rmt_rsp.valid) begin
                if (rsp_match_found_w) begin
                    logic [2:0] src_bit;
                    logic [7:0] src_mask;
                    logic [7:0] nxt_pend;
                    logic       has_data;
                    logic       is_nack;
                    logic       nxt_data_rcvd;
                    logic       nxt_err;
                    logic       nxt_poison;

                    src_bit  = node_to_die_local_idx(rmt_rsp.src_node);
                    src_mask = 8'd1 << src_bit;
                    nxt_pend = tbl_r[rsp_match_idx_w].rmt_ack_pend & (~src_mask);

                    has_data = (rmt_rsp.rsp_op == COH_RSP_DATA_S) ||
                               (rmt_rsp.rsp_op == COH_RSP_DATA_E) ||
                               (rmt_rsp.rsp_op == COH_RSP_DATA_O) ||
                               (rmt_rsp.rsp_op == COH_RSP_DATA_M) ||
                               (rmt_rsp.rsp_op == COH_RSP_SNP_HIT_M) ||
                               (rmt_rsp.rsp_op == COH_RSP_SNP_HIT_O);

                    is_nack  = (rmt_rsp.rsp_op == COH_RSP_NACK);
                    if (is_nack) begin
                        nacks_cnt_r <= nacks_cnt_r + 32'd1;
                    end

                    nxt_data_rcvd = tbl_r[rsp_match_idx_w].data_rcvd || has_data;
                    nxt_err       = tbl_r[rsp_match_idx_w].err_seen ||
                                    (rmt_rsp.rsp_op == COH_RSP_ERR) ||
                                    is_nack || rmt_rsp.ecc_ue;
                    nxt_poison    = tbl_r[rsp_match_idx_w].poison_seen || rmt_rsp.poison;

                    tbl_r[rsp_match_idx_w].rmt_ack_pend <= nxt_pend;
                    tbl_r[rsp_match_idx_w].rmt_ack_rcvd <= tbl_r[rsp_match_idx_w].rmt_ack_rcvd | src_mask;
                    tbl_r[rsp_match_idx_w].data_rcvd    <= nxt_data_rcvd;
                    tbl_r[rsp_match_idx_w].err_seen     <= nxt_err;
                    tbl_r[rsp_match_idx_w].poison_seen  <= nxt_poison;
                    tbl_r[rsp_match_idx_w].nack_seen    <= tbl_r[rsp_match_idx_w].nack_seen || is_nack;
                    if (has_data) begin
                        tbl_r[rsp_match_idx_w].data_buf   <= rmt_rsp.data;
                        tbl_r[rsp_match_idx_w].dirty_seen <= tbl_r[rsp_match_idx_w].dirty_seen || rmt_rsp.dirty;
                    end

                    if ((nxt_pend == 8'd0) &&
                        (!tbl_r[rsp_match_idx_w].need_data || nxt_data_rcvd || nxt_err)) begin
                        tbl_r[rsp_match_idx_w].done_pending <= 1'b1;
                    end
                end else if (node_is_remote(rmt_rsp.src_node, local_die_id)) begin
                    orphans_cnt_r <= orphans_cnt_r + 32'd1;
                end
            end

            if (done_found_w && proxy_done_ready) begin
                tbl_r[done_idx_w] <= '0;
                done_rr_ptr_r     <= PTR_W'((int'(done_idx_w) + 1) % PROXY_ENTRIES);
                completions_cnt_r <= completions_cnt_r + 32'd1;
            end

            if (proxy_alloc_valid && proxy_alloc_ready) begin
                d2d_proxy_entry_t ent;
                ent = '0;
                ent.valid        = 1'b1;
                ent.txn_id       = proxy_alloc_txn_id;
                ent.epoch_id     = cur_epoch_r;
                ent.line_tag     = alloc_tag_w;
                ent.orig_op      = proxy_alloc_op;
                ent.src_node     = proxy_alloc_src_node;
                ent.rmt_ack_pend = (proxy_alloc_rmt_mask == 8'd0) ? 8'h01 : proxy_alloc_rmt_mask;
                ent.need_data    = proxy_alloc_need_data;
                tbl_r[free_idx_w] <= ent;

                cur_epoch_r  <= (cur_epoch_r == 8'hFF) ? 8'd1 : (cur_epoch_r + 8'd1);
                allocs_cnt_r <= allocs_cnt_r + 32'd1;
            end

            if (fence_req_valid && fence_req_ready) begin
                fences_cnt_r <= fences_cnt_r + 32'd1;
                if (active_cnt_w == 5'd0) begin
                    fence_ack_valid_r <= 1'b1;
                    fence_ack_epoch_r <= cur_epoch_r;
                    fence_ack_node_r  <= fence_src_node;
                end else begin
                    fence_active_r       <= 1'b1;
                    fence_target_epoch_r <= cur_epoch_r;
                    fence_node_r         <= fence_src_node;
                end
            end else if (fence_active_r && fence_drained_w &&
                         ((!fence_ack_valid_r) || fence_ack_ready)) begin
                fence_active_r    <= 1'b0;
                fence_ack_valid_r <= 1'b1;
                fence_ack_epoch_r <= fence_target_epoch_r;
                fence_ack_node_r  <= fence_node_r;
            end
        end
    end

    assign proxy_alloc_epoch_id      = cur_epoch_r;

    assign proxy_done_valid          = done_found_w;
    assign proxy_done_txn_id         = done_found_w ? tbl_r[done_idx_w].txn_id : '0;
    assign proxy_done_epoch_id       = done_found_w ? tbl_r[done_idx_w].epoch_id : '0;
    assign proxy_done_addr           = done_found_w ? tag_to_addr(tbl_r[done_idx_w].line_tag) : '0;
    assign proxy_done_has_data       = done_found_w ? tbl_r[done_idx_w].data_rcvd : 1'b0;
    assign proxy_done_data           = done_found_w ? tbl_r[done_idx_w].data_buf : '0;
    assign proxy_done_dirty          = done_found_w ? tbl_r[done_idx_w].dirty_seen : 1'b0;
    assign proxy_done_err            = done_found_w ? tbl_r[done_idx_w].err_seen : 1'b0;
    assign proxy_done_poison         = done_found_w ? tbl_r[done_idx_w].poison_seen : 1'b0;

    assign fence_ack_valid           = fence_ack_valid_r;
    assign fence_ack_epoch_id        = fence_ack_epoch_r;
    assign fence_ack_node            = fence_ack_node_r;

    assign d2d_fence_busy            = fence_active_r;
    assign d2d_proxy_full            = !free_found_w;
    assign d2d_line_hazard_stall     = line_hazard_w;
    assign d2d_active_cnt_out        = active_cnt_w;
    assign d2d_cur_epoch_out         = cur_epoch_r;
    assign d2d_timeout_alert_out     = timeout_alert_r;
    assign d2d_allocs_cnt_out        = allocs_cnt_r;
    assign d2d_completions_cnt_out   = completions_cnt_r;
    assign d2d_fences_cnt_out        = fences_cnt_r;
    assign d2d_timeouts_cnt_out      = timeouts_cnt_r;
    assign d2d_orphans_cnt_out       = orphans_cnt_r;
    assign d2d_nacks_cnt_out         = nacks_cnt_r;
    assign d2d_hazard_stalls_cnt_out = hazard_stalls_cnt_r;

endmodule
