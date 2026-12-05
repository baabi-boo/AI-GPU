// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_sharer_tracker (
    input  logic                                   clk,
    input  logic                                   reset,
    // Combinational coherence analysis inputs
    input  VX_l2_moesi_pkg::moesi_dir_state_e      cur_state,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] cur_sharer_vec,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0]   cur_owner_node,
    input  logic                                   cur_dirty_in_llc,
    input  VX_l2_moesi_pkg::coh_req_op_e           req_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0]   req_src_node,
    input  logic                                   req_src_die,
    input  logic                                   local_die_id,
    // Computed snoop & next-owner plan
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] snoop_tgt_mask,
    output logic [$clog2(VX_l2_moesi_pkg::L2_MAX_SHARERS+1)-1:0] snoop_ack_cnt,
    output VX_l2_moesi_pkg::coh_snp_op_e           snoop_op_out,
    output logic                                   snoop_needed,
    output logic                                   snoop_targets_owner_only,
    output logic                                   snoop_targets_remote_die,
    output logic                                   req_is_already_sharer,
    output logic                                   req_is_owner,
    output logic                                   has_other_sharers,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] other_sharers_mask,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] next_sharer_vec,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0]   next_owner_node,
    output logic                                   next_dirty_in_llc,
    output logic                                   allow_exclusive_grant,
    // Registered invariant checking & event tracking
    input  logic                                   check_valid,
    input  VX_l2_moesi_pkg::l2_dir_entry_t         check_entry,
    output logic                                   invariant_ok,
    output logic                                   invariant_err_sticky,
    output logic [31:0]                            owner_xfer_cnt_out,
    output logic [31:0]                            dirty_share_cnt_out,
    output logic [31:0]                            remote_sharer_hits_out
);

    import VX_l2_moesi_pkg::*;

    localparam int SHARER_CNT_W = $clog2(L2_MAX_SHARERS + 1);

    function automatic logic [3:0] node_to_idx(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        return guard_zero ? 4'd0 : nid[3:0];
    endfunction

    function automatic logic [L2_MAX_SHARERS-1:0] node_to_mask(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [L2_MAX_SHARERS-1:0] m;
        m = '0;
        m[node_to_idx(nid)] = 1'b1;
        return m;
    endfunction

    // Dual-die topology places nodes [7:0] on Die 0 and [15:8] on Die 1
    function automatic logic mask_has_remote_die(
        input logic [L2_MAX_SHARERS-1:0] mask,
        input logic                      loc_die
    );
        if (loc_die == 1'b0) begin
            return |mask[15:8];
        end else begin
            return |mask[7:0];
        end
    endfunction

    logic [L2_MAX_SHARERS-1:0] req_node_mask_w;
    logic [L2_MAX_SHARERS-1:0] owner_node_mask_w;
    logic [L2_MAX_SHARERS-1:0] other_mask_w;
    logic [SHARER_CNT_W-1:0]   cur_sharer_popcnt_w;
    logic [SHARER_CNT_W-1:0]   snoop_popcnt_w;

    assign req_node_mask_w   = node_to_mask(req_src_node);
    assign owner_node_mask_w = node_to_mask(cur_owner_node);
    assign other_mask_w      = cur_sharer_vec & (~req_node_mask_w);

    assign req_is_already_sharer = |(cur_sharer_vec & req_node_mask_w);
    assign req_is_owner          = l2_state_has_owner(cur_state) && (cur_owner_node == req_src_node);
    assign has_other_sharers     = |other_mask_w;
    assign other_sharers_mask    = other_mask_w;

    VX_popcount #(
        .MODEL (1),
        .N     (L2_MAX_SHARERS)
    ) u_cur_popcnt (
        .data_in  (cur_sharer_vec),
        .data_out (cur_sharer_popcnt_w)
    );

    // Combinational snoop target selection and MOESI owner/sharer update rules
    logic [L2_MAX_SHARERS-1:0] snp_mask_comb;
    coh_snp_op_e               snp_op_comb;
    logic                      snp_need_comb;
    logic                      snp_owner_only_comb;
    logic [L2_MAX_SHARERS-1:0] nxt_sharers_comb;
    logic [L2_NODE_ID_W-1:0]   nxt_owner_comb;
    logic                      nxt_dirty_comb;
    logic                      allow_excl_comb;

    always_comb begin
        snp_mask_comb       = '0;
        snp_op_comb         = COH_SNP_NONE;
        snp_need_comb       = 1'b0;
        snp_owner_only_comb = 1'b0;
        nxt_sharers_comb    = cur_sharer_vec;
        nxt_owner_comb      = cur_owner_node;
        nxt_dirty_comb      = cur_dirty_in_llc;
        allow_excl_comb     = 1'b0;

        case (req_op)
            COH_REQ_GETS: begin
                case (cur_state)
                    DIR_ST_I: begin
                        // Line not cached anywhere: grant E cleanly (single sharer = requester)
                        allow_excl_comb  = 1'b1;
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                        nxt_dirty_comb   = 1'b0;
                    end
                    DIR_ST_S: begin
                        // Shared hit in directory: no snoop required, add requester
                        nxt_sharers_comb = cur_sharer_vec | req_node_mask_w;
                        nxt_owner_comb   = '0;
                    end
                    DIR_ST_E: begin
                        if (req_is_owner) begin
                            nxt_sharers_comb = owner_node_mask_w;
                            nxt_owner_comb   = cur_owner_node;
                        end else begin
                            // Downgrade exclusive owner E -> S, forward clean/latest data
                            snp_mask_comb       = owner_node_mask_w;
                            snp_op_comb         = COH_SNP_SHARED;
                            snp_need_comb       = 1'b1;
                            snp_owner_only_comb = 1'b1;
                            nxt_sharers_comb    = cur_sharer_vec | req_node_mask_w;
                            nxt_owner_comb      = '0;
                        end
                    end
                    DIR_ST_M: begin
                        if (req_is_owner) begin
                            nxt_sharers_comb = owner_node_mask_w;
                            nxt_owner_comb   = cur_owner_node;
                        end else begin
                            // M -> O dirty sharing: keep dirty ownership at previous owner, avoid memory WB
                            snp_mask_comb       = owner_node_mask_w;
                            snp_op_comb         = COH_SNP_SHARED;
                            snp_need_comb       = 1'b1;
                            snp_owner_only_comb = 1'b1;
                            nxt_sharers_comb    = cur_sharer_vec | req_node_mask_w;
                            nxt_owner_comb      = cur_owner_node;
                            nxt_dirty_comb      = 1'b0;
                        end
                    end
                    DIR_ST_O: begin
                        if (req_is_owner) begin
                            nxt_sharers_comb = cur_sharer_vec | req_node_mask_w;
                            nxt_owner_comb   = cur_owner_node;
                        end else begin
                            // O -> O: dirty owner supplies data directly to new sharer
                            snp_mask_comb       = owner_node_mask_w;
                            snp_op_comb         = COH_SNP_SHARED;
                            snp_need_comb       = 1'b1;
                            snp_owner_only_comb = 1'b1;
                            nxt_sharers_comb    = cur_sharer_vec | req_node_mask_w;
                            nxt_owner_comb      = cur_owner_node;
                        end
                    end
                    default: begin
                        nxt_sharers_comb = cur_sharer_vec;
                    end
                endcase
            end

            COH_REQ_GETM,
            COH_REQ_D2D_FWD: begin
                case (cur_state)
                    DIR_ST_I: begin
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                        nxt_dirty_comb   = 1'b0;
                    end
                    DIR_ST_S: begin
                        // Invalidate all other sharers
                        snp_mask_comb    = other_mask_w;
                        snp_op_comb      = COH_SNP_MAKE_INV;
                        snp_need_comb    = |other_mask_w;
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                        nxt_dirty_comb   = 1'b0;
                    end
                    DIR_ST_E,
                    DIR_ST_M: begin
                        if (!req_is_owner && (|other_mask_w)) begin
                            snp_mask_comb       = other_mask_w;
                            snp_op_comb         = COH_SNP_UNIQUE;
                            snp_need_comb       = 1'b1;
                            snp_owner_only_comb = 1'b1;
                        end
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                        nxt_dirty_comb   = 1'b0;
                    end
                    DIR_ST_O: begin
                        // Invalidate all non-requester sharers, recall dirty data if requester is not owner
                        if (|other_mask_w) begin
                            snp_mask_comb       = other_mask_w;
                            snp_op_comb         = req_is_owner ? COH_SNP_MAKE_INV : COH_SNP_UNIQUE;
                            snp_need_comb       = 1'b1;
                            snp_owner_only_comb = 1'b0;
                        end
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                        nxt_dirty_comb   = 1'b0;
                    end
                    default: begin
                        nxt_sharers_comb = req_node_mask_w;
                        nxt_owner_comb   = req_src_node;
                    end
                endcase
            end

            COH_REQ_UPGRADE: begin
                // Silent upgrade S/E/O -> M: invalidate all other sharers
                if (|other_mask_w) begin
                    snp_mask_comb = other_mask_w;
                    snp_op_comb   = COH_SNP_MAKE_INV;
                    snp_need_comb = 1'b1;
                end
                nxt_sharers_comb = req_node_mask_w;
                nxt_owner_comb   = req_src_node;
                nxt_dirty_comb   = 1'b0;
            end

            COH_REQ_PUTS: begin
                if ((cur_state == DIR_ST_O) && req_is_owner) begin
                    // Dirty O-owner cannot clean-evict via PutS; preserve owner bit in sharer_vec
                    nxt_sharers_comb = cur_sharer_vec;
                    nxt_owner_comb   = cur_owner_node;
                end else begin
                    nxt_sharers_comb = cur_sharer_vec & (~req_node_mask_w);
                    if (cur_state == DIR_ST_O) begin
                        nxt_owner_comb = cur_owner_node;
                    end else begin
                        nxt_owner_comb = '0;
                    end
                end
            end

            COH_REQ_PUTE,
            COH_REQ_PUTM: begin
                if (l2_state_has_owner(cur_state) && !req_is_owner) begin
                    // Non-owner cannot drop another node's ownership
                    nxt_sharers_comb = cur_sharer_vec & (~req_node_mask_w);
                    nxt_owner_comb   = cur_owner_node;
                    nxt_dirty_comb   = cur_dirty_in_llc;
                end else begin
                    nxt_sharers_comb = cur_sharer_vec & (~req_node_mask_w);
                    nxt_owner_comb   = '0;
                    nxt_dirty_comb   = (req_op == COH_REQ_PUTM) ? 1'b1 : cur_dirty_in_llc;
                end
            end

            COH_REQ_PUTO: begin
                if (l2_state_has_owner(cur_state) && !req_is_owner) begin
                    // Non-owner cannot drop another node's dirty ownership
                    nxt_sharers_comb = cur_sharer_vec & (~req_node_mask_w);
                    nxt_owner_comb   = cur_owner_node;
                    nxt_dirty_comb   = cur_dirty_in_llc;
                end else begin
                    // Owner drops dirty ownership back to LLC; remaining sharers stay in S
                    nxt_sharers_comb = cur_sharer_vec & (~req_node_mask_w);
                    nxt_owner_comb   = '0;
                    nxt_dirty_comb   = 1'b1;
                end
            end

            COH_REQ_ATOMIC,
            COH_REQ_TENSOR_RED,
            COH_REQ_FLUSH_INV: begin
                // L2 in-place atomic/reduction or flush recalls & invalidates ALL remote/local copies
                if (|cur_sharer_vec) begin
                    snp_mask_comb = cur_sharer_vec;
                    snp_op_comb   = COH_SNP_CLEAN_INV;
                    snp_need_comb = 1'b1;
                end
                nxt_sharers_comb = '0;
                nxt_owner_comb   = '0;
                nxt_dirty_comb   = (req_op == COH_REQ_FLUSH_INV) ? 1'b0 : 1'b1;
            end

            default: begin
                nxt_sharers_comb = cur_sharer_vec;
                nxt_owner_comb   = cur_owner_node;
            end
        endcase
    end

    VX_popcount #(
        .MODEL (1),
        .N     (L2_MAX_SHARERS)
    ) u_snp_popcnt (
        .data_in  (snp_mask_comb),
        .data_out (snoop_popcnt_w)
    );

    assign snoop_tgt_mask           = snp_mask_comb;
    assign snoop_ack_cnt            = snoop_popcnt_w;
    assign snoop_op_out             = snp_op_comb;
    assign snoop_needed             = snp_need_comb;
    assign snoop_targets_owner_only = snp_owner_only_comb;
    assign snoop_targets_remote_die = mask_has_remote_die(snp_mask_comb, local_die_id);
    assign next_sharer_vec          = nxt_sharers_comb;
    assign next_owner_node          = nxt_owner_comb;
    assign next_dirty_in_llc        = nxt_dirty_comb;
    assign allow_exclusive_grant    = allow_excl_comb;

    // SWMR & MOESI directory invariant checker on stable entries
    logic [SHARER_CNT_W-1:0] chk_popcnt_w;
    logic                    chk_ok_w;

    VX_popcount #(
        .MODEL (1),
        .N     (L2_MAX_SHARERS)
    ) u_chk_popcnt (
        .data_in  (check_entry.sharer_vec),
        .data_out (chk_popcnt_w)
    );

    always_comb begin
        logic [L2_MAX_SHARERS-1:0] own_mask;
        own_mask = node_to_mask(check_entry.owner_node);
        chk_ok_w = 1'b1;
        if (check_entry.valid) begin
            case (check_entry.state)
                DIR_ST_I: begin
                    chk_ok_w = (check_entry.sharer_vec == '0);
                end
                DIR_ST_S: begin
                    chk_ok_w = (chk_popcnt_w >= SHARER_CNT_W'(1));
                end
                DIR_ST_E,
                DIR_ST_M: begin
                    chk_ok_w = (chk_popcnt_w == SHARER_CNT_W'(1)) &&
                               ((check_entry.sharer_vec & own_mask) == own_mask);
                end
                DIR_ST_O: begin
                    chk_ok_w = (chk_popcnt_w >= SHARER_CNT_W'(1)) &&
                               ((check_entry.sharer_vec & own_mask) == own_mask);
                end
                default: begin
                    chk_ok_w = 1'b1;
                end
            endcase
        end
    end

    assign invariant_ok = chk_ok_w;

    // Registered invariant error sticky & sharer telemetry counters
    logic        inv_err_sticky_r;
    logic [31:0] owner_xfer_cnt_r;
    logic [31:0] dirty_share_cnt_r;
    logic [31:0] remote_sharer_hits_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            inv_err_sticky_r     <= 1'b0;
            owner_xfer_cnt_r     <= 32'd0;
            dirty_share_cnt_r    <= 32'd0;
            remote_sharer_hits_r <= 32'd0;
        end else begin
            if (check_valid && !chk_ok_w) begin
                inv_err_sticky_r <= 1'b1;
            end
            if (check_valid && (req_op == COH_REQ_GETS) && (cur_state == DIR_ST_M) && !req_is_owner) begin
                dirty_share_cnt_r <= dirty_share_cnt_r + 32'd1;
            end
            if (check_valid && ((req_op == COH_REQ_GETM) || (req_op == COH_REQ_UPGRADE)) &&
                l2_state_has_owner(cur_state) && !req_is_owner) begin
                owner_xfer_cnt_r <= owner_xfer_cnt_r + 32'd1;
            end
            if (check_valid && (mask_has_remote_die(cur_sharer_vec, local_die_id) || (req_src_die != local_die_id))) begin
                remote_sharer_hits_r <= remote_sharer_hits_r + 32'd1;
            end
        end
    end

    assign invariant_err_sticky   = inv_err_sticky_r;
    assign owner_xfer_cnt_out     = owner_xfer_cnt_r;
    assign dirty_share_cnt_out    = dirty_share_cnt_r;
    assign remote_sharer_hits_out = remote_sharer_hits_r;

    `UNUSED_VAR (cur_sharer_popcnt_w)
    `UNUSED_VAR (req_src_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (cur_owner_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (check_entry.owner_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (check_entry.line_tag)
    `UNUSED_VAR (check_entry.dirty_in_llc)
    `UNUSED_VAR (check_entry.sf_tracked)
    `UNUSED_VAR (check_entry.rrpv)
    `UNUSED_VAR (check_entry.poison)

endmodule
