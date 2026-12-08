// SPDX-License-Identifier: Apache-2.0
//
// Two fixed, independently leased protected source reservations around one
// original serial AXI bulk writer. This is an observer and slot dispatcher;
// it neither accepts host AXI traffic itself nor constructs native replies.
// Bind AW/W/B to accepted edges on the same original writer and bind the
// c0 observations to its final shared guard client, after both write
// filters. Local deny replies at the filters are not media evidence.
// Slots retain separate loans, replies, and quarantine. Shared transport
// integrity failure closes future permission but never cancels owed traffic.
module VX_dxa_v2_guarded_host_fill_pair #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [1:0][31:0] SOURCE_BASE = {32'h0000_3080, 32'h0000_3000},
    parameter logic [1:0][31:0] METADATA_BASE = {32'h0000_3200, 32'h0000_3180}
) (
    input wire clk,
    input wire reset,
    input wire media_open,
    input wire common_transport_fault,
    input wire [1:0] source_transport_fault,

    input wire                      aw_fire,
    input wire [AXI_ADDR_BITS-1:0]   aw_addr,
    input wire [AXI_ID_BITS-1:0]     aw_id,
    input wire [7:0]                aw_len,
    input wire [2:0]                aw_size,
    input wire [1:0]                aw_burst,
    input wire                      aw_lock,
    input wire                      w_fire,
    input wire [63:0]               w_strobe,
    input wire                      w_last,
    input wire                      b_fire,
    input wire [AXI_ID_BITS-1:0]     b_id,
    input wire [1:0]                b_status,

    output wire [1:0]                     permit_source_fill,
    output wire [1:0][25:0]               permit_source_beat,
    input wire [1:0]                      fill_capture_fire,
    input wire [1:0][25:0]                fill_capture_beat,
    input wire [1:0][GUARD_TAG_BITS-1:0]   fill_capture_tag,
    input wire                            fill_req_fire,
    input wire [1:0]                      fill_req_op,
    input wire [25:0]                     fill_req_beat,
    input wire [GUARD_TAG_BITS-1:0]       fill_req_tag,
    input wire [63:0]                     fill_req_strobe,
    input wire                            fill_rsp_fire,
    input wire [1:0]                      fill_rsp_op,
    input wire [GUARD_TAG_BITS-1:0]       fill_rsp_tag,
    input wire [511:0]                    fill_rsp_data,
    input wire                            fill_rsp_corrected,
    input wire                            fill_rsp_error,

    input wire [1:0]                      arm_valid,
    output wire [1:0]                     arm_ready,
    input wire [1:0][31:0]                arm_epoch,
    input wire [1:0][AXI_ID_BITS-1:0]     arm_awid,
    input wire [1:0]                      bind_valid,
    output wire [1:0]                     bind_ready,
    input wire [1:0][31:0]                bind_epoch,
    output wire [1:0]                     loan_valid,
    input wire [1:0]                      loan_ready,
    output wire [1:0][31:0]               loan_epoch,
    output wire [1:0][31:0]               loan_source_base,
    output wire [1:0][31:0]               loan_source_end,
    input wire [1:0]                      loan_release_valid,
    output wire [1:0]                     loan_release_ready,
    input wire [1:0][31:0]                loan_release_epoch,

    output wire [1:0]                     source_write_paid,
    output wire [1:0][1:0]                source_write_paid_mask,
    output wire [1:0][7:0]                source_paid_prefix_bytes,
    output wire [1:0]                     source_b_paid,
    output wire [1:0]                     source_prepared,
    output wire [1:0][3:0]                fill_status,
    output wire [1:0]                     lease_active,
    output wire [1:0][31:0]               lease_epoch,
    output wire [1:0]                     release_fire,
    output wire [1:0]                     quarantined,
    output wire [1:0]                     protocol_fault,

    input wire [32:0] span_run_start_addr,
    input wire [32:0] span_run_end_addr,
    output wire span_pool_disjoint,
    output wire configuration_ok,
    output wire bulk_aw_active,
    output wire [1:0] bulk_aw_window,
    output logic common_protocol_fault
);
    localparam logic [1:0] WRITE = 2'd1;
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;
    localparam logic [1:0][32:0] SOURCE_START =
        {{1'b0, SOURCE_BASE[1]}, {1'b0, SOURCE_BASE[0]}};
    localparam logic [1:0][32:0] SOURCE_END =
        {SOURCE_START[1] + 33'd128, SOURCE_START[0] + 33'd128};
    localparam logic [1:0][32:0] META_START =
        {{1'b0, METADATA_BASE[1]}, {1'b0, METADATA_BASE[0]}};
    localparam logic [1:0][32:0] META_END =
        {META_START[1] + 33'd128, META_START[0] + 33'd128};

    function automatic logic disjoint(
        input logic [32:0] a_start, a_end, b_start, b_end
    );
        return a_end <= b_start || b_end <= a_start;
    endfunction

    localparam bit SHAPE_OK = AXI_ADDR_BITS >= 32 && AXI_ADDR_BITS <= 64
        && AXI_ID_BITS >= 1 && GUARD_TAG_BITS >= 1
        && SOURCE_BASE[0][6:0] == 0 && SOURCE_BASE[1][6:0] == 0
        && METADATA_BASE[0][5:0] == 0 && METADATA_BASE[1][5:0] == 0
        && SOURCE_END[0] <= LOW_HALF_END && SOURCE_END[1] <= LOW_HALF_END
        && META_END[0] <= LOW_HALF_END && META_END[1] <= LOW_HALF_END
        && disjoint(SOURCE_START[0], SOURCE_END[0], SOURCE_START[1], SOURCE_END[1])
        && disjoint(META_START[0], META_END[0], META_START[1], META_END[1])
        && disjoint(SOURCE_START[0], SOURCE_END[0], META_START[0], META_END[0])
        && disjoint(SOURCE_START[0], SOURCE_END[0], META_START[1], META_END[1])
        && disjoint(SOURCE_START[1], SOURCE_END[1], META_START[0], META_END[0])
        && disjoint(SOURCE_START[1], SOURCE_END[1], META_START[1], META_END[1]);
    if (!SHAPE_OK) begin : g_bad_geometry
        initial $fatal(1, "guarded host fill pair: invalid or overlapping low-half reservations");
    end

    // This policy covers the entire offered span, not just its budget-
    // clipped prefix. The mounted span service still validates its ABI.
    assign configuration_ok = SHAPE_OK;
    assign span_pool_disjoint = SHAPE_OK
        && disjoint(span_run_start_addr, span_run_end_addr, SOURCE_START[0], SOURCE_END[0])
        && disjoint(span_run_start_addr, span_run_end_addr, SOURCE_START[1], SOURCE_END[1])
        && disjoint(span_run_start_addr, span_run_end_addr, META_START[0], META_END[0])
        && disjoint(span_run_start_addr, span_run_end_addr, META_START[1], META_END[1]);

    // Track every accepted original AW (including ordinary and rejected
    // transactions) through its original paid B. An exact-address decode is
    // routing only: each P102 owner independently proves prior arm, full
    // address/ID, INCR geometry, W shape, actual WRITE receipts and final B.
    // The attached writer has no pre-AW W and no same-edge B/AW turnover.
    logic bulk_aw_active_q;
    logic [1:0] bulk_aw_window_q;
    logic [AXI_ID_BITS-1:0] bulk_awid_q;
    wire [1:0] aw_window_now;
    wire observe_aw = !reset && aw_fire && !bulk_aw_active_q && !w_fire && !b_fire;
    wire observe_b = !reset && b_fire && bulk_aw_active_q && b_id == bulk_awid_q;
    assign bulk_aw_active = !reset && bulk_aw_active_q;
    assign bulk_aw_window = bulk_aw_active ? bulk_aw_window_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            bulk_aw_active_q <= 1'b0;
            bulk_aw_window_q <= '0;
            bulk_awid_q <= '0;
        end else if (observe_aw) begin
            bulk_aw_active_q <= 1'b1;
            bulk_aw_window_q <= aw_window_now;
            bulk_awid_q <= aw_id;
        end else if (observe_b) begin
            bulk_aw_active_q <= 1'b0;
            bulk_aw_window_q <= '0;
        end
    end

    // A wrong direction, foreign owner or impossible accepted writer edge
    // is a shared integrity failure, not a completion. A canonical matched
    // media error is NOT shared: only the P102 owner of that AW sees it.
    wire [1:0] final_source_match, final_meta_match, cross_capture;
    wire common_protocol_now = !reset && (
        (aw_fire && !observe_aw)
        || (w_fire && (!bulk_aw_active_q || b_fire))
        || (b_fire && !observe_b)
        || (fill_req_fire && (!bulk_aw_active_q || fill_req_op != WRITE
            || (|final_meta_match) || ((|final_source_match) && final_source_match != bulk_aw_window_q)))
        || (fill_rsp_fire && !bulk_aw_active_q)
        || (|cross_capture));
    always_ff @(posedge clk) begin
        if (reset)
            common_protocol_fault <= 1'b0;
        else if (common_protocol_now)
            common_protocol_fault <= 1'b1;
    end

    for (genvar s = 0; s < 2; ++s) begin : g_slot
        localparam logic [25:0] FIRST_SOURCE = SOURCE_BASE[s][31:6];
        localparam logic [25:0] FIRST_META = METADATA_BASE[s][31:6];
        localparam logic [26:0] LAST_SOURCE = {1'b0, FIRST_SOURCE} + 27'd2;
        localparam logic [26:0] LAST_META = {1'b0, FIRST_META} + 27'd2;
        assign aw_window_now[s] = aw_addr == AXI_ADDR_BITS'(SOURCE_BASE[s]);
        assign final_source_match[s] = fill_req_beat >= FIRST_SOURCE
                                    && {1'b0, fill_req_beat} < LAST_SOURCE;
        assign final_meta_match[s] = fill_req_beat >= FIRST_META
                                  && {1'b0, fill_req_beat} < LAST_META;

        wire aw_owned = bulk_aw_active && bulk_aw_window_q[s];
        assign cross_capture[s] = fill_capture_fire[s]
                               && (!aw_owned || !permit_source_fill[s]
                                   || fill_capture_beat[s] != permit_source_beat[s]);
        wire transport_bad = common_transport_fault || common_protocol_fault
                          || common_protocol_now || source_transport_fault[s];

        // The stable, previously granted permit and all authentic older
        // edges remain connected during a later fault. Do not feed a peer's
        // accepted W, guard return, or B to this owner. The original guard's
        // registered return is required; it cannot reply on new admission.
        VX_dxa_v2_guarded_host_fill_burst_owner #(
            .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
            .GUARD_TAG_BITS(GUARD_TAG_BITS), .SOURCE_BASE(SOURCE_BASE[s])
        ) u_fill (
            .clk, .reset, .media_open, .transport_fault(transport_bad),
            .arm_valid(arm_valid[s]), .arm_ready(arm_ready[s]),
            .arm_epoch(arm_epoch[s]), .arm_awid(arm_awid[s]),
            .aw_fire(observe_aw && aw_window_now[s]), .aw_addr, .aw_id, .aw_len, .aw_size, .aw_burst, .aw_lock,
            .w_fire(w_fire && aw_owned), .w_strobe, .w_last,
            .b_fire(b_fire && aw_owned), .b_id, .b_status,
            .permit_source_fill(permit_source_fill[s]), .permit_source_beat(permit_source_beat[s]),
            .fill_capture_fire(fill_capture_fire[s] && aw_owned),
            .fill_capture_beat(fill_capture_beat[s]), .fill_capture_tag(fill_capture_tag[s]),
            .fill_req_fire(fill_req_fire && aw_owned), .fill_req_op, .fill_req_beat, .fill_req_tag, .fill_req_strobe,
            .fill_rsp_fire(fill_rsp_fire && aw_owned), .fill_rsp_op, .fill_rsp_tag, .fill_rsp_data,
            .fill_rsp_corrected, .fill_rsp_error,
            .bind_valid(bind_valid[s]), .bind_ready(bind_ready[s]), .bind_epoch(bind_epoch[s]),
            .loan_valid(loan_valid[s]), .loan_ready(loan_ready[s]), .loan_epoch(loan_epoch[s]),
            .loan_source_base(loan_source_base[s]), .loan_source_end(loan_source_end[s]),
            .loan_release_valid(loan_release_valid[s]), .loan_release_ready(loan_release_ready[s]),
            .loan_release_epoch(loan_release_epoch[s]), .source_write_paid(source_write_paid[s]),
            .source_write_paid_mask(source_write_paid_mask[s]), .source_paid_prefix_bytes(source_paid_prefix_bytes[s]),
            .source_b_paid(source_b_paid[s]), .source_prepared(source_prepared[s]), .fill_status(fill_status[s]),
            .lease_active(lease_active[s]), .lease_epoch(lease_epoch[s]), .release_fire(release_fire[s]),
            .quarantined(quarantined[s]), .protocol_fault(protocol_fault[s])
        );
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset) $onehot0(bulk_aw_window));
    assert property (@(posedge clk) disable iff (reset)
        bulk_aw_active_q && !observe_b |=> bulk_aw_active_q
        && $stable({bulk_aw_window_q, bulk_awid_q}));
    assert property (@(posedge clk) disable iff (reset)
        observe_aw |=> bulk_aw_active_q && bulk_aw_window_q == $past(aw_window_now)
        && bulk_awid_q == $past(aw_id));
    assert property (@(posedge clk) disable iff (reset)
        observe_b |=> !bulk_aw_active_q && bulk_aw_window_q == 0);
    assert property (@(posedge clk) disable iff (reset)
        common_protocol_now |=> common_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        (|permit_source_fill) |-> $onehot(permit_source_fill)
        && (permit_source_fill & bulk_aw_window) == permit_source_fill);
`endif
endmodule
