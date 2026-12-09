// SPDX-License-Identifier: Apache-2.0

// Optional cold provisioning of two immutable LE128 descriptor records.
// The sole writer is a dedicated P31 client. Its write-only grant is never
// used by another producer and this owner cannot issue again once mounted.
// The independent read-only P31/AXI mount is admitted after four true
// full-line WRITE receipts and the separately accepted activation report.
module VX_dxa_v2_b2_descriptor_media_seed_owner #(
    parameter int ADDR_BITS = 26,
    parameter logic [63:0] META_BASE = 64'h8000,
    parameter logic [7:0] WR_CFG_TAG = 8'had,
    parameter logic [7:0] RD_CFG_TAG = 8'hae,
    parameter logic [7:0] WR_TAG_BASE = 8'hb0
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire read_window_open,

    input  wire boot_valid,
    output wire boot_ready,
    input  wire [31:0] boot_epoch,
    input  wire seed_valid,
    output wire seed_ready,
    input  wire [31:0] seed_epoch,
    input  wire [2:0] seed_index,
    input  wire [511:0] seed_data,

    output wire boot_rsp_valid,
    input  wire boot_rsp_ready,
    output wire [31:0] boot_rsp_epoch,
    output wire [3:0] boot_rsp_status,
    output wire [3:0] boot_rsp_paid_mask,
    output wire boot_rsp_write_cfg_paid,
    output wire boot_rsp_read_cfg_paid,
    output wire activate_fire,
    output wire activated,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    output wire wr_cfg_valid,
    input  wire wr_cfg_ready,
    output wire wr_cfg_enable,
    output wire wr_cfg_allow_read,
    output wire wr_cfg_allow_write,
    output wire [31:0] wr_cfg_window_base,
    output wire [31:0] wr_cfg_window_end,
    output wire [7:0] wr_cfg_tag,
    input  wire wr_cfg_rsp_valid,
    output wire wr_cfg_rsp_ready,
    input  wire [7:0] wr_cfg_rsp_tag,
    input  wire [1:0] wr_cfg_rsp_status,

    output wire rd_cfg_valid,
    input  wire rd_cfg_ready,
    output wire rd_cfg_enable,
    output wire rd_cfg_allow_read,
    output wire rd_cfg_allow_write,
    output wire [31:0] rd_cfg_window_base,
    output wire [31:0] rd_cfg_window_end,
    output wire [7:0] rd_cfg_tag,
    input  wire rd_cfg_rsp_valid,
    output wire rd_cfg_rsp_ready,
    input  wire [7:0] rd_cfg_rsp_tag,
    input  wire [1:0] rd_cfg_rsp_status,

    output wire wr_req_valid,
    input  wire wr_req_ready,
    output wire [1:0] wr_req_op,
    output wire [24:0] wr_req_beat,
    output wire [7:0] wr_req_tag,
    output wire [511:0] wr_req_data,
    output wire [63:0] wr_req_strobe,
    input  wire wr_rsp_valid,
    output wire wr_rsp_ready,
    input  wire [1:0] wr_rsp_op,
    input  wire [7:0] wr_rsp_tag,
    input  wire [511:0] wr_rsp_data,
    input  wire wr_rsp_corrected,
    input  wire wr_rsp_error,
    input  wire [2:0] wr_rsp_status
);
    // Preserve the carry through full byte arithmetic. The banked backing
    // can expose 26 address bits, but both frozen windows and P164 are
    // bounded to 25-bit beats. The composer zero-extends, not truncates,
    // the actual write/read guard requests into a 26-bit banked domain.
    localparam logic [64:0] LIMIT = {1'b0, META_BASE} + 65'd256;
    localparam logic [64:0] BACKING_END = 65'd1 << (ADDR_BITS + 6);
    localparam bit GEOMETRY_OK = (ADDR_BITS == 25 || ADDR_BITS == 26)
        && (META_BASE[6:0] === 7'd0)
        && ((LIMIT <= BACKING_END && LIMIT <= 65'h8000_0000) === 1'b1);
    localparam logic TAG_PARITY = ^{WR_CFG_TAG, RD_CFG_TAG, WR_TAG_BASE};
    localparam bit TAGS_OK = ((TAG_PARITY === 1'b0) || (TAG_PARITY === 1'b1))
        && (WR_TAG_BASE[1:0] === 2'b00) && (WR_CFG_TAG != RD_CFG_TAG);
    localparam bit CONFIG_OK = GEOMETRY_OK && TAGS_OK;
    localparam logic [24:0] FIRST_BEAT = 25'(META_BASE >> 6);
    if (!CONFIG_OK) begin : g_bad_config
        initial $fatal(1, "VX_dxa_v2_b2_descriptor_media_seed_owner: invalid aperture or tags");
    end

    localparam logic [1:0] WRITE = 2'd1;
    localparam logic [1:0] INSTALLED = 2'd0, BAD_WINDOW = 2'd2, BAD_PERMISSIONS = 2'd3;
    localparam logic [2:0] WINDOW_OK = 3'd0, WINDOW_MEDIA = 3'd5, WINDOW_PROTOCOL = 3'd6;
    localparam logic [3:0] OK = 4'd0, BAD_SEED = 4'd1, WRITE_CFG_DENIED = 4'd2, WRITE_MEDIA = 4'd3,
        WRITE_DENIED = 4'd4, READ_CFG_DENIED = 4'd5, PROTOCOL = 4'd6, TRANSPORT = 4'd7;

    typedef enum logic [3:0] {
        COLD, WR_CFG_OFFER, WR_CFG_WAIT, FEED, WRITE_OFFER, WRITE_WAIT,
        RD_CFG_OFFER, RD_CFG_WAIT, CHECK_OPEN, REPORT, ACTIVE, PARK
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [2:0] index_q;
    logic [511:0] seed_q;
    logic [3:0] mask_q, status_q;
    logic wr_installed_q, rd_installed_q;
    logic bad_wr_cfg_q, bad_rd_cfg_q, bad_write_q, protocol_q, transport_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    function automatic bit cfg_status_ok(input logic [1:0] s);
        // Both cfg requests install a grant; REVOKED is not their receipt.
        return (s === INSTALLED) || (s === BAD_WINDOW) || (s === BAD_PERMISSIONS);
    endfunction

    wire live = CONFIG_OK && (reset === 1'b0);
    wire [7:0] current_write_tag = WR_TAG_BASE | 8'(index_q[1:0]);

    // Offers are functions of owned state, never of lower READY or a
    // newly arriving fault. No subchannel can pay on an offer edge.
    assign wr_cfg_valid = live && (state_q == WR_CFG_OFFER);
    assign wr_cfg_enable = 1'b1;
    assign wr_cfg_allow_read = 1'b0;
    assign wr_cfg_allow_write = 1'b1;
    assign wr_cfg_window_base = CONFIG_OK ? META_BASE[31:0] : '0;
    assign wr_cfg_window_end = CONFIG_OK ? LIMIT[31:0] : '0;
    assign wr_cfg_tag = WR_CFG_TAG;
    wire wr_cfg_take = wr_cfg_valid && (wr_cfg_ready === 1'b1);

    assign rd_cfg_valid = live && (state_q == RD_CFG_OFFER);
    assign rd_cfg_enable = 1'b1;
    assign rd_cfg_allow_read = 1'b1;
    assign rd_cfg_allow_write = 1'b0;
    assign rd_cfg_window_base = wr_cfg_window_base;
    assign rd_cfg_window_end = wr_cfg_window_end;
    assign rd_cfg_tag = RD_CFG_TAG;
    wire rd_cfg_take = rd_cfg_valid && (rd_cfg_ready === 1'b1);

    assign wr_req_valid = live && (state_q == WRITE_OFFER);
    assign wr_req_op = WRITE;
    assign wr_req_beat = wr_req_valid ? (FIRST_BEAT + 25'(index_q[1:0])) : '0;
    assign wr_req_tag = wr_req_valid ? current_write_tag : '0;
    assign wr_req_data = wr_req_valid ? seed_q : '0;
    assign wr_req_strobe = wr_req_valid ? '1 : '0;
    wire wr_req_take = wr_req_valid && (wr_req_ready === 1'b1);

    wire wr_cfg_owned = (state_q == WR_CFG_WAIT) && (wr_cfg_rsp_tag === WR_CFG_TAG)
        && cfg_status_ok(wr_cfg_rsp_status);
    wire rd_cfg_owned = (state_q == RD_CFG_WAIT) && (rd_cfg_rsp_tag === RD_CFG_TAG)
        && cfg_status_ok(rd_cfg_rsp_status);
    wire write_okay = (wr_rsp_status === WINDOW_OK);
    wire write_owned = (state_q == WRITE_WAIT) && (wr_rsp_op === WRITE)
        && (wr_rsp_tag === current_write_tag) && known(^wr_rsp_status)
        && (wr_rsp_data === '0) && (wr_rsp_corrected === 1'b0)
        && (wr_rsp_error === !write_okay);

    // Reject a foreign, early or malformed head without spending the
    // real debt. A head previously refused cannot later requalify merely
    // because its apparent identity or the owner state changed.
    assign wr_cfg_rsp_ready = live && wr_cfg_owned && !bad_wr_cfg_q;
    assign rd_cfg_rsp_ready = live && rd_cfg_owned && !bad_rd_cfg_q;
    assign wr_rsp_ready = live && write_owned && !bad_write_q;
    wire wr_cfg_pay = wr_cfg_rsp_ready && (wr_cfg_rsp_valid === 1'b1);
    wire rd_cfg_pay = rd_cfg_rsp_ready && (rd_cfg_rsp_valid === 1'b1);
    wire write_pay = wr_rsp_ready && (wr_rsp_valid === 1'b1);

    wire bad_wr_cfg = (wr_cfg_rsp_valid !== 1'b0) && ((wr_cfg_rsp_valid !== 1'b1) || !wr_cfg_owned);
    wire bad_rd_cfg = (rd_cfg_rsp_valid !== 1'b0) && ((rd_cfg_rsp_valid !== 1'b1) || !rd_cfg_owned);
    wire bad_write = (wr_rsp_valid !== 1'b0) && ((wr_rsp_valid !== 1'b1) || !write_owned);
    // With this exclusive install-only binding the stock drain opens on
    // the clock that pays its matching INSTALLED report, not before.
    wire open_bad = (read_window_open !== rd_installed_q);
    wire protocol_now = bad_wr_cfg || bad_rd_cfg || bad_write || open_bad
        || (write_pay && (wr_rsp_status === WINDOW_PROTOCOL));
    wire transport_now = (independent_fault !== 1'b0);
    wire protocol_active = protocol_q || protocol_now;
    wire fault_active = protocol_active || transport_q || transport_now;
    wire [3:0] fault_status = protocol_active ? PROTOCOL : TRANSPORT;

    assign protocol_fault = live && protocol_active;
    assign boot_ready = live && (state_q == COLD) && !fault_active
        && known(^boot_epoch) && (boot_epoch != 32'd0);
    assign seed_ready = live && (state_q == FEED) && !fault_active;
    wire seed_take = seed_ready && (seed_valid === 1'b1);
    wire seed_shape = (seed_epoch === epoch_q) && (seed_index === index_q) && known(^seed_data);
    wire all_earned = wr_installed_q && rd_installed_q && (index_q == 3'd4) && (mask_q == 4'hf);

    assign boot_rsp_valid = live && (state_q == REPORT);
    assign boot_rsp_epoch = boot_rsp_valid ? epoch_q : '0;
    assign boot_rsp_status = boot_rsp_valid ? status_q : '0;
    assign boot_rsp_paid_mask = boot_rsp_valid ? mask_q : '0;
    assign boot_rsp_write_cfg_paid = boot_rsp_valid && wr_installed_q;
    assign boot_rsp_read_cfg_paid = boot_rsp_valid && rd_installed_q;
    wire boot_rsp_pay = boot_rsp_valid && (boot_rsp_ready === 1'b1);
    assign activate_fire = boot_rsp_pay && (status_q == OK) && all_earned && !fault_active;
    assign activated = live && (state_q == ACTIVE) && all_earned && !fault_active;
    assign busy = live && (state_q != COLD) && (state_q != ACTIVE) && (state_q != PARK);
    assign parked = live && (fault_active || (state_q == PARK) || (boot_rsp_valid && (status_q != OK)));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= COLD;
            {epoch_q, index_q, seed_q, mask_q, status_q} <= '0;
            {wr_installed_q, rd_installed_q, bad_wr_cfg_q, bad_rd_cfg_q, bad_write_q,
             protocol_q, transport_q} <= '0;
        end else if (live) begin
            if (protocol_now) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;
            if (bad_wr_cfg) bad_wr_cfg_q <= 1'b1;
            if (bad_rd_cfg) bad_rd_cfg_q <= 1'b1;
            if (bad_write) bad_write_q <= 1'b1;

            case (state_q)
                COLD: begin
                    if (fault_active)
                        state_q <= PARK;
                    else if (boot_valid === 1'b1 && boot_ready) begin
                        epoch_q <= boot_epoch;
                        state_q <= WR_CFG_OFFER;
                    end
                end
                WR_CFG_OFFER: if (wr_cfg_take)
                    state_q <= WR_CFG_WAIT;
                WR_CFG_WAIT: if (wr_cfg_pay) begin
                    wr_installed_q <= (wr_cfg_rsp_status == INSTALLED);
                    if (fault_active || (wr_cfg_rsp_status != INSTALLED)) begin
                        status_q <= fault_active ? fault_status : WRITE_CFG_DENIED;
                        state_q <= REPORT;
                    end else begin
                        state_q <= FEED;
                    end
                end
                FEED: begin
                    if (fault_active || (seed_take && !seed_shape)) begin
                        status_q <= fault_active ? fault_status : BAD_SEED;
                        state_q <= REPORT;
                    end else if (seed_take) begin
                        seed_q <= seed_data;
                        state_q <= WRITE_OFFER;
                    end
                end
                WRITE_OFFER: if (wr_req_take)
                    state_q <= WRITE_WAIT;
                WRITE_WAIT: if (write_pay) begin
                    if (write_okay) begin
                        mask_q[index_q[1:0]] <= 1'b1;
                        index_q <= index_q + 3'd1;
                    end
                    if (fault_active || !write_okay) begin
                        status_q <= fault_active ? fault_status :
                            ((wr_rsp_status == WINDOW_MEDIA) ? WRITE_MEDIA : WRITE_DENIED);
                        state_q <= REPORT;
                    end else begin
                        state_q <= (index_q == 3'd3) ? RD_CFG_OFFER : FEED;
                    end
                end
                RD_CFG_OFFER: if (rd_cfg_take)
                    state_q <= RD_CFG_WAIT;
                RD_CFG_WAIT: if (rd_cfg_pay) begin
                    rd_installed_q <= (rd_cfg_rsp_status == INSTALLED);
                    if (fault_active || (rd_cfg_rsp_status != INSTALLED)) begin
                        status_q <= fault_active ? fault_status : READ_CFG_DENIED;
                        state_q <= REPORT;
                    end else begin
                        state_q <= CHECK_OPEN;
                    end
                end
                CHECK_OPEN: begin
                    status_q <= fault_active ? fault_status : OK;
                    state_q <= REPORT;
                end
                REPORT: if (boot_rsp_pay)
                    state_q <= activate_fire ? ACTIVE : PARK;
                ACTIVE: if (fault_active)
                    state_q <= PARK;
                PARK: begin end
                default: begin
                    protocol_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        wr_cfg_valid && !wr_cfg_take |=> wr_cfg_valid &&
        $stable({wr_cfg_enable, wr_cfg_allow_read, wr_cfg_allow_write, wr_cfg_window_base, wr_cfg_window_end, wr_cfg_tag}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rd_cfg_valid && !rd_cfg_take |=> rd_cfg_valid &&
        $stable({rd_cfg_enable, rd_cfg_allow_read, rd_cfg_allow_write, rd_cfg_window_base, rd_cfg_window_end, rd_cfg_tag}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        wr_req_valid && !wr_req_take |=> wr_req_valid &&
        $stable({wr_req_op, wr_req_beat, wr_req_tag, wr_req_data, wr_req_strobe}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        wr_req_valid |-> wr_installed_q && (index_q < 3'd4) && !rd_installed_q);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rd_cfg_valid |-> wr_installed_q && (index_q == 3'd4) && (mask_q == 4'hf) && !wr_req_valid);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        wr_cfg_take |-> !wr_cfg_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        wr_req_take |-> !write_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rd_cfg_take |-> !rd_cfg_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !(write_pay && write_okay) |=> $stable({mask_q, index_q}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (write_pay && write_okay) |=> (index_q == ($past(index_q) + 3'd1))
            && ($countones(mask_q) == int'(index_q)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        boot_rsp_valid && !boot_rsp_pay |=> boot_rsp_valid &&
        $stable({boot_rsp_epoch, boot_rsp_status, boot_rsp_paid_mask, boot_rsp_write_cfg_paid, boot_rsp_read_cfg_paid}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        boot_rsp_valid && (boot_rsp_status == OK) |-> all_earned && !activated);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        activate_fire |-> all_earned && (read_window_open === 1'b1) && !fault_active);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        activated |-> !boot_ready && !seed_ready && !wr_req_valid && !wr_cfg_valid && !rd_cfg_valid);
`endif
endmodule
