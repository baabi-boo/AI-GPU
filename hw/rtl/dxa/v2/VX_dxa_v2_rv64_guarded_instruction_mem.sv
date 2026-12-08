// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// A private, uncached RV64 instruction link. Stock fetches are exact
// four-byte words backed by one real guarded 64-byte READ. The stock
// port-0 DCR flush token drains this link, not a shared hardware cache.
module VX_dxa_v2_rv64_guarded_instruction_mem import VX_gpu_pkg::*; #(
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_TAG_BITS = ICACHE_TAG_WIDTH,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [31:0] WINDOW_BASE = '0,
    parameter logic [31:0] WINDOW_END = '0
) (
    input wire clk,
    input wire reset,

    VX_mem_bus_if.slave instruction_bus_if,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    output wire ingress_empty,
    output wire owner_drained,
    output wire quarantined,
    output logic protocol_fault,
    output wire corrected_pulse,

    output wire fault_valid,
    input wire fault_ready,
    output wire [3:0] fault_status,
    output wire [BUS_TAG_BITS-1:0] fault_tag,
    output wire [BYTE_ADDR_WIDTH-1:0] fault_addr,
    output wire [1:0] fault_op
);
    localparam integer WORD_ADDR_WIDTH = BYTE_ADDR_WIDTH - 2;
    localparam integer CHECK_BITS = BYTE_ADDR_WIDTH + 1;
    localparam logic [31:0] HBM_END = 32'h8000_0000;
    localparam logic [1:0] GUARD_READ = 2'd0;
    localparam logic [1:0] FETCH = 2'd0, FLUSH = 2'd1, BAD_REQUEST = 2'd2, UNOWNED = 2'd3;
    localparam logic [3:0] BAD_SHAPE = 4'd1, OUTSIDE = 4'd2, MEDIA = 4'd3, PROTOCOL = 4'd4;
    localparam logic [MEM_ATTR_WIDTH-1:0] FLUSH_ATTR = MEM_ATTR_WIDTH'(1) << MEM_ATTR_FLUSH_OFFS;
    localparam logic CONFIG_OK = `VX_CFG_XLEN == 64 && `VX_CFG_VM_ENABLED == 0
        && BYTE_ADDR_WIDTH >= 31 && BYTE_ADDR_WIDTH <= 64 && BUS_TAG_BITS >= 2
        && GUARD_TAG_WIDTH >= 1 && GUARD_TAG_WIDTH <= 8
        && WINDOW_BASE[5:0] == 0 && WINDOW_END[5:0] == 0
        && WINDOW_BASE < WINDOW_END && WINDOW_END <= HBM_END;

    if (!CONFIG_OK) begin : g_bad_configuration
        initial $fatal(1, "guarded instruction memory: invalid RV64 transport or whole-beat grant");
    end
    `STATIC_ASSERT($bits(instruction_bus_if.req_data.addr) == WORD_ADDR_WIDTH
                   && $bits(instruction_bus_if.req_data.data) == 32
                   && $bits(instruction_bus_if.req_data.byteen) == 4
                   && $bits(instruction_bus_if.req_data.attr) == MEM_ATTR_WIDTH
                   && $bits(instruction_bus_if.req_data.tag) == BUS_TAG_BITS
                   && $bits(instruction_bus_if.rsp_data.data) == 32
                   && $bits(instruction_bus_if.rsp_data.tag) == BUS_TAG_BITS,
                   ("guarded instruction memory: incompatible stock instruction bus"))

    typedef enum logic [2:0] {IDLE, OFFER, WAIT_GUARD, RETURN_WORD, PARKED} phase_t;
    phase_t phase_q;

    logic poisoned_q, fault_pending_q;
    logic [BYTE_ADDR_WIDTH-1:0] request_addr_q, fault_addr_q;
    logic [BUS_TAG_BITS-1:0] request_tag_q, fault_tag_q;
    logic [1:0] fault_op_q;
    logic [3:0] fault_status_q;
    logic [31:0] word_q;
    logic [GUARD_TAG_WIDTH-1:0] next_token_q, owed_token_q;

    // Interpret and bound the complete containing physical beat before
    // the first conversion to the guard's narrower physical beat number.
    wire [CHECK_BITS-1:0] byte_addr = CHECK_BITS'(instruction_bus_if.req_data.addr) << 2;
    wire [CHECK_BITS-1:0] beat_base = {byte_addr[CHECK_BITS-1:6], 6'b0};
    wire [CHECK_BITS-1:0] beat_end = beat_base + CHECK_BITS'(64);
    wire in_window = beat_base >= CHECK_BITS'(WINDOW_BASE) && beat_end <= CHECK_BITS'(WINDOW_END);
    wire [BUS_TAG_BITS-1:0] stock_tag = instruction_bus_if.req_data.tag;
    wire [MEM_ATTR_WIDTH-1:0] stock_attr = instruction_bus_if.req_data.attr;
    wire stock_is_flush = stock_attr[MEM_ATTR_FLUSH_OFFS];
    wire stock_shape = !instruction_bus_if.req_data.rw && instruction_bus_if.req_data.data == 0;
    wire shape_fetch = stock_shape && stock_attr == 0
                     && instruction_bus_if.req_data.byteen == 4'hf && !stock_tag[0];
    // The real VX_dcr_flush uses requester 1. Its zero original tag
    // becomes the complete wire tag 1 when the arbiter adds select bit 0.
    wire shape_flush = stock_shape && stock_attr == FLUSH_ATTR
                     && instruction_bus_if.req_data.addr == 0 && stock_tag == BUS_TAG_BITS'(1)
                     && (instruction_bus_if.req_data.byteen == 0 || instruction_bus_if.req_data.byteen == 4'd1);

    assign instruction_bus_if.req_ready = !reset && CONFIG_OK && phase_q == IDLE
                                        && !poisoned_q && !guard_rsp_valid;
    wire stock_take = instruction_bus_if.req_valid && instruction_bus_if.req_ready;
    wire request_bad = stock_take && !(shape_fetch || shape_flush);
    wire request_outside = stock_take && shape_fetch && !in_window;

    // The native offer remains booked after faults. It cannot be
    // replaced by a flush response or paid by an inexact echo.
    assign guard_req_valid = !reset && phase_q == OFFER;
    assign guard_req_op = GUARD_READ;
    assign guard_req_beat = guard_req_valid ? request_addr_q[30:6] : '0;
    assign guard_req_tag = guard_req_valid ? next_token_q : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_take = guard_req_valid && guard_req_ready;

    assign guard_rsp_ready = !reset;
    wire guard_return = guard_rsp_valid && guard_rsp_ready;
    wire matching = guard_return && phase_q == WAIT_GUARD
                  && guard_rsp_op == GUARD_READ && guard_rsp_tag == owed_token_q;
    wire foreign = guard_return && !matching;
    wire bad_guard_shape = matching && guard_rsp_error && (guard_rsp_corrected || guard_rsp_data != 0);
    wire unknown_phase = !(phase_q == IDLE || phase_q == OFFER || phase_q == WAIT_GUARD
                        || phase_q == RETURN_WORD || phase_q == PARKED);
    wire protocol_bad = foreign || bad_guard_shape || unknown_phase;
    wire media_bad = matching && guard_rsp_error;
    wire fault_now = request_bad || request_outside || protocol_bad || media_bad;
    wire clean_read = matching && !poisoned_q && !fault_now;
    assign corrected_pulse = clean_read && guard_rsp_corrected;
    assign quarantined = !reset && (poisoned_q || fault_now);

    assign instruction_bus_if.rsp_valid = !reset && phase_q == RETURN_WORD;
    assign instruction_bus_if.rsp_data.tag = instruction_bus_if.rsp_valid ? request_tag_q : '0;
    assign instruction_bus_if.rsp_data.data = instruction_bus_if.rsp_valid ? word_q : '0;
    wire stock_return = instruction_bus_if.rsp_valid && instruction_bus_if.rsp_ready;

    assign ingress_empty = !reset && !instruction_bus_if.req_valid;
    assign owner_drained = CONFIG_OK && ingress_empty && phase_q == IDLE
                        && !poisoned_q && !guard_rsp_valid;
    assign fault_valid = !reset && fault_pending_q;
    assign fault_status = fault_valid ? fault_status_q : '0;
    assign fault_tag = fault_valid ? fault_tag_q : '0;
    assign fault_addr = fault_valid ? fault_addr_q : '0;
    assign fault_op = fault_valid ? fault_op_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            poisoned_q <= 1'b0;
            protocol_fault <= 1'b0;
            fault_pending_q <= 1'b0;
            fault_status_q <= '0;
            fault_tag_q <= '0;
            fault_addr_q <= '0;
            fault_op_q <= UNOWNED;
        end else begin
            if (fault_valid && fault_ready)
                fault_pending_q <= 1'b0;
            if (protocol_bad)
                protocol_fault <= 1'b1;
            if (fault_now && !poisoned_q) begin
                poisoned_q <= 1'b1;
                fault_pending_q <= 1'b1;
                fault_status_q <= protocol_bad ? PROTOCOL : request_bad ? BAD_SHAPE
                                : request_outside ? OUTSIDE : MEDIA;
                if (request_bad || request_outside) begin
                    fault_tag_q <= stock_tag;
                    fault_addr_q <= BYTE_ADDR_WIDTH'(byte_addr);
                    fault_op_q <= stock_is_flush ? FLUSH : request_bad ? BAD_REQUEST : FETCH;
                end else if (phase_q == OFFER || phase_q == WAIT_GUARD) begin
                    fault_tag_q <= request_tag_q;
                    fault_addr_q <= request_addr_q;
                    fault_op_q <= FETCH;
                end else begin
                    fault_tag_q <= '0;
                    fault_addr_q <= '0;
                    fault_op_q <= UNOWNED;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            request_addr_q <= '0;
            request_tag_q <= '0;
            word_q <= '0;
            next_token_q <= '0;
            owed_token_q <= '0;
        end else begin
            case (phase_q)
                IDLE: begin
                    if (fault_now)
                        phase_q <= PARKED;
                    else if (stock_take) begin
                        request_addr_q <= BYTE_ADDR_WIDTH'(byte_addr);
                        request_tag_q <= stock_tag;
                        if (shape_flush) begin
                            // No pending instruction owner exists here.
                            // Pay only this actual stock control token.
                            word_q <= '0;
                            phase_q <= RETURN_WORD;
                        end else begin
                            phase_q <= OFFER;
                        end
                    end
                end
                OFFER: if (guard_take) begin
                    owed_token_q <= next_token_q;
                    next_token_q <= next_token_q + GUARD_TAG_WIDTH'(1);
                    phase_q <= WAIT_GUARD;
                end
                WAIT_GUARD: if (matching) begin
                    if (clean_read) begin
                        word_q <= guard_rsp_data[{request_addr_q[5:2], 5'b0} +: 32];
                        phase_q <= RETURN_WORD;
                    end else begin
                        phase_q <= PARKED;
                    end
                end
                RETURN_WORD: if (stock_return)
                    phase_q <= (poisoned_q || fault_now) ? PARKED : IDLE;
                PARKED: begin end
                default: phase_q <= PARKED;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        instruction_bus_if.rsp_valid && !instruction_bus_if.rsp_ready |=> instruction_bus_if.rsp_valid
        && $stable(instruction_bus_if.rsp_data));
    assert property (@(posedge clk) disable iff (reset)
        fault_valid && !fault_ready |=> fault_valid && $stable({fault_status, fault_tag, fault_addr, fault_op}));
    assert property (@(posedge clk) disable iff (reset)
        phase_q == WAIT_GUARD && foreign |=> phase_q == WAIT_GUARD && $stable(owed_token_q));
    assert property (@(posedge clk) disable iff (reset)
        owner_drained |-> ingress_empty && !guard_req_valid && !guard_rsp_valid && !quarantined
        && !instruction_bus_if.rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        quarantined |=> quarantined && !instruction_bus_if.req_ready && !owner_drained);
`endif
endmodule
