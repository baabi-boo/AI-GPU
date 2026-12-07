// SPDX-License-Identifier: Apache-2.0
//
// Opt-in two-pseudo-channel composition. The single-channel modules own
// every media transaction, timing decision and codec operation. This top
// only routes native addresses, reserves host tags and arbitrates results.
module VX_hbm3e_codeword_array #(
    parameter integer ECC_FORMAT = 0
) (
    input  wire         clk,
    input  wire         reset,
    output wire [1:0]   storage_format,

    input  wire         req_valid,
    output wire         req_ready,
    input  wire         req_write,
    input  wire [24:0]  req_addr,
    input  wire [7:0]   req_tag,
    input  wire [511:0] req_wdata,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire         rsp_write,
    output wire [7:0]   rsp_tag,
    output wire [511:0] rsp_rdata,
    output wire         rsp_corrected,
    output wire         rsp_error,

    output wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [2],
    output wire [2:0]   phy_cmd_bank [2],
    output wire [14:0]  phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [7:0]   phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],

    input  wire [1:0]   phy_cpl_valid,
    output wire [1:0]   phy_cpl_ready,
    input  wire [1:0]   phy_cpl_write,
    input  wire [7:0]   phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0]   phy_cpl_error,

    output wire [1:0]   refresh_overdue,
    output wire [1:0]   phy_protocol_fault
);
    wire [1:0] ch_format [2];
    wire [1:0] ch_req_ready, ch_rsp_valid, ch_rsp_write, ch_rsp_corrected, ch_rsp_error;
    wire [7:0] ch_rsp_tag [2];
    wire [511:0] ch_rsp_rdata [2];
    reg [1:0] tag_live_q;
    reg [7:0] live_tag_q [2];

    wire req_channel = req_addr[0];
    wire duplicate_tag = (tag_live_q[0] && live_tag_q[0] == req_tag)
                      || (tag_live_q[1] && live_tag_q[1] == req_tag);
    assign storage_format = ch_format[0] == ch_format[1] ? ch_format[0] : 2'd3;
    wire can_route = !reset && storage_format != 2'd3 && !duplicate_tag;
    assign req_ready = can_route && ch_req_ready[req_channel];
    wire take_req = req_valid && req_ready;

    reg next_channel_q, hold_q, held_channel_q;
    // Child results are themselves held until accepted; pin only the
    // selection, not a second copy of the wide response. A late higher
    // priority contender cannot change a result already offered upstream.
    wire rsp_channel = hold_q ? held_channel_q
                    : (ch_rsp_valid[next_channel_q] ? next_channel_q : !next_channel_q);
    assign rsp_valid = !reset && ch_rsp_valid[rsp_channel];
    assign rsp_write = rsp_valid && ch_rsp_write[rsp_channel];
    assign rsp_tag = rsp_valid ? ch_rsp_tag[rsp_channel] : '0;
    assign rsp_rdata = rsp_valid ? ch_rsp_rdata[rsp_channel] : '0;
    assign rsp_corrected = rsp_valid && ch_rsp_corrected[rsp_channel];
    assign rsp_error = rsp_valid && ch_rsp_error[rsp_channel];
    wire take_rsp = rsp_valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            next_channel_q <= 0;
            hold_q <= 0;
            held_channel_q <= 0;
        end else if (take_rsp) begin
            next_channel_q <= !rsp_channel;
            hold_q <= 0;
        end else if (rsp_valid && !hold_q) begin
            held_channel_q <= rsp_channel;
            hold_q <= 1;
        end
    end

    for (genvar c = 0; c < 2; ++c) begin : g_channel
        localparam bit THIS_CHANNEL = (c != 0);
        // The reservation covers execution and every held response cycle.
        // A cross-channel duplicate may be admitted only on the cycle
        // following that tag's actual public response transfer.
        always_ff @(posedge clk) begin
            if (reset) begin
                tag_live_q[c] <= 0;
                live_tag_q[c] <= '0;
            end else if (take_req && req_channel == THIS_CHANNEL) begin
                tag_live_q[c] <= 1;
                live_tag_q[c] <= req_tag;
            end else if (take_rsp && rsp_channel == THIS_CHANNEL) begin
                tag_live_q[c] <= 0;
            end
        end

        VX_hbm3e_codeword_channel #(.ECC_FORMAT(ECC_FORMAT)) u_channel (
            .clk, .reset, .storage_format(ch_format[c]),
            .req_valid(req_valid && can_route && req_channel == THIS_CHANNEL),
            .req_ready(ch_req_ready[c]), .req_write, .req_beat(req_addr[24:1]), .req_tag, .req_wdata,
            .rsp_valid(ch_rsp_valid[c]), .rsp_ready(take_rsp && rsp_channel == THIS_CHANNEL),
            .rsp_write(ch_rsp_write[c]), .rsp_tag(ch_rsp_tag[c]), .rsp_rdata(ch_rsp_rdata[c]),
            .rsp_corrected(ch_rsp_corrected[c]), .rsp_error(ch_rsp_error[c]),
            .phy_cmd_valid(phy_cmd_valid[c]), .phy_cmd_ready(phy_cmd_ready[c]),
            .phy_cmd_op(phy_cmd_op[c]), .phy_cmd_bank(phy_cmd_bank[c]), .phy_cmd_row(phy_cmd_row[c]),
            .phy_cmd_col(phy_cmd_col[c]), .phy_cmd_token(phy_cmd_token[c]), .phy_cmd_wcode(phy_cmd_wcode[c]),
            .phy_cpl_valid(phy_cpl_valid[c]), .phy_cpl_ready(phy_cpl_ready[c]),
            .phy_cpl_write(phy_cpl_write[c]), .phy_cpl_token(phy_cpl_token[c]),
            .phy_cpl_rcode(phy_cpl_rcode[c]), .phy_cpl_error(phy_cpl_error[c]),
            .refresh_overdue(refresh_overdue[c]), .phy_protocol_fault(phy_protocol_fault[c])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            ch_rsp_valid[c] |-> tag_live_q[c] && ch_rsp_tag[c] == live_tag_q[c]);
        assert property (@(posedge clk) disable iff (reset)
            take_req && req_channel == THIS_CHANNEL |-> !tag_live_q[c] && !duplicate_tag);
        assert property (@(posedge clk) disable iff (reset)
            take_rsp && rsp_channel == THIS_CHANNEL && ch_rsp_valid[1-c]
                |=> rsp_valid && rsp_channel != THIS_CHANNEL);
`endif
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_write, rsp_tag, rsp_rdata, rsp_corrected, rsp_error, rsp_channel}));
    assert property (@(posedge clk) disable iff (reset)
        tag_live_q == 2'b11 |-> live_tag_q[0] != live_tag_q[1]);
`endif
endmodule
