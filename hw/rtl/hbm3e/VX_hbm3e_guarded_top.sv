// SPDX-License-Identifier: Apache-2.0
//
// Multi-requester HBM endpoint. Every client shares one physical beat
// reservation table, ahead of individually scheduled memory channels.
// Connect scrub and masked writers to client ports; none may bypass the
// guard at the same physical addresses. This is still a PHY adapter boundary.
module VX_hbm3e_guarded_top #(
    parameter integer CLIENTS = 3,
    parameter integer CHANNELS = 2,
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
    localparam integer ADDR_BITS = $clog2(CHANNELS) + $clog2(BANKS) + ROW_BITS + COL_BITS,
    localparam integer BANK_BITS = (BANKS > 1 ? $clog2(BANKS) : 1),
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer CODE_BITS = DATA_BITS / 64 * 72,
    localparam integer PHY_SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = PHY_SLOT_BITS + PHY_GENERATION_BITS
) (
    input wire clk,
    input wire reset,

    // One shared ingress: native physical beat numbers and client-local tags.
    // Operation encodings: 0 read, 1 (possibly masked) write, 2 scrub.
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
    output wire                 guard_protocol_fault
);
    wire native_req_valid, native_req_ready, native_req_write;
    wire [ADDR_BITS-1:0] native_req_beat;
    wire [NATIVE_TAG_BITS-1:0] native_req_tag;
    wire [DATA_BITS-1:0] native_req_data;
    wire native_rsp_valid, native_rsp_ready, native_rsp_write;
    wire native_rsp_error, native_rsp_corrected;
    wire [NATIVE_TAG_BITS-1:0] native_rsp_tag;
    wire [DATA_BITS-1:0] native_rsp_data;

    VX_hbm3e_beat_guard #(
        .CLIENTS(CLIENTS), .ADDR_BITS(ADDR_BITS), .DATA_BITS(DATA_BITS),
        .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .NATIVE_TAG_BITS(NATIVE_TAG_BITS), .DEPTH(GUARD_DEPTH)
    ) u_guard (
        .clk, .reset,
        .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .native_req_valid, .native_req_ready, .native_req_write, .native_req_beat, .native_req_tag, .native_req_data,
        .native_rsp_valid, .native_rsp_ready, .native_rsp_write, .native_rsp_tag, .native_rsp_data,
        .native_rsp_corrected, .native_rsp_error, .protocol_fault(guard_protocol_fault)
    );

    VX_hbm3e_controller #(
        .CHANNELS(CHANNELS), .BANKS(BANKS), .GROUPS(GROUPS), .ROW_BITS(ROW_BITS),
        .COL_BITS(COL_BITS), .DATA_BITS(DATA_BITS), .TAG_BITS(NATIVE_TAG_BITS),
        .SLOTS(CHANNEL_SLOTS), .TOKEN_GENERATION_BITS(PHY_GENERATION_BITS),
        .T_RCD(T_RCD), .T_RP(T_RP), .T_RAS(T_RAS), .T_FAW(T_FAW), .T_REFI(T_REFI), .T_RFC_PB(T_RFC_PB),
        .T_RRD_S(T_RRD_S), .T_RRD_L(T_RRD_L), .T_CCD_S(T_CCD_S), .T_CCD_L(T_CCD_L),
        .T_RTP(T_RTP), .T_WR(T_WR), .T_WTR(T_WTR), .T_RTW(T_RTW), .AGE_LIMIT(AGE_LIMIT)
    ) u_controller (
        .clk, .reset,
        .req_valid(native_req_valid), .req_ready(native_req_ready),
        .req_write(native_req_write), .req_addr(native_req_beat), .req_tag(native_req_tag), .req_wdata(native_req_data),
        .rsp_valid(native_rsp_valid), .rsp_ready(native_rsp_ready), .rsp_write(native_rsp_write),
        .rsp_tag(native_rsp_tag), .rsp_rdata(native_rsp_data), .rsp_corrected(native_rsp_corrected), .rsp_error(native_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault
    );
endmodule
