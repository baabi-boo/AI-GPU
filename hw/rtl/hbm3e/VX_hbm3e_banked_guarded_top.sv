// SPDX-License-Identifier: Apache-2.0
//
// Opt-in banked guarded memory: one real guard/controller per independently
// timed channel. All requesters route one full physical beat number through
// the same decoder, so any same-beat access uses the same existing guard.
// Unrelated eligible clients can reach healthy lanes while another native
// lane is backpressured. This is not a default path or a physical PHY.
module VX_hbm3e_banked_guarded_top #(
    parameter integer CLIENTS = 4,
    parameter integer CHANNELS = 4,
    parameter integer BANKS = 8,
    parameter integer GROUPS = 4,
    parameter integer ROW_BITS = 15,
    parameter integer COL_BITS = 6,
    parameter integer DATA_BITS = 512,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer NATIVE_TAG_BITS = 8,
    parameter integer GUARD_DEPTH = 8,
    parameter integer CHANNEL_SLOTS = 8,
    parameter integer PHY_GENERATION_BITS = 3,
    parameter integer T_RCD = 8,
    parameter integer T_RP = 8,
    parameter integer T_RAS = 20,
    parameter integer T_FAW = 24,
    parameter integer T_REFI = 384,
    parameter integer T_RFC_PB = 36,
    parameter integer T_RRD_S = 4,
    parameter integer T_RRD_L = 6,
    parameter integer T_CCD_S = 2,
    parameter integer T_CCD_L = 4,
    parameter integer T_RTP = 6,
    parameter integer T_WR = 10,
    parameter integer T_WTR = 8,
    parameter integer T_RTW = 6,
    parameter integer AGE_LIMIT = 64,
    localparam integer CHANNEL_BITS = (CHANNELS > 1 ? $clog2(CHANNELS) : 1),
    localparam integer LOCAL_ADDR_BITS = $clog2(BANKS) + ROW_BITS + COL_BITS,
    localparam integer ADDR_BITS = LOCAL_ADDR_BITS + CHANNEL_BITS,
    localparam integer BANK_BITS = (BANKS > 1 ? $clog2(BANKS) : 1),
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer CODE_BITS = DATA_BITS / 64 * 72,
    localparam integer PHY_SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = PHY_SLOT_BITS + PHY_GENERATION_BITS
) (
    input wire clk,
    input wire reset,

    // One native physical beat domain with independent client handshakes.
    // Low channel bits select the guard; op encodings match that guard.
    input  wire [CLIENTS-1:0]        req_valid,
    output wire [CLIENTS-1:0]        req_ready,
    input  wire [1:0]                req_op [CLIENTS],
    input  wire [ADDR_BITS-1:0]      req_beat [CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] req_tag [CLIENTS],
    input  wire [DATA_BITS-1:0]      req_data [CLIENTS],
    input  wire [BEAT_BYTES-1:0]     req_strobe [CLIENTS],
    output wire [CLIENTS-1:0]        rsp_valid,
    input  wire [CLIENTS-1:0]        rsp_ready,
    output wire [1:0]                rsp_op [CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] rsp_tag [CLIENTS],
    output wire [DATA_BITS-1:0]      rsp_data [CLIENTS],
    output wire [CLIENTS-1:0]        rsp_corrected,
    output wire [CLIENTS-1:0]        rsp_error,

    // Independently timed command/return ports. WR/RD produce one
    // explicit echoed-token result; maintenance commands do not.
    output wire [CHANNELS-1:0]  phy_cmd_valid,
    input  wire [CHANNELS-1:0]  phy_cmd_ready,
    output wire [2:0]            phy_cmd_op [CHANNELS],
    output wire [BANK_BITS-1:0]  phy_cmd_bank [CHANNELS],
    output wire [ROW_BITS-1:0]   phy_cmd_row [CHANNELS],
    output wire [COL_BITS-1:0]   phy_cmd_col [CHANNELS],
    output wire [TOKEN_BITS-1:0] phy_cmd_token [CHANNELS],
    output wire [CODE_BITS-1:0]  phy_cmd_wcode [CHANNELS],
    input  wire [CHANNELS-1:0]  phy_cpl_valid,
    output wire [CHANNELS-1:0]  phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0] phy_cpl_token [CHANNELS],
    input  wire [CODE_BITS-1:0]  phy_cpl_rcode [CHANNELS],
    input  wire [CHANNELS-1:0]  phy_cpl_error,
    output wire [CHANNELS-1:0]  refresh_overdue,
    output wire [CHANNELS-1:0]  phy_protocol_fault,
    output wire                 guard_protocol_fault,
    output wire [CHANNELS-1:0]  lane_guard_protocol_fault,
    output wire [CLIENTS-1:0]   router_protocol_fault
);
    localparam integer GUARD_SLOT_BITS = (GUARD_DEPTH > 1 ? $clog2(GUARD_DEPTH) : 1);
    localparam bit GEOMETRY_OK = (CHANNELS == 2 || CHANNELS == 4) && CLIENTS >= 1
        && DATA_BITS == 512 && CLIENT_TAG_BITS >= 1 && PHY_GENERATION_BITS >= 1 && CHANNEL_SLOTS >= 1
        && GUARD_DEPTH >= 1 && NATIVE_TAG_BITS > GUARD_SLOT_BITS + 1
        && BANKS >= 1 && (BANKS & (BANKS - 1)) == 0 && GROUPS >= 1
        && BANKS % (GROUPS >= 1 ? GROUPS : 1) == 0 && ROW_BITS >= 1 && COL_BITS >= 1;
    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_banked_guarded_top: unsupported guard or lane geometry");
    end

    wire [CLIENTS-1:0] router_req_ready;
    assign req_ready = GEOMETRY_OK ? router_req_ready : '0;
    assign guard_protocol_fault = (|lane_guard_protocol_fault) || (|router_protocol_fault);
    wire [CLIENTS-1:0] lane_req_valid [CHANNELS], lane_req_ready [CHANNELS];
    wire [1:0] lane_req_op [CHANNELS][CLIENTS];
    wire [LOCAL_ADDR_BITS-1:0] lane_req_beat [CHANNELS][CLIENTS];
    wire [CLIENT_TAG_BITS-1:0] lane_req_tag [CHANNELS][CLIENTS];
    wire [DATA_BITS-1:0] lane_req_data [CHANNELS][CLIENTS];
    wire [BEAT_BYTES-1:0] lane_req_strobe [CHANNELS][CLIENTS];
    wire [CLIENTS-1:0] lane_rsp_valid [CHANNELS], lane_rsp_ready [CHANNELS];
    wire [1:0] lane_rsp_op [CHANNELS][CLIENTS];
    wire [CLIENT_TAG_BITS-1:0] lane_rsp_tag [CHANNELS][CLIENTS];
    wire [DATA_BITS-1:0] lane_rsp_data [CHANNELS][CLIENTS];
    wire [CLIENTS-1:0] lane_rsp_corrected [CHANNELS], lane_rsp_error [CHANNELS];

    VX_hbm3e_channel_guard_router #(
        .CLIENTS(CLIENTS), .CHANNELS(CHANNELS), .LOCAL_ADDR_BITS(LOCAL_ADDR_BITS),
        .DATA_BITS(DATA_BITS), .CLIENT_TAG_BITS(CLIENT_TAG_BITS)
    ) u_router (
        .clk, .reset, .req_valid(GEOMETRY_OK ? req_valid : '0), .req_ready(router_req_ready),
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .lane_req_valid, .lane_req_ready, .lane_req_op, .lane_req_beat, .lane_req_tag,
        .lane_req_data, .lane_req_strobe, .lane_rsp_valid, .lane_rsp_ready, .lane_rsp_op,
        .lane_rsp_tag, .lane_rsp_data, .lane_rsp_corrected, .lane_rsp_error, .router_protocol_fault
    );

    for (genvar l = 0; l < CHANNELS; l = l + 1) begin : g_lane
        // The PHY token and refresh state stay lane-local. Packing this
        // one-channel port is pure wiring; no PHY command or ACK is made up.
        wire [0:0] cmd_valid, cpl_ready, overdue, phy_fault;
        wire [2:0] cmd_op [1];
        wire [BANK_BITS-1:0] cmd_bank [1];
        wire [ROW_BITS-1:0] cmd_row [1];
        wire [COL_BITS-1:0] cmd_col [1];
        wire [TOKEN_BITS-1:0] cmd_token [1], cpl_token [1];
        wire [CODE_BITS-1:0] cmd_wcode [1], cpl_rcode [1];
        assign phy_cmd_valid[l] = cmd_valid[0];
        assign phy_cmd_op[l] = cmd_op[0];
        assign phy_cmd_bank[l] = cmd_bank[0];
        assign phy_cmd_row[l] = cmd_row[0];
        assign phy_cmd_col[l] = cmd_col[0];
        assign phy_cmd_token[l] = cmd_token[0];
        assign phy_cmd_wcode[l] = cmd_wcode[0];
        assign cpl_token[0] = phy_cpl_token[l];
        assign cpl_rcode[0] = phy_cpl_rcode[l];
        assign phy_cpl_ready[l] = cpl_ready[0];
        assign refresh_overdue[l] = overdue[0];
        assign phy_protocol_fault[l] = phy_fault[0];

        VX_hbm3e_guarded_top #(
            .CLIENTS(CLIENTS), .CHANNELS(1), .BANKS(BANKS), .GROUPS(GROUPS),
            .ROW_BITS(ROW_BITS), .COL_BITS(COL_BITS), .DATA_BITS(DATA_BITS),
            .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .NATIVE_TAG_BITS(NATIVE_TAG_BITS),
            .GUARD_DEPTH(GUARD_DEPTH), .CHANNEL_SLOTS(CHANNEL_SLOTS),
            .PHY_GENERATION_BITS(PHY_GENERATION_BITS),
            .T_RCD(T_RCD), .T_RP(T_RP), .T_RAS(T_RAS), .T_FAW(T_FAW), .T_REFI(T_REFI),
            .T_RFC_PB(T_RFC_PB), .T_RRD_S(T_RRD_S), .T_RRD_L(T_RRD_L),
            .T_CCD_S(T_CCD_S), .T_CCD_L(T_CCD_L), .T_RTP(T_RTP), .T_WR(T_WR),
            .T_WTR(T_WTR), .T_RTW(T_RTW), .AGE_LIMIT(AGE_LIMIT)
        ) u_guarded (
            .clk, .reset,
            .req_valid(lane_req_valid[l]), .req_ready(lane_req_ready[l]), .req_op(lane_req_op[l]),
            .req_beat(lane_req_beat[l]), .req_tag(lane_req_tag[l]),
            .req_data(lane_req_data[l]), .req_strobe(lane_req_strobe[l]),
            .rsp_valid(lane_rsp_valid[l]), .rsp_ready(lane_rsp_ready[l]), .rsp_op(lane_rsp_op[l]),
            .rsp_tag(lane_rsp_tag[l]), .rsp_data(lane_rsp_data[l]),
            .rsp_corrected(lane_rsp_corrected[l]), .rsp_error(lane_rsp_error[l]),
            .phy_cmd_valid(cmd_valid), .phy_cmd_ready({phy_cmd_ready[l]}), .phy_cmd_op(cmd_op),
            .phy_cmd_bank(cmd_bank), .phy_cmd_row(cmd_row), .phy_cmd_col(cmd_col),
            .phy_cmd_token(cmd_token), .phy_cmd_wcode(cmd_wcode),
            .phy_cpl_valid({phy_cpl_valid[l]}), .phy_cpl_ready(cpl_ready),
            .phy_cpl_token(cpl_token), .phy_cpl_rcode(cpl_rcode), .phy_cpl_error({phy_cpl_error[l]}),
            .refresh_overdue(overdue), .phy_protocol_fault(phy_fault), .guard_protocol_fault(lane_guard_protocol_fault[l])
        );
    end
endmodule
