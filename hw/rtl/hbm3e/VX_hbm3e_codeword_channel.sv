// SPDX-License-Identifier: Apache-2.0
//
// Serialized, opt-in codeword memory path for one modeled pseudo-channel.
// Only the scheduler and the selected published codec implement those
// functions. This wrapper owns one host transaction and one media token.
module VX_hbm3e_codeword_channel #(
    parameter integer ECC_FORMAT = 0
) (
    input  wire         clk,
    input  wire         reset,
    output wire [1:0]   storage_format,

    input  wire         req_valid,
    output wire         req_ready,
    input  wire         req_write,
    input  wire [23:0]  req_beat,
    input  wire [7:0]   req_tag,
    input  wire [511:0] req_wdata,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire         rsp_write,
    output wire [7:0]   rsp_tag,
    output wire [511:0] rsp_rdata,
    output wire         rsp_corrected,
    output wire         rsp_error,

    output wire         phy_cmd_valid,
    input  wire         phy_cmd_ready,
    output wire [2:0]   phy_cmd_op,
    output wire [2:0]   phy_cmd_bank,
    output wire [14:0]  phy_cmd_row,
    output wire [5:0]   phy_cmd_col,
    output wire [7:0]   phy_cmd_token,
    output wire [575:0] phy_cmd_wcode,

    input  wire         phy_cpl_valid,
    output wire         phy_cpl_ready,
    input  wire         phy_cpl_write,
    input  wire [7:0]   phy_cpl_token,
    input  wire [575:0] phy_cpl_rcode,
    input  wire         phy_cpl_error,

    output wire         refresh_overdue,
    output reg          phy_protocol_fault
);
    localparam [2:0] RD = 3'd2, WR = 3'd3;
    typedef enum logic [3:0] {
        IDLE, ENCODE_REQ, ENCODE_RSP, SCHEDULE, WAIT_CAS, WAIT_CPL,
        DECODE_REQ, DECODE_RSP, RESULT
    } state_t;
    state_t state_q;
    reg write_q, corrected_q, error_q;
    reg [23:0] beat_q;
    reg [7:0] tag_q, token_q;
    // Each buffer changes ownership by phase. In particular, code_q is
    // either the finished encode for WR or a trusted captured RD return.
    reg [511:0] data_q;
    reg [575:0] code_q;

    wire sched_ready, sched_cmd_valid;
    wire [7:0] sched_cmd_token;
    wire cmd_is_cas = phy_cmd_op == RD || phy_cmd_op == WR;
    wire cas_fire = phy_cmd_valid && phy_cmd_ready && cmd_is_cas;
    assign phy_cmd_valid = !reset && sched_cmd_valid;
    assign phy_cmd_token = cmd_is_cas ? sched_cmd_token : '0;
    assign phy_cmd_wcode = phy_cmd_op == WR ? code_q : '0;

    // A CAS offer is not a launch. The same edge as the accepted CAS is
    // the earliest legal acknowledgment; otherwise wait for its echo.
    assign phy_cpl_ready = !reset;
    wire cpl_fire = phy_cpl_valid && phy_cpl_ready;
    wire owns_cpl = (state_q == WAIT_CPL || (state_q == WAIT_CAS && cas_fire))
                 && phy_cpl_token == token_q && phy_cpl_write == write_q;
    wire good_echo = cpl_fire && owns_cpl;
    wire bad_echo = cpl_fire && !owns_cpl;
    wire channel_fault = refresh_overdue || phy_protocol_fault || bad_echo;

    wire codec_req_ready, codec_rsp_valid, codec_rsp_decode;
    wire [7:0] codec_rsp_tag;
    wire [511:0] codec_rsp_data;
    wire [575:0] codec_rsp_code;
    wire codec_rsp_corrected, codec_rsp_error;
    wire codec_rsp_ready = state_q == ENCODE_RSP || state_q == DECODE_RSP;
    wire codec_bad = codec_rsp_error || codec_rsp_tag != tag_q
                  || codec_rsp_decode != (state_q == DECODE_RSP);

    assign req_ready = !reset && state_q == IDLE && storage_format != 2'd3;
    assign rsp_valid = !reset && state_q == RESULT;
    assign rsp_tag = rsp_valid ? tag_q : '0;
    assign rsp_write = rsp_valid && write_q;
    assign rsp_error = rsp_valid && error_q;
    assign rsp_corrected = rsp_valid && !write_q && !error_q && corrected_q;
    assign rsp_rdata = rsp_valid && !write_q && !error_q ? data_q : '0;

    VX_hbm3e_scheduler #(.DEPTH(1)) u_scheduler (
        .clk, .reset,
        .req_valid(state_q == SCHEDULE), .req_ready(sched_ready), .req_write(write_q),
        .req_bank(beat_q[8:6]), .req_row(beat_q[23:9]), .req_col(beat_q[5:0]), .req_tag(token_q),
        .cmd_valid(sched_cmd_valid), .cmd_ready(!reset && phy_cmd_ready), .cmd_op(phy_cmd_op),
        .cmd_bank(phy_cmd_bank), .cmd_row(phy_cmd_row), .cmd_col(phy_cmd_col),
        .cmd_tag(sched_cmd_token), .refresh_overdue
    );

    VX_hbm3e_codeword_port #(.ECC_FORMAT(ECC_FORMAT)) u_codeword (
        .clk, .reset, .storage_format,
        .req_valid(state_q == ENCODE_REQ || state_q == DECODE_REQ), .req_ready(codec_req_ready),
        .req_decode(state_q == DECODE_REQ), .req_tag(tag_q),
        .req_data(data_q), .req_code(code_q),
        .rsp_valid(codec_rsp_valid), .rsp_ready(codec_rsp_ready),
        .rsp_decode(codec_rsp_decode), .rsp_tag(codec_rsp_tag), .rsp_data(codec_rsp_data),
        .rsp_code(codec_rsp_code), .rsp_corrected(codec_rsp_corrected), .rsp_error(codec_rsp_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            write_q <= 0;
            error_q <= 0;
            corrected_q <= 0;
            beat_q <= '0;
            tag_q <= '0;
            token_q <= '0;
            data_q <= '0;
            code_q <= '0;
            phy_protocol_fault <= 0;
        end else begin
            if (bad_echo)
                phy_protocol_fault <= 1;
            case (state_q)
                IDLE: if (req_valid && req_ready) begin
                    write_q <= req_write;
                    beat_q <= req_beat;
                    tag_q <= req_tag;
                    token_q <= token_q + 1'b1;
                    data_q <= req_write ? req_wdata : '0;
                    corrected_q <= 0;
                    error_q <= channel_fault;
                    if (channel_fault)
                        state_q <= RESULT;
                    else
                        state_q <= req_write ? ENCODE_REQ : SCHEDULE;
                end
                ENCODE_REQ: if (codec_req_ready)
                    state_q <= ENCODE_RSP;
                ENCODE_RSP: if (codec_rsp_valid) begin
                    if (codec_bad || channel_fault) begin
                        error_q <= 1;
                        state_q <= RESULT;
                    end else begin
                        code_q <= codec_rsp_code;
                        state_q <= SCHEDULE;
                    end
                end
                SCHEDULE: if (sched_ready)
                    state_q <= WAIT_CAS;
                WAIT_CAS, WAIT_CPL: begin
                    if (good_echo) begin
                        if (phy_cpl_error || channel_fault || write_q) begin
                            error_q <= phy_cpl_error || channel_fault;
                            state_q <= RESULT;
                        end else begin
                            code_q <= phy_cpl_rcode;
                            state_q <= DECODE_REQ;
                        end
                    end else if (cas_fire) begin
                        // Missed/malformed returns never release ownership.
                        state_q <= WAIT_CPL;
                    end
                end
                DECODE_REQ: if (codec_req_ready)
                    state_q <= DECODE_RSP;
                DECODE_RSP: if (codec_rsp_valid) begin
                    error_q <= codec_bad || channel_fault;
                    corrected_q <= !codec_bad && !channel_fault && codec_rsp_corrected;
                    data_q <= codec_rsp_data;
                    state_q <= RESULT;
                end
                RESULT: if (rsp_ready)
                    state_q <= IDLE;
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_tag, rsp_write, rsp_rdata, rsp_corrected, rsp_error}));
    assert property (@(posedge clk) disable iff (reset)
        phy_cmd_valid && !phy_cmd_ready |=> phy_cmd_valid
        && $stable({phy_cmd_op, phy_cmd_bank, phy_cmd_row, phy_cmd_col, phy_cmd_token, phy_cmd_wcode}));
    assert property (@(posedge clk) disable iff (reset)
        cas_fire |-> state_q == WAIT_CAS && phy_cmd_token == token_q && (phy_cmd_op == WR) == write_q);
    assert property (@(posedge clk) disable iff (reset)
        state_q == WAIT_CPL && !good_echo |=> state_q == WAIT_CPL);
    assert property (@(posedge clk) disable iff (reset)
        state_q == WAIT_CPL && good_echo && write_q |=> rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> !req_ready && ((!rsp_error && !rsp_write) || (!rsp_corrected && rsp_rdata == 0)));
`endif
endmodule
