// SPDX-License-Identifier: Apache-2.0
//
// One finite RS1 patrol per physical lane with a shared, banked ingress.
// Ordinary endpoints can only read/write. Every requester of a physical
// beat uses the same P81 lane guard, including each explicit patrol SCRUB.
//
// A single trusted owner declares the already provisioned format at P81.
// Only its registered, monotonic media_open enables new RUN or control
// transfers; no command, timer or permit starts while media is closed.
// The latch is not media authentication, a format probe or conversion.
//
// Each run authorizes a half-open local byte interval. The full physical
// beat is {local_beat[23:0], lane[1:0]}; local cursors may equal the exclusive
// 0x40000000 limit and are not global byte addresses. Raw same-lane ordinary
// offers and the independent hint only defer new patrol work. They cannot
// cancel held offers or owed work or certify idleness. Reset is coordinated
// with all guards and backing lanes; it does not restore stored codewords.
// No device mapping, physical Chipkill, global span or default path.
module VX_hbm3e_banked_guarded_rs_patrol_service #(
    parameter integer FOREGROUND_CLIENTS = 2,
    parameter integer GUARD_DEPTH = 4,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4
) (
    input  wire                             clk,
    input  wire                             reset,

    input  wire                             media_format_valid,
    output wire                             media_format_ready,
    input  wire [1:0]                       media_format,
    output wire [1:0]                       storage_format,
    output wire                             media_open,
    output wire                             media_format_fault,

    // Trusted ordinary addresses are full 26-bit normalized physical beats.
    // Ordinary clients cannot select SCRUB. Zero-mask writes remain no-ops.
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_req_ready,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_write,
    input  wire [25:0]                      fg_req_beat [FOREGROUND_CLIENTS],
    input  wire [7:0]                       fg_req_tag [FOREGROUND_CLIENTS],
    input  wire [511:0]                     fg_req_data [FOREGROUND_CLIENTS],
    input  wire [63:0]                      fg_req_strobe [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_valid,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_ready,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_write,
    output wire [7:0]                       fg_rsp_tag [FOREGROUND_CLIENTS],
    output wire [511:0]                     fg_rsp_data [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_corrected,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_error,

    // Lane-local byte interval, with independent run, control and receipt.
    // Identical run tags on different lanes are separate owners.
    input  wire [3:0]                       foreground_busy_hint,
    input  wire [3:0]                       patrol_run_valid,
    output wire [3:0]                       patrol_run_ready,
    input  wire [7:0]                       patrol_run_tag [4],
    input  wire [31:0]                      patrol_run_start_addr [4],
    input  wire [31:0]                      patrol_run_end_addr [4],
    input  wire [24:0]                      patrol_run_max_attempts [4],
    input  wire [31:0]                      patrol_run_max_cycles [4],
    input  wire [15:0]                      patrol_run_gap_cycles [4],
    input  wire [3:0]                       patrol_ctrl_valid,
    output wire [3:0]                       patrol_ctrl_ready,
    input  wire [7:0]                       patrol_ctrl_tag [4],
    input  wire [1:0]                       patrol_ctrl_op [4],
    output wire [3:0]                       patrol_busy,
    output wire [3:0]                       patrol_paused,
    output wire [3:0]                       patrol_control_fault,
    output wire [3:0]                       patrol_protocol_fault,
    output wire [3:0]                       patrol_rsp_valid,
    input  wire [3:0]                       patrol_rsp_ready,
    output wire [7:0]                       patrol_rsp_tag [4],
    output wire [2:0]                       patrol_rsp_status [4],
    output wire [31:0]                      patrol_rsp_next_addr [4],
    output wire [24:0]                      patrol_rsp_attempted [4],
    output wire [24:0]                      patrol_rsp_clean [4],
    output wire [24:0]                      patrol_rsp_repaired [4],
    output wire [3:0]                       patrol_rsp_failed_valid,
    output wire [31:0]                      patrol_rsp_failed_addr [4],
    // P35 reports a generic media error, not a codec/transport root cause.
    output wire [2:0]                       patrol_rsp_port_status [4],
    output wire [31:0]                      patrol_rsp_elapsed_cycles [4],

    // P81 codeword PHY ABI. Each completion echoes a lane-local 8-bit
    // token and direction. Equal tokens on different lanes share no debt.
    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [7:0]                       phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [3:0]                       phy_cpl_write,
    input  wire [7:0]                       phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [ALL_CLIENTS-1:0]           router_protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    if (FOREGROUND_CLIENTS < 1) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_banked_guarded_rs_patrol_service: foreground client required");
    end

    wire [ALL_CLIENTS-1:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [ALL_CLIENTS-1:0] guard_rsp_corrected, guard_rsp_error;
    wire [1:0] guard_req_op [ALL_CLIENTS], guard_rsp_op [ALL_CLIENTS];
    wire [25:0] guard_req_beat [ALL_CLIENTS];
    wire [7:0] guard_req_tag [ALL_CLIENTS], guard_rsp_tag [ALL_CLIENTS];
    wire [511:0] guard_req_data [ALL_CLIENTS], guard_rsp_data [ALL_CLIENTS];
    wire [63:0] guard_req_strobe [ALL_CLIENTS];

    for (genvar c = 0; c < FOREGROUND_CLIENTS; ++c) begin : g_foreground
        assign guard_req_valid[c] = fg_req_valid[c];
        assign fg_req_ready[c] = guard_req_ready[c];
        assign guard_req_op[c] = fg_req_write[c] ? WRITE : READ;
        assign guard_req_beat[c] = fg_req_beat[c];
        assign guard_req_tag[c] = fg_req_tag[c];
        assign guard_req_data[c] = fg_req_data[c];
        assign guard_req_strobe[c] = fg_req_strobe[c];

        assign fg_rsp_valid[c] = guard_rsp_valid[c];
        assign guard_rsp_ready[c] = fg_rsp_ready[c];
        assign fg_rsp_write[c] = guard_rsp_op[c] == WRITE;
        assign fg_rsp_tag[c] = guard_rsp_tag[c];
        assign fg_rsp_data[c] = guard_rsp_data[c];
        assign fg_rsp_corrected[c] = guard_rsp_corrected[c];
        assign fg_rsp_error[c] = guard_rsp_error[c];

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            fg_rsp_valid[c] |-> guard_rsp_op[c] == READ || guard_rsp_op[c] == WRITE);
`endif
    end

    wire [3:0] patrol_foreground_busy;
    for (genvar l = 0; l < 4; ++l) begin : g_patrol
        localparam integer PATROL_CLIENT = FOREGROUND_CLIENTS + l;
        localparam [1:0] LANE = 2'(l);
        wire [23:0] local_scrub_beat;
        wire [FOREGROUND_CLIENTS-1:0] same_lane_offer;
        for (genvar c = 0; c < FOREGROUND_CLIENTS; ++c) begin : g_pressure
            assign same_lane_offer[c] = fg_req_valid[c] && fg_req_beat[c][1:0] == LANE;
        end
        assign patrol_foreground_busy[l] = foreground_busy_hint[l] || (|same_lane_offer);
        assign guard_req_beat[PATROL_CLIENT] = {local_scrub_beat, LANE};

        // Only admission is qualified here. P81 cannot re-close a live
        // mount except under coordinated reset. The P35/P81 work and
        // receipt paths have no live qualification or alternate source.
        wire run_ready_i, ctrl_ready_i;
        assign patrol_run_ready[l] = media_open && run_ready_i;
        assign patrol_ctrl_ready[l] = media_open && ctrl_ready_i;
        VX_hbm3e_guarded_scrub_patrol #(.ADDR_BITS(24), .CLIENT_TAG_BITS(8), .TAG_BITS(8)) u_patrol (
            .clk, .reset,
            .run_valid(media_open && patrol_run_valid[l]), .run_ready(run_ready_i), .run_tag(patrol_run_tag[l]),
            .run_start_addr(patrol_run_start_addr[l]), .run_end_addr(patrol_run_end_addr[l]),
            .run_max_attempts(patrol_run_max_attempts[l]), .run_max_cycles(patrol_run_max_cycles[l]),
            .run_gap_cycles(patrol_run_gap_cycles[l]), .foreground_busy(patrol_foreground_busy[l]),
            .ctrl_valid(media_open && patrol_ctrl_valid[l]), .ctrl_ready(ctrl_ready_i), .ctrl_tag(patrol_ctrl_tag[l]),
            .ctrl_op(patrol_ctrl_op[l]), .busy(patrol_busy[l]), .paused(patrol_paused[l]),
            .control_fault(patrol_control_fault[l]), .protocol_fault(patrol_protocol_fault[l]),
            .rsp_valid(patrol_rsp_valid[l]), .rsp_ready(patrol_rsp_ready[l]), .rsp_tag(patrol_rsp_tag[l]),
            .rsp_status(patrol_rsp_status[l]), .rsp_next_addr(patrol_rsp_next_addr[l]),
            .rsp_attempted(patrol_rsp_attempted[l]), .rsp_clean(patrol_rsp_clean[l]),
            .rsp_repaired(patrol_rsp_repaired[l]), .rsp_failed_valid(patrol_rsp_failed_valid[l]),
            .rsp_failed_addr(patrol_rsp_failed_addr[l]), .rsp_port_status(patrol_rsp_port_status[l]),
            .rsp_elapsed_cycles(patrol_rsp_elapsed_cycles[l]),
            .guard_req_valid(guard_req_valid[PATROL_CLIENT]), .guard_req_ready(guard_req_ready[PATROL_CLIENT]),
            .guard_req_op(guard_req_op[PATROL_CLIENT]), .guard_req_beat(local_scrub_beat),
            .guard_req_tag(guard_req_tag[PATROL_CLIENT]), .guard_req_data(guard_req_data[PATROL_CLIENT]),
            .guard_req_strobe(guard_req_strobe[PATROL_CLIENT]), .guard_rsp_valid(guard_rsp_valid[PATROL_CLIENT]),
            .guard_rsp_ready(guard_rsp_ready[PATROL_CLIENT]), .guard_rsp_op(guard_rsp_op[PATROL_CLIENT]),
            .guard_rsp_tag(guard_rsp_tag[PATROL_CLIENT]), .guard_rsp_data(guard_rsp_data[PATROL_CLIENT]),
            .guard_rsp_corrected(guard_rsp_corrected[PATROL_CLIENT]), .guard_rsp_error(guard_rsp_error[PATROL_CLIENT])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            !media_open |-> !patrol_run_ready[l] && !patrol_ctrl_ready[l] && !patrol_busy[l]
                && !patrol_rsp_valid[l] && !guard_req_valid[PATROL_CLIENT]);
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[PATROL_CLIENT] |-> guard_req_op[PATROL_CLIENT] == 2'd2
                && guard_req_beat[PATROL_CLIENT][1:0] == LANE
                && guard_req_data[PATROL_CLIENT] == '0 && guard_req_strobe[PATROL_CLIENT] == '0);
        assert property (@(posedge clk) disable iff (reset)
            guard_rsp_valid[PATROL_CLIENT] |-> guard_rsp_op[PATROL_CLIENT] == 2'd2);
`endif
    end

    VX_hbm3e_banked_guarded_rs_codeword_top #(
        .CLIENTS(ALL_CLIENTS), .CLIENT_TAG_BITS(8), .GUARD_DEPTH(GUARD_DEPTH)
    ) u_banked (
        .clk, .reset, .media_format_valid, .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data),
        .req_strobe(guard_req_strobe), .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> fg_req_ready == '0 && fg_rsp_valid == '0);
`endif
endmodule
