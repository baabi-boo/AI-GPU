// SPDX-License-Identifier: Apache-2.0
// Joins a paid original stock group failure with independently paid exact
// role seals. This is not group retirement and does not change source state.
module VX_dxa_stock_failure_provenance (
    input wire clk,
    input wire reset,

    input wire bind_fire,
    input wire [31:0] bind_epoch,
    input wire [1:0][31:0] bind_seq,
    input wire [1:0] bind_phase,
    input wire retire_fire,
    input wire lease_live,
    input wire [31:0] lease_epoch,
    input wire [1:0][31:0] lease_seq,

    input wire [1:0] seal_fire,
    input wire [1:0][31:0] seal_epoch,
    input wire [1:0][31:0] seal_seq,
    input wire [1:0] lower_control_ok,

    input wire rsp_fire,
    input wire [31:0] rsp_epoch,
    input wire rsp_success,
    input wire [1:0] rsp_member_projected,
    input wire [1:0][31:0] rsp_member_seq,
    input wire [1:0][2:0] rsp_member_kind,
    input wire [1:0][7:0] rsp_member_status,
    input wire [1:0][31:0] rsp_member_bytes,
    input wire [31:0] rsp_raw_tag,
    input wire [2:0] rsp_raw_publish_status,
    input wire [7:0] rsp_raw_publish_committed_bytes,
    input wire rsp_raw_fetch_valid,
    input wire [2:0] rsp_raw_fetch_status,
    input wire [1:0] rsp_raw_fetch_meta_beats,
    input wire rsp_raw_child_valid,
    input wire [2:0] rsp_raw_agg_cta_mask,
    input wire [2:0] rsp_raw_agg_notified_mask,
    input wire [1:0] rsp_raw_agg_outcome,
    input wire [3:0] rsp_raw_agg_status,
    input wire [2:0] rsp_raw_agg_codec_status,
    input wire [2:0][31:0] rsp_raw_agg_bytes,
    input wire rsp_raw_lease_protocol_fault,

    output wire [1:0] ticket_valid,
    input wire [1:0] ticket_ready,
    output wire [31:0] ticket_epoch,
    output wire [1:0][31:0] ticket_seq,
    output wire [1:0] ticket_phase,
    output wire [1:0][31:0] ticket_bytes,
    output wire [1:0] scope_live,
    output logic fault
);
    localparam logic [2:0] TRANSFER = 3'd3;
    localparam logic [7:0] MEDIA = 8'h03;
    localparam logic [2:0] SELECTED = 3'b101;

    logic active_q, paid_q, seen_rsp_q, paid_success_q;
    logic [31:0] epoch_q;
    logic [1:0][31:0] seq_q, bytes_q;
    logic [1:0] phase_q, sealed_q, offered_q, spent_q, enabled_q;
    wire lease_exact = active_q && lease_live && lease_epoch == epoch_q
                    && lease_seq == seq_q;
    wire bind_ok = !active_q && bind_epoch != 0 && bind_seq[0] != 0
                && bind_seq[1] != 0;
    wire expected_payment = lease_exact && !seen_rsp_q && rsp_epoch == epoch_q;
    wire raw_member_bytes = rsp_raw_agg_bytes[0] == rsp_member_bytes[0]
                         && rsp_raw_agg_bytes[1] == 0
                         && rsp_raw_agg_bytes[2] == rsp_member_bytes[1];
    wire paid_failure = !rsp_success && (&rsp_member_projected)
                     && rsp_member_seq == seq_q
                     && rsp_member_kind == {2{TRANSFER}}
                     && rsp_member_status == {2{MEDIA}}
                     && rsp_raw_tag == epoch_q && rsp_raw_publish_status == 0
                     && rsp_raw_publish_committed_bytes == 8'd128
                     && rsp_raw_fetch_valid && rsp_raw_fetch_status == 0
                     && rsp_raw_fetch_meta_beats == 2 && rsp_raw_child_valid
                     && rsp_raw_agg_cta_mask == SELECTED
                     && rsp_raw_agg_notified_mask == SELECTED
                     && rsp_raw_agg_outcome == 2'd2 && rsp_raw_agg_status == MEDIA[3:0]
                     && rsp_raw_agg_codec_status == 0 && raw_member_bytes
                     && !rsp_raw_lease_protocol_fault;
    wire retire_ok = lease_exact && seen_rsp_q && paid_success_q && !paid_q && !rsp_fire;

    wire [1:0] seal_match, expose, take;
    wire fault_now = (bind_fire && !bind_ok) || (rsp_fire && !expected_payment)
                  || (retire_fire && !retire_ok) || (|(seal_fire & ~seal_match))
                  || (active_q && !lease_exact);
    wire clean = !fault && !fault_now;
    for (genvar r = 0; r != 2; ++r) begin : g_role
        assign seal_match[r] = lease_exact && !sealed_q[r]
                            && seal_epoch[r] == epoch_q && seal_seq[r] == seq_q[r];
        assign expose[r] = !reset && lease_exact && clean && !retire_fire
                        && paid_q && sealed_q[r] && !spent_q[r] && lower_control_ok[r];
        assign ticket_valid[r] = !reset && (offered_q[r] || expose[r]);
        assign take[r] = ticket_valid[r] && ticket_ready[r];
        // Once an offered ticket loses a trusted lease, it remains a valid
        // handshake but it cannot reacquire write authority on restored pins.
        assign scope_live[r] = !reset && enabled_q[r] && lease_exact && clean
                            && !retire_fire && paid_q && sealed_q[r] && lower_control_ok[r];
    end
    assign ticket_epoch = epoch_q;
    assign ticket_seq = seq_q;
    assign ticket_phase = phase_q;
    assign ticket_bytes = bytes_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            active_q <= 1'b0;
            paid_q <= 1'b0;
            seen_rsp_q <= 1'b0;
            paid_success_q <= 1'b0;
            epoch_q <= '0;
            seq_q <= '0;
            bytes_q <= '0;
            phase_q <= '0;
            sealed_q <= '0;
            offered_q <= '0;
            spent_q <= '0;
            enabled_q <= '0;
            fault <= 1'b0;
        end else begin
            if (fault_now)
                fault <= 1'b1;

            if (bind_fire && bind_ok && clean) begin
                active_q <= 1'b1;
                epoch_q <= bind_epoch;
                seq_q <= bind_seq;
                phase_q <= bind_phase;
                enabled_q <= '1;
            end else if (retire_fire && retire_ok && clean) begin
                active_q <= 1'b0;
                seen_rsp_q <= 1'b0;
                paid_success_q <= 1'b0;
                sealed_q <= '0;
                enabled_q <= '0;
            end
            if (rsp_fire && expected_payment && clean) begin
                seen_rsp_q <= 1'b1;
                paid_success_q <= rsp_success;
                if (paid_failure) begin
                    paid_q <= 1'b1;
                    bytes_q <= rsp_member_bytes;
                end
            end
            if (!retire_fire)
                sealed_q <= sealed_q | (seal_fire & seal_match);
            offered_q <= ticket_valid & ~ticket_ready;
            spent_q <= spent_q | take;
            if (paid_q)
                enabled_q <= enabled_q & lower_control_ok & {2{lease_exact && clean}};
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $rose(paid_q) |-> $past(rsp_fire && expected_payment && paid_failure && clean));
    assert property (@(posedge clk) disable iff (reset)
        (|ticket_valid) |-> paid_q && seen_rsp_q && active_q);
    assert property (@(posedge clk) disable iff (reset)
        paid_q |=> paid_q && $stable({epoch_q, seq_q, phase_q, bytes_q}));
    for (genvar i = 0; i != 2; ++i) begin : g_assert_role
        assert property (@(posedge clk) disable iff (reset)
            ticket_valid[i] && !ticket_ready[i] |=> ticket_valid[i]);
        assert property (@(posedge clk) disable iff (reset)
            scope_live[i] |-> sealed_q[i] && paid_q && lease_exact);
    end
`endif
endmodule
