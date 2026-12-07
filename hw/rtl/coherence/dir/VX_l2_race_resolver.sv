// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_race_resolver (
    input  logic                                   clk,
    input  logic                                   reset,
    // Incoming bypassed request colliding with an active transient transaction
    input  logic                                   race_req_valid,
    output logic                                   race_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_req_t           race_req,
    // Active transaction context from MOESI FSM
    input  logic                                   fsm_busy,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] fsm_txn_id,
    input  VX_l2_moesi_pkg::l2_coh_req_t           fsm_active_req,
    input  VX_l2_moesi_pkg::moesi_dir_state_e      fsm_dir_state,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] fsm_owner_node,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] fsm_snoop_pend_mask,
    input  logic                                   fsm_ecc_ue_seen,
    // Synthetic ack output to VX_l2_ack_collector (resolves WB-vs-Snoop & Evict-vs-Snoop)
    output logic                                   synth_ack_valid,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] synth_ack_txn_id,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] synth_ack_src_node,
    output logic                                   synth_ack_has_data,
    output logic                                   synth_ack_dirty,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] synth_ack_data,
    output logic                                   synth_ack_poison,
    // Direct response to the racing requester (WB_ACK or NACK/upgrade-loser retry)
    output VX_l2_moesi_pkg::l2_coh_rsp_t           race_rsp_out,
    input  logic                                   race_rsp_ready,
    // Poison & state-override advisories to MOESI FSM
    output logic                                   fsm_force_poison,
    output logic                                   fsm_absorb_wb_data,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] fsm_wb_data_buf,
    output logic                                   fsm_upgrade_loser_nack,
    // Race & poison telemetry
    output logic [31:0]                            wb_snoop_races_out,
    output logic [31:0]                            upgrade_races_out,
    output logic [31:0]                            evict_snoop_races_out,
    output logic [31:0]                            poison_events_out
);

    import VX_l2_moesi_pkg::*;

    function automatic logic same_line(
        input logic [L2_PA_W-1:0] a,
        input logic [L2_PA_W-1:0] b
    );
        logic guard_zero;
        guard_zero = &{1'b0, a[6:0], b[6:0]};
        return guard_zero ? 1'b0 : (a[L2_PA_W-1:7] == b[L2_PA_W-1:7]);
    endfunction

    function automatic logic node_in_mask(
        input logic [L2_MAX_SHARERS-1:0] mask,
        input logic [L2_NODE_ID_W-1:0]   nid
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        return guard_zero ? 1'b0 : mask[nid[3:0]];
    endfunction

    function automatic logic is_dirty_wb(
        input coh_req_op_e op
    );
        return (op == COH_REQ_PUTM) || (op == COH_REQ_PUTO);
    endfunction

    function automatic logic is_clean_evict(
        input coh_req_op_e op
    );
        return (op == COH_REQ_PUTS) || (op == COH_REQ_PUTE);
    endfunction

    function automatic logic is_upgrade_req(
        input coh_req_op_e op
    );
        return (op == COH_REQ_UPGRADE);
    endfunction

    // Registered outputs (owned by race resolver)
    logic                      synth_ack_valid_r;
    logic [L2_TXN_ID_W-1:0]    synth_ack_txn_id_r;
    logic [L2_NODE_ID_W-1:0]   synth_ack_src_node_r;
    logic                      synth_ack_has_data_r;
    logic                      synth_ack_dirty_r;
    logic [L2_SECTOR_BITS-1:0] synth_ack_data_r;
    logic                      synth_ack_poison_r;

    l2_coh_rsp_t               race_rsp_out_r;
    logic                      fsm_force_poison_r;
    logic                      fsm_absorb_wb_data_r;
    logic [L2_SECTOR_BITS-1:0] fsm_wb_data_buf_r;
    logic                      fsm_upgrade_loser_nack_r;

    // Telemetry counters
    logic [31:0]               wb_snoop_races_r;
    logic [31:0]               upgrade_races_r;
    logic [31:0]               evict_snoop_races_r;
    logic [31:0]               poison_events_r;

    logic can_accept_race_w;
    assign can_accept_race_w = (~race_rsp_out_r.valid) || race_rsp_ready;
    assign race_req_ready    = can_accept_race_w;

    assign synth_ack_valid       = synth_ack_valid_r;
    assign synth_ack_txn_id      = synth_ack_txn_id_r;
    assign synth_ack_src_node    = synth_ack_src_node_r;
    assign synth_ack_has_data    = synth_ack_has_data_r;
    assign synth_ack_dirty       = synth_ack_dirty_r;
    assign synth_ack_data        = synth_ack_data_r;
    assign synth_ack_poison      = synth_ack_poison_r;

    assign race_rsp_out           = race_rsp_out_r;
    assign fsm_force_poison       = fsm_force_poison_r;
    assign fsm_absorb_wb_data     = fsm_absorb_wb_data_r;
    assign fsm_wb_data_buf        = fsm_wb_data_buf_r;
    assign fsm_upgrade_loser_nack = fsm_upgrade_loser_nack_r;

    assign wb_snoop_races_out    = wb_snoop_races_r;
    assign upgrade_races_out     = upgrade_races_r;
    assign evict_snoop_races_out = evict_snoop_races_r;
    assign poison_events_out     = poison_events_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            synth_ack_valid_r        <= 1'b0;
            synth_ack_txn_id_r       <= '0;
            synth_ack_src_node_r     <= '0;
            synth_ack_has_data_r     <= 1'b0;
            synth_ack_dirty_r        <= 1'b0;
            synth_ack_data_r         <= '0;
            synth_ack_poison_r       <= 1'b0;
            race_rsp_out_r           <= '0;
            fsm_force_poison_r       <= 1'b0;
            fsm_absorb_wb_data_r     <= 1'b0;
            fsm_wb_data_buf_r        <= '0;
            fsm_upgrade_loser_nack_r <= 1'b0;
            wb_snoop_races_r         <= 32'd0;
            upgrade_races_r          <= 32'd0;
            evict_snoop_races_r      <= 32'd0;
            poison_events_r          <= 32'd0;
        end else begin
            // Single-cycle pulse outputs clear unless re-asserted
            synth_ack_valid_r        <= 1'b0;
            fsm_absorb_wb_data_r     <= 1'b0;
            fsm_upgrade_loser_nack_r <= 1'b0;

            if (race_rsp_out_r.valid && race_rsp_ready) begin
                race_rsp_out_r.valid <= 1'b0;
            end

            // Track ECC-UE / poison escalation on active line
            if (fsm_busy && (fsm_ecc_ue_seen || (fsm_dir_state == DIR_ST_POISON) || fsm_active_req.poison)) begin
                if (!fsm_force_poison_r) begin
                    poison_events_r <= poison_events_r + 32'd1;
                end
                fsm_force_poison_r <= 1'b1;
            end else if (!fsm_busy) begin
                fsm_force_poison_r <= 1'b0;
            end

            if (race_req_valid && race_req_ready) begin
                logic line_match;
                logic src_snooped;
                logic src_was_owner;

                line_match    = fsm_busy && same_line(race_req.addr, fsm_active_req.addr);
                src_snooped   = node_in_mask(fsm_snoop_pend_mask, race_req.src_node);
                src_was_owner = (race_req.src_node == fsm_owner_node);

                if (race_req.poison || (line_match && fsm_ecc_ue_seen)) begin
                    // Case 4: Poison / ECC-UE propagation — poison directory line and respond ERR
                    fsm_force_poison_r        <= 1'b1;
                    poison_events_r           <= poison_events_r + 32'd1;
                    race_rsp_out_r.valid      <= 1'b1;
                    race_rsp_out_r.txn_id     <= race_req.txn_id;
                    race_rsp_out_r.src_node   <= '0;
                    race_rsp_out_r.dst_node   <= race_req.src_node;
                    race_rsp_out_r.rsp_op     <= COH_RSP_ERR;
                    race_rsp_out_r.grant_state <= MOESI_I;
                    race_rsp_out_r.addr       <= race_req.addr;
                    race_rsp_out_r.data       <= '0;
                    race_rsp_out_r.sector_mask <= race_req.sector_mask;
                    race_rsp_out_r.dirty      <= 1'b0;
                    race_rsp_out_r.ecc_ce     <= 1'b0;
                    race_rsp_out_r.ecc_ue     <= 1'b1;
                    race_rsp_out_r.poison     <= 1'b1;

                    if (line_match && src_snooped) begin
                        synth_ack_valid_r    <= 1'b1;
                        synth_ack_txn_id_r   <= fsm_txn_id;
                        synth_ack_src_node_r <= race_req.src_node;
                        synth_ack_has_data_r <= 1'b0;
                        synth_ack_dirty_r    <= 1'b0;
                        synth_ack_data_r     <= '0;
                        synth_ack_poison_r   <= 1'b1;
                    end
                end else if (line_match && is_dirty_wb(race_req.op) && (src_snooped || src_was_owner)) begin
                    // Case 1: Snoop-vs-Writeback race
                    // Owner sent PutM/PutO while directory has an outstanding snoop to that owner.
                    // Absorb the WB payload as the snoop response and acknowledge the WB cleanly.
                    synth_ack_valid_r    <= 1'b1;
                    synth_ack_txn_id_r   <= fsm_txn_id;
                    synth_ack_src_node_r <= race_req.src_node;
                    synth_ack_has_data_r <= 1'b1;
                    synth_ack_dirty_r    <= 1'b1;
                    synth_ack_data_r     <= race_req.wdata;
                    synth_ack_poison_r   <= race_req.poison;

                    fsm_absorb_wb_data_r <= 1'b1;
                    fsm_wb_data_buf_r    <= race_req.wdata;

                    race_rsp_out_r.valid       <= 1'b1;
                    race_rsp_out_r.txn_id      <= race_req.txn_id;
                    race_rsp_out_r.src_node    <= '0;
                    race_rsp_out_r.dst_node    <= race_req.src_node;
                    race_rsp_out_r.rsp_op      <= COH_RSP_WB_ACK;
                    race_rsp_out_r.grant_state <= MOESI_I;
                    race_rsp_out_r.addr        <= race_req.addr;
                    race_rsp_out_r.data        <= '0;
                    race_rsp_out_r.sector_mask <= race_req.sector_mask;
                    race_rsp_out_r.dirty       <= 1'b0;
                    race_rsp_out_r.ecc_ce      <= 1'b0;
                    race_rsp_out_r.ecc_ue      <= 1'b0;
                    race_rsp_out_r.poison      <= 1'b0;

                    wb_snoop_races_r <= wb_snoop_races_r + 32'd1;
                end else if (line_match && is_clean_evict(race_req.op) && src_snooped) begin
                    // Case 3: Eviction-vs-Snoop race
                    // Sharer silently evicted (PutS/PutE) while invalidation/probe was in flight.
                    // Convert early eviction into synthetic ack completion and reply WB_ACK.
                    synth_ack_valid_r    <= 1'b1;
                    synth_ack_txn_id_r   <= fsm_txn_id;
                    synth_ack_src_node_r <= race_req.src_node;
                    synth_ack_has_data_r <= 1'b0;
                    synth_ack_dirty_r    <= 1'b0;
                    synth_ack_data_r     <= '0;
                    synth_ack_poison_r   <= 1'b0;

                    race_rsp_out_r.valid       <= 1'b1;
                    race_rsp_out_r.txn_id      <= race_req.txn_id;
                    race_rsp_out_r.src_node    <= '0;
                    race_rsp_out_r.dst_node    <= race_req.src_node;
                    race_rsp_out_r.rsp_op      <= COH_RSP_WB_ACK;
                    race_rsp_out_r.grant_state <= MOESI_I;
                    race_rsp_out_r.addr        <= race_req.addr;
                    race_rsp_out_r.data        <= '0;
                    race_rsp_out_r.sector_mask <= race_req.sector_mask;
                    race_rsp_out_r.dirty       <= 1'b0;
                    race_rsp_out_r.ecc_ce      <= 1'b0;
                    race_rsp_out_r.ecc_ue      <= 1'b0;
                    race_rsp_out_r.poison      <= 1'b0;

                    evict_snoop_races_r <= evict_snoop_races_r + 32'd1;
                end else if (line_match && is_upgrade_req(race_req.op) &&
                             ((fsm_active_req.op == COH_REQ_UPGRADE) || (fsm_active_req.op == COH_REQ_GETM))) begin
                    // Case 2: Concurrent Upgrade (S->M) race
                    // Winner holds the line; loser receives COH_RSP_NACK so it retries as ReadUnique/GetM
                    // and its pending invalidation ack is satisfied cleanly.
                    fsm_upgrade_loser_nack_r <= 1'b1;

                    race_rsp_out_r.valid       <= 1'b1;
                    race_rsp_out_r.txn_id      <= race_req.txn_id;
                    race_rsp_out_r.src_node    <= '0;
                    race_rsp_out_r.dst_node    <= race_req.src_node;
                    race_rsp_out_r.rsp_op      <= COH_RSP_NACK;
                    race_rsp_out_r.grant_state <= MOESI_I;
                    race_rsp_out_r.addr        <= race_req.addr;
                    race_rsp_out_r.data        <= '0;
                    race_rsp_out_r.sector_mask <= race_req.sector_mask;
                    race_rsp_out_r.dirty       <= 1'b0;
                    race_rsp_out_r.ecc_ce      <= 1'b0;
                    race_rsp_out_r.ecc_ue      <= 1'b0;
                    race_rsp_out_r.poison      <= 1'b0;

                    if (src_snooped) begin
                        synth_ack_valid_r    <= 1'b1;
                        synth_ack_txn_id_r   <= fsm_txn_id;
                        synth_ack_src_node_r <= race_req.src_node;
                        synth_ack_has_data_r <= 1'b0;
                        synth_ack_dirty_r    <= 1'b0;
                        synth_ack_data_r     <= '0;
                        synth_ack_poison_r   <= 1'b0;
                    end

                    upgrade_races_r <= upgrade_races_r + 32'd1;
                end else begin
                    // No path accepted data. A dirty owner must retain the
                    // line and retry or supply it to the outstanding snoop;
                    // acknowledging an unmatched writeback loses its data.
                    race_rsp_out_r.valid       <= 1'b1;
                    race_rsp_out_r.txn_id      <= race_req.txn_id;
                    race_rsp_out_r.src_node    <= '0;
                    race_rsp_out_r.dst_node    <= race_req.src_node;
                    race_rsp_out_r.rsp_op      <= (is_upgrade_req(race_req.op) || is_dirty_wb(race_req.op))
                                                 ? COH_RSP_NACK : COH_RSP_WB_ACK;
                    race_rsp_out_r.grant_state <= MOESI_I;
                    race_rsp_out_r.addr        <= race_req.addr;
                    race_rsp_out_r.data        <= '0;
                    race_rsp_out_r.sector_mask <= race_req.sector_mask;
                    race_rsp_out_r.dirty       <= 1'b0;
                    race_rsp_out_r.ecc_ce      <= 1'b0;
                    race_rsp_out_r.ecc_ue      <= 1'b0;
                    race_rsp_out_r.poison      <= 1'b0;
                end
            end
        end
    end

    `UNUSED_VAR (race_req.src_node[L2_NODE_ID_W-1:4])
    `UNUSED_VAR (race_req.src_die)
    `UNUSED_VAR (race_req.amo_op)
    `UNUSED_VAR (race_req.dtype)
    `UNUSED_VAR (race_req.addr[6:0])
    `UNUSED_VAR (race_req.cmp_data)
    `UNUSED_VAR (race_req.mig_part_id)
    `UNUSED_VAR (race_req.qos)
    `UNUSED_VAR (race_req.valid)
    `UNUSED_VAR (fsm_active_req.valid)
    `UNUSED_VAR (fsm_active_req.txn_id)
    `UNUSED_VAR (fsm_active_req.src_node)
    `UNUSED_VAR (fsm_active_req.src_die)
    `UNUSED_VAR (fsm_active_req.amo_op)
    `UNUSED_VAR (fsm_active_req.dtype)
    `UNUSED_VAR (fsm_active_req.addr[6:0])
    `UNUSED_VAR (fsm_active_req.sector_mask)
    `UNUSED_VAR (fsm_active_req.wdata)
    `UNUSED_VAR (fsm_active_req.cmp_data)
    `UNUSED_VAR (fsm_active_req.mig_part_id)
    `UNUSED_VAR (fsm_active_req.qos)

endmodule
