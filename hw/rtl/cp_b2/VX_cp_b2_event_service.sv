// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in typed EVENT_SIGNAL and EVENT_WAIT on one dedicated AXI master.
// A WAIT miss yields the bus after its real read terminal while retaining
// its client slot. This is not attached to the stock scalar done interface.
module VX_cp_b2_event_service
    import VX_cp_pkg::*;
#(
    parameter int CLIENTS = 2,
    parameter int ID_W = VX_CP_AXI_TID_WIDTH_C,
    parameter logic [ID_W-1:0] TID_PREFIX = '0,
    localparam int CLIENT_BITS = (CLIENTS > 1) ? $clog2(CLIENTS) : 1
)(
    input  wire               clk,
    input  wire               reset,

    input  wire [CLIENTS-1:0] req_valid,
    output wire [CLIENTS-1:0] req_ready,
    input  cmd_t              req_cmd [CLIENTS],
    input  wire [15:0]        req_max_polls [CLIENTS],

    output wire [CLIENTS-1:0] rsp_valid,
    input  wire [CLIENTS-1:0] rsp_ready,
    output logic [2:0]        rsp_status [CLIENTS],
    output logic [1:0]        rsp_axi_resp [CLIENTS],
    output logic [15:0]       rsp_polls [CLIENTS],
    output logic [63:0]       rsp_observed [CLIENTS],
    output logic              protocol_fault,

    VX_mem_axi_if.master      axi_m
);
    localparam [2:0] OK = 3'd0, BAD_COMMAND = 3'd1, WAIT_EXHAUSTED = 3'd2,
                     READ_ERROR = 3'd3, WRITE_ERROR = 3'd4, PROTOCOL_ERROR = 3'd5;
    localparam [1:0] AXI_OKAY = 2'b00;
    typedef enum logic [1:0] {SLOT_FREE, SLOT_QUEUED, SLOT_HELD} slot_state_t;
    typedef enum logic [1:0] {BUS_IDLE, BUS_READ, BUS_WRITE} bus_state_t;

    slot_state_t slot [CLIENTS];
    logic [63:0] addr_r [CLIENTS], value_r [CLIENTS];
    wait_op_e compare_r [CLIENTS];
    logic is_wait_r [CLIENTS];
    logic [15:0] max_polls_r [CLIENTS];
    wire [CLIENTS-1:0] eligible;

    bus_state_t bus_state;
    logic [CLIENT_BITS-1:0] owner;
    logic ar_sent, aw_sent, w_sent, suspect;
    wire [63:0] active_addr = addr_r[owner];
    wire [63:0] active_value = value_r[owner];
    wire [5:0] byte_lane = active_addr[5:0];
    wire [8:0] bit_lane = {byte_lane, 3'b0};

    // Exact single-beat, eight-byte AXI transfers; AW and W are independent
    // offers. A subordinate may require WVALID before asserting AWREADY.
    // Address bits [5:3] select one addressed 64-bit lane of the 512-bit bus.
    assign axi_m.awvalid = !reset && bus_state == BUS_WRITE && !aw_sent;
    assign axi_m.awaddr = active_addr;
    assign axi_m.awid = TID_PREFIX;
    assign axi_m.awlen = 8'd0;
    assign axi_m.awsize = 3'd3;
    assign axi_m.awburst = 2'b01;

    assign axi_m.wvalid = !reset && bus_state == BUS_WRITE && !w_sent;
    assign axi_m.wdata = 512'(active_value) << bit_lane;
    assign axi_m.wstrb = 64'hff << byte_lane;
    assign axi_m.wlast = 1'b1;

    assign axi_m.arvalid = !reset && bus_state == BUS_READ && !ar_sent;
    assign axi_m.araddr = active_addr;
    assign axi_m.arid = TID_PREFIX;
    assign axi_m.arlen = 8'd0;
    assign axi_m.arsize = 3'd3;
    assign axi_m.arburst = 2'b01;

    // Consume off-owner traffic without attributing it. Count a coincident
    // real response only if its actual request transfers on that edge.
    // Reset must be coordinated with the responder and flush old returns.
    // This fixed ID is not replay protection; a lost debt does not time out.
    assign axi_m.rready = !reset;
    assign axi_m.bready = !reset;
    wire ar_fire = axi_m.arvalid && axi_m.arready;
    wire aw_fire = axi_m.awvalid && axi_m.awready;
    wire w_fire = axi_m.wvalid && axi_m.wready;
    wire r_fire = axi_m.rvalid && axi_m.rready;
    wire b_fire = axi_m.bvalid && axi_m.bready;

    wire read_owed = bus_state == BUS_READ && (ar_sent || ar_fire);
    wire write_addr_taken = aw_sent || aw_fire;
    wire write_data_taken = w_sent || w_fire;
    wire write_owed = bus_state == BUS_WRITE && write_addr_taken && write_data_taken;
    wire read_terminal = r_fire && read_owed && axi_m.rid == TID_PREFIX && axi_m.rlast;
    wire write_terminal = b_fire && write_owed && axi_m.bid == TID_PREFIX;
    wire bus_terminal = read_terminal || write_terminal;
    wire bad_read_echo = r_fire && !read_terminal;
    wire bad_write_echo = b_fire && !write_terminal;
    // A wrong ID or malformed length does not release the slot. A B
    // response after only half the write is accepted also poisons it,
    // but cannot replace the matching response after both channels.
    wire poison_read = read_owed && bad_read_echo;
    wire poison_write = bus_state == BUS_WRITE && (write_addr_taken || write_data_taken) && bad_write_echo;

    logic [CLIENTS-1:0] bids;
    wire [CLIENT_BITS-1:0] selected;
    wire selected_valid;
    wire [CLIENTS-1:0] unused_pick_onehot;
    always_comb begin
        bids = '0;
        if (!reset) begin
            if (bus_state == BUS_IDLE)
                bids = eligible;
            else
                bids[owner] = 1'b1;
        end
    end

    // Pin the arbiter to the active owner until the real terminal. After a
    // miss, that owner remains queued but selection starts after it.
    VX_rr_arbiter #(.NUM_REQS(CLIENTS)) u_rr (
        .clk, .reset, .requests(bids), .grant_index(selected),
        .grant_onehot(unused_pick_onehot), .grant_valid(selected_valid), .grant_ready(bus_terminal)
    );

    wire clean_read = read_terminal && !suspect && axi_m.rresp == AXI_OKAY;
    wire [63:0] read_value = clean_read ? 64'(axi_m.rdata >> bit_lane) : 64'd0;
    wire [15:0] next_poll_count = rsp_polls[owner] + 16'd1;
    wire poll_limit_reached = next_poll_count == max_polls_r[owner];
    logic read_match;
    always_comb begin
        read_match = 1'b0;
        if (clean_read) begin
            case (compare_r[owner])
                WAIT_OP_EQ: read_match = read_value == active_value;
                WAIT_OP_GE: read_match = read_value >= active_value;
                WAIT_OP_GT: read_match = read_value >  active_value;
                WAIT_OP_NE: read_match = read_value != active_value;
                default:    read_match = 1'b0;
            endcase
        end
    end

    wire poll_yield = clean_read && !read_match && !poll_limit_reached;
    wire complete_slot = bus_terminal && !poll_yield;
    logic [2:0] terminal_status;
    always_comb begin
        if (suspect)
            terminal_status = PROTOCOL_ERROR;
        else if (read_terminal) begin
            if (axi_m.rresp != AXI_OKAY)
                terminal_status = READ_ERROR;
            else if (read_match)
                terminal_status = OK;
            else
                terminal_status = WAIT_EXHAUSTED;
        end else
            terminal_status = axi_m.bresp == AXI_OKAY ? OK : WRITE_ERROR;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            bus_state <= BUS_IDLE;
            owner <= '0;
            ar_sent <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            suspect <= 0;
            protocol_fault <= 0;
        end else begin
            if (bad_read_echo || bad_write_echo)
                protocol_fault <= 1;
            if (bus_terminal) begin
                bus_state <= BUS_IDLE;
                ar_sent <= 0;
                aw_sent <= 0;
                w_sent <= 0;
                suspect <= 0;
            end else if (bus_state == BUS_IDLE && selected_valid) begin
                owner <= selected;
                bus_state <= is_wait_r[selected] ? BUS_READ : BUS_WRITE;
            end else begin
                if (ar_fire)
                    ar_sent <= 1;
                if (aw_fire)
                    aw_sent <= 1;
                if (w_fire)
                    w_sent <= 1;
                if (poison_read || poison_write)
                    suspect <= 1;
            end
        end
    end

    for (genvar c = 0; c < CLIENTS; ++c) begin : g_client
        `UNUSED_VAR (req_cmd[c].hdr.reserved)
        `UNUSED_VAR (req_cmd[c].hdr.flags)
        `UNUSED_VAR (req_cmd[c].arg2[63:2])
        `UNUSED_VAR (req_cmd[c].profile_slot)

        wire is_wait = req_cmd[c].hdr.opcode == CMD_EVENT_WAIT;
        wire is_signal = req_cmd[c].hdr.opcode == CMD_EVENT_SIGNAL;
        // arg0 and arg1 keep their command meaning; budget is a distinct
        // sideband, not a reinterpretation of reserved arg2 bits.
        wire command_ok = req_cmd[c].arg0[2:0] == 0
                       && (is_signal || (is_wait && req_max_polls[c] != 0));

        assign eligible[c] = slot[c] == SLOT_QUEUED;
        assign req_ready[c] = !reset && slot[c] == SLOT_FREE;
        assign rsp_valid[c] = !reset && slot[c] == SLOT_HELD;
        wire req_fire = req_valid[c] && req_ready[c];
        wire rsp_fire = rsp_valid[c] && rsp_ready[c];

        always_ff @(posedge clk) begin
            if (reset) begin
                slot[c] <= SLOT_FREE;
                addr_r[c] <= '0;
                value_r[c] <= '0;
                compare_r[c] <= WAIT_OP_EQ;
                is_wait_r[c] <= 0;
                max_polls_r[c] <= '0;
                rsp_status[c] <= OK;
                rsp_axi_resp[c] <= '0;
                rsp_polls[c] <= '0;
                rsp_observed[c] <= '0;
            end else if (req_fire) begin
                slot[c] <= command_ok ? SLOT_QUEUED : SLOT_HELD;
                addr_r[c] <= req_cmd[c].arg0;
                value_r[c] <= req_cmd[c].arg1;
                compare_r[c] <= wait_op_e'(req_cmd[c].arg2[1:0]);
                is_wait_r[c] <= is_wait;
                max_polls_r[c] <= req_max_polls[c];
                rsp_status[c] <= command_ok ? OK : BAD_COMMAND;
                rsp_axi_resp[c] <= '0;
                rsp_polls[c] <= '0;
                rsp_observed[c] <= '0;
            end else if (bus_terminal && owner == CLIENT_BITS'(c)) begin
                // Polls count only attributed read terminals, including a
                // failed one. A wait value is exposed only for a clean read.
                if (read_terminal)
                    rsp_polls[c] <= next_poll_count;
                if (complete_slot) begin
                    slot[c] <= SLOT_HELD;
                    rsp_status[c] <= terminal_status;
                    rsp_axi_resp[c] <= read_terminal ? axi_m.rresp : axi_m.bresp;
                    rsp_observed[c] <= clean_read ? read_value : '0;
                end
            end else if (rsp_fire) begin
                slot[c] <= SLOT_FREE;
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid[c] && !rsp_ready[c] |=> rsp_valid[c]
             && $stable({rsp_status[c], rsp_axi_resp[c], rsp_polls[c], rsp_observed[c]}));
        assert property (@(posedge clk) disable iff (reset)
            poll_yield && owner == CLIENT_BITS'(c) |=> !rsp_valid[c] && eligible[c]);
`endif
    end

`ifndef SYNTHESIS
    initial begin
        if (CLIENTS < 1 || ID_W < 1 || $bits(axi_m.awaddr) != 64 || $bits(axi_m.araddr) != 64
            || $bits(axi_m.wdata) != 512 || $bits(axi_m.rdata) != 512 || $bits(axi_m.wstrb) != 64
            || $bits(axi_m.awid) != ID_W || $bits(axi_m.arid) != ID_W
            || $bits(axi_m.bid) != ID_W || $bits(axi_m.rid) != ID_W)
            $fatal(1, "VX_cp_b2_event_service: unsupported client count or AXI geometry");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        axi_m.awvalid && !axi_m.awready |=> axi_m.awvalid
        && $stable({axi_m.awaddr, axi_m.awid, axi_m.awlen, axi_m.awsize, axi_m.awburst}));
    assert property (@(posedge clk) disable iff (reset)
        axi_m.wvalid && !axi_m.wready |=> axi_m.wvalid
        && $stable({axi_m.wdata, axi_m.wstrb, axi_m.wlast}));
    assert property (@(posedge clk) disable iff (reset)
        axi_m.arvalid && !axi_m.arready |=> axi_m.arvalid
        && $stable({axi_m.araddr, axi_m.arid, axi_m.arlen, axi_m.arsize, axi_m.arburst}));
    assert property (@(posedge clk) disable iff (reset)
        poison_read |=> bus_state == BUS_READ && ar_sent && suspect && $stable(owner));
    assert property (@(posedge clk) disable iff (reset)
        poison_write |=> bus_state == BUS_WRITE && suspect && $stable(owner));
    assert property (@(posedge clk) disable iff (reset)
        read_terminal |-> rsp_polls[owner] < max_polls_r[owner]);
    assert property (@(posedge clk) disable iff (reset)
        bus_state != BUS_IDLE |-> eligible[owner]);
`endif
endmodule
