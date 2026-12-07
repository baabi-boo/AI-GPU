// SPDX-License-Identifier: Apache-2.0
//
// Opt-in RS-only physical-beat service. Two ordinary clients and one finite
// patrol share one reservation table and one stored-codeword path. Only the
// trusted run port can request maintenance; no timer or default path starts it.
module VX_hbm3e_guarded_rs_patrol_service (
    input  wire         clk,
    input  wire         reset,

    // A trusted owner declares the existing media's format once after reset.
    // OPEN or FAULT appears on the next cycle and lasts until coordinated
    // reset. This neither detects the old format nor converts stored bytes.
    input  wire         media_format_valid,
    output wire         media_format_ready,
    input  wire [1:0]   media_format,
    output wire [1:0]   storage_format,
    output wire         media_open,
    output wire         media_format_fault,

    // Physical beat addresses and per-client tags. Only READ/WRITE are
    // representable. All writes retain the shared guard's real byte strobes,
    // including a zero mask as a local no-op, not a media write receipt.
    input  wire [1:0]   fg_req_valid,
    output wire [1:0]   fg_req_ready,
    input  wire [1:0]   fg_req_write,
    input  wire [24:0]  fg_req_beat [2],
    input  wire [7:0]   fg_req_tag [2],
    input  wire [511:0] fg_req_data [2],
    input  wire [63:0]  fg_req_strobe [2],
    output wire [1:0]   fg_rsp_valid,
    input  wire [1:0]   fg_rsp_ready,
    output wire [1:0]   fg_rsp_write,
    output wire [7:0]   fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2],
    output wire [1:0]   fg_rsp_corrected,
    output wire [1:0]   fg_rsp_error,

    // Trusted aligned byte interval [start,end). P35 enforces the finite
    // budgets, gap and permit and owns all status/counter semantics. Pressure
    // is a hint for new work, not idle detection or cancellation of owed work.
    input  wire         foreground_busy,
    input  wire         patrol_run_valid,
    output wire         patrol_run_ready,
    input  wire [7:0]   patrol_run_tag,
    input  wire [31:0]  patrol_run_start_addr,
    input  wire [31:0]  patrol_run_end_addr,
    input  wire [25:0]  patrol_run_max_attempts,
    input  wire [31:0]  patrol_run_max_cycles,
    input  wire [15:0]  patrol_run_gap_cycles,
    input  wire         patrol_ctrl_valid,
    output wire         patrol_ctrl_ready,
    input  wire [7:0]   patrol_ctrl_tag,
    input  wire [1:0]   patrol_ctrl_op,
    output wire         patrol_busy,
    output wire         patrol_paused,
    output wire         patrol_control_fault,
    output wire         patrol_protocol_fault,

    output wire         patrol_rsp_valid,
    input  wire         patrol_rsp_ready,
    output wire [7:0]   patrol_rsp_tag,
    output wire [2:0]   patrol_rsp_status,
    output wire [31:0]  patrol_rsp_next_addr,
    output wire [25:0]  patrol_rsp_attempted,
    output wire [25:0]  patrol_rsp_clean,
    output wire [25:0]  patrol_rsp_repaired,
    output wire         patrol_rsp_failed_valid,
    output wire [31:0]  patrol_rsp_failed_addr,
    output wire [2:0]   patrol_rsp_port_status,
    output wire [31:0]  patrol_rsp_elapsed_cycles,

    // Exact codeword media ABI, distinct from the default native PHY. Lane
    // tokens and return direction are retained; coordinate reset with media
    // and both requesters. Reset does not clear media or promise rollback.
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
    output wire [1:0]   phy_protocol_fault,
    output wire         guard_protocol_fault
);
    localparam [1:0] RS_FORMAT = 2'd1;
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam integer PATROL_CLIENT = 2;

    typedef enum logic [1:0] {UNBOUND, OPEN, REJECTED} mount_state_t;
    mount_state_t mount_q;

    assign media_format_ready = !reset && mount_q == UNBOUND;
    assign media_open = !reset && mount_q == OPEN;
    assign media_format_fault = !reset && mount_q == REJECTED;
    wire mount_accept = media_format_valid && media_format_ready;
    wire mount_matches = media_format == RS_FORMAT && storage_format == RS_FORMAT;

    always_ff @(posedge clk) begin
        if (reset)
            mount_q <= UNBOUND;
        else if (mount_accept)
            mount_q <= mount_matches ? OPEN : REJECTED;
    end

    wire [2:0]   guard_req_valid, guard_req_ready;
    wire [1:0]   guard_req_op [3];
    wire [24:0]  guard_req_beat [3];
    wire [7:0]   guard_req_tag [3];
    wire [511:0] guard_req_data [3];
    wire [63:0]  guard_req_strobe [3];
    wire [2:0]   guard_rsp_valid, guard_rsp_ready;
    wire [1:0]   guard_rsp_op [3];
    wire [7:0]   guard_rsp_tag [3];
    wire [511:0] guard_rsp_data [3];
    wire [2:0]   guard_rsp_corrected, guard_rsp_error;

    for (genvar client = 0; client < 2; ++client) begin : g_foreground
        assign guard_req_valid[client] = media_open && fg_req_valid[client];
        assign fg_req_ready[client] = media_open && guard_req_ready[client];
        assign guard_req_op[client] = fg_req_write[client] ? WRITE : READ;
        assign guard_req_beat[client] = fg_req_beat[client];
        assign guard_req_tag[client] = fg_req_tag[client];
        assign guard_req_data[client] = fg_req_data[client];
        assign guard_req_strobe[client] = fg_req_strobe[client];

        assign fg_rsp_valid[client] = media_open && guard_rsp_valid[client];
        assign guard_rsp_ready[client] = media_open && fg_rsp_ready[client];
        assign fg_rsp_write[client] = guard_rsp_op[client] == WRITE;
        assign fg_rsp_tag[client] = guard_rsp_tag[client];
        assign fg_rsp_data[client] = guard_rsp_data[client];
        assign fg_rsp_corrected[client] = guard_rsp_corrected[client];
        assign fg_rsp_error[client] = guard_rsp_error[client];

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            fg_rsp_valid[client] |-> guard_rsp_op[client] == READ || guard_rsp_op[client] == WRITE);
        assert property (@(posedge clk) disable iff (reset)
            fg_rsp_valid[client] && !fg_rsp_ready[client] |=> fg_rsp_valid[client] &&
            $stable({fg_rsp_write[client], fg_rsp_tag[client], fg_rsp_data[client],
                     fg_rsp_corrected[client], fg_rsp_error[client]}));
