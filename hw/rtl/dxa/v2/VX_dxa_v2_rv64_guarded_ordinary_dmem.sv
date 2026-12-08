// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// The whole physical beat is granted exclusively against outside writers.
// Every access to it, including a masked store's RMW, must use the same
// unchanged guard. This endpoint has no cache and is not a generic fence,
// coherent fabric, AMO target, allocation service, or isolation boundary.
module VX_dxa_v2_rv64_guarded_ordinary_dmem import VX_gpu_pkg::*; #(
    parameter integer NUM_PORTS = DCACHE_NUM_REQS,
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    parameter integer GUARD_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [GUARD_ADDR_WIDTH+6:0] WINDOW_BASE = '0,
    parameter logic [GUARD_ADDR_WIDTH+6:0] WINDOW_END = '0,
    localparam integer PORT_WIDTH = `LOG2UP(NUM_PORTS)
) (
    input  wire clk,
    input  wire reset,
    VX_mem_bus_if.slave ordinary_bus_if [NUM_PORTS],

    output wire                        guard_req_valid,
    input  wire                        guard_req_ready,
    output wire [1:0]                  guard_req_op,
    output wire [GUARD_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0]  guard_req_tag,
    output wire [511:0]                guard_req_data,
    output wire [63:0]                 guard_req_strobe,

    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error,

    output wire                        ingress_empty,
    output wire                        owner_drained,
    output wire                        quarantined,
    output logic                       protocol_fault,
    output wire                        corrected_pulse,
    output wire                        write_commit_pulse,
    output wire                        fault_valid,
    input  wire                        fault_ready,
    output wire [3:0]                  fault_status,
    output wire [PORT_WIDTH-1:0]       fault_port,
    output wire [BUS_TAG_BITS-1:0]     fault_tag,
    output wire [BYTE_ADDR_WIDTH-1:0]  fault_addr,
    output wire [1:0]                  fault_op
);
    localparam integer ADDR_SHIFT = $clog2(BUS_DATA_BYTES);
    localparam integer WORD_ADDR_WIDTH = BYTE_ADDR_WIDTH - ADDR_SHIFT;
    localparam integer WORD_BITS = BUS_DATA_BYTES * 8;
    localparam integer WINDOW_BITS = GUARD_ADDR_WIDTH + 7;
    localparam integer CHECK_BITS = `MAX(BYTE_ADDR_WIDTH + 1, WINDOW_BITS);
    localparam logic [WINDOW_BITS-1:0] APERTURE_END = WINDOW_BITS'(1) << (GUARD_ADDR_WIDTH + 6);
    localparam logic [1:0] OP_READ = 2'd0, OP_WRITE = 2'd1, OP_FENCE = 2'd2, OP_UNOWNED = 2'd3;
    localparam logic [3:0] BAD_SHAPE = 4'd1, OUTSIDE = 4'd2, MEDIA = 4'd3, PROTOCOL = 4'd4;

    if (`VX_CFG_XLEN != 64 || NUM_PORTS < 1 || BYTE_ADDR_WIDTH < 16 || BYTE_ADDR_WIDTH > 64
        || (BUS_DATA_BYTES != 8 && BUS_DATA_BYTES != 16 && BUS_DATA_BYTES != 32)
        || BUS_TAG_BITS <= UUID_WIDTH || GUARD_ADDR_WIDTH < 1 || GUARD_ADDR_WIDTH > 25
        || GUARD_TAG_WIDTH < 1 || WINDOW_BASE[5:0] != 0 || WINDOW_END[5:0] != 0
        || WINDOW_BASE >= WINDOW_END || WINDOW_END > APERTURE_END) begin : g_bad_config
        initial $fatal(1, "unsupported guarded ordinary D-memory geometry or grant");
    end

    typedef enum logic [2:0] {IDLE, OFFER, WAIT_GUARD, RETURN_WORD, PARK} phase_t;
    typedef struct packed {
        logic rw;
        logic [WORD_ADDR_WIDTH-1:0] addr;
        logic [WORD_BITS-1:0] data;
        logic [BUS_DATA_BYTES-1:0] byteen;
        mem_bus_attr_t attr;
        logic [BUS_TAG_BITS-1:0] tag;
    } request_t;
    phase_t phase_q;
    request_t [NUM_PORTS-1:0] requests;
    wire [NUM_PORTS-1:0] req_offer, data_offer, req_accept, return_take;
    logic selection_valid;
    logic [PORT_WIDTH-1:0] selected;
    logic [PORT_WIDTH-1:0] next_port_q, owner_port_q;
    logic [BUS_TAG_BITS-1:0] owner_tag_q;
    logic [BYTE_ADDR_WIDTH-1:0] owner_addr_q;
    logic [GUARD_ADDR_WIDTH-1:0] owner_beat_q;
    logic [5:0] owner_offset_q;
    logic [1:0] owner_op_q;
    logic [WORD_BITS-1:0] write_data_q, return_data_q;
    logic [BUS_DATA_BYTES-1:0] write_mask_q;
    logic [GUARD_TAG_WIDTH-1:0] token_q, owed_token_q;

    logic poisoned_q, report_q;
    logic [3:0] fault_status_q;
    logic [PORT_WIDTH-1:0] fault_port_q;
    logic [BUS_TAG_BITS-1:0] fault_tag_q;
    logic [BYTE_ADDR_WIDTH-1:0] fault_addr_q;
    logic [1:0] fault_op_q;

    // Prefer data already offered on any ordinary port over a fresh DCR
    // fence. The board/core must quiesce its pre-ingress traffic, not rely
    // on this adapter to classify future, still invisible offers as old.
    wire prefer_data = |data_offer;
    always_comb begin
        selection_valid = 1'b0;
        selected = '0;
        for (integer unsigned n = 0; n < NUM_PORTS; ++n) begin
            integer unsigned p;
            p = int'(next_port_q) + n;
            if (p >= NUM_PORTS)
                p = p - NUM_PORTS;
            if (!selection_valid && (prefer_data ? data_offer[p] : req_offer[p])) begin
                selection_valid = 1'b1;
                selected = PORT_WIDTH'(p);
            end
        end
    end
    request_t candidate;
    assign candidate = requests[selected];
    wire [CHECK_BITS-1:0] byte_address = CHECK_BITS'(candidate.addr) << ADDR_SHIFT;
    wire [CHECK_BITS-1:0] beat_begin = {byte_address[CHECK_BITS-1:6], 6'b0};
    wire [CHECK_BITS-1:0] beat_end = beat_begin + CHECK_BITS'(64);
    wire window_ok = beat_begin >= CHECK_BITS'(WINDOW_BASE) && beat_end <= CHECK_BITS'(WINDOW_END);
    // VX_dcr_flush injects requester 1 with zero own tag. The stock mem
    // arbiter puts its selector in bit 0; other bits are not discarded.
    wire dcr_fence = candidate.attr.is_flush && !candidate.rw
                  && candidate.attr == (MEM_ATTR_WIDTH'(1) << MEM_ATTR_FLUSH_OFFS)
                  && candidate.addr == 0 && candidate.data == 0 && candidate.tag == BUS_TAG_BITS'(1)
                  && (candidate.byteen == 0 || candidate.byteen == BUS_DATA_BYTES'(1));
    wire ordinary_data = !candidate.attr.is_flush && !candidate.attr.is_noalloc && !candidate.attr.amo.amo_valid
                      && !candidate.attr.is_addr_io && !candidate.attr.is_addr_local && !candidate.attr.is_addr_om;
    wire candidate_shape = ordinary_data || dcr_fence;
    wire [1:0] candidate_op = candidate.attr.is_flush ? OP_FENCE : (candidate.rw ? OP_WRITE : OP_READ);
    wire admit = !reset && phase_q == IDLE && !poisoned_q && !guard_rsp_valid && selection_valid;
    wire ordinary_fire = |req_accept;
    wire returned_word = |return_take;

    for (genvar p = 0; p < NUM_PORTS; ++p) begin : g_port
        `STATIC_ASSERT($bits(ordinary_bus_if[p].req_data.addr) == WORD_ADDR_WIDTH
                       && $bits(ordinary_bus_if[p].req_data.data) == WORD_BITS
                       && $bits(ordinary_bus_if[p].req_data.byteen) == BUS_DATA_BYTES
                       && $bits(ordinary_bus_if[p].req_data.attr) == MEM_ATTR_WIDTH
                       && $bits(ordinary_bus_if[p].req_data.tag) == BUS_TAG_BITS
                       && $bits(ordinary_bus_if[p].rsp_data.tag) == BUS_TAG_BITS,
                       ("guarded ordinary D-memory interface shape mismatch"))

        assign requests[p] = request_t'(ordinary_bus_if[p].req_data);
        assign req_offer[p] = ordinary_bus_if[p].req_valid;
        assign data_offer[p] = req_offer[p] && !requests[p].attr.is_flush;
        assign ordinary_bus_if[p].req_ready = admit && selected == PORT_WIDTH'(p);
        assign req_accept[p] = req_offer[p] && ordinary_bus_if[p].req_ready;
        assign ordinary_bus_if[p].rsp_valid = !reset && phase_q == RETURN_WORD && owner_port_q == PORT_WIDTH'(p);
        assign ordinary_bus_if[p].rsp_data.tag = owner_tag_q;
        assign ordinary_bus_if[p].rsp_data.data = return_data_q;
        assign return_take[p] = ordinary_bus_if[p].rsp_valid && ordinary_bus_if[p].rsp_ready;

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            ordinary_bus_if[p].rsp_valid && !ordinary_bus_if[p].rsp_ready |=> ordinary_bus_if[p].rsp_valid
            && $stable(ordinary_bus_if[p].rsp_data));
        assert property (@(posedge clk) disable iff (reset)
            return_take[p] |-> owner_port_q == PORT_WIDTH'(p) && owner_op_q != OP_WRITE);
`endif
    end

    assign guard_req_valid = !reset && phase_q == OFFER;
    assign guard_req_op = owner_op_q;
    assign guard_req_beat = owner_beat_q;
    assign guard_req_tag = token_q;
    assign guard_req_data = owner_op_q == OP_WRITE ? 512'(write_data_q) << {owner_offset_q, 3'b000} : '0;
    assign guard_req_strobe = owner_op_q == OP_WRITE ? 64'(write_mask_q) << owner_offset_q : '0;
    wire guard_take = guard_req_valid && guard_req_ready;

    assign guard_rsp_ready = !reset;
    wire guard_return = guard_rsp_valid && guard_rsp_ready;
    wire matching = guard_return && phase_q == WAIT_GUARD
                 && guard_rsp_op == owner_op_q && guard_rsp_tag == owed_token_q;
    wire foreign = guard_return && !matching;
    wire response_shape_bad = matching && (((owner_op_q == OP_WRITE || guard_rsp_error) && guard_rsp_data != 0)
                                        || (guard_rsp_error && guard_rsp_corrected));
    wire unknown_phase = !(phase_q == IDLE || phase_q == OFFER || phase_q == WAIT_GUARD
                        || phase_q == RETURN_WORD || phase_q == PARK);
    wire protocol_bad = foreign || response_shape_bad || unknown_phase;
    wire request_bad = ordinary_fire && !candidate_shape;
    wire request_outside = ordinary_fire && ordinary_data && !window_ok;
    wire media_bad = matching && guard_rsp_error;
    wire fault_now = protocol_bad || request_bad || request_outside || media_bad;
    wire clean_lower = matching && !poisoned_q && !fault_now;
    assign corrected_pulse = clean_lower && guard_rsp_corrected;
    assign write_commit_pulse = clean_lower && owner_op_q == OP_WRITE;

    assign ingress_empty = !reset && !(|req_offer);
    assign owner_drained = ingress_empty && phase_q == IDLE && !poisoned_q && !guard_rsp_valid;
    assign quarantined = !reset && poisoned_q;
    assign fault_valid = !reset && report_q;
    assign fault_status = fault_status_q;
    assign fault_port = fault_port_q;
    assign fault_tag = fault_tag_q;
    assign fault_addr = fault_addr_q;
    assign fault_op = fault_op_q;

    // No error bit exists on the current stock bus. Affected reads do
    // not receive fake data. Report the first fault, park the requester
    // and require coordinated reset. A previously offered clean upper
    // response and any genuine lower debt must not be revoked.
    always_ff @(posedge clk) begin
        if (reset) begin
            poisoned_q <= 1'b0;
            report_q <= 1'b0;
            protocol_fault <= 1'b0;
            fault_status_q <= '0;
            fault_port_q <= '0;
            fault_tag_q <= '0;
            fault_addr_q <= '0;
            fault_op_q <= OP_UNOWNED;
        end else begin
            if (fault_valid && fault_ready)
                report_q <= 1'b0;
            if (protocol_bad)
                protocol_fault <= 1'b1;
            if (fault_now && !poisoned_q) begin
                poisoned_q <= 1'b1;
                report_q <= 1'b1;
                fault_status_q <= protocol_bad ? PROTOCOL
                                : request_bad ? BAD_SHAPE
                                : request_outside ? OUTSIDE : MEDIA;
                if (request_bad || request_outside) begin
                    fault_port_q <= selected;
                    fault_tag_q <= candidate.tag;
                    fault_addr_q <= BYTE_ADDR_WIDTH'(byte_address);
                    fault_op_q <= candidate_op;
                end else if (phase_q == OFFER || phase_q == WAIT_GUARD) begin
                    fault_port_q <= owner_port_q;
                    fault_tag_q <= owner_tag_q;
                    fault_addr_q <= owner_addr_q;
                    fault_op_q <= owner_op_q;
                end else begin
                    fault_port_q <= '0;
                    fault_tag_q <= '0;
                    fault_addr_q <= '0;
                    fault_op_q <= OP_UNOWNED;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            next_port_q <= '0;
            owner_port_q <= '0;
            owner_tag_q <= '0;
            owner_addr_q <= '0;
            owner_beat_q <= '0;
            owner_offset_q <= '0;
            owner_op_q <= OP_READ;
            write_data_q <= '0;
            write_mask_q <= '0;
            return_data_q <= '0;
            token_q <= '0;
            owed_token_q <= '0;
        end else begin
            case (phase_q)
                IDLE: begin
                    if (fault_now)
                        phase_q <= PARK;
                    else if (ordinary_fire) begin
                        owner_port_q <= selected;
                        owner_tag_q <= candidate.tag;
                        owner_addr_q <= BYTE_ADDR_WIDTH'(byte_address);
                        owner_beat_q <= GUARD_ADDR_WIDTH'(byte_address >> 6);
                        owner_offset_q <= byte_address[5:0];
                        owner_op_q <= candidate_op;
                        write_data_q <= candidate.rw ? candidate.data : '0;
                        write_mask_q <= candidate.rw ? candidate.byteen : '0;
                        next_port_q <= selected == PORT_WIDTH'(NUM_PORTS - 1) ? '0 : selected + PORT_WIDTH'(1);
                        if (dcr_fence) begin
                            return_data_q <= '0;
                            phase_q <= RETURN_WORD;
                        end else if (!candidate.rw || candidate.byteen != 0) begin
                            phase_q <= OFFER;
                        end
                    end
                end
                OFFER: if (guard_take) begin
                    owed_token_q <= token_q;
                    token_q <= token_q + GUARD_TAG_WIDTH'(1);
                    phase_q <= WAIT_GUARD;
                end
                WAIT_GUARD: if (matching) begin
                    if (!clean_lower)
                        phase_q <= PARK;
                    else if (owner_op_q == OP_READ) begin
                        return_data_q <= guard_rsp_data[{owner_offset_q, 3'b000} +: WORD_BITS];
                        phase_q <= RETURN_WORD;
                    end else begin
                        phase_q <= IDLE;
                    end
                end
                RETURN_WORD: if (returned_word)
                    phase_q <= (poisoned_q || fault_now) ? PARK : IDLE;
                PARK: begin end
                default: phase_q <= PARK;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) $onehot0(req_accept) && $onehot0(return_take));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_take |-> phase_q == OFFER && (owner_op_q != OP_WRITE || guard_req_strobe != 0));
    assert property (@(posedge clk) disable iff (reset)
        phase_q == WAIT_GUARD && foreign |=> phase_q == WAIT_GUARD && quarantined);
    assert property (@(posedge clk) disable iff (reset)
        matching && !clean_lower |=> phase_q == PARK && quarantined);
    assert property (@(posedge clk) disable iff (reset)
        write_commit_pulse |-> matching && owner_op_q == OP_WRITE && !guard_rsp_error && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        fault_valid && !fault_ready |=> fault_valid
        && $stable({fault_status, fault_port, fault_tag, fault_addr, fault_op}));
    assert property (@(posedge clk) disable iff (reset)
        quarantined |=> quarantined && !owner_drained && !(|req_accept));
    assert property (@(posedge clk) disable iff (reset)
        ordinary_fire && dcr_fence |-> phase_q == IDLE && !prefer_data && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(phase_q == RETURN_WORD) |-> $past((ordinary_fire && dcr_fence)
        || (clean_lower && owner_op_q == OP_READ)));
`endif
endmodule
