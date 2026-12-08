// SPDX-License-Identifier: Apache-2.0
//
// One opt-in protected 128-byte source loan. This is an observer and
// permission owner for the existing serial guarded AXI writer, not an AXI
// endpoint. Observe its real AW/W/B handshakes and the real protected
// filter/lower handshakes. The filter denies both source beats except the
// exact permitted full WRITE and preserves its first-offer classification.
// Two native pays plus one accepted original OKAY B are needed for a loan.
// The caller fences every other writer and keeps reset coordinated.
module VX_dxa_v2_guarded_host_fill_burst_owner #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000
) (
    input wire clk,
    input wire reset,
    input wire media_open,
    input wire transport_fault,

    input  wire                     arm_valid,
    output wire                     arm_ready,
    input  wire [31:0]              arm_epoch,
    input  wire [AXI_ID_BITS-1:0]    arm_awid,

    input wire                     aw_fire,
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

    output wire                      permit_source_fill,
    output wire [25:0]               permit_source_beat,
    input  wire                      fill_capture_fire,
    input  wire [25:0]               fill_capture_beat,
    input  wire [GUARD_TAG_BITS-1:0]  fill_capture_tag,
    input  wire                      fill_req_fire,
    input  wire [1:0]                fill_req_op,
    input  wire [25:0]               fill_req_beat,
    input  wire [GUARD_TAG_BITS-1:0]  fill_req_tag,
    input  wire [63:0]               fill_req_strobe,
    input  wire                      fill_rsp_fire,
    input  wire [1:0]                fill_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]  fill_rsp_tag,
    input  wire [511:0]              fill_rsp_data,
    input  wire                      fill_rsp_corrected,
    input  wire                      fill_rsp_error,

    input  wire        bind_valid,
    output wire        bind_ready,
    input  wire [31:0] bind_epoch,
    output wire        loan_valid,
    input  wire        loan_ready,
    output wire [31:0] loan_epoch,
    output wire [31:0] loan_source_base,
    output wire [31:0] loan_source_end,
    input  wire        loan_release_valid,
    output wire        loan_release_ready,
    input  wire [31:0] loan_release_epoch,

    output wire        source_write_paid,
    output wire [1:0]  source_write_paid_mask,
    output wire [7:0]  source_paid_prefix_bytes,
    output wire        source_b_paid,
    output wire        source_prepared,
    output wire [3:0]  fill_status,
    output wire        lease_active,
    output wire [31:0] lease_epoch,
    output wire        release_fire,
    output wire        quarantined,
    output logic       protocol_fault
);
    localparam [1:0] WRITE = 2'd1, OKAY = 2'd0;
    localparam [3:0] FILL_PENDING = 4'd0, FILL_READY = 4'd1, FILL_MEDIA = 4'd2,
                     FILL_B_ERROR = 4'd3, FILL_NO_WRITE = 4'd4, FILL_PROTOCOL = 4'd5,
                     FILL_TRANSPORT = 4'd6, FILL_BAD_W = 4'd7;
    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd128;
    localparam logic [25:0] SOURCE_BEAT = {1'b0, SOURCE_BASE[30:6]};
    localparam logic [25:0] UPPER_BEAT = SOURCE_BEAT + 26'd1;
    localparam bit SHAPE_OK = AXI_ADDR_BITS >= 32 && AXI_ID_BITS >= 1 && GUARD_TAG_BITS >= 1
                           && SOURCE_BASE[6:0] == 0 && SOURCE_END <= 33'h08000_0000;
    if (!SHAPE_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_host_fill_burst_owner: invalid low-half source pair");
    end

    typedef enum logic [3:0] {
        IDLE, ARMED, WAIT_W, WAIT_CAPTURE, WAIT_REQ, WAIT_RSP, DRAIN_W,
        WAIT_B, PREPARED, LOANED, RELEASE_CHECK, PARKED
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [AXI_ID_BITS-1:0] awid_q;
    logic [GUARD_TAG_BITS-1:0] write_tag_q;
    logic w_index_q;
    logic [1:0] w_count_q, write_paid_q;
    logic [3:0] status_q;
    logic b_paid_q, transport_fault_q, loan_held_q;

    wire exact_aw = aw_fire && aw_id == awid_q && aw_addr == AXI_ADDR_BITS'(SOURCE_BASE)
                 && aw_len == 8'd1 && aw_size == 3'd6 && aw_burst == 2'd1 && !aw_lock;
    wire owns_aw = state_q == WAIT_W || state_q == WAIT_CAPTURE || state_q == WAIT_REQ
                || state_q == WAIT_RSP || state_q == DRAIN_W || state_q == WAIT_B;
    wire can_watch_w = (state_q == WAIT_W || state_q == DRAIN_W) && w_count_q < 2'd2;
    wire w_take = w_fire && can_watch_w;
    wire w_last_ok = w_last == w_index_q;
    wire w_full = &w_strobe;
    wire next_w_is_final = w_count_q == 2'd1;

    // A permission comes from the prior exact public W edge, not a
    // contemporaneous WSTRB. Keep it for that older capture despite a
    // later fault; never let the next, merely drained W get permission.
    wire [25:0] expected_beat = w_index_q ? UPPER_BEAT : SOURCE_BEAT;
    assign permit_source_fill = !reset && state_q == WAIT_CAPTURE;
    assign permit_source_beat = permit_source_fill ? expected_beat : '0;
    wire match_capture = fill_capture_fire && state_q == WAIT_CAPTURE
                      && fill_capture_beat == expected_beat;
    wire match_req = fill_req_fire && state_q == WAIT_REQ
                  && fill_req_op == WRITE && fill_req_beat == expected_beat
                  && fill_req_tag == write_tag_q && (&fill_req_strobe);
    wire match_rsp = fill_rsp_fire && state_q == WAIT_RSP
                  && fill_rsp_op == WRITE && fill_rsp_tag == write_tag_q;
    wire rsp_shape_ok = !(|fill_rsp_data) && !fill_rsp_corrected;
    wire write_paid = match_rsp && rsp_shape_ok && !fill_rsp_error;
    wire match_b = b_fire && state_q == WAIT_B && w_count_q == 2'd2 && b_id == awid_q;

    // There is one attached AW/W/B writer. Before the exact post-arm AW its
    // ordinary activity (even the same ID) is not our evidence. An actual
    // protected WRITE without an owner is never ordinary. The return has no
    // address, so unassociated ordinary responses outside an owned AW are
    // deliberately not inferred to be protected merely by a reused tag.
    wire protected_req = fill_req_op == WRITE
                      && (fill_req_beat == SOURCE_BEAT || fill_req_beat == UPPER_BEAT);
    wire release_matches = state_q == LOANED && loan_release_epoch == epoch_q;
    wire release_fault = loan_release_valid && !release_matches;
    wire protocol_now = !reset && (
        (fill_capture_fire && !match_capture)
        || (fill_req_fire && (owns_aw || protected_req) && !match_req)
        || (owns_aw && fill_rsp_fire && (!match_rsp || !rsp_shape_ok))
        || (owns_aw && (aw_fire || (w_fire && !can_watch_w) || (b_fire && !match_b)))
        || (state_q == WAIT_W && w_count_q != {1'b0, w_index_q})
        || release_fault);
    wire transport_now = !reset && (transport_fault || (state_q != IDLE && !media_open));
    wire transport_bad = transport_now || transport_fault_q;
    wire unsafe = protocol_now || protocol_fault || transport_bad;

    assign arm_ready = !reset && SHAPE_OK && media_open && state_q == IDLE && arm_epoch > epoch_q && !unsafe;
    wire arm_fire = arm_valid && arm_ready;

    // After a public loan has been offered, a late fault cannot withdraw
    // it. Such a fault still forbids any clean release/reuse of that epoch.
    wire loan_path = !reset && state_q == PREPARED
                  && (loan_held_q || (!unsafe && bind_epoch == epoch_q));
    assign loan_valid = loan_path && bind_valid;
    assign bind_ready = loan_path && loan_ready;
    wire loan_fire = loan_valid && loan_ready;
    assign loan_epoch = loan_valid ? epoch_q : '0;
    assign loan_source_base = loan_valid ? SOURCE_BASE : '0;
    assign loan_source_end = loan_valid ? SOURCE_END[31:0] : '0;
    assign loan_release_ready = !reset && release_matches && !unsafe;
    wire release_take = loan_release_valid && loan_release_ready;
    assign release_fire = !reset && state_q == RELEASE_CHECK && !unsafe;

    assign source_write_paid_mask = reset ? 2'b00 : write_paid_q;
    assign source_write_paid = (&source_write_paid_mask);
    assign source_paid_prefix_bytes = source_write_paid ? 8'd128
                                     : (source_write_paid_mask[0] ? 8'd64 : 8'd0);
    assign source_b_paid = !reset && b_paid_q;
    assign source_prepared = source_write_paid && source_b_paid
                          && (state_q == PREPARED || state_q == LOANED || state_q == RELEASE_CHECK);
    assign fill_status = reset ? FILL_PENDING : status_q;
    assign lease_active = !reset && state_q != IDLE;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign quarantined = !reset && (state_q == PARKED || unsafe);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q           <= IDLE;
            epoch_q           <= '0;
            awid_q            <= '0;
            write_tag_q       <= '0;
            w_index_q         <= 1'b0;
            w_count_q         <= '0;
            write_paid_q      <= '0;
            b_paid_q          <= 1'b0;
            status_q          <= FILL_PENDING;
            transport_fault_q <= 1'b0;
            protocol_fault    <= 1'b0;
            loan_held_q       <= 1'b0;
        end else begin
            if (protocol_now)
                protocol_fault <= 1'b1;
            if (transport_now)
                transport_fault_q <= 1'b1;
            if (w_take)
                w_count_q <= w_count_q + 2'd1;
            if (write_paid)
                write_paid_q[w_index_q] <= 1'b1;
            if (match_b)
                b_paid_q <= 1'b1;
            if (loan_valid && !loan_ready)
                loan_held_q <= 1'b1;
            if (loan_fire)
                loan_held_q <= 1'b0;

            case (state_q)
                IDLE: if (arm_fire) begin
                    state_q <= ARMED;
                    epoch_q <= arm_epoch;
                    awid_q  <= arm_awid;
                end
                ARMED: if (exact_aw && !unsafe) begin
                    state_q   <= WAIT_W;
                    w_index_q <= 1'b0;
                    w_count_q <= '0;
                end else if (unsafe) begin
                    state_q <= PARKED;
                end
                WAIT_W: if (w_take) begin
                    if (w_full && w_last_ok && !unsafe) begin
                        state_q <= WAIT_CAPTURE;
                    end else begin
                        // The original writer still takes and drains its
                        // declared packet; we grant no new native WRITE.
                        if (!w_last_ok || ((|w_strobe) && !w_full))
                            status_q <= FILL_BAD_W;
                        else if (!w_full)
                            status_q <= FILL_NO_WRITE;
                        state_q <= next_w_is_final ? WAIT_B : DRAIN_W;
                    end
                end
                WAIT_CAPTURE: if (match_capture) begin
                    write_tag_q <= fill_capture_tag;
                    state_q <= WAIT_REQ;
                end
                WAIT_REQ: if (match_req)
                    state_q <= WAIT_RSP;
                WAIT_RSP: if (match_rsp) begin
                    // Wrong identity keeps debt. A paid identity with
                    // malformed payload drains the owner without credit.
                    if (rsp_shape_ok && fill_rsp_error)
                        status_q <= FILL_MEDIA;
                    if (w_index_q)
                        state_q <= WAIT_B;
                    else if (write_paid && !unsafe) begin
                        w_index_q <= 1'b1;
                        state_q <= WAIT_W;
                    end else begin
                        state_q <= DRAIN_W;
                    end
                end
                DRAIN_W: if (w_take && next_w_is_final)
                    state_q <= WAIT_B;
                WAIT_B: if (match_b) begin
                    if ((&write_paid_q) && b_status == OKAY && !unsafe) begin
                        status_q <= FILL_READY;
                        state_q <= PREPARED;
                    end else begin
                        if (status_q == FILL_PENDING)
                            status_q <= (b_status == OKAY) ? FILL_NO_WRITE : FILL_B_ERROR;
                        state_q <= PARKED;
                    end
                end
                PREPARED: if (loan_fire)
                    state_q <= LOANED;
                LOANED: if (release_take)
                    state_q <= RELEASE_CHECK;
                RELEASE_CHECK: if (release_fire) begin
                    state_q      <= IDLE;
                    status_q     <= FILL_PENDING;
                    write_paid_q <= '0;
                    b_paid_q     <= 1'b0;
                end
                PARKED: ;
                default: begin
                    state_q <= PARKED;
                    protocol_fault <= 1'b1;
                end
            endcase

            if (protocol_now || protocol_fault)
                status_q <= FILL_PROTOCOL;
            else if (transport_bad)
                status_q <= FILL_TRANSPORT;
        end
    end

    // Registered guard and serial AXI writer only; finite equal-tag replay,
    // storage rollback, and abandoning a stalled offer are outside scope.
`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        (bind_valid && bind_ready) == loan_fire);
    assert property (@(posedge clk) disable iff (reset)
        bind_valid && !bind_ready |=> bind_valid && $stable(bind_epoch));
    assert property (@(posedge clk) disable iff (reset)
        loan_valid && !loan_ready |=> loan_valid && $stable({loan_epoch, loan_source_base, loan_source_end}));
    assert property (@(posedge clk) disable iff (reset)
        loan_valid |-> source_prepared && lease_active && loan_epoch == lease_epoch);
    assert property (@(posedge clk) disable iff (reset)
        permit_source_fill |-> (w_count_q == {1'b0, w_index_q} + 2'd1)
            && (permit_source_beat == (w_index_q ? UPPER_BEAT : SOURCE_BEAT)));
    assert property (@(posedge clk) disable iff (reset)
        $rose(permit_source_fill) |-> $past(state_q == WAIT_W && w_take && w_full && w_last_ok && !unsafe));
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_prepared) |-> $past(match_b && (&write_paid_q) && b_status == OKAY && !unsafe));
    assert property (@(posedge clk) disable iff (reset)
        state_q == WAIT_RSP && !match_rsp |=> state_q == WAIT_RSP);
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_write_paid_mask[0]) |-> $past(write_paid && !w_index_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_write_paid_mask[1]) |-> $past(write_paid && w_index_q));
    assert property (@(posedge clk) disable iff (reset)
        source_write_paid_mask[1] |-> source_write_paid_mask[0]);
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_b_paid) |-> $past(match_b));
    assert property (@(posedge clk) disable iff (reset)
        release_fire |-> $past(release_take) && !arm_ready);
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !release_fire |=> lease_active && $stable(lease_epoch));
`endif
endmodule
