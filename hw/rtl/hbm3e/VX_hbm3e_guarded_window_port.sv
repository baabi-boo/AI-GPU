// SPDX-License-Identifier: Apache-2.0

// One guarded, post-translation native HBM client. A trusted control plane
// installs/revokes its whole-beat address grant; the same bound beat guard
// still serializes physical accesses and performs masked RMW. The read/write
// bits authorize client operations, not the private read inside an allowed
// RMW. This is not an allocator, an upper AXI queue fence or system isolation.
// Reset must flush the attached guard and native/PHY path together.
module VX_hbm3e_guarded_window_port #(
    parameter integer ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer CFG_TAG_BITS = 8,
    localparam integer WINDOW_BITS = ADDR_BITS + 7
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       cfg_valid,
    output wire                       cfg_ready,
    input  wire                       cfg_enable,
    input  wire                       cfg_allow_read,
    input  wire                       cfg_allow_write,
    input  wire [WINDOW_BITS-1:0]     cfg_window_base,
    input  wire [WINDOW_BITS-1:0]     cfg_window_end,
    input  wire [CFG_TAG_BITS-1:0]    cfg_tag,
    output wire                       cfg_rsp_valid,
    input  wire                       cfg_rsp_ready,
    output wire [CFG_TAG_BITS-1:0]    cfg_rsp_tag,
    output wire [1:0]                 cfg_rsp_status,

    input  wire                       client_req_valid,
    output wire                       client_req_ready,
    input  wire [1:0]                 client_req_op,
    input  wire [ADDR_BITS-1:0]       client_req_beat,
    input  wire [CLIENT_TAG_BITS-1:0] client_req_tag,
    input  wire [511:0]               client_req_data,
    input  wire [63:0]                client_req_strobe,
    output wire                       client_rsp_valid,
    input  wire                       client_rsp_ready,
    output wire [1:0]                 client_rsp_op,
    output wire [CLIENT_TAG_BITS-1:0] client_rsp_tag,
    output wire [511:0]               client_rsp_data,
    output wire                       client_rsp_corrected,
    output wire                       client_rsp_error,
    output wire [2:0]                 client_rsp_status,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [ADDR_BITS-1:0]       guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0]               guard_req_data,
    output wire [63:0]                guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error,
    output logic                      protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam [1:0] INSTALLED = 2'd0, REVOKED = 2'd1, BAD_WINDOW = 2'd2, BAD_PERMISSIONS = 2'd3;
    // MEDIA_ERROR carries the matched guard's error bit, not a physical
    // fault diagnosis. Local denials never request a guard response.
    localparam [2:0] OK = 3'd0, NO_WINDOW = 3'd1, OUTSIDE = 3'd2, PERMISSION = 3'd3,
                     BAD_OP = 3'd4, MEDIA_ERROR = 3'd5, PROTOCOL = 3'd6, BAD_SHAPE = 3'd7;
    localparam [WINDOW_BITS-1:0] APERTURE_END = WINDOW_BITS'(1) << (ADDR_BITS + 6);

    typedef enum logic [2:0] {
        IDLE, GUARD_OFFER, GUARD_WAIT, CLIENT_HELD, CONFIG_HELD, QUARANTINE
    } state_t;
    state_t state_q;

    logic grant_active_q, grant_read_q, grant_write_q;
    logic [WINDOW_BITS-1:0] grant_base_q, grant_end_q;
    logic cfg_read_q, cfg_write_q;
    logic [WINDOW_BITS-1:0] cfg_base_q, cfg_end_q;
    logic [CFG_TAG_BITS-1:0] cfg_tag_q;
    logic [1:0] cfg_status_q;
    logic [1:0] owner_op_q;
    logic [CLIENT_TAG_BITS-1:0] owner_tag_q, next_token_q, owed_token_q;
    logic [ADDR_BITS-1:0] beat_q;
    logic [511:0] escrow_data_q, response_data_q;
    logic [63:0] escrow_strobe_q;
    logic corrected_q, suspect_q;
    logic [2:0] response_status_q;

    wire idle = !reset && state_q == IDLE;
    // At the native boundary, configuration wins a simultaneous idle
    // offer. It cannot pass an accepted client operation or its result.
    assign cfg_ready = idle;
    assign client_req_ready = idle && !cfg_valid;
    wire cfg_fire = cfg_valid && cfg_ready;
    wire client_req_fire = client_req_valid && client_req_ready;

    wire cfg_geometry_ok = cfg_window_base[5:0] == 0 && cfg_window_end[5:0] == 0
                        && cfg_window_base < cfg_window_end && cfg_window_end <= APERTURE_END;
    wire [1:0] candidate_status = !cfg_enable ? REVOKED
                                : !cfg_geometry_ok ? BAD_WINDOW
                                : !(cfg_allow_read || cfg_allow_write) ? BAD_PERMISSIONS : INSTALLED;

    assign cfg_rsp_valid = !reset && state_q == CONFIG_HELD;
    wire cfg_rsp_fire = cfg_rsp_valid && cfg_rsp_ready;
    assign cfg_rsp_tag = cfg_rsp_valid ? cfg_tag_q : '0;
    assign cfg_rsp_status = cfg_rsp_valid ? cfg_status_q : '0;

    // One more bit than a byte address is needed for the exclusive end of
    // the final physical beat. Byte enables cannot shrink this footprint.
    wire [WINDOW_BITS-1:0] request_begin = {1'b0, client_req_beat, 6'b0};
    wire [WINDOW_BITS-1:0] request_end = request_begin + WINDOW_BITS'(64);
    wire request_is_read = client_req_op == READ;
    wire request_is_write = client_req_op == WRITE;
    wire in_window = request_begin >= grant_base_q && request_end <= grant_end_q;
    wire [2:0] request_status = !(request_is_read || request_is_write) ? BAD_OP
                              : request_is_read && client_req_strobe != 0 ? BAD_SHAPE
                              : !grant_active_q ? NO_WINDOW
                              : !in_window ? OUTSIDE
                              : !(request_is_read ? grant_read_q : grant_write_q) ? PERMISSION : OK;

    assign guard_req_valid = !reset && state_q == GUARD_OFFER;
    assign guard_req_op = guard_req_valid ? owner_op_q : '0;
    assign guard_req_beat = guard_req_valid ? beat_q : '0;
    assign guard_req_tag = guard_req_valid ? next_token_q : '0;
    assign guard_req_data = guard_req_valid ? escrow_data_q : '0;
    assign guard_req_strobe = guard_req_valid ? escrow_strobe_q : '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // Retag for the single outstanding guard debt. Rotating finite tokens
    // distinguish other echoes, not same-tag replay after wrap. The proper
    // original op and owed token must both match before accepting a terminal.
    assign guard_rsp_ready = !reset;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_terminal = guard_rsp_fire && state_q == GUARD_WAIT
                       && guard_rsp_op == owner_op_q && guard_rsp_tag == owed_token_q;
    wire foreign_echo = guard_rsp_fire && !guard_terminal;
    wire bad_guard_shape = ((owner_op_q == WRITE || guard_rsp_error) && guard_rsp_data != 0)
                        || (guard_rsp_error && guard_rsp_corrected);

    assign client_rsp_valid = !reset && state_q == CLIENT_HELD;
    wire client_rsp_fire = client_rsp_valid && client_rsp_ready;
    assign client_rsp_op = client_rsp_valid ? owner_op_q : '0;
    assign client_rsp_tag = client_rsp_valid ? owner_tag_q : '0;
    assign client_rsp_status = client_rsp_valid ? response_status_q : '0;
    assign client_rsp_error = client_rsp_valid && response_status_q != OK;
    assign client_rsp_data = client_rsp_valid ? response_data_q : '0;
    assign client_rsp_corrected = client_rsp_valid && corrected_q;

