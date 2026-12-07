// SPDX-License-Identifier: Apache-2.0
//
// Opt-in foreground maintenance at one dedicated shared beat-guard client.
// The trusted binder grants exactly one scrub of an already translated,
// normalized physical beat. Only an explicit matching command spends that
// permit. Neither granting nor revoking an unused permit touches memory.
//
// The true guard receipt is held through the caller's handshake. This keeps
// the guard's one SCRUB slot occupied, not its same-beat reservation: the
// latter ends at the true native terminal, possibly before the caller is ready.
// All accesses to that backing must share the same guard; no bypass,
// periodic work, automatic retry, cancellation of debt or rollback is implied.
module VX_hbm3e_guarded_scrub_port #(
    parameter integer ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer TAG_BITS = 8,
    parameter integer TICKET_BITS = 8
) (
    input  wire                       clk,
    input  wire                       reset,

    // Trusted idle-only operation. Enable replaces an unused permit;
    // disable revokes it. This channel takes priority over command admission.
    input  wire                       permit_valid,
    output wire                       permit_ready,
    input  wire                       permit_enable,
    input  wire [TICKET_BITS-1:0]      permit_ticket,
    input  wire [ADDR_BITS-1:0]        permit_beat,

    input  wire                       cmd_valid,
    output wire                       cmd_ready,
    input  wire [TICKET_BITS-1:0]      cmd_ticket,
    input  wire [TAG_BITS-1:0]         cmd_tag,
    input  wire [31:0]                cmd_addr,

    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output wire [TICKET_BITS-1:0]      rsp_ticket,
    output wire [TAG_BITS-1:0]         rsp_tag,
    output wire [31:0]                rsp_addr,
    output wire [2:0]                 rsp_status,
    output logic                      protocol_fault,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [ADDR_BITS-1:0]        guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0]  guard_req_tag,
    output wire [511:0]               guard_req_data,
    output wire [63:0]                guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0]  guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error
);
    localparam [32:0] APERTURE_END = 33'd1 << (ADDR_BITS + 6);
    localparam [1:0] SCRUB = 2'd2;
    localparam [2:0] CLEAN = 3'd0, REPAIRED = 3'd1, BAD_ADDR = 3'd2,
                     BAD_PERMIT = 3'd3, MEDIA_ERROR = 3'd4, PROTOCOL = 3'd5;

    if (ADDR_BITS < 1 || ADDR_BITS > 25 || CLIENT_TAG_BITS < 1
        || TAG_BITS < 1 || TICKET_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_guarded_scrub_port: unsupported geometry");
    end

    typedef enum logic [1:0] {IDLE, OFFER, WAIT_RESPONSE, LOCAL_RESPONSE} state_t;
    state_t state_q;
    logic permit_live_q;
    logic [TICKET_BITS-1:0] permit_ticket_q, owner_ticket_q;
    logic [ADDR_BITS-1:0] permit_beat_q, owner_beat_q;
    logic [TAG_BITS-1:0] owner_tag_q;
    logic [31:0] owner_addr_q;
    logic [CLIENT_TAG_BITS-1:0] next_guard_tag_q, owed_guard_tag_q;
    logic poison_q;
    logic [2:0] local_status_q;

    wire idle = !reset && state_q == IDLE;
    assign permit_ready = idle;
    assign cmd_ready = idle && !permit_valid;
    wire permit_fire = permit_valid && permit_ready;
    wire cmd_fire = cmd_valid && cmd_ready;

    // Widen the full address before normalizing, even at the top of aperture.
    wire [32:0] addr_end = {1'b0, cmd_addr} + 33'd64;
    wire addr_ok = cmd_addr[5:0] == '0 && addr_end <= APERTURE_END;
    wire [ADDR_BITS-1:0] cmd_beat = ADDR_BITS'(cmd_addr >> 6);
    wire permit_matches = permit_live_q && cmd_ticket == permit_ticket_q && cmd_beat == permit_beat_q;
    wire valid_intent = addr_ok && permit_matches;

    assign guard_req_valid = !reset && state_q == OFFER;
    assign guard_req_op = SCRUB;
    assign guard_req_beat = owner_beat_q;
    assign guard_req_tag = next_guard_tag_q;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // The bound beat guard has a registered result. A coincident/early,
    // unowned or wrong-shape echo may be drained, but cannot consume a debt.
    // If no truthful terminal ever follows such an echo, remain occupied until
    // coordinated reset. Finite tickets/tags do not identify equal replays.
    wire matching_guard = state_q == WAIT_RESPONSE
        && guard_rsp_op == SCRUB && guard_rsp_tag == owed_guard_tag_q
        && guard_rsp_data == '0 && !(guard_rsp_error && guard_rsp_corrected);
    assign guard_rsp_ready = !reset && (!matching_guard || rsp_ready);
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_terminal = guard_rsp_fire && matching_guard;
    wire foreign_echo = guard_rsp_fire && !matching_guard;

    // An error may be an uncorrectable read, a transport error, or a failed
    // repair write; the unchanged guard does not distinguish them here.
    assign rsp_valid = !reset && (state_q == LOCAL_RESPONSE || (matching_guard && guard_rsp_valid));
    assign rsp_tag = owner_tag_q;
    assign rsp_ticket = owner_ticket_q;
    assign rsp_addr = owner_addr_q;
    assign rsp_status = state_q == LOCAL_RESPONSE ? local_status_q
                      : (poison_q ? PROTOCOL
                          : (guard_rsp_error ? MEDIA_ERROR : (guard_rsp_corrected ? REPAIRED : CLEAN)));
    wire rsp_fire = rsp_valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            permit_live_q <= 1'b0;
            permit_ticket_q <= '0;
            permit_beat_q <= '0;
            owner_tag_q <= '0;
            owner_ticket_q <= '0;
            owner_beat_q <= '0;
            owner_addr_q <= '0;
            next_guard_tag_q <= '0;
            owed_guard_tag_q <= '0;
            poison_q <= 1'b0;
            local_status_q <= BAD_PERMIT;
            protocol_fault <= 1'b0;
        end else begin
            if (foreign_echo) begin
                protocol_fault <= 1'b1;
                if (state_q == OFFER || state_q == WAIT_RESPONSE)
                    poison_q <= 1'b1;
            end

            case (state_q)
                IDLE: begin
                    if (permit_fire) begin
                        permit_live_q <= permit_enable;
                        permit_ticket_q <= permit_ticket;
                        permit_beat_q <= permit_beat;
                    end else if (cmd_fire) begin
                        owner_tag_q <= cmd_tag;
                        owner_ticket_q <= cmd_ticket;
                        owner_addr_q <= cmd_addr;
                        if (!valid_intent) begin
                            local_status_q <= addr_ok ? BAD_PERMIT : BAD_ADDR;
                            state_q <= LOCAL_RESPONSE;
                        end else begin
                            permit_live_q <= 1'b0;
                            owner_beat_q <= cmd_beat;
                            poison_q <= foreign_echo;
                            state_q <= OFFER;
                        end
                    end
                end
                OFFER: begin
                    if (guard_req_fire) begin
                        owed_guard_tag_q <= next_guard_tag_q;
                        next_guard_tag_q <= next_guard_tag_q + 1'b1;
                        state_q <= WAIT_RESPONSE;
                    end
                end
                WAIT_RESPONSE: begin
                    if (guard_terminal)
                        state_q <= IDLE;
                end
                LOCAL_RESPONSE: begin
                    if (rsp_fire)
                        state_q <= IDLE;
                end
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !(permit_fire && cmd_fire));
    assert property (@(posedge clk) disable iff (reset)
        permit_fire |=> !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && !valid_intent |=> rsp_valid && !guard_req_valid && $stable(permit_live_q));
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && valid_intent |=> guard_req_valid && !permit_live_q);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == WAIT_RESPONSE && foreign_echo |=> state_q == WAIT_RESPONSE && !permit_ready);
    assert property (@(posedge clk) disable iff (reset)
        guard_terminal |-> rsp_fire);
    assert property (@(posedge clk) disable iff (reset)
        state_q == WAIT_RESPONSE && rsp_fire |-> guard_terminal);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_tag, rsp_ticket, rsp_addr, rsp_status}));
`endif
endmodule
