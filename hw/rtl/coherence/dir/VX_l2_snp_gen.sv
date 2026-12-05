// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_snp_gen #(
    parameter int UNICAST_MODE = 1
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Input snoop command from MOESI FSM
    input  logic                                   cmd_valid,
    output logic                                   cmd_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] cmd_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] cmd_tgt_mask,
    input  VX_l2_moesi_pkg::coh_snp_op_e           cmd_snp_op,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    cmd_addr,
    input  logic                                   cmd_need_data,
    // Output snoop packet stream toward NoC / UCIe D2D
    output VX_l2_moesi_pkg::l2_coh_snp_t           snp_out,
    input  logic                                   snp_out_ready,
    // Status & telemetry
    output logic                                   busy_out,
    output logic [31:0]                            snoops_emitted_out,
    output logic [31:0]                            mcast_cmds_out
);

    import VX_l2_moesi_pkg::*;

    function automatic logic found_lsb(
        input  logic [L2_MAX_SHARERS-1:0] mask,
        output logic [3:0]                idx_out
    );
        logic hit;
        hit     = 1'b0;
        idx_out = 4'd0;
        for (int i = 0; i < L2_MAX_SHARERS; ++i) begin
            if (mask[i] && !hit) begin
                hit     = 1'b1;
                idx_out = 4'(i);
            end
        end
        return hit;
    endfunction

    logic                      active_r;
    logic [L2_TXN_ID_W-1:0]    txn_id_r;
    logic [L2_MAX_SHARERS-1:0] rem_mask_r;
    coh_snp_op_e               snp_op_r;
    logic [L2_PA_W-1:0]        addr_r;
    logic                      need_data_r;
    logic                      unicast_mode_r;

    // Registered output snoop packet (output-owned handshake)
    l2_coh_snp_t               snp_out_r;
    logic [31:0]               snoops_emitted_r;
    logic [31:0]               mcast_cmds_r;

    logic [3:0]                next_node_idx_w;
    logic                      has_next_node_w;
    logic [L2_MAX_SHARERS-1:0] next_node_bit_w;

    always_comb begin
        has_next_node_w = found_lsb(rem_mask_r, next_node_idx_w);
        next_node_bit_w = '0;
        if (has_next_node_w) begin
            next_node_bit_w[next_node_idx_w] = 1'b1;
        end
    end

    logic can_push_out_w;
    assign can_push_out_w = (~snp_out_r.valid) || snp_out_ready;
    assign cmd_ready      = (!active_r) && can_push_out_w;
    assign busy_out       = active_r || snp_out_r.valid;

    assign snp_out            = snp_out_r;
    assign snoops_emitted_out = snoops_emitted_r;
    assign mcast_cmds_out     = mcast_cmds_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            active_r         <= 1'b0;
            txn_id_r         <= '0;
            rem_mask_r       <= '0;
            snp_op_r         <= COH_SNP_NONE;
            addr_r           <= '0;
            need_data_r      <= 1'b0;
            unicast_mode_r   <= (UNICAST_MODE != 0);
            snp_out_r        <= '0;
            snoops_emitted_r <= 32'd0;
            mcast_cmds_r     <= 32'd0;
        end else begin
            // Clear consumed output packet when downstream accepts
            if (snp_out_r.valid && snp_out_ready) begin
                snp_out_r.valid <= 1'b0;
            end

            if (active_r && can_push_out_w) begin
                if (has_next_node_w) begin
                    logic [L2_MAX_SHARERS-1:0] mask_after;
                    mask_after             = rem_mask_r & (~next_node_bit_w);
                    snp_out_r.valid       <= 1'b1;
                    snp_out_r.txn_id      <= txn_id_r;
                    snp_out_r.tgt_node    <= {1'b0, next_node_idx_w};
                    snp_out_r.tgt_mask    <= next_node_bit_w;
                    snp_out_r.snp_op      <= snp_op_r;
                    snp_out_r.addr        <= addr_r;
                    snp_out_r.need_data   <= need_data_r;
                    rem_mask_r            <= mask_after;
                    snoops_emitted_r      <= snoops_emitted_r + 32'd1;
                    if (mask_after == '0) begin
                        active_r <= 1'b0;
                    end
                end else begin
                    active_r <= 1'b0;
                end
            end else if (cmd_valid && cmd_ready) begin
                if (cmd_tgt_mask != '0) begin
                    if (unicast_mode_r) begin
                        logic [3:0]                first_idx;
                        logic                      first_ok;
                        logic [L2_MAX_SHARERS-1:0] first_bit;
                        logic [L2_MAX_SHARERS-1:0] mask_rem;
                        first_ok  = found_lsb(cmd_tgt_mask, first_idx);
                        first_bit = '0;
                        if (first_ok) begin
                            first_bit[first_idx] = 1'b1;
                        end
                        mask_rem = cmd_tgt_mask & (~first_bit);
                        snp_out_r.valid     <= 1'b1;
                        snp_out_r.txn_id    <= cmd_txn_id;
                        snp_out_r.tgt_node  <= {1'b0, first_idx};
                        snp_out_r.tgt_mask  <= first_bit;
                        snp_out_r.snp_op    <= cmd_snp_op;
                        snp_out_r.addr      <= cmd_addr;
                        snp_out_r.need_data <= cmd_need_data;
                        snoops_emitted_r    <= snoops_emitted_r + 32'd1;
                        if (mask_rem != '0) begin
                            active_r    <= 1'b1;
                            txn_id_r    <= cmd_txn_id;
                            rem_mask_r  <= mask_rem;
                            snp_op_r    <= cmd_snp_op;
                            addr_r      <= cmd_addr;
                            need_data_r <= cmd_need_data;
                            mcast_cmds_r <= mcast_cmds_r + 32'd1;
                        end
                    end else begin
                        // Multicast packet mode: emit single snoop with full tgt_mask
                        logic [3:0] first_idx;
                        logic       first_ok;
                        first_ok            = found_lsb(cmd_tgt_mask, first_idx);
                        snp_out_r.valid     <= first_ok;
                        snp_out_r.txn_id    <= cmd_txn_id;
                        snp_out_r.tgt_node  <= {1'b0, first_idx};
                        snp_out_r.tgt_mask  <= cmd_tgt_mask;
                        snp_out_r.snp_op    <= cmd_snp_op;
                        snp_out_r.addr      <= cmd_addr;
                        snp_out_r.need_data <= cmd_need_data;
                        snoops_emitted_r    <= snoops_emitted_r + 32'd1;
                        mcast_cmds_r        <= mcast_cmds_r + 32'd1;
                    end
                end
            end
        end
    end

endmodule
