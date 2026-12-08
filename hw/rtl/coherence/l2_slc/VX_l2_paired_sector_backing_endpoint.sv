// SPDX-License-Identifier: Apache-2.0
//
// Optional paired-sector storage transaction endpoint, not a coherent SoC
// port. One trusted slice in a two-slice die-zero profile, one caller
// command at a time. Both 64B sectors are checked before cache admission.
// An actual owner READ on a storage miss supplies the clean installation.
// P116 keeps authority for old dirty rows and consumes dedicated write
// receipts, not the caller's READ result or a posted request handshake.
//
// Bind the same static grants to the real typed owner and backing. That
// owner must provide one later exact READ result for each accepted READ;
// an indistinguishable replay after ID/address reuse is outside scope.
// Controllers coordinate reset. No new caller can borrow older credit.
`include "VX_platform.vh"

module VX_l2_paired_sector_backing_endpoint #(
    parameter int SLICE_INDEX = 0,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_2840
) (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [1:0] cmd_op,
    input wire [7:0] cmd_id,
    input wire [47:0] cmd_addr,
    input wire [2:0] cmd_partition,
    input wire [511:0] cmd_data,
    input wire [1:0] cmd_repl_way,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [3:0] rsp_status,
    output wire [7:0] rsp_id,
    output wire [47:0] rsp_addr,
    output wire [2:0] rsp_partition,
    output wire [1:0] rsp_way,
    output wire [511:0] rsp_data,
    output wire rsp_dirty,
    output wire rsp_ecc_ce,
    output wire rsp_ecc_ue,

    output wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t p2_req_out,
    input wire p2_req_ready,
    input VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t p2_read_rsp_in,
    output wire p2_read_rsp_ready,

    input wire write_receipt_valid,
    output wire write_receipt_ready,
    input wire [7:0] write_receipt_id,
    input wire [47:0] write_receipt_addr,
    input wire [2:0] write_receipt_partition,
    input wire [63:0] write_receipt_strobe,
    input wire [2:0] write_receipt_status
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam logic [48:0] APERTURE_END = 49'h1_0000_0000;
    localparam bit PROFILE_OK = (SLICE_INDEX == 0 || SLICE_INDEX == 1)
        && L2_PA_W == 48 && L2_TXN_ID_W == 8 && L2_SECTOR_BYTES == 64
        && L2_LINE_BYTES == 128 && P2_MEM_DATA_W == 512
        && $bits(p2_backing_mem_req_t) == 638 && $bits(p2_backing_mem_rsp_t) == 571
        && WINDOW_BASE[5:0] == 6'd0 && WINDOW_END[5:0] == 6'd0
        && WINDOW_BASE < WINDOW_END && {1'b0, WINDOW_END} <= APERTURE_END
        && (WINDOW_BASE >> 12) == ((WINDOW_END - 48'd1) >> 12);

    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2;
    // 1/2 are public misses only for WRITE_HIT. 3 is the local P116 install
    // terminal internally, and public READ_FILLED only after matching it.
    localparam logic [3:0] READ_HIT = 4'd0, WRITE_LINE_MISS = 4'd1, WRITE_SECTOR_MISS = 4'd2,
        READ_FILLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,
        TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10, MEDIA_READ_ERROR = 4'd11,
        ADDRESS_REJECT = 4'd12, ENDPOINT_PROTOCOL_ERROR = 4'd13;

    typedef enum logic [3:0] {
        IDLE, OFFER_ACCESS, WAIT_ACCESS, OFFER_READ, WAIT_READ,
        OFFER_INSTALL, WAIT_INSTALL, HOLD_RSP
    } state_t;

    state_t state_q;
    logic [1:0] op_q, repl_way_q, rsp_way_q;
    logic [7:0] id_q;
    logic [47:0] addr_q;
    logic [2:0] partition_q;
    logic [511:0] payload_q;
    logic [3:0] result_q;
    logic dirty_q, ecc_ce_q, ecc_ue_q;
    logic read_owed_q, install_qualified_q;
    logic read_refused_q, leaf_refused_q;

    wire [48:0] byte_end = {1'b0, cmd_addr} + 49'd64;
    wire home = 1'(l2_hash_slice_id(cmd_addr, 1'b0));
    wire address_ok = cmd_addr[5:0] == 6'd0 && home == 1'(SLICE_INDEX)
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && byte_end <= {1'b0, WINDOW_END} && byte_end <= APERTURE_END;
    wire operation_ok = cmd_op == READ || cmd_op == WRITE_HIT;

    wire leaf_configuration_ok, leaf_parked, leaf_protocol_fault;
    wire leaf_cmd_valid = !reset && (state_q == OFFER_ACCESS || (state_q == OFFER_INSTALL && install_qualified_q));
    wire leaf_cmd_ready;
    wire [1:0] leaf_cmd_op = state_q == OFFER_INSTALL ? INSTALL_CLEAN : op_q;
    wire [7:0] leaf_cmd_id = id_q;
    wire [47:0] leaf_cmd_addr = addr_q;
    wire [2:0] leaf_cmd_partition = partition_q;
    wire [511:0] leaf_cmd_data = payload_q;
    wire [1:0] leaf_cmd_repl_way = repl_way_q;
    wire leaf_issue = leaf_cmd_valid && leaf_cmd_ready;

    wire leaf_rsp_valid, leaf_rsp_ready;
    wire [3:0] leaf_rsp_status;
    wire [7:0] leaf_rsp_id;
    wire [47:0] leaf_rsp_addr;
    wire [2:0] leaf_rsp_partition;
    wire [1:0] leaf_rsp_way;
    wire [511:0] leaf_rsp_data;
    wire leaf_rsp_dirty, leaf_rsp_ecc_ce, leaf_rsp_ecc_ue;
    wire p2_backing_mem_req_t leaf_wb_req;
    wire leaf_wb_req_ready;

    VX_l2_sector_residency u_residency (
        .clk, .reset,
        .configuration_ok(leaf_configuration_ok), `UNUSED_PIN (busy),
        .parked(leaf_parked), .protocol_fault(leaf_protocol_fault),
        .cmd_valid(leaf_cmd_valid), .cmd_ready(leaf_cmd_ready), .cmd_op(leaf_cmd_op),
        .cmd_id(leaf_cmd_id), .cmd_addr(leaf_cmd_addr), .cmd_partition(leaf_cmd_partition),
        .cmd_data(leaf_cmd_data), .cmd_repl_way(leaf_cmd_repl_way), `UNUSED_PIN (cmd_ways_live),
        .rsp_valid(leaf_rsp_valid), .rsp_ready(leaf_rsp_ready), .rsp_status(leaf_rsp_status),
        .rsp_id(leaf_rsp_id), .rsp_addr(leaf_rsp_addr), .rsp_partition(leaf_rsp_partition),
        .rsp_way(leaf_rsp_way), .rsp_data(leaf_rsp_data), .rsp_dirty(leaf_rsp_dirty),
        .rsp_ecc_ce(leaf_rsp_ecc_ce), .rsp_ecc_ue(leaf_rsp_ecc_ue),
        .wb_req_out(leaf_wb_req), .wb_req_ready(leaf_wb_req_ready),
        .write_receipt_valid, .write_receipt_ready, .write_receipt_id,
        .write_receipt_addr, .write_receipt_partition, .write_receipt_strobe, .write_receipt_status
    );

    wire leaf_miss = leaf_rsp_status == WRITE_LINE_MISS || leaf_rsp_status == WRITE_SECTOR_MISS;
    wire leaf_integrity = leaf_rsp_status == TAG_INTEGRITY || leaf_rsp_status == BANK_INTEGRITY;
    wire leaf_read_result = state_q == WAIT_ACCESS && op_q == READ
        && (leaf_rsp_status == READ_HIT || leaf_miss || leaf_integrity);
    wire leaf_write_result = state_q == WAIT_ACCESS && op_q == WRITE_HIT
        && (leaf_rsp_status == DIRTY_WRITTEN || leaf_miss || leaf_integrity);
    wire leaf_install_result = state_q == WAIT_INSTALL && install_qualified_q
        && (leaf_rsp_status == READ_FILLED || leaf_integrity || leaf_rsp_status == WB_FAILED);
    wire leaf_result_shape = (leaf_rsp_status == READ_HIT || leaf_rsp_data == '0)
        && (leaf_rsp_status == READ_HIT || leaf_rsp_dirty == (leaf_rsp_status == DIRTY_WRITTEN))
        && (!leaf_rsp_ecc_ue || leaf_rsp_status == BANK_INTEGRITY);
    wire leaf_match = !leaf_refused_q && (leaf_read_result || leaf_write_result || leaf_install_result)
        && leaf_result_shape && leaf_rsp_id == id_q && leaf_rsp_addr == addr_q
        && leaf_rsp_partition == partition_q;
    assign leaf_rsp_ready = !reset && leaf_rsp_valid && leaf_match;
    wire leaf_pay = leaf_rsp_valid && leaf_rsp_ready;
    wire leaf_refuse_now = !reset && leaf_rsp_valid && !leaf_match;

    // Keep using the captured offer until accepted. Once a clean READ has
    // paid, the active install alone may offer old victim writes; there is
    // no same-slice demand/victim competition for the one typed owner.
    wire read_offer = !reset && state_q == OFFER_READ;
    wire write_path = !reset && state_q == WAIT_INSTALL;
    assign p2_req_out = read_offer
        ? '{valid: 1'b1, is_write: 1'b0, txn_id: id_q, addr: addr_q,
            wdata: '0, wstrb: '0, mig_part_id: partition_q, poison: 1'b0}
        : (write_path ? leaf_wb_req : '0);
    assign leaf_wb_req_ready = write_path && p2_req_ready;
    wire read_issue = read_offer && p2_req_ready;

    // Request acceptance and accepted response are separate edges. Early
    // and malformed heads remain refused even if the visible input later
    // looks like a response for this slot. A correctly matched media error
    // is a terminal result, not a malformed head or an ECC-bank fault.
    wire media_read_match = state_q == WAIT_READ && read_owed_q && !read_refused_q
        && !leaf_refused_q && !leaf_protocol_fault && !write_receipt_valid
        && p2_read_rsp_in.txn_id == id_q && p2_read_rsp_in.addr == addr_q
        && p2_read_rsp_in.err == p2_read_rsp_in.poison
        && (!p2_read_rsp_in.err || p2_read_rsp_in.rdata == '0);
    assign p2_read_rsp_ready = !reset && p2_read_rsp_in.valid && media_read_match;
    wire read_pay = p2_read_rsp_in.valid && p2_read_rsp_ready;
    wire read_refuse_now = !reset && p2_read_rsp_in.valid && !media_read_match;

    assign configuration_ok = PROFILE_OK && leaf_configuration_ok;
    assign busy = !reset && state_q != IDLE;
    assign protocol_fault = !reset && (read_refused_q || leaf_refused_q || leaf_protocol_fault);
    assign parked = !reset && (read_refused_q || leaf_refused_q || leaf_parked || leaf_protocol_fault);
    assign cmd_ready = !reset && configuration_ok && state_q == IDLE && !parked
        && !p2_read_rsp_in.valid && !write_receipt_valid && !leaf_rsp_valid;
    wire cmd_pay = cmd_valid && cmd_ready;

    assign rsp_valid = !reset && state_q == HOLD_RSP;
    assign rsp_status = rsp_valid ? result_q : '0;
    assign rsp_id = rsp_valid ? id_q : '0;
    assign rsp_addr = rsp_valid ? addr_q : '0;
    assign rsp_partition = rsp_valid ? partition_q : '0;
    assign rsp_way = rsp_valid ? rsp_way_q : '0;
    assign rsp_data = rsp_valid && (result_q == READ_HIT || result_q == READ_FILLED) ? payload_q : '0;
    assign rsp_dirty = rsp_valid && dirty_q;
    assign rsp_ecc_ce = rsp_valid && ecc_ce_q;
    assign rsp_ecc_ue = rsp_valid && ecc_ue_q;
    wire public_pay = rsp_valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            op_q <= READ;
            repl_way_q <= '0;
            rsp_way_q <= '0;
            id_q <= '0;
            addr_q <= '0;
            partition_q <= '0;
            payload_q <= '0;
            result_q <= '0;
            dirty_q <= 1'b0;
            ecc_ce_q <= 1'b0;
            ecc_ue_q <= 1'b0;
            read_owed_q <= 1'b0;
            install_qualified_q <= 1'b0;
            read_refused_q <= 1'b0;
            leaf_refused_q <= 1'b0;
        end else begin
            if (read_refuse_now)
                read_refused_q <= 1'b1;
            if (leaf_refuse_now)
                leaf_refused_q <= 1'b1;

            case (state_q)
                IDLE: if (cmd_pay) begin
                    op_q <= cmd_op;
                    repl_way_q <= cmd_repl_way;
                    id_q <= cmd_id;
                    addr_q <= cmd_addr;
                    partition_q <= cmd_partition;
                    payload_q <= cmd_data;
                    rsp_way_q <= '0;
                    dirty_q <= 1'b0;
                    ecc_ce_q <= 1'b0;
                    ecc_ue_q <= 1'b0;
                    read_owed_q <= 1'b0;
                    install_qualified_q <= 1'b0;
                    if (!operation_ok) begin
                        result_q <= BAD_CMD;
                        state_q <= HOLD_RSP;
                    end else if (cmd_partition != TRUSTED_PARTITION) begin
                        result_q <= PARTITION_REJECTED;
                        state_q <= HOLD_RSP;
                    end else if (!address_ok) begin
                        result_q <= ADDRESS_REJECT;
                        state_q <= HOLD_RSP;
                    end else begin
                        state_q <= OFFER_ACCESS;
                    end
                end
                OFFER_ACCESS: if (leaf_issue)
                    state_q <= WAIT_ACCESS;
                WAIT_ACCESS: begin
                    if (leaf_refuse_now) begin
                        result_q <= ENDPOINT_PROTOCOL_ERROR;
                        state_q <= HOLD_RSP;
                    end else if (leaf_pay) begin
                        if (op_q == READ && leaf_miss) begin
                            if (read_refused_q || read_refuse_now || leaf_protocol_fault) begin
                                result_q <= ENDPOINT_PROTOCOL_ERROR;
                                state_q <= HOLD_RSP;
                            end else begin
                                state_q <= OFFER_READ;
                            end
                        end else begin
                            result_q <= leaf_rsp_status;
                            rsp_way_q <= leaf_rsp_way;
                            dirty_q <= leaf_rsp_dirty;
                            ecc_ce_q <= leaf_rsp_ecc_ce;
                            ecc_ue_q <= leaf_rsp_ecc_ue;
                            if (leaf_rsp_status == READ_HIT)
                                payload_q <= leaf_rsp_data;
                            state_q <= HOLD_RSP;
                        end
                    end
                end
                OFFER_READ: if (read_issue) begin
                    read_owed_q <= 1'b1;
                    state_q <= WAIT_READ;
                end
                WAIT_READ: if (read_pay) begin
                    read_owed_q <= 1'b0;
                    if (p2_read_rsp_in.err) begin
                        result_q <= MEDIA_READ_ERROR;
                        state_q <= HOLD_RSP;
                    end else begin
                        payload_q <= p2_read_rsp_in.rdata;
                        install_qualified_q <= 1'b1;
                        state_q <= OFFER_INSTALL;
                    end
                end
                OFFER_INSTALL: if (leaf_issue)
                    state_q <= WAIT_INSTALL;
                WAIT_INSTALL: begin
                    if (leaf_refuse_now) begin
                        result_q <= ENDPOINT_PROTOCOL_ERROR;
                        state_q <= HOLD_RSP;
                    end else if (leaf_pay) begin
                        result_q <= leaf_rsp_status;
                        rsp_way_q <= leaf_rsp_way;
                        ecc_ce_q <= leaf_rsp_ecc_ce;
                        ecc_ue_q <= leaf_rsp_ecc_ue;
                        install_qualified_q <= 1'b0;
                        state_q <= HOLD_RSP;
                    end
                end
                HOLD_RSP: if (public_pay)
                    state_q <= IDLE;
                default: begin
                    state_q <= IDLE;
                    leaf_refused_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    localparam int RSP_W = 4 + 8 + 48 + 3 + 2 + 512 + 3;
    wire [RSP_W-1:0] result_bits = {rsp_status, rsp_id, rsp_addr, rsp_partition, rsp_way,
        rsp_data, rsp_dirty, rsp_ecc_ce, rsp_ecc_ue};
    logic check_req_hold_q, check_rsp_hold_q, check_issue_q, check_refusal_q;
    logic check_success_q, check_error_q, check_install_q, check_rejected_q;
    p2_backing_mem_req_t check_req_q;
    logic [RSP_W-1:0] check_rsp_q;
    logic [511:0] check_read_payload_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            check_req_hold_q <= 1'b0;
            check_rsp_hold_q <= 1'b0;
            check_issue_q <= 1'b0;
            check_refusal_q <= 1'b0;
            check_success_q <= 1'b0;
            check_error_q <= 1'b0;
            check_install_q <= 1'b0;
            check_rejected_q <= 1'b0;
            check_req_q <= '0;
            check_rsp_q <= '0;
            check_read_payload_q <= '0;
        end else begin
            check_req_hold_q <= p2_req_out.valid && !p2_req_ready;
            check_rsp_hold_q <= rsp_valid && !rsp_ready;
            check_issue_q <= read_issue;
            check_refusal_q <= read_refused_q || read_refuse_now;
            check_success_q <= read_pay && !p2_read_rsp_in.err;
            check_error_q <= read_pay && p2_read_rsp_in.err;
            check_install_q <= leaf_pay && state_q == WAIT_INSTALL && leaf_rsp_status == READ_FILLED;
            check_rejected_q <= cmd_pay && (!operation_ok || cmd_partition != TRUSTED_PARTITION || !address_ok);
            if (p2_req_out.valid && !p2_req_ready)
                check_req_q <= p2_req_out;
            if (rsp_valid && !rsp_ready)
                check_rsp_q <= result_bits;
            if (read_pay && !p2_read_rsp_in.err)
                check_read_payload_q <= p2_read_rsp_in.rdata;

            if (check_req_hold_q)
                assert (p2_req_out.valid && p2_req_out == check_req_q);
            if (check_rsp_hold_q)
                assert (rsp_valid && result_bits == check_rsp_q);
            if (check_issue_q)
                assert (state_q == WAIT_READ && read_owed_q);
            if (check_refusal_q)
                assert (protocol_fault && parked && !p2_read_rsp_ready);
            if (check_success_q)
                assert (state_q == OFFER_INSTALL && install_qualified_q && leaf_cmd_data == check_read_payload_q);
            if (check_error_q)
                assert (rsp_valid && rsp_status == MEDIA_READ_ERROR && rsp_data == '0 && !leaf_cmd_valid);
            if (check_install_q)
                assert (rsp_valid && rsp_status == READ_FILLED);
            if (check_rejected_q)
                assert (rsp_valid && rsp_data == '0 && !p2_req_out.valid && !leaf_cmd_valid);
            if (read_pay)
                assert (state_q == WAIT_READ && read_owed_q && !read_issue && !leaf_cmd_valid && !leaf_wb_req.valid);
            if (leaf_cmd_valid && leaf_cmd_op == INSTALL_CLEAN)
                assert (state_q == OFFER_INSTALL && install_qualified_q && !read_owed_q);
            if (leaf_wb_req.valid || write_receipt_ready)
                assert (state_q == WAIT_INSTALL && install_qualified_q && !read_owed_q && !read_offer);
            if (rsp_valid) begin
                if (rsp_status != READ_HIT && rsp_status != READ_FILLED)
                    assert (rsp_data == '0);
                if (rsp_status == DIRTY_WRITTEN) begin
                    assert (rsp_dirty);
                end else if (rsp_status != READ_HIT) begin
                    assert (!rsp_dirty);
                end
            end
            assert (!(cmd_pay && (public_pay || read_pay || read_issue || leaf_issue)));
        end
    end
`endif
endmodule
