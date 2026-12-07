// SPDX-License-Identifier: Apache-2.0
//
// Bounded directed trace with unconstrained data, partial byte mask and
// success/failure of the initial RMW read. The unrelated beat must dispatch
// while the conflicting write is blocked; all native requests are ready.
module formal_hbm3e_beat_guard (
    input  wire clk,
    input  wire [63:0] symbolic_original,
    input  wire [63:0] symbolic_replacement,
    input  wire [63:0] symbolic_following,
    input  wire [7:0]  symbolic_mask,
    input  wire        symbolic_read_error,
    input  wire        symbolic_read_corrected,
    input  wire        symbolic_wrong_write_echo,
    output wire        repaired_case,
    output wire        rejected_case,
    output wire        unrelated_progress,
    output wire        quarantined_case
);
    reg [5:0] cycle_q = 0;
    wire reset = cycle_q < 2;
    reg [63:0] original_q, replacement_q, following_q;
    reg [7:0] strobe_q;
    reg read_error_q, read_corrected_q, wrong_write_echo_q;

    wire [2:0] req_valid = {cycle_q == 4, cycle_q == 3, cycle_q == 2};
    wire [2:0] req_ready, rsp_valid;
    wire [1:0] op [3] = '{2'd1, 2'd1, 2'd0};
    wire [1:0] address [3] = '{2'd0, 2'd0, 2'd1};
    wire [1:0] id [3] = '{2'd2, 2'd2, 2'd2};
    wire [63:0] request_data [3] = '{replacement_q, following_q, 64'd0};
    wire [7:0] request_strobe [3] = '{strobe_q, 8'hff, 8'd0};
    wire [1:0] response_operation [3], response_id [3];
    wire [63:0] response_data [3];
    wire [2:0] response_corrected, response_error;
    wire cmd_valid, cmd_write, response_ready, protocol_fault;
    wire [1:0] cmd_beat;
    wire [4:0] cmd_tag;
    wire [63:0] cmd_data;

    typedef enum logic [2:0] {
        A_READ, A_WAIT_READ, A_MERGE, A_WAIT_MERGE, A_FOLLOW, A_WAIT_FOLLOW, A_DONE
    } phase_t;
    phase_t phase_q;
    reg [4:0] a_tag_q, b_tag_q;
    reg b_seen_q, malformed_seen_q;
    reg [2:0] responses_q;

    wire respond_b = b_seen_q && cycle_q == 9;
    wire respond_a_read = phase_q == A_WAIT_READ && cycle_q == 12;
    wire respond_a_write = (phase_q == A_WAIT_MERGE && cycle_q == 19)
                        || (phase_q == A_WAIT_FOLLOW && cycle_q == 24);
    wire malformed_echo = wrong_write_echo_q && phase_q == A_WAIT_MERGE && cycle_q == 16;
    wire native_respond = respond_b || respond_a_read || respond_a_write || malformed_echo;
    wire terminal = !reset && phase_q == A_DONE && (&responses_q);
    assign repaired_case = terminal && !read_error_q && !malformed_seen_q;
    assign rejected_case = terminal && read_error_q;
    assign quarantined_case = terminal && malformed_seen_q;
    assign unrelated_progress = !reset && b_seen_q && phase_q == A_WAIT_READ;

    VX_hbm3e_beat_guard #(
        .CLIENTS(3), .ADDR_BITS(2), .DATA_BITS(64), .CLIENT_TAG_BITS(2),
        .NATIVE_TAG_BITS(5), .DEPTH(3)
    ) dut (
        .clk, .reset, .req_valid, .req_ready, .req_op(op), .req_beat(address), .req_tag(id),
        .req_data(request_data), .req_strobe(request_strobe), .rsp_valid, .rsp_ready(3'b111),
        .rsp_op(response_operation), .rsp_tag(response_id), .rsp_data(response_data),
        .rsp_corrected(response_corrected), .rsp_error(response_error),
        .native_req_valid(cmd_valid), .native_req_ready(1'b1), .native_req_write(cmd_write),
        .native_req_beat(cmd_beat), .native_req_tag(cmd_tag), .native_req_data(cmd_data),
        .native_rsp_valid(native_respond), .native_rsp_ready(response_ready),
        .native_rsp_write(respond_a_write), .native_rsp_tag(respond_b ? b_tag_q : a_tag_q),
        .native_rsp_data(respond_a_read ? original_q : 64'h10f0_e2d3_5c6b_7a89),
        .native_rsp_corrected(respond_a_read && !read_error_q && read_corrected_q),
        .native_rsp_error(respond_a_read && read_error_q), .protocol_fault
    );

    always @(posedge clk) begin
        cycle_q <= cycle_q + 1'b1;
        if (reset) begin
            original_q <= symbolic_original;
            replacement_q <= symbolic_replacement;
            following_q <= symbolic_following;
            strobe_q <= symbolic_mask;
            read_error_q <= symbolic_read_error;
            read_corrected_q <= symbolic_read_corrected;
            wrong_write_echo_q <= symbolic_wrong_write_echo;
            phase_q <= A_READ;
            a_tag_q <= '0;
            b_tag_q <= '0;
            b_seen_q <= 0;
            malformed_seen_q <= 0;
            responses_q <= '0;
        end else begin
            // Only actual partial writes; no local zero-strobe or full-write branch.
            assume (strobe_q != 0 && strobe_q != 8'hff);
            assert ((req_ready & req_valid) == req_valid);
            assert (response_ready && protocol_fault == malformed_seen_q);
            if (malformed_echo) malformed_seen_q <= 1;
            if (cycle_q == 8) assert (unrelated_progress);
            if (cycle_q == 29) assert (repaired_case || rejected_case || quarantined_case);

            if (cmd_valid) begin
                if (cmd_beat == 1) begin
                    // A different beat can use the native port while A is still locked.
                    assert (!cmd_write && !b_seen_q && phase_q == A_WAIT_READ);
                    b_seen_q <= 1;
                    b_tag_q <= cmd_tag;
                end else begin
                    assert (cmd_beat == 0);
                    case (phase_q)
                        A_READ: begin
                            assert (!cmd_write);
                            a_tag_q <= cmd_tag;
                            phase_q <= A_WAIT_READ;
                        end
                        A_MERGE: begin
                            assert (cmd_write && cmd_tag != a_tag_q && !read_error_q);
                            for (integer i = 0; i < 8; i = i + 1) begin
                                if (strobe_q[i])
                                    assert (cmd_data[i*8 +: 8] == replacement_q[i*8 +: 8]);
                                else
                                    assert (cmd_data[i*8 +: 8] == original_q[i*8 +: 8]);
                            end
                            a_tag_q <= cmd_tag;
                            phase_q <= A_WAIT_MERGE;
                        end
                        A_FOLLOW: begin
                            // The follower may not write until the RMW terminates:
                            // no internal write is legal in the error branch.
                            assert (cmd_write && cmd_data == following_q);
                            a_tag_q <= cmd_tag;
                            phase_q <= A_WAIT_FOLLOW;
                        end
                        default: assert (0);
                    endcase
                end
            end

            if (respond_a_read) phase_q <= read_error_q ? A_FOLLOW : A_MERGE;
            if (respond_a_write) phase_q <= phase_q == A_WAIT_MERGE ? A_FOLLOW : A_DONE;

            for (integer i = 0; i < 3; i = i + 1) begin
                if (rsp_valid[i]) begin
                    assert (!responses_q[i] && response_id[i] == id[i] && response_operation[i] == op[i]);
                    if (i == 0) begin
                        assert (response_error[i] == (read_error_q || malformed_seen_q));
                        assert (response_corrected[i] == (!read_error_q && !malformed_seen_q && read_corrected_q));
                        assert (response_data[i] == 0);
                        assert (phase_q == A_FOLLOW || phase_q == A_WAIT_FOLLOW || phase_q == A_DONE);
                    end else if (i == 1) begin
                        assert (!response_error[i] && !response_corrected[i] && response_data[i] == 0);
                        assert (phase_q == A_DONE);
                    end else begin
                        assert (!response_error[i] && !response_corrected[i]);
                        assert (response_data[i] == 64'h10f0_e2d3_5c6b_7a89);
                    end
                    responses_q[i] <= 1;
                end
            end
        end
    end
endmodule
