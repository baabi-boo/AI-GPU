// SPDX-License-Identifier: Apache-2.0
//
// Four independently dispatched guards over the existing fixed RS1
// codeword channels. All clients use the same full physical beat map:
// {row[14:0], bank[2:0], col[5:0], lane[1:0]}.
// This is a trusted guard interface, not an ordinary-only or bounded-window
// endpoint. The caller authorizes each address and any explicit SCRUB.
//
// The owner declares the already provisioned format once, as in P52. The
// static codec reports its configuration, not the format of stored bytes.
// No format detection, conversion, autonomous scrub, device-lane mapping,
// physical Chipkill, or default path is implemented here.
module VX_hbm3e_banked_guarded_rs_codeword_top #(
    parameter integer CLIENTS = 4,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer GUARD_DEPTH = 4
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       media_format_valid,
    output wire                       media_format_ready,
    input  wire [1:0]                 media_format,
    output wire [1:0]                 storage_format,
    output wire                       media_open,
    output wire                       media_format_fault,

    // READ/WRITE/SCRUB are 0/1/2, reserved 3 uses the guard's local error.
    // Foreground users that must not scrub require a separate binder.
    input  wire [CLIENTS-1:0]         req_valid,
    output wire [CLIENTS-1:0]         req_ready,
    input  wire [1:0]                 req_op [CLIENTS],
    input  wire [25:0]                req_beat [CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] req_tag [CLIENTS],
    input  wire [511:0]               req_data [CLIENTS],
    input  wire [63:0]                req_strobe [CLIENTS],
    output wire [CLIENTS-1:0]         rsp_valid,
    input  wire [CLIENTS-1:0]         rsp_ready,
    output wire [1:0]                 rsp_op [CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] rsp_tag [CLIENTS],
    output wire [511:0]               rsp_data [CLIENTS],
    output wire [CLIENTS-1:0]         rsp_corrected,
    output wire [CLIENTS-1:0]         rsp_error,

    // Codeword PHY ABI, not the P77 SECDED native controller ABI. A return
    // belongs to the originating lane and must echo the 8-bit token and
    // direction. Coordinate reset on all lanes and flush any old returns.
    input  wire [3:0]                 phy_cmd_ready,
    output wire [3:0]                 phy_cmd_valid,
    output wire [2:0]                 phy_cmd_op [4],
    output wire [2:0]                 phy_cmd_bank [4],
    output wire [14:0]                phy_cmd_row [4],
    output wire [5:0]                 phy_cmd_col [4],
    output wire [7:0]                 phy_cmd_token [4],
    output wire [575:0]               phy_cmd_wcode [4],
    input  wire [3:0]                 phy_cpl_valid,
    output wire [3:0]                 phy_cpl_ready,
    input  wire [3:0]                 phy_cpl_write,
    input  wire [7:0]                 phy_cpl_token [4],
    input  wire [575:0]               phy_cpl_rcode [4],
    input  wire [3:0]                 phy_cpl_error,
    output wire [3:0]                 refresh_overdue,
    output wire [3:0]                 phy_protocol_fault,
    output wire [3:0]                 lane_guard_protocol_fault,
    output wire [CLIENTS-1:0]         router_protocol_fault,
    output wire                       guard_protocol_fault
);
    localparam integer RS_FORMAT = 1;
    localparam integer LOCAL_ADDR_BITS = 24;
    localparam integer NATIVE_TAG_BITS = 8;
    localparam integer GUARD_SLOT_BITS = (GUARD_DEPTH > 1 ? $clog2(GUARD_DEPTH) : 1);
    localparam bit GEOMETRY_OK = CLIENTS >= 1 && CLIENT_TAG_BITS >= 1
        && GUARD_DEPTH >= 1 && NATIVE_TAG_BITS > GUARD_SLOT_BITS + 1;
    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_banked_guarded_rs_codeword_top: unsupported guard geometry");
    end

    typedef enum logic [1:0] {UNBOUND, OPEN, REJECTED} media_state_t;
    media_state_t media_state_q;
    wire [1:0] lane_format [4];
    wire [3:0] lane_is_rs;
    assign storage_format = (&lane_is_rs) ? 2'd1 : 2'd3;
    assign media_format_ready = !reset && GEOMETRY_OK && media_state_q == UNBOUND;
    assign media_open = !reset && GEOMETRY_OK && media_state_q == OPEN;
    assign media_format_fault = !reset && media_state_q == REJECTED;
    wire format_fire = media_format_valid && media_format_ready;
    wire format_ok = media_format == 2'd1 && storage_format == 2'd1;
    always_ff @(posedge clk) begin
        if (reset)
            media_state_q <= UNBOUND;
        else if (format_fire)
            media_state_q <= format_ok ? OPEN : REJECTED;
    end

    wire [CLIENTS-1:0] router_req_ready;
    wire [CLIENTS-1:0] lane_req_valid [4], lane_req_ready [4];
    wire [1:0] lane_req_op [4][CLIENTS];
    wire [LOCAL_ADDR_BITS-1:0] lane_req_beat [4][CLIENTS];
    wire [CLIENT_TAG_BITS-1:0] lane_req_tag [4][CLIENTS];
    wire [511:0] lane_req_data [4][CLIENTS];
    wire [63:0] lane_req_strobe [4][CLIENTS];
    wire [CLIENTS-1:0] lane_rsp_valid [4], lane_rsp_ready [4];
    wire [1:0] lane_rsp_op [4][CLIENTS];
    wire [CLIENT_TAG_BITS-1:0] lane_rsp_tag [4][CLIENTS];
    wire [511:0] lane_rsp_data [4][CLIENTS];
    wire [CLIENTS-1:0] lane_rsp_corrected [4], lane_rsp_error [4];

    // The mount only controls admission. Later PHY faults are handled by
    // the affected real child; they cannot retract a prior host offer,
    // reset a guard booking, or stop another lane's scheduler.
    assign req_ready = media_open ? router_req_ready : '0;
    assign guard_protocol_fault = (|lane_guard_protocol_fault) || (|router_protocol_fault);
    VX_hbm3e_channel_guard_router #(
        .CLIENTS(CLIENTS), .CHANNELS(4), .LOCAL_ADDR_BITS(LOCAL_ADDR_BITS),
        .DATA_BITS(512), .CLIENT_TAG_BITS(CLIENT_TAG_BITS)
    ) u_router (
        .clk, .reset, .req_valid(media_open ? req_valid : '0), .req_ready(router_req_ready),
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .lane_req_valid, .lane_req_ready, .lane_req_op, .lane_req_beat, .lane_req_tag,
        .lane_req_data, .lane_req_strobe, .lane_rsp_valid, .lane_rsp_ready, .lane_rsp_op,
        .lane_rsp_tag, .lane_rsp_data, .lane_rsp_corrected, .lane_rsp_error, .router_protocol_fault
    );

    for (genvar l = 0; l < 4; ++l) begin : g_lane
        assign lane_is_rs[l] = lane_format[l] == 2'd1;
        wire native_req_valid, native_req_ready, native_req_write;
        wire [LOCAL_ADDR_BITS-1:0] native_req_beat;
        wire [NATIVE_TAG_BITS-1:0] native_req_tag, native_rsp_tag;
        wire [511:0] native_req_data, native_rsp_data;
        wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_corrected, native_rsp_error;

        // Same physical beat, same guard. Merged writes and SCRUB repair
        // stay booked there through the matching real channel terminal.
        VX_hbm3e_beat_guard #(
            .CLIENTS(CLIENTS), .ADDR_BITS(LOCAL_ADDR_BITS), .DATA_BITS(512),
            .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .NATIVE_TAG_BITS(NATIVE_TAG_BITS), .DEPTH(GUARD_DEPTH)
        ) u_guard (
            .clk, .reset,
            .req_valid(lane_req_valid[l]), .req_ready(lane_req_ready[l]), .req_op(lane_req_op[l]),
            .req_beat(lane_req_beat[l]), .req_tag(lane_req_tag[l]), .req_data(lane_req_data[l]),
            .req_strobe(lane_req_strobe[l]),
            .rsp_valid(lane_rsp_valid[l]), .rsp_ready(lane_rsp_ready[l]), .rsp_op(lane_rsp_op[l]),
            .rsp_tag(lane_rsp_tag[l]), .rsp_data(lane_rsp_data[l]),
            .rsp_corrected(lane_rsp_corrected[l]), .rsp_error(lane_rsp_error[l]),
            .native_req_valid, .native_req_ready, .native_req_write, .native_req_beat, .native_req_tag,
            .native_req_data, .native_rsp_valid, .native_rsp_ready, .native_rsp_write, .native_rsp_tag,
            .native_rsp_data, .native_rsp_corrected, .native_rsp_error, .protocol_fault(lane_guard_protocol_fault[l])
        );

        // The production channel serializes one owned media transaction.
        // A held request or real return on this lane does not gate others.
        VX_hbm3e_codeword_channel #(.ECC_FORMAT(RS_FORMAT)) u_channel (
            .clk, .reset, .storage_format(lane_format[l]),
            .req_valid(native_req_valid), .req_ready(native_req_ready), .req_write(native_req_write),
            .req_beat(native_req_beat), .req_tag(native_req_tag), .req_wdata(native_req_data),
            .rsp_valid(native_rsp_valid), .rsp_ready(native_rsp_ready), .rsp_write(native_rsp_write),
            .rsp_tag(native_rsp_tag), .rsp_rdata(native_rsp_data),
            .rsp_corrected(native_rsp_corrected), .rsp_error(native_rsp_error),
            .phy_cmd_valid(phy_cmd_valid[l]), .phy_cmd_ready(phy_cmd_ready[l]),
            .phy_cmd_op(phy_cmd_op[l]), .phy_cmd_bank(phy_cmd_bank[l]),
            .phy_cmd_row(phy_cmd_row[l]), .phy_cmd_col(phy_cmd_col[l]),
            .phy_cmd_token(phy_cmd_token[l]), .phy_cmd_wcode(phy_cmd_wcode[l]),
            .phy_cpl_valid(phy_cpl_valid[l]), .phy_cpl_ready(phy_cpl_ready[l]),
            .phy_cpl_write(phy_cpl_write[l]), .phy_cpl_token(phy_cpl_token[l]),
            .phy_cpl_rcode(phy_cpl_rcode[l]), .phy_cpl_error(phy_cpl_error[l]),
            .refresh_overdue(refresh_overdue[l]), .phy_protocol_fault(phy_protocol_fault[l])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            !media_open |-> lane_req_valid[l] == '0 && !native_req_valid);
        assert property (@(posedge clk) disable iff (reset)
            !media_open && phy_cmd_valid[l] |-> phy_cmd_op[l] != 3'd2 && phy_cmd_op[l] != 3'd3);
`endif
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> req_ready == '0 && rsp_valid == '0);
    assert property (@(posedge clk) disable iff (reset)
        format_fire && format_ok |=> media_open && !media_format_ready && !media_format_fault);
    assert property (@(posedge clk) disable iff (reset)
        format_fire && !format_ok |=> media_format_fault && !media_format_ready && !media_open);
    assert property (@(posedge clk) disable iff (reset) media_open |=> media_open);
    assert property (@(posedge clk) disable iff (reset) media_format_fault |=> media_format_fault);
`endif
endmodule