`endif
    end

    // The open latch cannot fall while work is owed except on coordinated
    // reset; these qualifiers do not revoke any held offer or result.
    wire patrol_run_ready_i, patrol_ctrl_ready_i, patrol_rsp_valid_i;
    wire patrol_guard_req_valid, patrol_guard_rsp_ready;
    // Check raw foreground offers even when the shared guard is full.
    // No READY or accept signal feeds this hint.
    wire patrol_foreground_busy = foreground_busy || (|fg_req_valid);

    assign patrol_run_ready = media_open && patrol_run_ready_i;
    assign patrol_ctrl_ready = media_open && patrol_ctrl_ready_i;
    assign patrol_rsp_valid = media_open && patrol_rsp_valid_i;
    assign guard_req_valid[PATROL_CLIENT] = media_open && patrol_guard_req_valid;
    assign guard_rsp_ready[PATROL_CLIENT] = media_open && patrol_guard_rsp_ready;

    VX_hbm3e_guarded_scrub_patrol #(
        .ADDR_BITS(25), .CLIENT_TAG_BITS(8), .TAG_BITS(8)
    ) u_patrol (
        .clk, .reset,
        .run_valid(media_open && patrol_run_valid), .run_ready(patrol_run_ready_i),
        .run_tag(patrol_run_tag), .run_start_addr(patrol_run_start_addr),
        .run_end_addr(patrol_run_end_addr), .run_max_attempts(patrol_run_max_attempts),
        .run_max_cycles(patrol_run_max_cycles), .run_gap_cycles(patrol_run_gap_cycles),
        .foreground_busy(patrol_foreground_busy),
        .ctrl_valid(media_open && patrol_ctrl_valid), .ctrl_ready(patrol_ctrl_ready_i),
        .ctrl_tag(patrol_ctrl_tag), .ctrl_op(patrol_ctrl_op),
        .busy(patrol_busy), .paused(patrol_paused), .control_fault(patrol_control_fault),
        .protocol_fault(patrol_protocol_fault),
        .rsp_valid(patrol_rsp_valid_i), .rsp_ready(media_open && patrol_rsp_ready),
        .rsp_tag(patrol_rsp_tag), .rsp_status(patrol_rsp_status),
        .rsp_next_addr(patrol_rsp_next_addr), .rsp_attempted(patrol_rsp_attempted),
        .rsp_clean(patrol_rsp_clean), .rsp_repaired(patrol_rsp_repaired),
        .rsp_failed_valid(patrol_rsp_failed_valid), .rsp_failed_addr(patrol_rsp_failed_addr),
        .rsp_port_status(patrol_rsp_port_status), .rsp_elapsed_cycles(patrol_rsp_elapsed_cycles),
        .guard_req_valid(patrol_guard_req_valid),
        .guard_req_ready(media_open && guard_req_ready[PATROL_CLIENT]),
        .guard_req_op(guard_req_op[PATROL_CLIENT]), .guard_req_beat(guard_req_beat[PATROL_CLIENT]),
        .guard_req_tag(guard_req_tag[PATROL_CLIENT]), .guard_req_data(guard_req_data[PATROL_CLIENT]),
        .guard_req_strobe(guard_req_strobe[PATROL_CLIENT]),
        .guard_rsp_valid(media_open && guard_rsp_valid[PATROL_CLIENT]),
        .guard_rsp_ready(patrol_guard_rsp_ready), .guard_rsp_op(guard_rsp_op[PATROL_CLIENT]),
        .guard_rsp_tag(guard_rsp_tag[PATROL_CLIENT]), .guard_rsp_data(guard_rsp_data[PATROL_CLIENT]),
        .guard_rsp_corrected(guard_rsp_corrected[PATROL_CLIENT]), .guard_rsp_error(guard_rsp_error[PATROL_CLIENT])
    );

    // No raw maintenance port, memory side entrance, or alternate codec.
    // Media scheduling/refresh stays live independently of the mount latch.
    VX_hbm3e_codeword_guarded_top #(
        .ECC_FORMAT(1), .CLIENTS(3), .CLIENT_TAG_BITS(8), .GUARD_DEPTH(4)
    ) u_memory (
        .clk, .reset, .storage_format,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data),
        .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> fg_req_ready == '0 && fg_rsp_valid == '0
        && !patrol_run_ready && !patrol_ctrl_ready && !patrol_rsp_valid && guard_req_valid == '0);
    assert property (@(posedge clk) disable iff (reset)
        mount_accept && mount_matches |=> media_open && !media_format_fault && !media_format_ready);
    assert property (@(posedge clk) disable iff (reset)
        mount_accept && !mount_matches |=> media_format_fault && !media_open && !media_format_ready);
    assert property (@(posedge clk) disable iff (reset) media_open |=> media_open);
    assert property (@(posedge clk) disable iff (reset) media_format_fault |=> media_format_fault);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[PATROL_CLIENT] |-> guard_req_op[PATROL_CLIENT] == 2'd2
        && guard_req_data[PATROL_CLIENT] == '0 && guard_req_strobe[PATROL_CLIENT] == '0);
    for (genvar lane = 0; lane < 2; ++lane) begin : g_closed_media
        // CAS commands are blocked when closed, not refresh or its prerequisites.
        assert property (@(posedge clk) disable iff (reset)
            !media_open && phy_cmd_valid[lane] |-> phy_cmd_op[lane] != 3'd2 && phy_cmd_op[lane] != 3'd3);
    end
`endif
endmodule
