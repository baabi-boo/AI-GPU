// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Private RV64 mailbox for one serialized, independently owned CTA. An
// explicit binder must join bind to the real core KMU admission and route
// only the selected core's uncached port here. The binder also supplies the
// actual prior owner/transport drain; a temporarily idle bus is not a lease.
// This leaf publishes no addresses, launches no DMA, and never uses txbar.
//
// The program's matching posted ACK is accepted after it has been returned
// both identified result words. It is not an architectural commit callback
// or authentication of arbitrary firmware. No response alone releases the
// core. Use a fresh nonzero sequence and coordinate reset and flush across the
// binding. Reusing a sequence, or sharing/misrouting the port, is outside this
// protocol. Existing MMIO regions, DCRs and instruction encoding are unchanged.
module VX_dxa_v2_rv64_cta_mailbox import VX_gpu_pkg::*; #(
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    // No address is reserved by default; the private binder selects one.
    parameter logic [BYTE_ADDR_WIDTH-1:0] MMIO_BASE = '0
) (
    input  wire            clk,
    input  wire            reset,

    input  wire            bind_valid,
    output wire            bind_ready,
    input  wire [31:0]     bind_seq,

    output wire            claim_valid,
    input  wire            claim_ready,
    output wire [31:0]     claim_seq,

    input  wire            result_valid,
    output wire            result_ready,
    input  wire [31:0]     result_seq,
    input  wire [7:0]      result_status,
    input  wire [31:0]     result_bytes,

    output wire            ack_valid,
    input  wire            ack_ready,
    output wire [31:0]     ack_seq,
    output wire [7:0]      ack_status,
    output wire [31:0]     ack_bytes,

    input  wire            owner_drained,
    output wire            lease_active,
    output wire [31:0]     lease_seq,
    output logic           protocol_fault,
    VX_mem_bus_if.slave    lsu_bus_if
);
    localparam integer BUS_BYTE_SHIFT = $clog2(BUS_DATA_BYTES);
    // Keep an unbound default inert even when simulation checks are absent.
    localparam bit PORT_CONFIGURED = `VX_CFG_XLEN == 64
                                  && BYTE_ADDR_WIDTH >= 16 && BYTE_ADDR_WIDTH <= 64
                                  && (BUS_DATA_BYTES == 8 || BUS_DATA_BYTES == 16 || BUS_DATA_BYTES == 32)
                                  && BUS_TAG_BITS > UUID_WIDTH && MMIO_BASE != 0 && MMIO_BASE[7:0] == 0;
    localparam [7:0] CLAIM_ADDR  = 8'h00, RESULT_ADDR = 8'h20,
                     STATUS_ADDR = 8'h40, ACK_ADDR    = 8'h60,
                     VERSION_ADDR = 8'h80;
    localparam [63:0] ABI_VERSION = 64'd1;
    localparam [7:0] NOT_POSTED = 8'hff;

    // Every register is a full low eight-byte access at its 32-byte cell.
    // Devices write posted SDs; neither invalid writes nor valid ones get an
    // LSU response. A malformed LD returns tagged neutral data, never read
    // credit, because the stock request/response bus has no error pin.
    typedef enum logic [2:0] {
        S_IDLE, S_WAIT_CLAIM, S_CLAIM, S_WAIT_RESULT,
        S_POSTED, S_ACK, S_DRAIN, S_QUARANTINE
    } state_t;
    state_t state_q;

    logic [31:0] owner_seq_q;
    logic [7:0] status_q;
    logic [31:0] bytes_q;
    logic result_seq_seen_q, result_status_seen_q;

    typedef enum logic [1:0] { RD_NEUTRAL, RD_RESULT_SEQ, RD_RESULT_STATUS } read_kind_t;
    read_kind_t read_kind, read_kind_q;
    logic read_pending_q;
    logic [BUS_TAG_BITS-1:0] read_tag_q;
    logic [63:0] read_data, read_data_q;

    assign bind_ready = !reset && PORT_CONFIGURED && state_q == S_IDLE && !read_pending_q && bind_seq != 0;
    wire bind_fire = bind_valid && bind_ready;
    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_seq = lease_active ? owner_seq_q : '0;

    assign claim_valid = !reset && state_q == S_CLAIM;
    assign claim_seq = claim_valid ? owner_seq_q : '0;
    wire claim_fire = claim_valid && claim_ready;

    // A source may already be offering its real result at claim acceptance;
    // the regular ready/valid hold carries it into the registered wait state.
    // An accepted foreign or reserved-status result does not pay this owner.
    assign result_ready = !reset && state_q == S_WAIT_RESULT;
    wire result_fire = result_valid && result_ready;
    wire result_matches = result_seq == owner_seq_q && result_status != NOT_POSTED;

    assign ack_valid = !reset && state_q == S_ACK;
    assign ack_seq = ack_valid ? owner_seq_q : '0;
    assign ack_status = ack_valid ? status_q : '0;
    assign ack_bytes = ack_valid ? bytes_q : '0;
    wire ack_fire = ack_valid && ack_ready;

    wire [BYTE_ADDR_WIDTH-1:0] req_addr = BYTE_ADDR_WIDTH'(lsu_bus_if.req_data.addr) << BUS_BYTE_SHIFT;
    mem_bus_attr_t req_attr;
    assign req_attr = mem_bus_attr_t'(lsu_bus_if.req_data.attr);
    // With amo_valid clear, the unused AMO payload is not an authority.
    `UNUSED_VAR ({req_attr.amo.hart_id, req_attr.amo.amo_unsigned, req_attr.amo.amo_op})
