// SPDX-License-Identifier: Apache-2.0

// Passive witness for the fixed P87 AF4S publisher's sole MX_B half-beat put.
// There is no READY, media data, response routing, or reclaim control here.
module VX_dxa_v2_af4s_mx_write_fault_witness #(
    parameter logic [24:0] MX_BEAT = 25'h0000016
) (
    input  wire         clk,
    input  wire         reset,

    input  wire         prep_begin_fire,
    input  wire [31:0]  prep_begin_epoch,
    input  wire         prep_end_fire,
    input  wire [31:0]  prep_end_epoch,

    input  wire         c4_req_fire,
    input  wire [1:0]   c4_req_op,
    input  wire [24:0]  c4_req_beat,
    input  wire [7:0]   c4_req_tag,
    input  wire [63:0]  c4_req_strobe,
    input  wire         c4_rsp_fire,
    input  wire [1:0]   c4_rsp_op,
    input  wire [7:0]   c4_rsp_tag,
    input  wire         c4_rsp_error,

    input  wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    input  wire [2:0]   phy_cmd_op [2],
    input  wire [2:0]   phy_cmd_bank [2],
    input  wire [14:0]  phy_cmd_row [2],
    input  wire [5:0]   phy_cmd_col [2],
    input  wire [5:0]   phy_cmd_token [2],
    input  wire [1:0]   phy_cpl_valid,
    input  wire [1:0]   phy_cpl_ready,
    input  wire [5:0]   phy_cpl_token [2],
    input  wire [1:0]   phy_cpl_error,

    output wire         write_fault_fire,
    output wire         ambiguous
);
    localparam [1:0] GUARD_WR = 2'd1;
    localparam [2:0] PHY_RD = 3'd2, PHY_WR = 3'd3, PHY_REF = 3'd4;
    // Frozen two-channel controller geometry: {row15, bank3, col6, lane1}.
    localparam integer MX_LANE = int'(MX_BEAT[0]);
    localparam [1:0] MX_LANE_MASK = 2'b01 << MX_LANE;

    typedef enum logic [3:0] {
        S_IDLE, S_ARMED, S_RD_ISSUE, S_RD_RETURN, S_WR_ISSUE, S_WR_RETURN,
        S_C4_CLEAN, S_C4_RD_ERROR, S_C4_WR_ERROR, S_DONE, S_DONE_WR_ERROR, S_POISON
    } state_t;

    state_t state_q, state_d;
    logic [31:0] epoch_q;
    logic [7:0] tag_q;
    logic [5:0] token_q;

    wire [1:0] cmd_fire = phy_cmd_valid & phy_cmd_ready;
    wire [1:0] cpl_fire = phy_cpl_valid & phy_cpl_ready;
    wire [1:0] cas_fire, reserved_fire;
    for (genvar lane = 0; lane < 2; ++lane) begin : g_phy_edges
        assign cas_fire[lane] = cmd_fire[lane]
                             && (phy_cmd_op[lane] == PHY_RD || phy_cmd_op[lane] == PHY_WR);
        assign reserved_fire[lane] = cmd_fire[lane] && phy_cmd_op[lane] > PHY_REF;
    end
    wire phy_data_edge = |(cas_fire | cpl_fire | reserved_fire);
    wire exact_cas = cas_fire == MX_LANE_MASK && !(|reserved_fire)
                  && {phy_cmd_row[MX_LANE], phy_cmd_bank[MX_LANE], phy_cmd_col[MX_LANE]} == MX_BEAT[24:1];
    wire curr_cpl = cpl_fire == MX_LANE_MASK && phy_cpl_token[MX_LANE] == phy_cmd_token[MX_LANE];
    wire owed_cpl = cpl_fire == MX_LANE_MASK && phy_cpl_token[MX_LANE] == token_q;
    wire exact_req = c4_req_op == GUARD_WR && c4_req_beat == MX_BEAT
                  && c4_req_strobe == 64'h00000000ffffffff;
    wire exact_rsp = c4_rsp_op == GUARD_WR && c4_rsp_tag == tag_q;

    function automatic state_t after_phy(input logic write_phase, input logic media_error);
        case ({write_phase, media_error})
            2'b00: after_phy = S_WR_ISSUE;
            2'b01: after_phy = S_C4_RD_ERROR;
            2'b10: after_phy = S_C4_CLEAN;
            2'b11: after_phy = S_C4_WR_ERROR;
            default: after_phy = S_POISON;
        endcase
    endfunction

    always_comb begin
        state_d = state_q;
        case (state_q)
            S_IDLE: begin
                if (prep_end_fire || c4_req_fire || c4_rsp_fire)
                    state_d = S_POISON;
                else if (prep_begin_fire)
                    state_d = prep_begin_epoch != 0 ? S_ARMED : S_POISON;
            end
            S_ARMED: begin
                // Earlier stager traffic may still be finishing. It cannot
                // seed this witness: c4 starts only after that prefix drains.
                if (c4_rsp_fire) begin
                    state_d = S_POISON;
                end else if (prep_end_fire) begin
                    state_d = !c4_req_fire && prep_end_epoch == epoch_q ? S_IDLE : S_POISON;
                end else if (c4_req_fire) begin
                    // Frozen guard/controller register the new request
                    // before any data CAS or completion can belong to it.
                    state_d = exact_req && !phy_data_edge ? S_RD_ISSUE : S_POISON;
                end
            end
            S_RD_ISSUE, S_WR_ISSUE: begin
                if (prep_end_fire || c4_req_fire || c4_rsp_fire || (|reserved_fire)) begin
                    state_d = S_POISON;
                end else if (|cas_fire) begin
                    if (exact_cas && phy_cmd_op[MX_LANE] == (state_q == S_WR_ISSUE ? PHY_WR : PHY_RD)) begin
                        if (|cpl_fire) begin
                            // A completion on its own CAS edge uses the live
                            // command token, not the held previous token.
                            state_d = curr_cpl ? after_phy(state_q == S_WR_ISSUE, phy_cpl_error[MX_LANE]) : S_POISON;
                        end else begin
                            state_d = state_q == S_WR_ISSUE ? S_WR_RETURN : S_RD_RETURN;
                        end
                    end else begin
                        state_d = S_POISON;
                    end
                end else if (|cpl_fire) begin
                    state_d = S_POISON;
                end
            end
            S_RD_RETURN, S_WR_RETURN: begin
                if (prep_end_fire || c4_req_fire || c4_rsp_fire || (|(cas_fire | reserved_fire)))
                    state_d = S_POISON;
                else if (|cpl_fire)
                    state_d = owed_cpl ? after_phy(state_q == S_WR_RETURN, phy_cpl_error[MX_LANE]) : S_POISON;
            end
            S_C4_CLEAN, S_C4_RD_ERROR, S_C4_WR_ERROR: begin
                if (prep_end_fire || c4_req_fire || phy_data_edge) begin
                    state_d = S_POISON;
                end else if (c4_rsp_fire) begin
                    if (exact_rsp && c4_rsp_error == (state_q != S_C4_CLEAN))
                        state_d = state_q == S_C4_WR_ERROR ? S_DONE_WR_ERROR : S_DONE;
                    else
                        state_d = S_POISON;
                end
            end
            S_DONE, S_DONE_WR_ERROR: begin
                if (c4_req_fire || c4_rsp_fire || phy_data_edge)
                    state_d = S_POISON;
                else if (prep_end_fire)
                    state_d = prep_end_epoch == epoch_q ? S_IDLE : S_POISON;
            end
            S_POISON: begin end
            default: state_d = S_POISON;
        endcase
        if (state_q != S_IDLE && prep_begin_fire)
            state_d = S_POISON;
    end

    // Include current ambiguity, even if a valid-looking receipt is present
    // on the same edge. The leaf is not permitted to gate its input fires.
    assign ambiguous = !reset && state_d == S_POISON;
    assign write_fault_fire = !reset && state_q == S_DONE_WR_ERROR && prep_end_fire
                           && prep_end_epoch == epoch_q && !ambiguous;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            epoch_q <= '0;
            tag_q <= '0;
            token_q <= '0;
        end else begin
            state_q <= state_d;
            if (state_d == S_IDLE || state_d == S_POISON) begin
                epoch_q <= '0;
                tag_q <= '0;
            end else begin
                if (state_q == S_IDLE)
                    epoch_q <= prep_begin_epoch;
                if (state_q == S_ARMED && state_d == S_RD_ISSUE)
                    tag_q <= c4_req_tag;
            end
            if ((state_q == S_RD_ISSUE && state_d == S_RD_RETURN)
             || (state_q == S_WR_ISSUE && state_d == S_WR_RETURN))
                token_q <= phy_cmd_token[MX_LANE];
            else if (state_d != S_RD_RETURN && state_d != S_WR_RETURN)
                token_q <= '0;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_POISON |=> ambiguous && !write_fault_fire);
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == S_DONE_WR_ERROR) |->
        $past(state_q == S_C4_WR_ERROR && c4_rsp_fire && exact_rsp && c4_rsp_error));
    assert property (@(posedge clk) disable iff (reset)
        write_fault_fire |=> state_q == S_IDLE && !write_fault_fire);
`endif
endmodule
