// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"
module VX_ucie_sva_monitors
    import VX_ucie_pkg::*;
#(
    parameter int RETRY_ENTRIES = UCIE_SIM_RETRY_ENTRIES,
    parameter int MAX_STALL_CYC = 2048
) (
    input  logic                 clk,
    input  logic                 reset,
    input  logic                 link_enable,
    // FDI interface
    input  ucie_fdi_flit_t       fdi_tx_in,
    input  logic                 fdi_tx_ready,
    input  ucie_fdi_flit_t       fdi_rx_out,
    input  logic                 fdi_rx_ready,
    // RDI PHY interface
    input  ucie_rdi_flit_t       rdi_tx_out,
    input  logic                 rdi_tx_ready,
    input  ucie_rdi_flit_t       rdi_rx_in,
    input  logic                 rdi_rx_ready,
    // Sideband interface
    input  ucie_sb_pkt_t         sb_tx_out,
    input  ucie_sb_pkt_t         sb_rx_in,
    // Link status & telemetry
    input  ucie_link_status_t    link_status_out,
    input  ucie_perf_cnt_t       perf_cnt_out
);
    function automatic logic ltssm_state_valid(input ucie_ltssm_state_e st);
        return (st <= UCIE_LTSSM_DISABLED);
    endfunction

    logic              prev_valid_q;
    logic              prev_reset_q;
    ucie_fdi_flit_t    prev_fdi_rx_q;
    logic              prev_fdi_rx_rdy_q;
    ucie_rdi_flit_t    prev_rdi_tx_q;
    logic              prev_rdi_tx_rdy_q;
    ucie_link_status_t prev_status_q;
    ucie_perf_cnt_t    prev_perf_q;
    logic [15:0]       fdi_rx_stall_q;
    logic [15:0]       rdi_tx_stall_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_valid_q      <= 1'b0;
            prev_reset_q      <= 1'b1;
            prev_fdi_rx_q     <= '0;
            prev_fdi_rx_rdy_q <= 1'b0;
            prev_rdi_tx_q     <= '0;
            prev_rdi_tx_rdy_q <= 1'b0;
            prev_status_q     <= '0;
            prev_perf_q       <= '0;
            fdi_rx_stall_q    <= 16'd0;
            rdi_tx_stall_q    <= 16'd0;
        end else begin
            prev_valid_q      <= 1'b1;
            prev_reset_q      <= reset;
            prev_fdi_rx_q     <= fdi_rx_out;
            prev_fdi_rx_rdy_q <= fdi_rx_ready;
            prev_rdi_tx_q     <= rdi_tx_out;
            prev_rdi_tx_rdy_q <= rdi_tx_ready;
            prev_status_q     <= link_status_out;
            prev_perf_q       <= perf_cnt_out;

            if (fdi_rx_out.valid && !fdi_rx_ready) begin
                if (fdi_rx_stall_q != 16'hFFFF) fdi_rx_stall_q <= fdi_rx_stall_q + 16'd1;
            end else begin
                fdi_rx_stall_q <= 16'd0;
            end

            if (rdi_tx_out.valid && !rdi_tx_ready) begin
                if (rdi_tx_stall_q != 16'hFFFF) rdi_tx_stall_q <= rdi_tx_stall_q + 16'd1;
            end else begin
                rdi_tx_stall_q <= 16'd0;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (!reset && prev_valid_q && !prev_reset_q) begin
            // 1. No X/Z on UCIe outputs
            assert (!$isunknown({fdi_tx_ready, fdi_rx_out.valid, rdi_tx_out.valid, rdi_rx_ready, sb_tx_out.valid}))
                else $error("VX_ucie_sva_monitors: X/Z on UCIe control outputs");
            assert (!$isunknown(link_status_out))
                else $error("VX_ucie_sva_monitors: X/Z on link_status_out");
            assert (!$isunknown(perf_cnt_out))
                else $error("VX_ucie_sva_monitors: X/Z on perf_cnt_out");

            if (fdi_rx_out.valid) begin
                assert (!$isunknown(fdi_rx_out))
                    else $error("VX_ucie_sva_monitors: X/Z on fdi_rx_out payload");
            end
            if (rdi_tx_out.valid) begin
                assert (!$isunknown(rdi_tx_out))
                    else $error("VX_ucie_sva_monitors: X/Z on rdi_tx_out payload");
            end
            if (sb_tx_out.valid) begin
                assert (!$isunknown(sb_tx_out))
                    else $error("VX_ucie_sva_monitors: X/Z on sb_tx_out payload");
            end

            // 2. LTSSM valid state encoding & operational-in-ACTIVE invariants
            assert (ltssm_state_valid(link_status_out.ltssm_state))
                else $error("VX_ucie_sva_monitors: illegal LTSSM state=%0d", link_status_out.ltssm_state);

            if (link_status_out.link_up) begin
                assert (link_status_out.ltssm_state == UCIE_LTSSM_ACTIVE)
                    else $error("VX_ucie_sva_monitors: link_up asserted outside ACTIVE (state=%0d)", link_status_out.ltssm_state);
                assert (ucie_ltssm_is_operational(link_status_out.ltssm_state))
                    else $error("VX_ucie_sva_monitors: link_up asserted in non-operational state");
            end

            if (link_status_out.ltssm_state == UCIE_LTSSM_ACTIVE) begin
                assert (link_status_out.link_up)
                    else $error("VX_ucie_sva_monitors: ACTIVE state without link_up");
                assert (!link_status_out.fatal_link_err)
                    else $error("VX_ucie_sva_monitors: fatal_link_err asserted in ACTIVE");
            end

            if (!link_enable) begin
                assert (!link_status_out.link_up)
                    else $error("VX_ucie_sva_monitors: link_up asserted while link_enable=0");
            end

            // 3. FDI traffic gated by link_up and retry occupancy bounded
            if (fdi_tx_ready) begin
                assert (link_status_out.link_up)
                    else $error("VX_ucie_sva_monitors: fdi_tx_ready asserted while link_up=0");
            end
            assert (int'(link_status_out.retry_occupancy) <= RETRY_ENTRIES)
                else $error("VX_ucie_sva_monitors: retry_occupancy=%0d exceeds %0d",
                            link_status_out.retry_occupancy, RETRY_ENTRIES);

            // 4. RDI chunk index, framing, & ACK/NAK mutual exclusion
            if (rdi_tx_out.valid) begin
                assert (!(rdi_tx_out.is_ack && rdi_tx_out.is_nak))
                    else $error("VX_ucie_sva_monitors: rdi_tx_out ACK and NAK simultaneously asserted");
                if (!rdi_tx_out.is_idle && !rdi_tx_out.is_ack && !rdi_tx_out.is_nak) begin
                    if (rdi_tx_out.chunk_idx == 2'd0) begin
                        assert (rdi_tx_out.sop)
                            else $error("VX_ucie_sva_monitors: chunk 0 missing sop");
                    end
                    if (rdi_tx_out.chunk_idx == 2'd3) begin
                        assert (rdi_tx_out.eop)
                            else $error("VX_ucie_sva_monitors: chunk 3 missing eop");
                    end
                end
            end

            // Sequence span conservation against retry occupancy
            if (link_status_out.link_up) begin
                assert (8'(link_status_out.tx_next_seq - link_status_out.tx_ack_seq) == link_status_out.retry_occupancy)
                    else $error("VX_ucie_sva_monitors: seq span != retry_occupancy");
            end

            // Sideband TX valid message legality
            if (sb_tx_out.valid) begin
                assert (int'(sb_tx_out.msg) <= int'(UCIE_SB_RETRAIN_REQ))
                    else $error("VX_ucie_sva_monitors: illegal sb_tx_out msg");
            end

            // 5. Handshake stability across backpressure
            if (prev_fdi_rx_q.valid && !prev_fdi_rx_rdy_q) begin
                assert (fdi_rx_out.valid && (fdi_rx_out == prev_fdi_rx_q))
                    else $error("VX_ucie_sva_monitors: fdi_rx_out mutated under stall");
            end
            if (prev_rdi_tx_q.valid && !prev_rdi_tx_rdy_q && prev_status_q.link_up && link_status_out.link_up) begin
                assert (rdi_tx_out.valid && (rdi_tx_out == prev_rdi_tx_q))
                    else $error("VX_ucie_sva_monitors: rdi_tx_out mutated under stall");
            end

            // 6. Telemetry counter monotonicity
            assert (perf_cnt_out.flits_tx >= prev_perf_q.flits_tx)
                else $error("VX_ucie_sva_monitors: flits_tx decreased");
            assert (perf_cnt_out.flits_rx >= prev_perf_q.flits_rx)
                else $error("VX_ucie_sva_monitors: flits_rx decreased");
            assert (perf_cnt_out.crc_errors >= prev_perf_q.crc_errors)
                else $error("VX_ucie_sva_monitors: crc_errors decreased");
            assert (perf_cnt_out.nak_sent >= prev_perf_q.nak_sent)
                else $error("VX_ucie_sva_monitors: nak_sent decreased");
            assert (perf_cnt_out.nak_recv >= prev_perf_q.nak_recv)
                else $error("VX_ucie_sva_monitors: nak_recv decreased");
            assert (perf_cnt_out.replay_events >= prev_perf_q.replay_events)
                else $error("VX_ucie_sva_monitors: replay_events decreased");
            assert (perf_cnt_out.retrain_events >= prev_perf_q.retrain_events)
                else $error("VX_ucie_sva_monitors: retrain_events decreased");
            assert (perf_cnt_out.credit_stalls >= prev_perf_q.credit_stalls)
                else $error("VX_ucie_sva_monitors: credit_stalls decreased");

            if (MAX_STALL_CYC > 0) begin
                assert (int'(fdi_rx_stall_q) < MAX_STALL_CYC)
                    else $error("VX_ucie_sva_monitors: fdi_rx_out stalled >= %0d", MAX_STALL_CYC);
                assert (int'(rdi_tx_stall_q) < MAX_STALL_CYC)
                    else $error("VX_ucie_sva_monitors: rdi_tx_out stalled >= %0d", MAX_STALL_CYC);
            end
        end
    end

`ifdef ASSERTIONS
    property p_ltssm_state_valid;
        @(posedge clk) disable iff (reset)
        ltssm_state_valid(link_status_out.ltssm_state);
    endproperty
    a_ltssm_state_valid: assert property (p_ltssm_state_valid)
        else $error("VX_ucie_sva_monitors: SVA illegal LTSSM state");

    property p_link_up_implies_active;
        @(posedge clk) disable iff (reset)
        link_status_out.link_up |-> (link_status_out.ltssm_state == UCIE_LTSSM_ACTIVE);
    endproperty
    a_link_up_implies_active: assert property (p_link_up_implies_active)
        else $error("VX_ucie_sva_monitors: SVA link_up outside ACTIVE");

    property p_fdi_rx_stable;
        @(posedge clk) disable iff (reset)
        (fdi_rx_out.valid && !fdi_rx_ready) |=> (fdi_rx_out.valid && $stable(fdi_rx_out));
    endproperty
    a_fdi_rx_stable: assert property (p_fdi_rx_stable)
        else $error("VX_ucie_sva_monitors: SVA fdi_rx_out unstable");

    property p_retry_occ_bound;
        @(posedge clk) disable iff (reset)
        int'(link_status_out.retry_occupancy) <= RETRY_ENTRIES;
    endproperty
    a_retry_occ_bound: assert property (p_retry_occ_bound)
        else $error("VX_ucie_sva_monitors: SVA retry occupancy OOB");

    property p_fdi_tx_rdy_gated;
        @(posedge clk) disable iff (reset)
        fdi_tx_ready |-> link_status_out.link_up;
    endproperty
    a_fdi_tx_rdy_gated: assert property (p_fdi_tx_rdy_gated)
        else $error("VX_ucie_sva_monitors: SVA fdi_tx_ready while link down");

    property p_rdi_ack_nak_mutex;
        @(posedge clk) disable iff (reset)
        rdi_tx_out.valid |-> !(rdi_tx_out.is_ack && rdi_tx_out.is_nak);
    endproperty
    a_rdi_ack_nak_mutex: assert property (p_rdi_ack_nak_mutex)
        else $error("VX_ucie_sva_monitors: SVA ACK/NAK simultaneous");
`endif

    `UNUSED_VAR (fdi_tx_in)
    `UNUSED_VAR (rdi_rx_in)
    `UNUSED_VAR (sb_rx_in)
    `UNUSED_VAR (prev_status_q)
    `UNUSED_VAR (prev_perf_q.remote_fwd_reqs)

endmodule
