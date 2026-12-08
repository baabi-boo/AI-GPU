// SPDX-License-Identifier: Apache-2.0
//
// Join one prepared host loan to the real guarded stock-pair bind.
// The job packet is opaque to the route; a trusted structural preflight
// checks it at the integration boundary, never substitutes for a loan.
// No result is manufactured here. Only an exact paid successful native
// receipt and actual paired stock retirement can authorize a later release.
module VX_dxa_v2_guarded_host_loan_pair_bind #(
    parameter integer JOB_BITS = 1,
    parameter integer COUNT_WIDTH = 19,
    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000
) (
    input wire clk,
    input wire reset,

    input  wire                        bind_valid,
    output wire                        bind_ready,
    input  wire                        bind_context_ok,
    input  wire [31:0]                 bind_epoch,
    input  wire [1:0][31:0]            bind_seq,
    input  wire [COUNT_WIDTH-1:0]      bind_expected_bytes,
    input  wire [JOB_BITS-1:0]         bind_job,

    output wire                        fill_bind_valid,
    input  wire                        fill_bind_ready,
    output wire [31:0]                 fill_bind_epoch,
    input  wire                        fill_source_prepared,
    input  wire                        fill_lease_active,
    input  wire [31:0]                 fill_lease_epoch,
    input  wire                        fill_quarantined,
    input  wire                        fill_release_fire,

    input  wire                        loan_valid,
    output wire                        loan_ready,
    input  wire [31:0]                 loan_epoch,
    input  wire [31:0]                 loan_source_base,
    input  wire [31:0]                 loan_source_end,
    output wire                        loan_release_valid,
    input  wire                        loan_release_ready,
    output wire [31:0]                 loan_release_epoch,

    output wire                        tile_bind_valid,
    input  wire                        tile_bind_ready,
    output wire [31:0]                 tile_bind_epoch,
    output wire [JOB_BITS-1:0]         tile_bind_job,
    input  wire                        tile_lease_active,
    input  wire [31:0]                 tile_lease_epoch,
    input  wire [1:0][31:0]            tile_lease_seq,
    input  wire                        tile_fault,
    input  wire [1:0]                  tile_program_acked,
    input  wire [1:0]                  tile_owner_drained,
    input  wire [1:0]                  tile_lane_sealed,
    input  wire                        tile_group_retire_fire,

    input  wire                        tile_rsp_fire,
    input  wire [31:0]                 tile_rsp_epoch,
    input  wire                        tile_rsp_success,
    input  wire [1:0][31:0]            tile_rsp_member_seq,
    input  wire [1:0][2:0]             tile_rsp_member_kind,
    input  wire [1:0][7:0]             tile_rsp_member_status,
    input  wire [1:0][31:0]            tile_rsp_member_bytes,
    input  wire [1:0]                  tile_rsp_member_projected,
    input  wire [31:0]                 tile_rsp_raw_tag,
    input  wire [2:0]                  tile_rsp_raw_publish_status,
    input  wire [7:0]                  tile_rsp_raw_publish_committed_bytes,
    input  wire                        tile_rsp_raw_fetch_valid,
    input  wire [2:0]                  tile_rsp_raw_fetch_status,
    input  wire [1:0]                  tile_rsp_raw_fetch_meta_beats,
    input  wire                        tile_rsp_raw_child_valid,
    input  wire [2:0]                  tile_rsp_raw_agg_cta_mask,
    input  wire [2:0]                  tile_rsp_raw_agg_notified_mask,
    input  wire [1:0]                  tile_rsp_raw_agg_outcome,
    input  wire [3:0]                  tile_rsp_raw_agg_status,
    input  wire [2:0]                  tile_rsp_raw_agg_codec_status,
    input  wire [2:0][COUNT_WIDTH-1:0] tile_rsp_raw_agg_bytes,
    input  wire                        tile_rsp_raw_lease_protocol_fault,

    output wire                        adapter_active,
    output wire [31:0]                 adapter_epoch,
    output wire                        adapter_quarantined,
    output logic                       adapter_protocol_fault,
    output wire                        adapter_transport_fault
);
    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd64;
    localparam bit SHAPE_OK = JOB_BITS >= 1 && COUNT_WIDTH >= 1 && COUNT_WIDTH <= 32
                           && SOURCE_BASE[5:0] == 0 && SOURCE_END <= 33'h08000_0000;
    if (!SHAPE_OK) begin : g_bad_loan_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_host_loan_pair_bind: invalid loan geometry");
    end

    typedef enum logic [2:0] {
        IDLE, LIVE, WAIT_TILE_RETIRE, CHECK_TILE_CLEAR, OFFER_RELEASE, WAIT_FILL_RELEASE, CLEAR, PARKED
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [1:0][31:0] seq_q;
    logic [COUNT_WIDTH-1:0] expected_q;
    logic fill_offer_held_q, tile_offer_held_q, release_offer_held_q;
    logic [31:0] held_epoch_q;
    logic [1:0][31:0] held_seq_q;
    logic [COUNT_WIDTH-1:0] held_expected_q;
    logic [JOB_BITS-1:0] held_job_q;

    wire fill_owned = fill_lease_active && fill_lease_epoch == epoch_q;
    wire tile_owned = tile_lease_active && tile_lease_epoch == epoch_q && tile_lease_seq == seq_q;
    wire final_drains = (&tile_program_acked) && (&tile_owner_drained) && (&tile_lane_sealed);
    wire receipt_owned = tile_owned && tile_rsp_epoch == epoch_q && tile_rsp_raw_tag == epoch_q
                      && tile_rsp_member_seq == seq_q;
    wire receipt_positive = tile_rsp_raw_publish_status == 0
                         && tile_rsp_raw_publish_committed_bytes == 8'd128
                         && tile_rsp_raw_fetch_valid && tile_rsp_raw_fetch_status == 0
                         && tile_rsp_raw_fetch_meta_beats == 2 && tile_rsp_raw_child_valid
                         && tile_rsp_raw_agg_cta_mask == 3'b101 && tile_rsp_raw_agg_notified_mask == 3'b101
                         && tile_rsp_raw_agg_outcome == 0 && tile_rsp_raw_agg_status == 0
                         && tile_rsp_raw_agg_codec_status == 0
                         && tile_rsp_raw_agg_bytes == {expected_q, {COUNT_WIDTH{1'b0}}, expected_q}
                         && !tile_rsp_raw_lease_protocol_fault
                         && (&tile_rsp_member_projected) && tile_rsp_member_kind == '0
                         && tile_rsp_member_status == '0
                         && tile_rsp_member_bytes == {32'(expected_q), 32'(expected_q)};

    // This current conclusion is independent of P95 READY/result/fault.
    // It may safely close the lender's existing release check even on
    // its decisive edge. Loan-side violations only feed back after a
    // clock, since P95's loan VALID itself depends on transport health.
    wire tile_owned_phase = state_q == LIVE || state_q == WAIT_TILE_RETIRE;
    wire tile_clear_phase = state_q == OFFER_RELEASE || state_q == WAIT_FILL_RELEASE || state_q == CLEAR;
    wire tile_fault_now = !reset && (
        (tile_owned_phase && !tile_owned)
        || ((state_q == IDLE || tile_clear_phase) && tile_lease_active)
        || (state_q == CHECK_TILE_CLEAR && tile_lease_active && !tile_owned)
        || (tile_rsp_fire && (state_q != LIVE || !receipt_owned || (tile_rsp_success && !receipt_positive)))
        || (tile_group_retire_fire && (state_q != WAIT_TILE_RETIRE || !tile_owned || !final_drains)));
    assign adapter_transport_fault = !reset && (tile_fault || tile_fault_now
                                                || adapter_protocol_fault || state_q == PARKED);
    wire unsafe = adapter_transport_fault || fill_quarantined;

    // Remember the first exposed lender bind, even if no prepared loan
    // is offered yet. Then remember a second, independent, tile grant.
    // A previously held VALID is not subject to a later health gate.
    wire fresh_context = SHAPE_OK && bind_context_ok && bind_epoch != 0
                      && bind_seq[0] != bind_seq[1] && bind_expected_bytes != 0;
    assign fill_bind_valid = !reset && state_q == IDLE
                          && (fill_offer_held_q || (bind_valid && fresh_context && !unsafe));
    assign fill_bind_epoch = fill_offer_held_q ? held_epoch_q : bind_epoch;
    wire [1:0][31:0] candidate_seq = fill_offer_held_q ? held_seq_q : bind_seq;
    wire [COUNT_WIDTH-1:0] candidate_expected = fill_offer_held_q ? held_expected_q : bind_expected_bytes;
    assign tile_bind_job = fill_offer_held_q ? held_job_q : bind_job;
    assign tile_bind_epoch = fill_bind_epoch;

    wire loan_exact = loan_epoch == fill_bind_epoch && loan_source_base == SOURCE_BASE
                   && loan_source_end == SOURCE_END[31:0] && fill_source_prepared
                   && fill_lease_active && fill_lease_epoch == fill_bind_epoch;
    wire route_open = !reset && state_q == IDLE && fill_bind_valid && bind_valid && loan_valid
                   && loan_exact && (tile_offer_held_q || !unsafe);
    assign tile_bind_valid = route_open;
    assign loan_ready = route_open && tile_bind_ready;
    wire joint_bind = loan_valid && loan_ready;
    assign bind_ready = !reset && fill_bind_ready;

    wire fill_owned_phase = tile_owned_phase || state_q == CHECK_TILE_CLEAR
                         || state_q == OFFER_RELEASE || state_q == WAIT_FILL_RELEASE;
    wire loan_fault_now = !reset && (
        (loan_valid && (state_q != IDLE || !fill_bind_valid || !loan_exact))
        || (fill_owned_phase && !fill_owned)
        || (fill_release_fire && state_q != WAIT_FILL_RELEASE));
    assign loan_release_valid = !reset && state_q == OFFER_RELEASE
                             && (release_offer_held_q || (!adapter_transport_fault && fill_owned
                                                        && !tile_lease_active));
    assign loan_release_epoch = loan_release_valid ? epoch_q : '0;
    wire release_take = loan_release_valid && loan_release_ready;
    assign adapter_active = !reset && state_q != IDLE;
    assign adapter_epoch = adapter_active ? epoch_q : '0;
    assign adapter_quarantined = !reset && (unsafe || loan_fault_now);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            epoch_q <= '0;
            seq_q <= '0;
            expected_q <= '0;
            fill_offer_held_q <= 1'b0;
            tile_offer_held_q <= 1'b0;
            release_offer_held_q <= 1'b0;
            held_epoch_q <= '0;
            held_seq_q <= '0;
            held_expected_q <= '0;
            held_job_q <= '0;
            adapter_protocol_fault <= 1'b0;
        end else begin
            if (loan_fault_now || tile_fault_now)
                adapter_protocol_fault <= 1'b1;
            if (fill_bind_valid && !fill_bind_ready && !fill_offer_held_q) begin
                fill_offer_held_q <= 1'b1;
                held_epoch_q <= bind_epoch;
                held_seq_q <= bind_seq;
                held_expected_q <= bind_expected_bytes;
                held_job_q <= bind_job;
            end
            if (tile_bind_valid && !tile_bind_ready)
                tile_offer_held_q <= 1'b1;
            if (loan_release_valid && !loan_release_ready)
                release_offer_held_q <= 1'b1;

            case (state_q)
                IDLE: if (joint_bind) begin
                    epoch_q <= fill_bind_epoch;
                    seq_q <= candidate_seq;
                    expected_q <= candidate_expected;
                    fill_offer_held_q <= 1'b0;
                    tile_offer_held_q <= 1'b0;
                    state_q <= LIVE;
                end
                LIVE: if (tile_rsp_fire) begin
                    if (receipt_owned && tile_rsp_success && receipt_positive && !unsafe)
                        state_q <= WAIT_TILE_RETIRE;
                    else
                        state_q <= PARKED;
                end
                WAIT_TILE_RETIRE: if (tile_group_retire_fire) begin
                    if (tile_owned && final_drains && !unsafe)
                        state_q <= CHECK_TILE_CLEAR;
                    else
                        state_q <= PARKED;
                end
                CHECK_TILE_CLEAR: if (!tile_lease_active && fill_owned && !unsafe)
                    state_q <= OFFER_RELEASE;
                OFFER_RELEASE: if (release_take) begin
                    release_offer_held_q <= 1'b0;
                    state_q <= WAIT_FILL_RELEASE;
                end
                WAIT_FILL_RELEASE: if (fill_release_fire) begin
                    if (fill_owned && !tile_lease_active && !unsafe)
                        state_q <= CLEAR;
                    else
                        state_q <= PARKED;
                end
                CLEAR: if (!fill_lease_active && !tile_lease_active && !unsafe)
                    state_q <= IDLE;
                PARKED: ;
                default: begin
                    state_q <= PARKED;
                    adapter_protocol_fault <= 1'b1;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        (bind_valid && bind_ready) == joint_bind
        && (fill_bind_valid && fill_bind_ready) == joint_bind
        && (tile_bind_valid && tile_bind_ready) == joint_bind);
    assert property (@(posedge clk) disable iff (reset)
        bind_valid && !bind_ready |=> bind_valid
        && $stable({bind_context_ok, bind_epoch, bind_seq, bind_expected_bytes, bind_job}));
    assert property (@(posedge clk) disable iff (reset)
        fill_bind_valid && !fill_bind_ready |=> fill_bind_valid && $stable(fill_bind_epoch));
    assert property (@(posedge clk) disable iff (reset)
        tile_bind_valid && !tile_bind_ready |=> tile_bind_valid && $stable({tile_bind_epoch, tile_bind_job}));
    assert property (@(posedge clk) disable iff (reset)
        loan_release_valid && !loan_release_ready |=> loan_release_valid && $stable(loan_release_epoch));
    assert property (@(posedge clk) disable iff (reset)
        release_take |-> state_q == OFFER_RELEASE && !tile_lease_active && fill_owned);
    assert property (@(posedge clk) disable iff (reset)
        joint_bind |-> loan_exact && !tile_lease_active && candidate_expected != 0);
`endif
endmodule
