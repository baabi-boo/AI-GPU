// SPDX-License-Identifier: Apache-2.0
//
// Optional single-die P2 backing-response owner for mounted P97 RS records.
// The frozen P2 port has one fill-only response path and posts writes.
// P97 returns one record for either operation. A dedicated, serially owned
// slot per slice remembers the accepted operation; a WRITE terminal must
// never enter the old fill path. This leaf does not modify either endpoint.
//
// A single P97 slot of the same slice index must provide one registered,
// canonical terminal after the actual lower acceptance. Packed results
// carry no operation or partition. Echoed ID/address alone cannot detect
// an indistinguishable old replay after reuse. All peers coordinate reset.
module VX_hbm3e_p2_response_owner import VX_p2_coh_bridge_pkg::*; #(
    parameter integer NUM_SLICES = P2_DEFAULT_SLICES,
    parameter logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = '0,
    parameter logic [NUM_SLICES-1:0][47:0] WINDOW_BASE = '0,
    parameter logic [NUM_SLICES-1:0][47:0] WINDOW_END = '0
) (
    input wire clk,
    input wire reset,

    // The actual same-index P97 mount, geometry and containment status.
    // Wire the same configured windows and partitions into both leaves.
    input wire media_open,
    input wire backing_windows_ok,
    input wire [NUM_SLICES-1:0] backing_slice_parked,
    output wire configuration_ok,

    input p2_backing_mem_req_t [NUM_SLICES-1:0] p2_req_in,
    output wire [NUM_SLICES-1:0] p2_req_ready,
    output wire p2_backing_mem_rsp_t [NUM_SLICES-1:0] p2_read_rsp_out,
    input wire [NUM_SLICES-1:0] p2_read_rsp_ready,

    output wire p2_backing_mem_req_t [NUM_SLICES-1:0] mem_req_out,
    input wire [NUM_SLICES-1:0] mem_req_ready,
    input p2_backing_mem_rsp_t [NUM_SLICES-1:0] mem_rsp_in,
    output wire [NUM_SLICES-1:0] mem_rsp_ready,

    // The enclosing owner must consume/fail-stop on this separately
    // monitored result. The source's posted accept is not persistence.
    output wire [NUM_SLICES-1:0] write_receipt_valid,
    input wire [NUM_SLICES-1:0] write_receipt_ready,
    output wire [NUM_SLICES-1:0][7:0] write_receipt_id,
    output wire [NUM_SLICES-1:0][47:0] write_receipt_addr,
    output wire [NUM_SLICES-1:0][2:0] write_receipt_partition,
    output wire [NUM_SLICES-1:0][63:0] write_receipt_strobe,
    output wire [NUM_SLICES-1:0][2:0] write_receipt_status,

    output wire [NUM_SLICES-1:0] slice_busy,
    output wire [NUM_SLICES-1:0] slice_backing_owed,
    output wire [NUM_SLICES-1:0] slice_parked,
    output wire [NUM_SLICES-1:0] slice_protocol_fault
);
    localparam integer SLICE_BITS = (NUM_SLICES > 1) ? $clog2(NUM_SLICES) : 1;
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam bit GEOMETRY_OK = (NUM_SLICES == 2 || NUM_SLICES == 4 || NUM_SLICES == 8)
        && VX_l2_moesi_pkg::L2_TXN_ID_W == 8 && VX_l2_moesi_pkg::L2_PA_W == 48
        && VX_l2_moesi_pkg::L2_SECTOR_BYTES == 64 && VX_l2_moesi_pkg::L2_LINE_BYTES == 128
        && P2_MEM_DATA_W == 512 && $bits(p2_backing_mem_req_t) == 638
        && $bits(p2_backing_mem_rsp_t) == 571;

    // Disjoint, beat-aligned windows each fit wholly in one page.
    // Compare the last included byte, not the possibly next-page end.
    // This deliberately does not
    // implement a system-wide interleaved HBM aperture. Inside each
    // window admit only the home of the unchanged single-die P2 hash.
    function automatic bit validate_windows();
        bit ok;
        ok = GEOMETRY_OK;
        for (int i = 0; i < NUM_SLICES; ++i) begin
            if (WINDOW_BASE[i][5:0] != 0 || WINDOW_END[i][5:0] != 0
                || WINDOW_BASE[i] >= WINDOW_END[i] || {1'b0, WINDOW_END[i]} > PHYSICAL_END
                || (WINDOW_BASE[i] >> 12) != ((WINDOW_END[i] - 48'd1) >> 12))
                ok = 1'b0;
            for (int j = i + 1; j < NUM_SLICES; ++j) begin
                if (WINDOW_BASE[i] < WINDOW_END[j] && WINDOW_BASE[j] < WINDOW_END[i])
                    ok = 1'b0;
            end
        end
        return ok;
    endfunction
    localparam bit WINDOWS_OK = validate_windows();
    assign configuration_ok = WINDOWS_OK;

    localparam logic [2:0] WRITE_COMMITTED = 3'd0, WRITE_NOOP = 3'd1;
    localparam logic [2:0] WRITE_BACKING_ERROR = 3'd2, WRITE_LOCAL_REJECT = 3'd3;
    typedef enum logic [2:0] {
        IDLE, OFFER_BACKING, WAIT_BACKING, HOLD_READ, HOLD_WRITE
    } lane_state_t;

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice
        localparam logic [SLICE_BITS-1:0] SLICE_INDEX = SLICE_BITS'(s);
        lane_state_t state_q;
        p2_backing_mem_req_t owner_q;
        logic [511:0] read_data_q;
        logic read_error_q, park_q, refused_head_q;
        logic [2:0] write_status_q;

        wire [48:0] exclusive_end = {1'b0, p2_req_in[s].addr} + 49'd64;
        wire [SLICE_BITS-1:0] home_slice =
            SLICE_BITS'(VX_l2_moesi_pkg::l2_hash_slice_id(p2_req_in[s].addr, 1'b0));
        wire lawful_record = !p2_req_in[s].poison
            && p2_req_in[s].mig_part_id == TRUSTED_PARTITIONS[s]
            && home_slice == SLICE_INDEX && p2_req_in[s].addr[6:0] == 0
            && $signed({1'b0, p2_req_in[s].addr}) >= $signed({1'b0, WINDOW_BASE[s]})
            && exclusive_end <= {1'b0, WINDOW_END[s]} && exclusive_end <= PHYSICAL_END
            && (p2_req_in[s].is_write || (p2_req_in[s].wstrb == '0 && p2_req_in[s].wdata == '0));

        assign slice_busy[s] = !reset && state_q != IDLE;
        assign slice_backing_owed[s] = !reset && state_q == WAIT_BACKING;
        assign slice_parked[s] = !reset && (park_q || backing_slice_parked[s]);
        assign slice_protocol_fault[s] = !reset && refused_head_q;
        // Own the exact ingress handshake, not a previously stalled
        // arbitration offer. No stability claim on that external mux.
        assign p2_req_ready[s] = !reset && WINDOWS_OK && media_open && backing_windows_ok
            && !slice_parked[s] && state_q == IDLE && !mem_rsp_in[s].valid;
        wire capture = p2_req_in[s].valid && p2_req_ready[s];

        // Once captured, neither changes at the source nor a later drop
        // in downstream readiness can replace this held record.
        assign mem_req_out[s] = (!reset && state_q == OFFER_BACKING) ? owner_q : '0;
        wire issue = mem_req_out[s].valid && mem_req_ready[s];

        // Match only after a real earlier issue. P97 reports err/poison
        // together, and data is zero for every WRITE or errored READ.
        // A clean READ payload can be zero; the debt, not data, determines
        // its operation. Disallow a previously refused head permanently in
        // this slice; an exact but early echo cannot later become payment.
        wire match = slice_backing_owed[s] && !refused_head_q
            && mem_rsp_in[s].txn_id == owner_q.txn_id && mem_rsp_in[s].addr == owner_q.addr
            && (mem_rsp_in[s].err == mem_rsp_in[s].poison)
            && (!(owner_q.is_write || mem_rsp_in[s].err) || mem_rsp_in[s].rdata == '0);
        wire refuse = !reset && mem_rsp_in[s].valid && !match;
        assign mem_rsp_ready[s] = mem_rsp_in[s].valid && match;
        wire pay = mem_rsp_in[s].valid && mem_rsp_ready[s];

        assign p2_read_rsp_out[s] = (!reset && state_q == HOLD_READ)
            ? '{valid: 1'b1, txn_id: owner_q.txn_id, addr: owner_q.addr,
                rdata: read_data_q, err: read_error_q, poison: read_error_q}
            : '0;
        assign write_receipt_valid[s] = !reset && state_q == HOLD_WRITE;
        assign write_receipt_id[s] = write_receipt_valid[s] ? owner_q.txn_id : '0;
        assign write_receipt_addr[s] = write_receipt_valid[s] ? owner_q.addr : '0;
        assign write_receipt_partition[s] = write_receipt_valid[s] ? owner_q.mig_part_id : '0;
        assign write_receipt_strobe[s] = write_receipt_valid[s] ? owner_q.wstrb : '0;
        assign write_receipt_status[s] = write_receipt_valid[s] ? write_status_q : '0;

        always_ff @(posedge clk) begin
            if (reset) begin
                state_q <= IDLE;
                owner_q <= '0;
                read_data_q <= '0;
                read_error_q <= 1'b0;
                write_status_q <= WRITE_COMMITTED;
                park_q <= 1'b0;
                refused_head_q <= 1'b0;
            end else begin
                if (refuse) begin
                    refused_head_q <= 1'b1;
                    park_q <= 1'b1;
                end
                case (state_q)
                    IDLE: if (capture) begin
                        owner_q <= p2_req_in[s];
                        if (lawful_record) begin
                            state_q <= OFFER_BACKING;
                        end else if (p2_req_in[s].is_write) begin
                            write_status_q <= WRITE_LOCAL_REJECT;
                            park_q <= 1'b1;
                            state_q <= HOLD_WRITE;
                        end else begin
                            read_data_q <= '0;
                            read_error_q <= 1'b1;
                            state_q <= HOLD_READ;
                        end
                    end
                    OFFER_BACKING: if (issue)
                        state_q <= WAIT_BACKING;
                    WAIT_BACKING: if (pay) begin
                        if (owner_q.is_write) begin
                            if (mem_rsp_in[s].err) begin
                                write_status_q <= WRITE_BACKING_ERROR;
                                park_q <= 1'b1;
                            end else begin
                                write_status_q <= owner_q.wstrb == '0 ? WRITE_NOOP : WRITE_COMMITTED;
                            end
                            state_q <= HOLD_WRITE;
                        end else begin
                            read_data_q <= mem_rsp_in[s].err ? '0 : mem_rsp_in[s].rdata;
                            read_error_q <= mem_rsp_in[s].err;
                            state_q <= HOLD_READ;
                        end
                    end
                    HOLD_READ: if (p2_read_rsp_ready[s])
                        state_q <= IDLE;
                    HOLD_WRITE: if (write_receipt_ready[s])
                        state_q <= IDLE;
                    default: begin
                        // There is no local recovery when ownership is lost.
                        state_q <= IDLE;
                        park_q <= 1'b1;
                        refused_head_q <= 1'b1;
                    end
                endcase
            end
        end

`ifdef ASSERTIONS
        // Sample the accepted record and the affected triggers per lane.
        // An implicit sequence trigger on a generated local net can be
        // merged with a peer's trigger by some simulation frontends.
        logic check_capture_q, check_legal_capture_q, check_refuse_q;
        p2_backing_mem_req_t check_accepted_req_q;
        always_ff @(posedge clk) begin
            if (reset) begin
                check_capture_q <= 1'b0;
                check_legal_capture_q <= 1'b0;
                check_refuse_q <= 1'b0;
                check_accepted_req_q <= '0;
            end else begin
                check_capture_q <= capture;
                check_legal_capture_q <= capture && lawful_record;
                check_refuse_q <= refuse;
                if (capture)
                    check_accepted_req_q <= p2_req_in[s];
            end
        end

        assert property (@(posedge clk) disable iff (reset)
            check_capture_q |-> owner_q == check_accepted_req_q);
        assert property (@(posedge clk) disable iff (reset)
            check_legal_capture_q |-> mem_req_out[s] == check_accepted_req_q);
        assert property (@(posedge clk) disable iff (reset)
            capture && !lawful_record && !p2_req_in[s].is_write |=>
                p2_read_rsp_out[s].valid && p2_read_rsp_out[s].err && p2_read_rsp_out[s].poison
                && p2_read_rsp_out[s].rdata == '0 && !mem_req_out[s].valid);
        assert property (@(posedge clk) disable iff (reset)
            capture && !lawful_record && p2_req_in[s].is_write |=>
                write_receipt_valid[s] && write_receipt_status[s] == WRITE_LOCAL_REJECT
                && !mem_req_out[s].valid && slice_parked[s]);

        assert property (@(posedge clk) disable iff (reset)
            mem_req_out[s].valid && !mem_req_ready[s] |=>
                mem_req_out[s].valid && $stable(mem_req_out[s]));
        assert property (@(posedge clk) disable iff (reset)
            pay |-> slice_backing_owed[s] && !issue && !refused_head_q);
        assert property (@(posedge clk) disable iff (reset)
            slice_backing_owed[s] && !pay |=> slice_backing_owed[s]);
        assert property (@(posedge clk) disable iff (reset)
            check_refuse_q |-> slice_protocol_fault[s] && slice_parked[s] && !mem_rsp_ready[s]);
        assert property (@(posedge clk) disable iff (reset)
            slice_parked[s] || slice_busy[s] |-> !p2_req_ready[s]);

        assert property (@(posedge clk) disable iff (reset)
            p2_read_rsp_out[s].valid |-> !owner_q.is_write && !write_receipt_valid[s]);
        assert property (@(posedge clk) disable iff (reset)
            write_receipt_valid[s] |-> owner_q.is_write && !p2_read_rsp_out[s].valid);
        assert property (@(posedge clk) disable iff (reset)
            pay && owner_q.is_write && mem_rsp_in[s].err |=>
                write_receipt_valid[s] && write_receipt_status[s] == WRITE_BACKING_ERROR
                && !slice_protocol_fault[s] && slice_parked[s]);
        assert property (@(posedge clk) disable iff (reset)
            p2_read_rsp_out[s].valid && !p2_read_rsp_ready[s] |=>
                p2_read_rsp_out[s].valid && $stable(p2_read_rsp_out[s]));
        assert property (@(posedge clk) disable iff (reset)
            write_receipt_valid[s] && !write_receipt_ready[s] |=> write_receipt_valid[s]
            && $stable({write_receipt_id[s], write_receipt_addr[s], write_receipt_partition[s],
                        write_receipt_strobe[s], write_receipt_status[s]}));
`endif
    end
endmodule
