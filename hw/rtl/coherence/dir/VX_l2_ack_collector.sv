// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_ack_collector #(
    parameter int TABLE_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Arm tracking entry when MOESI FSM issues snoops
    input  logic                                   arm_valid,
    output logic                                   arm_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] arm_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    arm_addr,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] arm_expected_mask,
    input  logic                                   arm_expect_data,
    // Incoming snoop responses from NoC / UCIe / Race Resolver
    input  VX_l2_moesi_pkg::l2_coh_rsp_t           snp_rsp_in,
    output logic                                   snp_rsp_ready,
    // Optional synthetic ack from race resolver (e.g., PutM / PutS / PutE absorbing snoop)
    input  logic                                   race_ack_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] race_ack_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] race_ack_src_node,
    input  logic                                   race_ack_has_data,
    input  logic                                   race_ack_dirty,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] race_ack_data,
    input  logic                                   race_ack_poison,
    // Completion notification to MOESI FSM
    output logic                                   done_valid,
    input  logic                                   done_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] done_txn_id,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    done_addr,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] done_received_mask,
    output logic                                   done_dirty_data_valid,
    output logic                                   done_clean_data_valid,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] done_data_buf,
    output logic [1:0]                             done_sector_mask,
    output logic                                   done_nack_seen,
    output logic                                   done_poison_seen,
    output logic                                   done_ecc_ce_seen,
    output logic                                   done_ecc_ue_seen,
    // Status & telemetry
    output logic                                   unmatched_rsp_pulse,
    output logic [31:0]                            acks_collected_out,
    output logic [31:0]                            dirty_fwds_merged_out
);

    import VX_l2_moesi_pkg::*;

    localparam int IDX_W = (TABLE_DEPTH > 1) ? $clog2(TABLE_DEPTH) : 1;

    `STATIC_ASSERT(TABLE_DEPTH >= 1, ("TABLE_DEPTH must be >= 1"))

    function automatic logic [L2_MAX_SHARERS-1:0] node_mask(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [L2_MAX_SHARERS-1:0] m;
        logic                      guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        m = '0;
        m[nid[3:0]] = guard_zero ? 1'b0 : 1'b1;
        return m;
    endfunction

    function automatic logic rsp_carries_data(
        input coh_rsp_op_e op,
        input logic        dirty_flag
    );
        return (op == COH_RSP_DATA_S) ||
               (op == COH_RSP_DATA_E) ||
               (op == COH_RSP_DATA_O) ||
               (op == COH_RSP_DATA_M) ||
               (op == COH_RSP_SNP_HIT_M) ||
               (op == COH_RSP_SNP_HIT_O) ||
               dirty_flag;
    endfunction

    function automatic logic rsp_is_dirty_data(
        input coh_rsp_op_e op,
        input logic        dirty_flag
    );
        return (op == COH_RSP_DATA_M) ||
               (op == COH_RSP_DATA_O) ||
               (op == COH_RSP_SNP_HIT_M) ||
               (op == COH_RSP_SNP_HIT_O) ||
               dirty_flag;
    endfunction

    typedef struct packed {
        logic                      valid;
        logic                      completed;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_PA_W-1:0]        addr;
        logic [L2_MAX_SHARERS-1:0] expected_mask;
        logic [L2_MAX_SHARERS-1:0] received_mask;
        logic                      expect_data;
        logic                      dirty_data_rcvd;
        logic                      clean_data_rcvd;
        logic [L2_SECTOR_BITS-1:0] data_buf;
        logic [1:0]                sector_mask;
        logic                      nack_seen;
        logic                      poison_seen;
        logic                      ecc_ce_seen;
        logic                      ecc_ue_seen;
    } ack_slot_t;

    ack_slot_t [TABLE_DEPTH-1:0] slots_r;
    logic [31:0]                 acks_collected_r;
    logic [31:0]                 dirty_fwds_merged_r;
    logic                        unmatched_pulse_r;

    // Free slot lookup for arming
    logic                        has_free_w;
    logic [IDX_W-1:0]            free_idx_w;
    logic                        arm_dup_found_w;
    logic [IDX_W-1:0]            arm_dup_idx_w;

    // Match lookup for incoming snoop response
    logic                        rsp_match_found_w;
    logic [IDX_W-1:0]            rsp_match_idx_w;

    // Match lookup for synthetic race-resolver ack
    logic                        race_match_found_w;
    logic [IDX_W-1:0]            race_match_idx_w;

    // Completed entry scan for done notification
    logic                        done_found_w;
    logic [IDX_W-1:0]            done_idx_w;

    always_comb begin
        has_free_w         = 1'b0;
        free_idx_w         = '0;
        arm_dup_found_w    = 1'b0;
        arm_dup_idx_w      = '0;
        rsp_match_found_w  = 1'b0;
        rsp_match_idx_w    = '0;
        race_match_found_w = 1'b0;
        race_match_idx_w   = '0;
        done_found_w       = 1'b0;
        done_idx_w         = '0;

        for (int i = 0; i < TABLE_DEPTH; ++i) begin
            if (!slots_r[i].valid && !has_free_w) begin
                has_free_w = 1'b1;
                free_idx_w = IDX_W'(i);
            end
            if (slots_r[i].valid && (slots_r[i].txn_id == arm_txn_id) && !arm_dup_found_w) begin
                arm_dup_found_w = 1'b1;
                arm_dup_idx_w   = IDX_W'(i);
            end
            if (slots_r[i].valid && !slots_r[i].completed &&
                ((slots_r[i].txn_id == snp_rsp_in.txn_id) ||
                 (slots_r[i].addr[L2_PA_W-1:7] == snp_rsp_in.addr[L2_PA_W-1:7])) &&
                !rsp_match_found_w) begin
                rsp_match_found_w = 1'b1;
                rsp_match_idx_w   = IDX_W'(i);
            end
            if (slots_r[i].valid && !slots_r[i].completed &&
                (slots_r[i].txn_id == race_ack_txn_id) && !race_match_found_w) begin
                race_match_found_w = 1'b1;
                race_match_idx_w   = IDX_W'(i);
            end
            if (slots_r[i].valid && slots_r[i].completed && !done_found_w) begin
                done_found_w = 1'b1;
                done_idx_w   = IDX_W'(i);
            end
        end
    end

    assign arm_ready     = has_free_w || arm_dup_found_w;
    assign snp_rsp_ready = 1'b1;

    assign done_valid            = done_found_w;
    assign done_txn_id           = slots_r[done_idx_w].txn_id;
    assign done_addr             = slots_r[done_idx_w].addr;
    assign done_received_mask    = slots_r[done_idx_w].received_mask;
    assign done_dirty_data_valid = slots_r[done_idx_w].dirty_data_rcvd;
    assign done_clean_data_valid = slots_r[done_idx_w].clean_data_rcvd;
    assign done_data_buf         = slots_r[done_idx_w].data_buf;
    assign done_sector_mask      = slots_r[done_idx_w].sector_mask;
    assign done_nack_seen        = slots_r[done_idx_w].nack_seen;
    assign done_poison_seen      = slots_r[done_idx_w].poison_seen;
    assign done_ecc_ce_seen      = slots_r[done_idx_w].ecc_ce_seen;
    assign done_ecc_ue_seen      = slots_r[done_idx_w].ecc_ue_seen;

    assign unmatched_rsp_pulse   = unmatched_pulse_r;
    assign acks_collected_out    = acks_collected_r;
    assign dirty_fwds_merged_out = dirty_fwds_merged_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            acks_collected_r    <= 32'd0;
            dirty_fwds_merged_r <= 32'd0;
            unmatched_pulse_r   <= 1'b0;
            for (int i = 0; i < TABLE_DEPTH; ++i) begin
                slots_r[i] <= '0;
            end
        end else begin
            unmatched_pulse_r <= 1'b0;

            // Retire completed slot when MOESI FSM consumes done_valid
            if (done_found_w && done_ready) begin
                slots_r[done_idx_w].valid     <= 1'b0;
                slots_r[done_idx_w].completed <= 1'b0;
            end

            // Arm new transaction tracking slot
            if (arm_valid && arm_ready) begin
                logic [IDX_W-1:0] dst_idx;
                dst_idx = arm_dup_found_w ? arm_dup_idx_w : free_idx_w;
                slots_r[dst_idx].valid           <= 1'b1;
                slots_r[dst_idx].completed       <= (arm_expected_mask == '0);
                slots_r[dst_idx].txn_id          <= arm_txn_id;
                slots_r[dst_idx].addr            <= arm_addr;
                slots_r[dst_idx].expected_mask   <= arm_expected_mask;
                slots_r[dst_idx].received_mask   <= '0;
                slots_r[dst_idx].expect_data     <= arm_expect_data;
                slots_r[dst_idx].dirty_data_rcvd <= 1'b0;
                slots_r[dst_idx].clean_data_rcvd <= 1'b0;
                slots_r[dst_idx].data_buf        <= '0;
                slots_r[dst_idx].sector_mask     <= 2'b11;
                slots_r[dst_idx].nack_seen       <= 1'b0;
                slots_r[dst_idx].poison_seen     <= 1'b0;
                slots_r[dst_idx].ecc_ce_seen     <= 1'b0;
                slots_r[dst_idx].ecc_ue_seen     <= 1'b0;
            end

            // Absorb incoming snoop response (or flag unmatched)
            if (snp_rsp_in.valid && snp_rsp_ready) begin
                if (rsp_match_found_w) begin
                    logic [L2_MAX_SHARERS-1:0] src_bit;
                    logic [L2_MAX_SHARERS-1:0] next_rcvd;
                    logic                      has_data;
                    logic                      is_dirty;
                    logic                      all_done_now;

                    src_bit   = node_mask(snp_rsp_in.src_node);
                    next_rcvd = slots_r[rsp_match_idx_w].received_mask |
                                (src_bit & slots_r[rsp_match_idx_w].expected_mask);
                    has_data  = rsp_carries_data(snp_rsp_in.rsp_op, snp_rsp_in.dirty);
                    is_dirty  = rsp_is_dirty_data(snp_rsp_in.rsp_op, snp_rsp_in.dirty);

                    slots_r[rsp_match_idx_w].received_mask <= next_rcvd;
                    acks_collected_r <= acks_collected_r + 32'd1;

                    if (has_data) begin
                        if (is_dirty) begin
                            slots_r[rsp_match_idx_w].dirty_data_rcvd <= 1'b1;
                            slots_r[rsp_match_idx_w].data_buf        <= snp_rsp_in.data;
                            slots_r[rsp_match_idx_w].sector_mask     <= snp_rsp_in.sector_mask;
                            dirty_fwds_merged_r <= dirty_fwds_merged_r + 32'd1;
                        end else if (!slots_r[rsp_match_idx_w].dirty_data_rcvd) begin
                            slots_r[rsp_match_idx_w].clean_data_rcvd <= 1'b1;
                            slots_r[rsp_match_idx_w].data_buf        <= snp_rsp_in.data;
                            slots_r[rsp_match_idx_w].sector_mask     <= snp_rsp_in.sector_mask;
                        end
                    end

                    if (snp_rsp_in.rsp_op == COH_RSP_NACK) begin
                        slots_r[rsp_match_idx_w].nack_seen <= 1'b1;
                    end
                    if (snp_rsp_in.poison || (snp_rsp_in.rsp_op == COH_RSP_ERR) || snp_rsp_in.ecc_ue) begin
                        slots_r[rsp_match_idx_w].poison_seen <= 1'b1;
                    end
                    if (snp_rsp_in.ecc_ce) begin
                        slots_r[rsp_match_idx_w].ecc_ce_seen <= 1'b1;
                    end
                    if (snp_rsp_in.ecc_ue) begin
                        slots_r[rsp_match_idx_w].ecc_ue_seen <= 1'b1;
                    end

                    all_done_now = ((next_rcvd & slots_r[rsp_match_idx_w].expected_mask) ==
                                    slots_r[rsp_match_idx_w].expected_mask);
                    if (all_done_now) begin
                        slots_r[rsp_match_idx_w].completed <= 1'b1;
                    end
                end else begin
                    unmatched_pulse_r <= 1'b1;
                end
            end

            // Absorb synthetic ack produced by race resolver (e.g., PutM-vs-Snoop or PutS-vs-Inv)
            if (race_ack_valid && race_match_found_w) begin
                logic [L2_MAX_SHARERS-1:0] r_bit;
                logic [L2_MAX_SHARERS-1:0] r_next_rcvd;
                logic                      r_done_now;

                r_bit       = node_mask(race_ack_src_node);
                r_next_rcvd = slots_r[race_match_idx_w].received_mask |
                              (r_bit & slots_r[race_match_idx_w].expected_mask);
                slots_r[race_match_idx_w].received_mask <= r_next_rcvd;
                acks_collected_r <= acks_collected_r + 32'd1;

                if (race_ack_has_data) begin
                    if (race_ack_dirty) begin
                        slots_r[race_match_idx_w].dirty_data_rcvd <= 1'b1;
                        slots_r[race_match_idx_w].data_buf        <= race_ack_data;
                        dirty_fwds_merged_r <= dirty_fwds_merged_r + 32'd1;
                    end else if (!slots_r[race_match_idx_w].dirty_data_rcvd) begin
                        slots_r[race_match_idx_w].clean_data_rcvd <= 1'b1;
                        slots_r[race_match_idx_w].data_buf        <= race_ack_data;
                    end
                end
                if (race_ack_poison) begin
                    slots_r[race_match_idx_w].poison_seen <= 1'b1;
                end

                r_done_now = ((r_next_rcvd & slots_r[race_match_idx_w].expected_mask) ==
                              slots_r[race_match_idx_w].expected_mask);
                if (r_done_now) begin
                    slots_r[race_match_idx_w].completed <= 1'b1;
                end
            end
        end
    end

    `UNUSED_VAR (snp_rsp_in.src_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (snp_rsp_in.dst_node)
    `UNUSED_VAR (snp_rsp_in.grant_state)
    `UNUSED_VAR (race_ack_src_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (snp_rsp_in.addr[6:0])

endmodule