`ifdef VX_CFG_EXT_ZACAS_ENABLE
    `UNUSED_VAR (req_attr.amo.amo_cmp)
`endif
    wire private_access = req_addr[BYTE_ADDR_WIDTH-1:8] == MMIO_BASE[BYTE_ADDR_WIDTH-1:8]
                       && req_attr.is_addr_io && !req_attr.is_addr_local && !req_attr.is_addr_om
                       && !req_attr.is_flush && !req_attr.is_noalloc && !req_attr.amo.amo_valid;
    wire claim_cell = req_addr[7:0] == CLAIM_ADDR;
    wire result_cell = req_addr[7:0] == RESULT_ADDR;
    wire status_cell = req_addr[7:0] == STATUS_ADDR;
    wire ack_cell = req_addr[7:0] == ACK_ADDR;
    wire version_cell = req_addr[7:0] == VERSION_ADDR;

    // One tagged read debt. Even a different addressed request waits
    // behind the held response; ACK therefore cannot race its final read.
    assign lsu_bus_if.req_ready = !reset && PORT_CONFIGURED && !read_pending_q;
    assign lsu_bus_if.rsp_valid = !reset && read_pending_q;
    assign lsu_bus_if.rsp_data.tag = read_tag_q;
    assign lsu_bus_if.rsp_data.data = (8*BUS_DATA_BYTES)'(read_data_q);
    wire bus_fire = lsu_bus_if.req_valid && lsu_bus_if.req_ready;
    wire read_fire = bus_fire && !lsu_bus_if.req_data.rw;
    wire write_fire = bus_fire && lsu_bus_if.req_data.rw;
    wire read_return = lsu_bus_if.rsp_valid && lsu_bus_if.rsp_ready;
    wire full_word_mask = lsu_bus_if.req_data.byteen == BUS_DATA_BYTES'(8'hff);
    wire read_valid_cell = private_access && full_word_mask && (version_cell || result_cell || status_cell);
    `UNUSED_VAR (lsu_bus_if.req_data.data >> 64)
    wire write_matches = private_access && full_word_mask
                      && lsu_bus_if.req_data.data[63:32] == '0
                      && lsu_bus_if.req_data.data[31:0] == owner_seq_q;
    wire cpu_claim = write_fire && claim_cell && write_matches && state_q == S_WAIT_CLAIM;
    wire cpu_ack = write_fire && ack_cell && write_matches && state_q == S_POSTED
                && result_seq_seen_q && result_status_seen_q;

    // owner_drained is a trusted held level for the captured lease only.
    // Make the host's ACK acceptance necessary, then take a separate
    // release edge without any old read or newly admitted request.
    wire release_fire = !reset && state_q == S_DRAIN && owner_drained && !read_pending_q && !bus_fire;

    always_comb begin
        read_data = '0;
        read_kind = RD_NEUTRAL;
        if (read_valid_cell) begin
            if (version_cell) begin
                read_data = ABI_VERSION;
            end else if (result_cell) begin
                if (state_q == S_POSTED) begin
                    read_data = {32'b0, owner_seq_q};
                    read_kind = RD_RESULT_SEQ;
                end
            end else if (state_q == S_POSTED) begin
                read_data = {24'b0, status_q, bytes_q};
                read_kind = RD_RESULT_STATUS;
            end else begin
                read_data = {24'b0, NOT_POSTED, 32'b0};
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            read_pending_q <= 1'b0;
            read_tag_q <= '0;
            read_data_q <= '0;
            read_kind_q <= RD_NEUTRAL;
        end else begin
            if (read_return)
                read_pending_q <= 1'b0;
            if (read_fire) begin
                read_pending_q <= 1'b1;
                read_tag_q <= lsu_bus_if.req_data.tag;
                read_data_q <= read_data;
                read_kind_q <= read_kind;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            owner_seq_q <= '0;
            status_q <= '0;
            bytes_q <= '0;
            result_seq_seen_q <= 1'b0;
            result_status_seen_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if ((bind_valid && bind_seq == 0)
                || (read_fire && !read_valid_cell)
                || (write_fire && !cpu_claim && !cpu_ack)
                || (result_fire && !result_matches))
                protocol_fault <= 1'b1;
            case (state_q)
                S_IDLE: if (bind_fire) begin
                    owner_seq_q <= bind_seq;
                    status_q <= '0;
                    bytes_q <= '0;
                    result_seq_seen_q <= 1'b0;
                    result_status_seen_q <= 1'b0;
                    state_q <= S_WAIT_CLAIM;
                end
                S_WAIT_CLAIM: if (cpu_claim)
                    state_q <= S_CLAIM;
                S_CLAIM: if (claim_fire)
                    state_q <= S_WAIT_RESULT;
                S_WAIT_RESULT: if (result_fire && result_matches) begin
                    status_q <= result_status;
                    bytes_q <= result_bytes;
                    state_q <= S_POSTED;
                end
                S_POSTED: begin
                    if (read_return && read_kind_q == RD_RESULT_SEQ)
                        result_seq_seen_q <= 1'b1;
                    if (read_return && read_kind_q == RD_RESULT_STATUS)
                        result_status_seen_q <= 1'b1;
                    if (cpu_ack)
                        state_q <= S_ACK;
                end
                S_ACK: if (ack_fire)
                    state_q <= S_DRAIN;
                S_DRAIN: if (release_fire)
                    state_q <= S_IDLE;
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
        if (!PORT_CONFIGURED || $bits(lsu_bus_if.req_data.addr) != BYTE_ADDR_WIDTH - BUS_BYTE_SHIFT
            || $bits(lsu_bus_if.req_data.data) != 8 * BUS_DATA_BYTES
            || $bits(lsu_bus_if.req_data.byteen) != BUS_DATA_BYTES
            || $bits(lsu_bus_if.req_data.attr) != MEM_ATTR_WIDTH
            || $bits(lsu_bus_if.req_data.tag) != BUS_TAG_BITS
            || $bits(lsu_bus_if.rsp_data.tag) != BUS_TAG_BITS)
            $fatal(1, "VX_dxa_v2_rv64_cta_mailbox: unsupported private LSU geometry");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bind_fire |=> lease_active && lease_seq == $past(bind_seq));
    assert property (@(posedge clk) disable iff (reset)
        claim_valid && !claim_ready |=> claim_valid && $stable(claim_seq));
    assert property (@(posedge clk) disable iff (reset)
        $rose(claim_valid) |-> $past(cpu_claim));
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == S_POSTED) |-> $past(result_fire && result_matches));
    assert property (@(posedge clk) disable iff (reset)
        result_fire && !result_matches |=> state_q == S_WAIT_RESULT);
    assert property (@(posedge clk) disable iff (reset)
        lsu_bus_if.rsp_valid && !lsu_bus_if.rsp_ready |=> lsu_bus_if.rsp_valid
        && $stable(lsu_bus_if.rsp_data));
    assert property (@(posedge clk) disable iff (reset)
        read_fire |=> lsu_bus_if.rsp_valid && lsu_bus_if.rsp_data.tag == $past(lsu_bus_if.req_data.tag));
    assert property (@(posedge clk) disable iff (reset)
        read_fire && !full_word_mask |=> lsu_bus_if.rsp_valid && lsu_bus_if.rsp_data.data == '0
        && read_kind_q == RD_NEUTRAL && protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_POSTED && read_return && read_kind_q == RD_NEUTRAL
        |=> $stable({result_seq_seen_q, result_status_seen_q}));
    assert property (@(posedge clk) disable iff (reset)
        write_fire |=> !lsu_bus_if.rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_POSTED && write_fire && ack_cell && !cpu_ack |=> state_q == S_POSTED
        && $stable({status_q, bytes_q}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(ack_valid) |-> $past(cpu_ack && result_seq_seen_q && result_status_seen_q));
    assert property (@(posedge clk) disable iff (reset)
        ack_valid && !ack_ready |=> ack_valid && $stable({ack_seq, ack_status, ack_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        ack_fire |=> lease_active && !bind_ready);
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !release_fire |=> lease_active);
    assert property (@(posedge clk) disable iff (reset)
        release_fire |-> !bind_ready && !lsu_bus_if.rsp_valid);
`endif
endmodule