`ifndef SYNTHESIS
    initial begin
        if (ADDR_BITS < 1 || ADDR_BITS > 25 || CLIENT_TAG_BITS < 1 || CFG_TAG_BITS < 1)
            $fatal(1, "VX_hbm3e_guarded_window_port: unsupported address or tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            {grant_active_q, grant_read_q, grant_write_q, grant_base_q, grant_end_q} <= '0;
            {cfg_read_q, cfg_write_q, cfg_base_q, cfg_end_q, cfg_tag_q, cfg_status_q} <= '0;
            {owner_op_q, owner_tag_q, next_token_q, owed_token_q, beat_q} <= '0;
            {escrow_data_q, escrow_strobe_q, response_data_q, corrected_q, suspect_q, response_status_q} <= '0;
            protocol_fault <= 0;
        end else begin
            if (foreign_echo || (guard_terminal && bad_guard_shape))
                protocol_fault <= 1;

            case (state_q)
                IDLE: begin
                    if (cfg_fire) begin
                        cfg_status_q <= candidate_status;
                        cfg_tag_q <= cfg_tag;
                        cfg_base_q <= cfg_window_base;
                        cfg_end_q <= cfg_window_end;
                        cfg_read_q <= cfg_allow_read;
                        cfg_write_q <= cfg_allow_write;
                        state_q <= CONFIG_HELD;
                    end else if (client_req_fire) begin
                        owner_op_q <= client_req_op;
                        owner_tag_q <= client_req_tag;
                        response_data_q <= '0;
                        corrected_q <= 0;
                        suspect_q <= 0;
                        if (request_status != OK || foreign_echo) begin
                            response_status_q <= request_status != OK ? request_status : PROTOCOL;
                            state_q <= CLIENT_HELD;
                        end else begin
                            beat_q <= client_req_beat;
                            escrow_data_q <= request_is_write ? client_req_data : '0;
                            escrow_strobe_q <= request_is_write ? client_req_strobe : '0;
                            state_q <= GUARD_OFFER;
                        end
                    end
                end
                GUARD_OFFER: begin
                    // An off-owner echo may poison the operation, but an
                    // already exposed valid offer is never withdrawn.
                    if (foreign_echo)
                        suspect_q <= 1;
                    if (guard_req_fire) begin
                        owed_token_q <= next_token_q;
                        next_token_q <= next_token_q + CLIENT_TAG_BITS'(1);
                        state_q <= GUARD_WAIT;
                    end
                end
                GUARD_WAIT: begin
                    if (foreign_echo)
                        suspect_q <= 1;
                    if (guard_terminal) begin
                        if (suspect_q || bad_guard_shape)
                            response_status_q <= PROTOCOL;
                        else if (guard_rsp_error)
                            response_status_q <= MEDIA_ERROR;
                        else begin
                            response_status_q <= OK;
                            response_data_q <= owner_op_q == READ ? guard_rsp_data : '0;
                            corrected_q <= guard_rsp_corrected;
                        end
                        state_q <= CLIENT_HELD;
                    end
                end
                CLIENT_HELD: if (client_rsp_fire)
                    state_q <= IDLE;
                CONFIG_HELD: if (cfg_rsp_fire) begin
                    if (cfg_status_q == INSTALLED) begin
                        grant_active_q <= 1;
                        grant_base_q <= cfg_base_q;
                        grant_end_q <= cfg_end_q;
                        grant_read_q <= cfg_read_q;
                        grant_write_q <= cfg_write_q;
                    end else begin
                        // Invalid replacement explicitly fails closed; the
                        // previous grant can never be used after this receipt.
                        {grant_active_q, grant_read_q, grant_write_q, grant_base_q, grant_end_q} <= '0;
                    end
                    state_q <= IDLE;
                end
                QUARANTINE: begin end
                default: begin
                    protocol_fault <= 1;
                    state_q <= QUARANTINE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cfg_fire |-> !client_req_fire && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_valid |-> !cfg_ready && !client_req_ready && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_valid && !cfg_rsp_ready |=> cfg_rsp_valid &&
        $stable({cfg_rsp_tag, cfg_rsp_status, grant_active_q, grant_read_q, grant_write_q, grant_base_q, grant_end_q}));
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_fire && cfg_rsp_status == INSTALLED |=> grant_active_q);
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_fire && cfg_rsp_status != INSTALLED |=> !grant_active_q);
    assert property (@(posedge clk) disable iff (reset)
        client_req_fire && request_status != OK |=> client_rsp_valid && client_rsp_error && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> grant_active_q
        && {1'b0, guard_req_beat, 6'b0} >= grant_base_q
        && ({1'b0, guard_req_beat, 6'b0} + WINDOW_BITS'(64)) <= grant_end_q
        && ((guard_req_op == READ && grant_read_q) || (guard_req_op == WRITE && grant_write_q)));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == GUARD_WAIT && !guard_terminal |=> state_q == GUARD_WAIT && !cfg_ready && !client_rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        client_rsp_valid && !client_rsp_ready |=> client_rsp_valid && !cfg_ready
        && $stable({client_rsp_op, client_rsp_tag, client_rsp_status, client_rsp_data, client_rsp_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        client_rsp_error |-> client_rsp_data == 0 && !client_rsp_corrected);
`endif
endmodule
