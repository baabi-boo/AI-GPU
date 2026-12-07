// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Optional bridge for one exclusively owned VX_cp_event_unit. This does not
// decode commands or alter the stock CP. Each client keeps one stable bid
// until the event sink accepts it and has room for one unconsumed completion.
module VX_cp_b2_event_owner
    import VX_cp_pkg::*;
#(
    parameter int CLIENTS = 2,
    localparam int CLIENT_BITS = (CLIENTS > 1) ? $clog2(CLIENTS) : 1
)(
    input  wire                 clk,
    input  wire                 reset,
    input  wire [CLIENTS-1:0]   req_valid,
    output wire [CLIENTS-1:0]   req_ready,
    input  cmd_t                req_cmd [CLIENTS],
    output wire [CLIENTS-1:0]   rsp_valid,
    input  wire [CLIENTS-1:0]   rsp_ready,

    // For the legacy event unit, pulse grant on event_valid && event_ready
    // and use its real done as event_done. With exclusive ownership and
    // coordinated reset, that unit can always accept in the offer phase.
    output wire                 event_valid,
    input  wire                 event_ready,
    output cmd_t                event_cmd,
    input  wire                 event_done
);
    typedef enum logic [1:0] {IDLE, OFFER, ACTIVE} phase_t;
    phase_t phase;
    logic [CLIENT_BITS-1:0] owner;
    cmd_t offered;
    logic [CLIENTS-1:0] pending, next_pending;

    logic [CLIENTS-1:0] bids;
    wire [CLIENTS-1:0] pick;
    wire [CLIENT_BITS-1:0] selected;
    wire selected_valid;
    wire accept = event_valid && event_ready;
    wire finish = !reset && phase == ACTIVE && event_done;

    // The existing arbiter picks from eligible clients while idle. During
    // OFFER its only candidate is the held owner, so its pointer advances
    // past that owner only when the real resource handshake actually fires.
    always_comb begin
        bids = '0;
        if (!reset) begin
            case (phase)
                IDLE:  bids = req_valid & ~pending;
                OFFER: bids[owner] = 1'b1;
                default: ;
            endcase
        end
    end

    VX_rr_arbiter #(.NUM_REQS(CLIENTS)) u_rr (
        .clk, .reset,
        .requests(bids),
        .grant_index(selected),
        .grant_onehot(pick),
        .grant_valid(selected_valid),
        .grant_ready(accept)
    );

    assign req_ready = accept ? pick : '0;
    assign event_valid = !reset && phase == OFFER;
    assign event_cmd = offered;
    assign rsp_valid = reset ? '0 : pending;

    always_comb begin
        next_pending = pending & ~rsp_ready;
        if (finish)
            next_pending[owner] = 1'b1;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            owner <= '0;
            offered <= '0;
            pending <= '0;
        end else begin
            pending <= next_pending;
            case (phase)
                IDLE: if (selected_valid) begin
                    owner <= selected;
                    offered <= req_cmd[selected];
                    phase <= OFFER;
                end
                OFFER: if (accept)
                    phase <= ACTIVE;
                ACTIVE: if (finish)
                    phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end

`ifndef SYNTHESIS
    initial assert (CLIENTS >= 1);
`endif
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) $onehot0(req_ready));
    assert property (@(posedge clk) disable iff (reset)
        event_valid && !event_ready |=> event_valid && $stable({owner, event_cmd}));
    assert property (@(posedge clk) disable iff (reset)
        event_valid |-> req_valid[owner] && req_cmd[owner] == event_cmd && !pending[owner]);
    assert property (@(posedge clk) disable iff (reset)
        event_done |-> phase == ACTIVE && !pending[owner]);
    for (genvar client = 0; client < CLIENTS; ++client) begin : g_response_assertion
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid[client] && !rsp_ready[client] |=> rsp_valid[client]);
        assert property (@(posedge clk) disable iff (reset)
            finish && owner == CLIENT_BITS'(client) |=> rsp_valid[client]);
    end
`endif
endmodule
