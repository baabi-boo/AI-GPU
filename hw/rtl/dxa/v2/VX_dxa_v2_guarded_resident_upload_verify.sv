// SPDX-License-Identifier: Apache-2.0
//
// Optional exact readback qualification for two independently owned full-beat
// uploads. Observe only the actual final c0 WRITE acceptance and the frozen
// lender's true WRITE/B evidence. Do not alter the original public writer,
// infer a datapath payment from a public B, or release any source allocation.
// The private audit port reads a still-exclusive source; equality proves its
// observed value, not a future memory value or an authenticated snapshot.
module VX_dxa_v2_guarded_resident_upload_verify #(
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [1:0][31:0] SOURCE_BASE = {32'h0000_3080, 32'h0000_3000}
) (
    input  wire                          clk,
    input  wire                          reset,
    input  wire                          media_open,
    input  wire                          common_transport_fault,
    input  wire [1:0]                    source_transport_fault,
    input  wire [1:0]                    fill_arm_fire,
    input  wire [1:0][31:0]              fill_arm_epoch,
    input  wire [1:0]                    fill_lease_active,
    input  wire [1:0][31:0]              fill_lease_epoch,
    input  wire [1:0]                    fill_source_prepared,
    input  wire [1:0]                    fill_source_b_paid,
    input  wire [1:0][1:0]               fill_source_write_paid_mask,
    input  wire [1:0]                    fill_quarantined,
    input  wire [1:0]                    fill_checked_release_fire,

    input  wire                          bulk_aw_active,
    input  wire [1:0]                    bulk_aw_window,
    input  wire                          c0_write_fire,
    input  wire [1:0]                    c0_write_op,
    input  wire [25:0]                   c0_write_beat,
    input  wire [511:0]                  c0_write_data,
    input  wire [63:0]                   c0_write_strobe,

    input  wire                          audit_cmd_valid,
    output wire                          audit_cmd_ready,
    input  wire                          audit_cmd_slot,
    input  wire [31:0]                   audit_cmd_source_epoch,
    output wire                          audit_rsp_valid,
    input  wire                          audit_rsp_ready,
    output wire                          audit_rsp_slot,
    output wire [31:0]                   audit_rsp_source_epoch,
    output wire [2:0]                    audit_rsp_status,
    output wire [1:0]                    audit_rsp_match_mask,
    output wire [1:0]                    audit_rsp_issued_mask,
    output wire [1:0]                    audit_rsp_paid_mask,
    output wire [7:0]                    audit_rsp_prefix_bytes,
    output wire                          audit_rsp_fault_beat_valid,
    output wire [25:0]                   audit_rsp_fault_beat,

    output wire                          guard_req_valid,
    input  wire                          guard_req_ready,
    output wire [1:0]                    guard_req_op,
    output wire [25:0]                   guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0]     guard_req_tag,
    output wire [511:0]                  guard_req_data,
    output wire [63:0]                   guard_req_strobe,
    input  wire                          guard_rsp_valid,
    output wire                          guard_rsp_ready,
    input  wire [1:0]                    guard_rsp_op,
    input  wire [GUARD_TAG_WIDTH-1:0]     guard_rsp_tag,
    input  wire [511:0]                  guard_rsp_data,
    input  wire                          guard_rsp_corrected,
    input  wire                          guard_rsp_error,

    output wire [1:0]                    qualified_source,
    output wire [1:0][31:0]              qualified_epoch,
    output wire [1:0]                    audit_slot_parked,
    output wire [1:0]                    audit_slot_transport_fault,
    output wire                          audit_active,
    output wire                          audit_guard_owed,
    output wire                          audit_common_fault
);
    localparam logic [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam logic [2:0] OK = 3'd0, MEDIA = 3'd1, CORRECTED = 3'd2, MISMATCH = 3'd3,
                           SOURCE_TRANSPORT = 3'd4, SHARED_PROTOCOL = 3'd5;
    localparam logic [32:0] LOW_HALF_END = 33'h0_8000_0000;
    localparam logic [1:0][32:0] START = {{1'b0, SOURCE_BASE[1]}, {1'b0, SOURCE_BASE[0]}};
    localparam logic [1:0][32:0] LIMIT = {START[1] + 33'd128, START[0] + 33'd128};
    localparam logic [1:0][25:0] BASE_BEAT = {SOURCE_BASE[1][31:6], SOURCE_BASE[0][31:6]};
    localparam bit GEOMETRY_OK = GUARD_TAG_WIDTH >= 2
       && SOURCE_BASE[0][6:0] == 0 && SOURCE_BASE[1][6:0] == 0
       && LIMIT[0] <= LOW_HALF_END && LIMIT[1] <= LOW_HALF_END
       && (LIMIT[0] <= START[1] || LIMIT[1] <= START[0]);
    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "resident upload verify: invalid two-slot low-half geometry or guard tag");
    end

    typedef enum logic [2:0] {IDLE, OFFER, WAIT_READ, BETWEEN, REPORT} state_t;
    state_t state_q;
    logic [1:0] record_live_q, qualified_q, slot_transport_q, slot_failure_q;
    logic [1:0][31:0] record_epoch_q;
    logic [1:0][1:0] captured_q;
    logic [1:0][1:0][511:0] expected_q;
    logic slot_q, half_q, fault_beat_valid_q;
    logic [31:0] epoch_q;
    logic [2:0] status_q;
    logic [1:0] matches_q, issued_q, paid_q;
    logic common_fault_q, refused_head_q;

    wire [1:0] address_hit, owned_source, source_proof, source_fault_now, available;
    wire [1:0] valid_arm, valid_release, c0_capture;
    assign audit_active = !reset && state_q != IDLE;
    assign audit_guard_owed = !reset && state_q == WAIT_READ;

    // P104 routes one original AW through its true accepted B. The data
    // capture is after both filters, on the final c0 handshake. An ordinary
    // c0 write outside these two windows is not an audit observation.
    wire protected_write = !reset && c0_write_fire && (|address_hit);
    wire exact_write_route = bulk_aw_active && bulk_aw_window == address_hit
                           && c0_write_op == WRITE && (&c0_write_strobe);
    wire c0_route_fault = protected_write && !exact_write_route;

    wire [25:0] read_beat = BASE_BEAT[slot_q] + 26'(half_q);
    // Dedicated guard port, one outstanding operation and compact echo.
    // The full source epoch is checked in the observer and retained in
    // receipts; the finite echo alone cannot prevent numeric-tag replay.
    wire [GUARD_TAG_WIDTH-1:0] read_tag = (GUARD_TAG_WIDTH'(epoch_q) << 2)
                                        | (GUARD_TAG_WIDTH'(slot_q) << 1)
                                        | GUARD_TAG_WIDTH'(half_q);
    assign guard_req_valid = !reset && state_q == OFFER;
    assign guard_req_op = READ;
    assign guard_req_beat = guard_req_valid ? read_beat : '0;
    assign guard_req_tag = guard_req_valid ? read_tag : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire take_read = guard_req_valid && guard_req_ready;

    // Registered lower terminal only, never an early or malformed echo.
    // Refusal is sticky: an illegal held head cannot graduate into a known
    // return after an older irrevocable request belatedly handshakes.
    wire canonical = !guard_rsp_error || (!guard_rsp_corrected && guard_rsp_data == 0);
    assign guard_rsp_ready = audit_guard_owed && !refused_head_q && guard_rsp_op == READ
                            && guard_rsp_tag == read_tag && canonical;
    wire read_pay = guard_rsp_ready && guard_rsp_valid;
    wire bad_head = !reset && guard_rsp_valid && !guard_rsp_ready;
    wire common_now = !reset && (common_transport_fault || c0_route_fault || bad_head
                                   || (!media_open && ((|record_live_q) || audit_active)));
    assign audit_common_fault = !reset && (common_fault_q || common_now);

    wire selected_stop = audit_slot_transport_fault[slot_q];
    wire [2:0] stop_status = audit_common_fault ? SHARED_PROTOCOL : SOURCE_TRANSPORT;
    wire [2:0] paid_status = (audit_common_fault || selected_stop) ? stop_status
                           : guard_rsp_error ? MEDIA : guard_rsp_corrected ? CORRECTED
                           : guard_rsp_data == expected_q[slot_q][half_q] ? OK : MISMATCH;
    wire value_failure = paid_status == MEDIA || paid_status == CORRECTED || paid_status == MISMATCH;

    assign audit_cmd_ready = !reset && GEOMETRY_OK && state_q == IDLE && media_open
                           && !audit_common_fault && available[audit_cmd_slot]
                           && audit_cmd_source_epoch == record_epoch_q[audit_cmd_slot];
    wire take_cmd = audit_cmd_valid && audit_cmd_ready;
    assign audit_rsp_valid = !reset && state_q == REPORT;
    assign audit_rsp_slot = audit_rsp_valid && slot_q;
    assign audit_rsp_source_epoch = audit_rsp_valid ? epoch_q : '0;
    assign audit_rsp_status = audit_rsp_valid ? status_q : '0;
    assign audit_rsp_match_mask = audit_rsp_valid ? matches_q : '0;
    assign audit_rsp_issued_mask = audit_rsp_valid ? issued_q : '0;
    assign audit_rsp_paid_mask = audit_rsp_valid ? paid_q : '0;
    assign audit_rsp_prefix_bytes = !audit_rsp_valid ? 8'd0
                                  : (&matches_q) ? 8'd128 : matches_q[0] ? 8'd64 : 8'd0;
    assign audit_rsp_fault_beat_valid = audit_rsp_valid && fault_beat_valid_q;
    assign audit_rsp_fault_beat = audit_rsp_fault_beat_valid ? read_beat : '0;
    wire take_report = audit_rsp_valid && audit_rsp_ready;
    wire accept_good = take_report && status_q == OK && !audit_common_fault && !selected_stop;

    for (genvar s = 0; s < 2; ++s) begin : g_source
        localparam logic SLOT = 1'(s);
        localparam logic [25:0] FIRST = BASE_BEAT[s], SECOND = BASE_BEAT[s] + 26'd1;
        wire is_upper = c0_write_beat == SECOND;
        assign address_hit[s] = c0_write_beat == FIRST || is_upper;
        assign owned_source[s] = record_live_q[s] && fill_lease_active[s]
                                && fill_lease_epoch[s] == record_epoch_q[s];
        // PREPARED and B-paid come only from the frozen P102/P104 owner's
        // exact original WAIT_B edge after both clean typed WRITE returns.
        // In particular B-paid alone can also describe a rejected write.
        assign source_proof[s] = owned_source[s] && fill_source_prepared[s] && fill_source_b_paid[s]
                               && (&fill_source_write_paid_mask[s]) && !fill_quarantined[s];
        wire audit_selected = audit_active && slot_q == SLOT;
        assign valid_arm[s] = fill_arm_fire[s] && !record_live_q[s] && !fill_lease_active[s]
                             && !fill_checked_release_fire[s] && fill_arm_epoch[s] > record_epoch_q[s];
        assign valid_release[s] = fill_checked_release_fire[s] && qualified_q[s] && owned_source[s]
                                 && !fill_arm_fire[s] && !audit_selected;
        wire selected_write = protected_write && exact_write_route && address_hit[s];
        wire expected_half = is_upper ? captured_q[s] == 2'b01 : captured_q[s] == 2'b00;
        assign c0_capture[s] = selected_write && owned_source[s] && expected_half
                              && !fill_source_prepared[s] && !fill_checked_release_fire[s];
        assign source_fault_now[s] = (fill_arm_fire[s] && !valid_arm[s])
            || (fill_checked_release_fire[s] && !valid_release[s])
            || (fill_lease_active[s] != record_live_q[s])
            || (record_live_q[s] && (!owned_source[s] || source_transport_fault[s]))
            || (selected_write && !c0_capture[s])
            || (audit_selected && (!source_proof[s] || epoch_q != record_epoch_q[s]));
        assign audit_slot_transport_fault[s] = !reset && (slot_transport_q[s] || source_fault_now[s]);
        assign audit_slot_parked[s] = !reset && (slot_failure_q[s] || audit_slot_transport_fault[s]);
        assign available[s] = source_proof[s] && (&captured_q[s]) && !qualified_q[s]
                            && !audit_slot_parked[s] && !fill_checked_release_fire[s];
        // This is retained evidence, not fresh authorization independent
        // of the lender's existing live health/permit. Preserve old offers.
        assign qualified_source[s] = !reset && qualified_q[s];
        assign qualified_epoch[s] = qualified_source[s] ? record_epoch_q[s] : '0;

        always_ff @(posedge clk) begin
            if (reset) begin
                record_live_q[s] <= 1'b0;
                record_epoch_q[s] <= '0;
                qualified_q[s] <= 1'b0;
                slot_transport_q[s] <= 1'b0;
                slot_failure_q[s] <= 1'b0;
                captured_q[s] <= '0;
                expected_q[s] <= '0;
            end else begin
                if (source_fault_now[s])
                    slot_transport_q[s] <= 1'b1;
                if (valid_release[s]) begin
                    record_live_q[s] <= 1'b0;
                    qualified_q[s] <= 1'b0;
                    captured_q[s] <= '0;
                end else if (valid_arm[s]) begin
                    record_live_q[s] <= 1'b1;
                    record_epoch_q[s] <= fill_arm_epoch[s];
                    captured_q[s] <= '0;
                end else if (c0_capture[s]) begin
                    captured_q[s][is_upper] <= 1'b1;
                    expected_q[s][is_upper] <= c0_write_data;
                end
                if (accept_good && slot_q == SLOT)
                    qualified_q[s] <= 1'b1;
                if ((read_pay && paid_status != OK && slot_q == SLOT)
                    || (take_report && status_q == OK && !accept_good && slot_q == SLOT))
                    slot_failure_q[s] <= 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            slot_q <= 1'b0;
            half_q <= 1'b0;
            epoch_q <= '0;
            status_q <= OK;
            matches_q <= '0;
            issued_q <= '0;
            paid_q <= '0;
            fault_beat_valid_q <= 1'b0;
            common_fault_q <= 1'b0;
            refused_head_q <= 1'b0;
        end else begin
            if (common_now)
                common_fault_q <= 1'b1;
            if (bad_head)
                refused_head_q <= 1'b1;
            case (state_q)
                IDLE: if (take_cmd) begin
                    slot_q <= audit_cmd_slot;
                    half_q <= 1'b0;
                    epoch_q <= audit_cmd_source_epoch;
                    status_q <= OK;
                    matches_q <= '0;
                    issued_q <= '0;
                    paid_q <= '0;
                    fault_beat_valid_q <= 1'b0;
                    state_q <= OFFER;
                end
                OFFER: if (take_read) begin
                    issued_q[half_q] <= 1'b1;
                    state_q <= WAIT_READ;
                end
                WAIT_READ: if (read_pay) begin
                    paid_q[half_q] <= 1'b1;
                    if (paid_status == OK) begin
                        matches_q[half_q] <= 1'b1;
                        state_q <= half_q ? REPORT : BETWEEN;
                    end else begin
                        status_q <= paid_status;
                        fault_beat_valid_q <= value_failure;
                        state_q <= REPORT;
                    end
                end
                // A fault in this fresh-issue gap owes no new upper READ.
                // Once OFFER is reached, that tuple must settle.
                BETWEEN: if (audit_common_fault || selected_stop) begin
                    status_q <= stop_status;
                    state_q <= REPORT;
                end else begin
                    half_q <= 1'b1;
                    state_q <= OFFER;
                end
                REPORT: if (take_report)
                    state_q <= IDLE;
                default: begin
                    state_q <= IDLE;
                    common_fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        audit_cmd_valid && !audit_cmd_ready |=> audit_cmd_valid &&
        $stable({audit_cmd_slot, audit_cmd_source_epoch}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
        $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        audit_rsp_valid && !audit_rsp_ready |=> audit_rsp_valid &&
        $stable({audit_rsp_slot, audit_rsp_source_epoch, audit_rsp_status, audit_rsp_match_mask,
                 audit_rsp_issued_mask, audit_rsp_paid_mask, audit_rsp_prefix_bytes,
                 audit_rsp_fault_beat_valid, audit_rsp_fault_beat}));
    assert property (@(posedge clk) disable iff (reset)
        refused_head_q |-> !guard_rsp_ready && audit_common_fault);
    assert property (@(posedge clk) disable iff (reset)
        take_cmd |-> source_proof[audit_cmd_slot] && (&captured_q[audit_cmd_slot]) &&
                     !qualified_source[audit_cmd_slot] && audit_cmd_source_epoch != 0);
    assert property (@(posedge clk) disable iff (reset)
        (|c0_capture) |-> $onehot(c0_capture) && protected_write && exact_write_route);
    assert property (@(posedge clk) disable iff (reset)
        read_pay |-> audit_guard_owed && issued_q[half_q] && !paid_q[half_q]);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> !guard_req_beat[25] && (!half_q || matches_q[0]));
    assert property (@(posedge clk) disable iff (reset)
        audit_rsp_valid |-> !audit_guard_owed && !guard_req_valid && issued_q == paid_q);
    assert property (@(posedge clk) disable iff (reset)
        audit_rsp_valid && audit_rsp_status == OK |-> (&matches_q) && (&paid_q));
    assert property (@(posedge clk) disable iff (reset)
        accept_good |-> source_proof[slot_q] && epoch_q == record_epoch_q[slot_q] && (&matches_q));
`endif
endmodule
