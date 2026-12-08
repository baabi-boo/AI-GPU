// SPDX-License-Identifier: Apache-2.0
//
// One host-filled 64-byte exchange loan. A pre-armed AXI write address,
// an actual full matching guard WRITE, and the same paid original AXI B
// are distinct obligations. A trusted consumer must actually accept the
// loan and later return its exact epoch. No synthetic accelerator result.
module VX_dxa_v2_guarded_host_fill_lease #(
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

    // Passive observations of the one attached writer's actual public
    // handshakes. No gate on its AW, W, or B transport lives here.
    input wire                      aw_fire,
    input wire [AXI_ADDR_BITS-1:0]   aw_addr,
    input wire [AXI_ID_BITS-1:0]     aw_id,
    input wire [7:0]                aw_len,
    input wire [2:0]                aw_size,
    input wire [1:0]                aw_burst,
    input wire                      aw_lock,
    input wire                      b_fire,
    input wire [AXI_ID_BITS-1:0]     b_id,
    input wire [1:0]                b_status,

    // Actual accepted filter capture, then the real lower request and
    // response edges. A local guard denial cannot count as a write.
    output wire                      permit_source_fill,
    input  wire                      fill_capture_fire,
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
                     FILL_TRANSPORT = 4'd6;
    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd64;
    localparam logic [25:0] SOURCE_BEAT = {1'b0, SOURCE_BASE[30:6]};
    localparam bit SHAPE_OK = AXI_ADDR_BITS >= 32 && AXI_ID_BITS >= 1 && GUARD_TAG_BITS >= 1
                           && SOURCE_BASE[5:0] == 0 && SOURCE_END <= 33'h08000_0000;
    if (!SHAPE_OK) begin : g_bad_fill_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_host_fill_lease: needs an aligned low-half source beat");
    end

    typedef enum logic [3:0] {
        IDLE, ARMED, AW_OWNED, WAIT_REQ, WAIT_WRITE, WAIT_B, PREPARED, LOANED, RELEASE_CHECK, PARKED
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [AXI_ID_BITS-1:0] awid_q;
    logic [GUARD_TAG_BITS-1:0] write_tag_q;
    logic [3:0] status_q;
    logic write_paid_q, b_paid_q, transport_fault_q, loan_held_q;

    wire exact_aw = aw_fire && aw_id == awid_q && aw_addr == AXI_ADDR_BITS'(SOURCE_BASE)
                 && aw_len == 0 && aw_size == 3'd6 && aw_burst == 2'd1 && !aw_lock;
    wire exact_req = fill_req_fire && fill_req_op == WRITE && fill_req_beat == SOURCE_BEAT
                  && (&fill_req_strobe);
    wire exact_rsp = fill_rsp_fire && fill_rsp_op == WRITE && fill_rsp_tag == write_tag_q;
    wire full_write_shape = !fill_rsp_corrected && !(|fill_rsp_data);
    wire owns_b = state_q == AW_OWNED || state_q == WAIT_REQ || state_q == WAIT_WRITE || state_q == WAIT_B;
    wire exact_b = owns_b && b_fire && b_id == awid_q;

    // Unrelated bulk transactions before the definitive AW, and after B,
    // are intentionally not evidence. They can still complete normally.
    wire loan_release_matches = state_q == LOANED && loan_release_epoch == epoch_q;
    wire release_fault = !reset && loan_release_valid && !loan_release_matches;
    wire protocol_now = !reset && (
        (fill_capture_fire && state_q != AW_OWNED)
        || (state_q == AW_OWNED && (fill_req_fire || fill_rsp_fire || (fill_capture_fire && b_fire)))
        || (state_q == WAIT_REQ && ((fill_req_fire && !exact_req) || fill_rsp_fire || b_fire))
        || (state_q == WAIT_WRITE && (fill_req_fire || (fill_rsp_fire && (!exact_rsp || !full_write_shape))
                                     || b_fire))
        || (state_q == WAIT_B && (fill_req_fire || fill_rsp_fire))
        || (owns_b && b_fire && !exact_b)
        || release_fault);
    wire transport_now = !reset && (transport_fault || (state_q != IDLE && !media_open));
    wire transport_bad = transport_now || transport_fault_q;
    wire unsafe = protocol_now || protocol_fault || transport_bad;

    assign arm_ready = !reset && SHAPE_OK && media_open && state_q == IDLE && arm_epoch > epoch_q && !unsafe;
    wire arm_fire = arm_valid && arm_ready;
    // Only ARMED before an AW edge can select that AW. Holding W from an
    // older AW through arm cannot confer permission. Do not feed an
    // observed fill_capture_fire back into this eligibility expression.
    assign permit_source_fill = !reset && state_q == AW_OWNED
                              && !protocol_fault && !transport_bad && !release_fault;

    wire loan_path = !reset && state_q == PREPARED
                  && (loan_held_q || (!unsafe && bind_epoch == epoch_q));
    assign loan_valid = loan_path && bind_valid;
    assign bind_ready = loan_path && loan_ready;
    wire loan_fire = loan_valid && loan_ready;
    assign loan_epoch = loan_valid ? epoch_q : '0;
    assign loan_source_base = loan_valid ? SOURCE_BASE : '0;
    assign loan_source_end = loan_valid ? SOURCE_END[31:0] : '0;
    assign loan_release_ready = !reset && loan_release_matches && !unsafe;
    wire loan_release_fire = loan_release_valid && loan_release_ready;

    assign source_write_paid = !reset && write_paid_q;
    assign source_b_paid = !reset && b_paid_q;
    assign source_prepared = !reset && write_paid_q && b_paid_q
                          && (state_q == PREPARED || state_q == LOANED || state_q == RELEASE_CHECK);
    assign fill_status = reset ? FILL_PENDING : status_q;
    assign lease_active = !reset && state_q != IDLE;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign release_fire = !reset && state_q == RELEASE_CHECK && !unsafe;
    assign quarantined = !reset && (state_q == PARKED || unsafe);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            epoch_q <= '0;
            awid_q <= '0;
            write_tag_q <= '0;
            status_q <= FILL_PENDING;
            write_paid_q <= 1'b0;
            b_paid_q <= 1'b0;
            transport_fault_q <= 1'b0;
            loan_held_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (transport_now)
                transport_fault_q <= 1'b1;
            if (protocol_now)
                protocol_fault <= 1'b1;
            if (exact_b)
                b_paid_q <= 1'b1;
            if (loan_valid && !loan_ready)
                loan_held_q <= 1'b1;
            if (loan_fire)
                loan_held_q <= 1'b0;

            case (state_q)
                IDLE: if (arm_fire) begin
                    epoch_q <= arm_epoch;
                    awid_q <= arm_awid;
                    state_q <= ARMED;
                end
                ARMED: if (exact_aw && !unsafe)
                    state_q <= AW_OWNED;
                AW_OWNED: if (exact_b) begin
                    status_q <= b_status == OKAY ? FILL_NO_WRITE : FILL_B_ERROR;
                    state_q <= PARKED;
                end else if (fill_capture_fire) begin
                    state_q <= WAIT_REQ;
                end
                WAIT_REQ: if (exact_req) begin
                    write_tag_q <= fill_req_tag;
                    state_q <= WAIT_WRITE;
                end else if (exact_b) begin
                    state_q <= PARKED;
                end
                WAIT_WRITE: if (exact_rsp) begin
                    write_paid_q <= full_write_shape && !fill_rsp_error;
                    if (fill_rsp_error)
                        status_q <= FILL_MEDIA;
                    state_q <= WAIT_B;
                end else if (exact_b) begin
                    state_q <= PARKED;
                end
                WAIT_B: if (exact_b) begin
                    if (write_paid_q && b_status == OKAY && !unsafe) begin
                        status_q <= FILL_READY;
                        state_q <= PREPARED;
                    end else begin
                        if (status_q != FILL_MEDIA)
                            status_q <= FILL_B_ERROR;
                        state_q <= PARKED;
                    end
                end
                PREPARED: if (loan_fire)
                    state_q <= LOANED;
                LOANED: if (loan_release_fire)
                    state_q <= RELEASE_CHECK;
                RELEASE_CHECK: if (release_fire) begin
                    state_q <= IDLE;
                    status_q <= FILL_PENDING;
                    write_paid_q <= 1'b0;
                    b_paid_q <= 1'b0;
                end
                PARKED: ;
                default: begin
                    state_q <= PARKED;
                    protocol_fault <= 1'b1;
                end
            endcase

            // These diagnoses do not take back a held loan or any old
            // AXI transfer, but they prevent clean re-use of this grant.
            if (protocol_now || protocol_fault)
                status_q <= FILL_PROTOCOL;
            else if (transport_bad)
                status_q <= FILL_TRANSPORT;
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        (bind_valid && bind_ready) == loan_fire);
    assert property (@(posedge clk) disable iff (reset)
        loan_valid |-> source_prepared && lease_active && loan_epoch == lease_epoch);
    assert property (@(posedge clk) disable iff (reset)
        bind_valid && !bind_ready |=> bind_valid && $stable(bind_epoch));
    assert property (@(posedge clk) disable iff (reset)
        loan_valid && !loan_ready |=> loan_valid && $stable({loan_epoch, loan_source_base, loan_source_end}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_write_paid) |-> $past(state_q == WAIT_WRITE && exact_rsp
                                        && full_write_shape && !fill_rsp_error));
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_b_paid) |-> $past(exact_b));
    assert property (@(posedge clk) disable iff (reset)
        release_fire |-> $past(loan_release_fire) && !arm_ready);
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !release_fire |=> lease_active && $stable(lease_epoch));
`endif
endmodule
