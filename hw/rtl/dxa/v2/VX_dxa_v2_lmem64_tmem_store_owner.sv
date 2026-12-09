// SPDX-License-Identifier: Apache-2.0
//
// One-shot consumer of a joined LMEM snapshot. The enclosing profile owns
// the allocation (plain region 1, warp 2, including row 3), the only TMEM
// writer, and a coordinated reset of all participants. A bank observation
// has no tag; it is attributable only inside this exclusive accepted ST.
// A failed operation reports its actual evidence; it cannot undo a write.
module VX_dxa_v2_lmem64_tmem_store_owner
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input  wire                 clk,
    input  wire                 reset,
    input  wire                 allocation_ready,

    input  wire                 snapshot_valid,
    output wire                 snapshot_ready,
    input  wire [63:0]          snapshot_ticket,
    input  wire [31:0]          snapshot_epoch,
    input  wire [7:0]           snapshot_tag,
    input  wire                 snapshot_success,
    input  wire [511:0]         snapshot_data,

    output wire                 st_valid,
    input  wire                 st_ready,
    output tile_store_t         st,
    input  wire                 ack_valid,
    output wire                 ack_ready,
    input  tile_store_ack_t     ack,
    input  tile_full_commit_t   full_commit,

    output wire                 result_valid,
    input  wire                 result_ready,
    output wire [63:0]          result_ticket,
    output wire [31:0]          result_epoch,
    output wire [7:0]           result_tag,
    output wire [1:0]           result_status,
    output wire                 result_ack_paid,
    output wire tmem_status_e   result_ack_status,
    output wire [7:0]           result_write_mask,
    output wire                 protocol_fault
);
    localparam logic [1:0] STORED = 2'd0, SNAPSHOT_FAILED = 2'd1,
        STORE_FAILED = 2'd2, PROTOCOL_FAILED = 2'd3;
    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_ROW_W-1:0] ROW = TMEM_ROW_W'(3);
    localparam logic [TMEM_COL_W-1:0] COLUMN = '0;
    localparam logic [TMEM_BANK_ADDR_W-1:0] WORD = tmem_bank_word_addr(ROW, COLUMN);

    if (TMEM_NUM_BANKS != 32 || TMEM_TAG_W != 8 || TMEM_BANK_WIDTH_BITS != 64
        || TMEM_BANK_WIDTH_BYTES != 8 || TMEM_BANK_ADDR_W != 10 || WORD != 10'd24)
        begin : g_incompatible_tmem
        initial $fatal(1, "LMEM64 store requires the stock 32-bank full-word TMEM geometry");
    end

    typedef enum logic [2:0] {AWAIT_SNAPSHOT, OFFER, COLLECT, REPORT, SPENT} phase_t;
    phase_t phase_q;
    logic [63:0] ticket_q;
    logic [31:0] epoch_q;
    logic [7:0] tag_q;
    logic [7:0][63:0] words_q;
    logic ack_paid_q, refuse_ack_q, fault_q;
    logic [7:0] observed_q, refuse_lane_q;
    tmem_status_e ack_status_q;
    logic [1:0] status_q;

    // Check a reduction of each *used* field. In four-state simulation an
    // unspecified bit is not hardware evidence, even when two Xs compare alike.
    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire collecting = live && phase_q == COLLECT;
    wire idle_granted = live && phase_q == AWAIT_SNAPSHOT && allocation_ready === 1'b1;
    wire have_snapshot_id = known(^{snapshot_ticket, snapshot_epoch, snapshot_tag, snapshot_success});
    wire candidate = snapshot_valid === 1'b1;
    wire malformed_head = idle_granted && (snapshot_valid !== 1'b0)
        && (!candidate || !have_snapshot_id);

    // Never reinterpret an unowned/foreign ACK head as payment just because
    // its fields later change under asserted VALID. Only an observed low
    // releases that refusal, and the operation remains permanently faulted.
    assign ack_ready = collecting && !ack_paid_q && !refuse_ack_q && ack_valid === 1'b1
        && ack.tag === tag_q && ack.warp_id === WARP && known(^ack.status);
    wire pay_ack = ack_ready && ack_valid;
    wire bad_ack = live && ack_valid !== 1'b0 && !pay_ack;
    wire paid_next = ack_paid_q || pay_ack;
    wire tmem_status_e ack_next = pay_ack ? ack.status : ack_status_q;

    wire [7:0] credit, rejected;
    for (genvar b = 0; b < 8; ++b) begin : g_bank
        localparam logic [TMEM_COL_W-1:0] COL = COLUMN + TMEM_COL_W'(b);
        if (tmem_swizzled_bank(ROW, COL, TMEM_SWIZZLE_NONE) != TMEM_BANK_ID_W'(b)
            || tmem_bank_word_addr(ROW, COL) != WORD) begin : g_bad_layout
            initial $fatal(1, "LMEM64 lane no longer maps to its physical bank at word 24");
        end
        assign credit[b] = collecting && full_commit.valid[b] === 1'b1
            && !refuse_lane_q[b] && !observed_q[b] && full_commit.addr[b] === WORD
            && full_commit.data[b] === words_q[b];
        assign rejected[b] = full_commit.valid[b] !== 1'b0 && !credit[b];
    end
    wire [7:0] mask_next = observed_q | credit;
    wire bad_observer = live && (|rejected || full_commit.valid[31:8] !== 24'd0);
    wire contradictory_ack = collecting && paid_next && ack_next != TMEM_STATUS_OK && |mask_next;

    // A producer may hold its snapshot until the actual allocation is ready.
    // Do not capture a new identity alongside stale external bus activity.
    assign snapshot_ready = idle_granted && !fault_q && !bad_ack && !bad_observer && !malformed_head;
    wire take_snapshot = candidate && snapshot_ready;
    wire bad_payload = take_snapshot && snapshot_success && !known(^snapshot_data);
    wire violation = bad_ack || bad_observer || contradictory_ack || malformed_head || bad_payload;
    assign protocol_fault = live && (fault_q || violation);

    // Words and command metadata are a single stable stock ready/valid offer;
    // a later violation does not cancel an offer the consumer can still take.
    assign st_valid = live && phase_q == OFFER;
    always_comb begin
        st = '0;
        st.tag = tag_q;
        st.region_id = REGION;
        st.warp_id = WARP;
        st.row_base = ROW;
        st.col_base = COLUMN;
        st.num_rows = 8'd1;
        st.num_cols = 10'd8;
        st.data = words_q;
        st.byte_en = '1;
        st.last = 1'b1;
    end

    assign result_valid = live && phase_q == REPORT;
    assign result_ticket = result_valid ? ticket_q : '0;
    assign result_epoch = result_valid ? epoch_q : '0;
    assign result_tag = result_valid ? tag_q : '0;
    assign result_status = result_valid ? status_q : STORED;
    assign result_ack_paid = result_valid && ack_paid_q;
    // OK with paid=0 is a neutral encoding, not a synthetic stock ACK.
    assign result_ack_status = result_ack_paid ? ack_status_q : TMEM_STATUS_OK;
    assign result_write_mask = result_valid ? observed_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= AWAIT_SNAPSHOT;
            ticket_q <= '0;
            epoch_q <= '0;
            tag_q <= '0;
            words_q <= '0;
            observed_q <= '0;
            refuse_lane_q <= '0;
            ack_paid_q <= 1'b0;
            refuse_ack_q <= 1'b0;
            ack_status_q <= TMEM_STATUS_OK;
            fault_q <= 1'b0;
            status_q <= STORED;
        end else begin
            if (violation)
                fault_q <= 1'b1;
            if (ack_valid === 1'b0)
                refuse_ack_q <= 1'b0;
            else if (bad_ack)
                refuse_ack_q <= 1'b1;
            // Includes unowned pulses and incorrectly addressed/data lanes. A
            // continuously asserted rejected lane cannot become new evidence.
            refuse_lane_q <= rejected;

            case (phase_q)
                AWAIT_SNAPSHOT: begin
                    if (take_snapshot) begin
                        ticket_q <= snapshot_ticket;
                        epoch_q <= snapshot_epoch;
                        tag_q <= snapshot_tag;
                        if (!snapshot_success || bad_payload) begin
                            status_q <= bad_payload ? PROTOCOL_FAILED : SNAPSHOT_FAILED;
                            phase_q <= REPORT;
                        end else begin
                            words_q <= snapshot_data;
                            phase_q <= OFFER;
                        end
                    end else if (violation) begin
                        phase_q <= SPENT;
                    end
                end
                OFFER: if (st_ready === 1'b1)
                    phase_q <= COLLECT;
                COLLECT: begin
                    observed_q <= mask_next;
                    if (pay_ack) begin
                        ack_paid_q <= 1'b1;
                        ack_status_q <= ack.status;
                    end
                    // Until genuine ACK retirement even an already-faulted
                    // owner stays here. Partial success evidence has no timer.
                    if (paid_next) begin
                        if (protocol_fault) begin
                            status_q <= PROTOCOL_FAILED;
                            phase_q <= REPORT;
                        end else if (ack_next != TMEM_STATUS_OK) begin
                            status_q <= STORE_FAILED;
                            phase_q <= REPORT;
                        end else if (&mask_next) begin
                            status_q <= STORED;
                            phase_q <= REPORT;
                        end
                    end
                end
                REPORT: if (result_ready === 1'b1)
                    phase_q <= SPENT;
                SPENT: begin end
                default: begin
                    fault_q <= 1'b1;
                    phase_q <= SPENT;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        st_valid && st_ready !== 1'b1 |=> st_valid && $stable(st));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_ready !== 1'b1 |=> result_valid && $stable({
            result_ticket, result_epoch, result_tag, result_status, result_ack_paid,
            result_ack_status, result_write_mask}));
    assert property (@(posedge clk) disable iff (reset)
        (pay_ack || |credit) |-> collecting);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == STORED |-> result_ack_paid
        && result_ack_status == TMEM_STATUS_OK && result_write_mask == 8'hff);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == SNAPSHOT_FAILED |-> !result_ack_paid && result_write_mask == 0);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == STORE_FAILED |-> result_ack_paid
        && result_ack_status != TMEM_STATUS_OK && result_write_mask == 0);
    assert property (@(posedge clk) disable iff (reset)
        phase_q == SPENT |=> phase_q == SPENT);
`endif
endmodule
