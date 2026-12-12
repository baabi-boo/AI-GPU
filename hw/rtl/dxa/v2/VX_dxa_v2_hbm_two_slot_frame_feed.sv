// SPDX-License-Identifier: Apache-2.0
//
// Opt-in contiguous byte source over the unchanged two-slot DXA reader.
// Two accepted aligned fragments may be owed, plus one older completed
// fragment in a registered serializer. The output is not a decode or a
// storage commit. A failed read leaves only the genuinely accepted prefix.
//
// The caller holds the trusted source allocation and whole-beat window
// through the result. The two exclusive guard clients share the physical
// aperture; they may read a full permitted beat for a smaller fragment.
// Reset is coordinated with the reader, the shared guard and its native PHY.
// No replay, timeout, retraction, cache or global access policy is provided.
module VX_dxa_v2_hbm_two_slot_frame_feed #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer JOB_TAG_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire                                     clk,
    input  wire                                     reset,

    input  wire                                     cmd_valid,
    output wire                                     cmd_ready,
    input  wire [JOB_TAG_BITS-1:0]                  cmd_tag,
    input  wire [ADDR_WIDTH-1:0]                    cmd_base,
    input  wire [31:0]                              cmd_bytes,
    input  wire [WINDOW_BITS-1:0]                  cmd_window_base,
    input  wire [WINDOW_BITS-1:0]                  cmd_window_end,

    output wire                                     out_valid,
    input  wire                                     out_ready,
    output wire [7:0]                               out_data,
    output wire                                     out_last,

    output wire                                     rsp_valid,
    input  wire                                     rsp_ready,
    output logic [JOB_TAG_BITS-1:0]                 rsp_tag,
    output logic [1:0]                              rsp_status,
    output wire [31:0]                              rsp_bytes,
    output wire                                     rsp_prefix_corrected,

    output wire [1:0]                               guard_req_valid,
    input  wire [1:0]                               guard_req_ready,
    output wire [1:0][1:0]                          guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0]            guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0]           guard_req_tag,
    output wire [1:0][511:0]                        guard_req_data,
    output wire [1:0][63:0]                         guard_req_strobe,
    input  wire [1:0]                               guard_rsp_valid,
    output wire [1:0]                               guard_rsp_ready,
    input  wire [1:0][1:0]                          guard_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0]           guard_rsp_tag,
    input  wire [1:0][511:0]                        guard_rsp_data,
    input  wire [1:0]                               guard_rsp_corrected,
    input  wire [1:0]                               guard_rsp_error,
    output wire [1:0]                               guard_protocol_fault,
    output logic                                    protocol_fault,
    output wire [1:0] reader_slot_busy
);
    localparam [1:0] OK = 2'd0, BAD_SPAN = 2'd1, READ_ERROR = 2'd2;
    localparam integer APERTURE_BITS = (ADDR_WIDTH < HBM_ADDR_WIDTH + 6) ? ADDR_WIDTH : HBM_ADDR_WIDTH + 6;
    localparam integer RANGE_BITS = (ADDR_WIDTH > WINDOW_BITS) ? ADDR_WIDTH : WINDOW_BITS;
    localparam integer WIDE_BITS = ((RANGE_BITS > 32) ? RANGE_BITS : 32) + 1;
    localparam [WIDE_BITS-1:0] APERTURE_END = WIDE_BITS'(1) << APERTURE_BITS;

    typedef enum logic [2:0] {S_IDLE, S_RUN, S_ABORT, S_HELD, S_QUARANTINE} state_t;
    state_t state_q;

    logic [WIDE_BITS-1:0] cursor_q;
    logic [31:0] job_bytes_q, remaining_issue_q, accepted_bytes_q;
    logic prefix_corrected_q;
    logic [1:0] desc_count_q;
    logic desc_head_q, desc_tail_q;
    logic [1:0][1:0] desc_size_q;
    logic [63:0] serializer_data_q;
    logic [3:0] serializer_bytes_q;
    logic serializer_corrected_q;

    // A zero-length range can end at the exclusive bound, but cannot use
    // a malformed grant. The alignment proves each physical beat touched
    // by any accepted logical fragment is wholly inside that grant.
    wire [WIDE_BITS-1:0] window_base_w = WIDE_BITS'(cmd_window_base);
    wire [WIDE_BITS-1:0] window_end_w = WIDE_BITS'(cmd_window_end);
    wire [WIDE_BITS-1:0] base_w = WIDE_BITS'(cmd_base);
    wire [WIDE_BITS-1:0] end_w = base_w + WIDE_BITS'(cmd_bytes);
    wire span_ok = cmd_window_base[5:0] == 0 && cmd_window_end[5:0] == 0
                 && window_base_w < window_end_w && window_end_w <= APERTURE_END
                 && base_w >= window_base_w && end_w <= window_end_w;

    wire read_req_ready, read_rsp_valid, read_rsp_corrected, read_rsp_error, read_rsp_tag;
    wire [63:0] read_rsp_data;
    wire read_req_tag = desc_tail_q;
    wire [ADDR_WIDTH-1:0] read_req_addr = ADDR_WIDTH'(cursor_q);
    logic [1:0] read_req_size;
    always_comb begin
        if (remaining_issue_q >= 8 && cursor_q[2:0] == 0)
            read_req_size = 2'd3;
        else if (remaining_issue_q >= 4 && cursor_q[1:0] == 0)
            read_req_size = 2'd2;
        else if (remaining_issue_q >= 2 && cursor_q[0] == 0)
            read_req_size = 2'd1;
        else
            read_req_size = 2'd0;
    end
    wire [3:0] issue_bytes = 4'd1 << read_req_size;
    wire [3:0] result_bytes = 4'd1 << desc_size_q[desc_head_q];
    logic [63:0] result_mask;
    always_comb begin
        case (desc_size_q[desc_head_q])
            2'd0: result_mask = 64'hff;
            2'd1: result_mask = 64'hffff;
            2'd2: result_mask = 64'hffff_ffff;
            default: result_mask = '1;
        endcase
    end

    assign cmd_ready = !reset && state_q == S_IDLE && reader_slot_busy == 0 && !read_rsp_valid;
    wire cmd_fire = cmd_valid && cmd_ready;
    assign out_valid = !reset && serializer_bytes_q != 0;
    assign out_data = out_valid ? serializer_data_q[7:0] : '0;
    assign out_last = out_valid && accepted_bytes_q + 32'd1 == job_bytes_q;
    wire out_fire = out_valid && out_ready;
    wire serializer_available = serializer_bytes_q == 0 || (out_fire && serializer_bytes_q == 4'd1);
    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_bytes = rsp_valid ? accepted_bytes_q : '0;
    assign rsp_prefix_corrected = rsp_valid && prefix_corrected_q;
    wire rsp_fire = rsp_valid && rsp_ready;

    // P46 is the in-order owner of these accepted fragments. A lane's
    // sticky guard diagnostic does not by itself pay any fragment debt.
    // An impossible private tag/shape does not furnish a terminal.
    wire result_shape_ok = read_rsp_error ? (read_rsp_data == 0 && !read_rsp_corrected)
                                         : ((read_rsp_data & ~result_mask) == 0);
    wire result_owned = desc_count_q != 0 && read_rsp_tag == desc_head_q && result_shape_ok;
    wire may_receive = state_q == S_RUN || state_q == S_ABORT;
    wire unexpected_reply = !reset && read_rsp_valid && (!may_receive || !result_owned);
    wire read_rsp_ready = !reset && may_receive && result_owned
                        && (state_q == S_ABORT || read_rsp_error || serializer_available);
    wire read_rsp_fire = read_rsp_valid && read_rsp_ready;
    wire fail_fire = read_rsp_fire && state_q == S_RUN && read_rsp_error;
    wire load_fire = read_rsp_fire && state_q == S_RUN && !read_rsp_error;
    wire discard_fire = read_rsp_fire && state_q == S_ABORT;
    wire descriptor_pop = fail_fire || load_fire || discard_fire;

    // No request escrow: this private issuer and P46 reserve the same
    // two slots on the same transfers. A free descriptor implies a free,
    // ready reader slot, even when the serializer is held. This is not
    // a generic downstream-ready assumption; assert the actual binding.
    // An accepted earlier error wins over offering a new fragment.
    wire read_req_valid = !reset && state_q == S_RUN && desc_count_q < 2
                        && remaining_issue_q != 0 && !fail_fire && !unexpected_reply;
    wire read_req_fire = read_req_valid && read_req_ready;

    VX_dxa_v2_hbm_two_slot_read #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .HOST_TAG_BITS(1),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG)
    ) u_reads (
        .clk, .reset,
        .req_valid(read_req_valid), .req_ready(read_req_ready), .req_addr(read_req_addr),
        .req_size(read_req_size), .req_tag(read_req_tag),
        .rsp_valid(read_rsp_valid), .rsp_ready(read_rsp_ready), .rsp_tag(read_rsp_tag),
        .rsp_data(read_rsp_data), .rsp_corrected(read_rsp_corrected), .rsp_error(read_rsp_error),
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .slot_busy(reader_slot_busy), .guard_protocol_fault
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            cursor_q <= '0;
            job_bytes_q <= '0;
            remaining_issue_q <= '0;
            accepted_bytes_q <= '0;
            prefix_corrected_q <= 1'b0;
            desc_count_q <= '0;
            desc_head_q <= 1'b0;
            desc_tail_q <= 1'b0;
            desc_size_q <= '0;
            serializer_data_q <= '0;
            serializer_bytes_q <= '0;
            serializer_corrected_q <= 1'b0;
            rsp_tag <= '0;
            rsp_status <= OK;
            protocol_fault <= 1'b0;
        end else begin
            if (unexpected_reply)
                protocol_fault <= 1'b1;
            if (out_fire) begin
                accepted_bytes_q <= accepted_bytes_q + 32'd1;
                prefix_corrected_q <= prefix_corrected_q || serializer_corrected_q;
                serializer_data_q <= serializer_data_q >> 8;
                serializer_bytes_q <= serializer_bytes_q - 4'd1;
            end
            if (read_req_fire) begin
                cursor_q <= cursor_q + WIDE_BITS'(issue_bytes);
                remaining_issue_q <= remaining_issue_q - 32'(issue_bytes);
                desc_size_q[desc_tail_q] <= read_req_size;
                desc_tail_q <= !desc_tail_q;
            end
            if (descriptor_pop)
                desc_head_q <= !desc_head_q;
            case ({read_req_fire, descriptor_pop})
                2'b10: desc_count_q <= desc_count_q + 2'd1;
                2'b01: desc_count_q <= desc_count_q - 2'd1;
                default: ;
            endcase
            if (load_fire) begin
                // Can replace an older serializer only on its last byte
                // transfer. The outward byte never bypasses this register.
                serializer_data_q <= read_rsp_data;
                serializer_bytes_q <= result_bytes;
                serializer_corrected_q <= read_rsp_corrected;
            end

            case (state_q)
                S_IDLE: begin
                    if (unexpected_reply) begin
                        state_q <= S_QUARANTINE;
                    end else if (cmd_fire) begin
                        rsp_tag <= cmd_tag;
                        cursor_q <= base_w;
                        job_bytes_q <= cmd_bytes;
                        remaining_issue_q <= cmd_bytes;
                        accepted_bytes_q <= '0;
                        prefix_corrected_q <= 1'b0;
                        if (!span_ok) begin
                            rsp_status <= BAD_SPAN;
                            state_q <= S_HELD;
                        end else begin
                            rsp_status <= OK;
                            state_q <= cmd_bytes == 0 ? S_HELD : S_RUN;
                        end
                    end
                end
                S_RUN: begin
                    if (unexpected_reply) begin
                        state_q <= S_QUARANTINE;
                    end else if (fail_fire) begin
                        // Current serializer can only contain earlier
                        // successful bytes; finish it, never load a later
                        // result. Already submitted physical work drains.
                        rsp_status <= READ_ERROR;
                        state_q <= S_ABORT;
                    end else if (remaining_issue_q == 0 && desc_count_q == 0 && serializer_bytes_q == 0) begin
                        if (accepted_bytes_q == job_bytes_q) begin
                            state_q <= S_HELD;
                        end else begin
                            protocol_fault <= 1'b1;
                            state_q <= S_QUARANTINE;
                        end
                    end
                end
                S_ABORT: begin
                    if (unexpected_reply)
                        state_q <= S_QUARANTINE;
                    else if (desc_count_q == 0 && serializer_bytes_q == 0)
                        state_q <= S_HELD;
                end
                S_HELD: if (rsp_fire)
                    state_q <= read_rsp_valid ? S_QUARANTINE : S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    protocol_fault <= 1'b1;
                    state_q <= S_QUARANTINE;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (ADDR_WIDTH < 6 || HBM_ADDR_WIDTH < 1 || HBM_ADDR_WIDTH > 25
            || JOB_TAG_BITS < 1 || GUARD_TAG_BITS < 1)
            $fatal(1, "VX_dxa_v2_hbm_two_slot_frame_feed: unsupported address or tag width");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        desc_count_q == ({1'b0, reader_slot_busy[0]} + {1'b0, reader_slot_busy[1]}));
    assert property (@(posedge clk) disable iff (reset)
        read_req_valid |-> read_req_ready && desc_count_q < 2);
    assert property (@(posedge clk) disable iff (reset)
        read_req_fire |-> remaining_issue_q >= 32'(issue_bytes)
        && ({1'b0, cursor_q[2:0]} & (issue_bytes - 4'd1)) == 0
        && cursor_q + WIDE_BITS'(issue_bytes) <= APERTURE_END);
    assert property (@(posedge clk) disable iff (reset)
        descriptor_pop == read_rsp_fire);
    assert property (@(posedge clk) disable iff (reset)
        (fail_fire || state_q == S_ABORT) |-> !read_req_valid && !load_fire);
    assert property (@(posedge clk) disable iff (reset)
        out_valid && !out_ready |=> out_valid && $stable({out_data, out_last}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> desc_count_q == 0 && serializer_bytes_q == 0 && !out_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_bytes == job_bytes_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == READ_ERROR |-> rsp_bytes < job_bytes_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_tag, rsp_status, rsp_bytes, rsp_prefix_corrected}));
`endif
endmodule
