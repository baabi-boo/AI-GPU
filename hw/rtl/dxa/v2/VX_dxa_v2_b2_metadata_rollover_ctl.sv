// SPDX-License-Identifier: Apache-2.0

// One opt-in warm replacement of a dedicated, previously paid metadata page.
// No descriptor bytes, job epochs, AXI traffic or queue retirement are owned
// here. The binder supplies the actual paid cold activation and independently
// witnessed old-page lifetime. Only fresh ingress may use page_active.
module VX_dxa_v2_b2_metadata_rollover_ctl #(
    parameter logic [63:0] META_BASE = 64'h8000,
    parameter logic [7:0] REVOKE_CFG_TAG = 8'haf
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire read_window_open,

    input  wire cold_activate_fire,
    input  wire [31:0] cold_activate_epoch,
    // These are genuine, persistent witnesses for the same old page. Once
    // drained, neither witness may disappear before warm publication pays.
    input  wire old_page_booked,
    input  wire old_page_drained,
    input  wire [31:0] old_page_epoch,

    input  wire rotate_valid,
    output wire rotate_ready,
    input  wire [31:0] rotate_from_epoch,
    input  wire [31:0] rotate_to_epoch,

    output wire owns_rd_revoke,
    output wire old_read_close_scope,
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

    output wire seed_start_valid,
    input  wire seed_start_ready,
    output wire [31:0] seed_start_epoch,
    input  wire seed_rsp_valid,
    output wire seed_rsp_ready,
    input  wire [31:0] seed_rsp_epoch,
    input  wire [3:0] seed_rsp_status,
    input  wire [3:0] seed_rsp_paid_mask,
    input  wire seed_rsp_write_cfg_paid,
    input  wire seed_rsp_read_cfg_paid,

    output wire rotate_rsp_valid,
    input  wire rotate_rsp_ready,
    output wire [31:0] rotate_rsp_from_epoch,
    output wire [31:0] rotate_rsp_to_epoch,
    output wire [3:0] rotate_rsp_status,
    output wire [3:0] rotate_rsp_paid_mask,
    output wire rotate_rsp_revoke_paid,
    output wire rotate_rsp_install_paid,
    output wire rotate_activate_fire,
    output wire page_active,
    output wire [31:0] page_epoch,
    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    // The unchanged P31/P38 endpoint uses 25-bit beats. Never truncate a
    // caller address or let an addition wrap into the fixed 32-bit aperture.
    localparam logic [64:0] META_END = {1'b0, META_BASE} + 65'd256;
    localparam bit CONFIG_OK = (META_BASE[6:0] === 7'd0)
        && ((META_END <= 65'h8000_0000) === 1'b1)
        && (((^REVOKE_CFG_TAG) === 1'b0) || ((^REVOKE_CFG_TAG) === 1'b1));
    if (!CONFIG_OK) begin : g_bad_config
        initial $fatal(1, "VX_dxa_v2_b2_metadata_rollover_ctl: invalid metadata aperture or revoke tag");
    end

    localparam logic [1:0] REVOKED = 2'd1;
    // Preserve the real P165 seed report encoding. WRITE_CFG_DENIED (2)
    // is impossible on warm reuse of an already paid, retained writer grant.
    localparam logic [3:0] OK = 4'd0, BAD_SEED = 4'd1,
        WRITE_MEDIA = 4'd3, WRITE_DENIED = 4'd4, READ_CFG_DENIED = 4'd5,
        PROTOCOL = 4'd6, TRANSPORT = 4'd7;

    typedef enum logic [3:0] {
        COLD, ACTIVE_OLD, DRAIN, REVOKE_OFFER, REVOKE_WAIT,
        CHECK_CLOSED, SEED_OFFER, SEED_WAIT, REPORT, ACTIVE_NEXT, PARK
    } state_t;
    state_t state_q;
    logic [31:0] page_epoch_q, from_epoch_q, to_epoch_q;
    logic [3:0] status_q, write_mask_q;
    logic drain_earned_q, close_scope_q, revoke_paid_q, install_paid_q;
    logic cfg_refused_q, seed_refused_q, protocol_q, transport_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    function automatic bit seed_shape(
        input logic [3:0] status,
        input logic [3:0] mask,
        input logic writer_paid,
        input logic reader_paid
    );
        bit partial_prefix;
        partial_prefix = (mask === 4'h0) || (mask === 4'h1)
            || (mask === 4'h3) || (mask === 4'h7);
        if (writer_paid !== 1'b1 || !known(reader_paid))
            return 1'b0;
        case (status)
            OK: return (mask === 4'hf) && reader_paid;
            BAD_SEED, WRITE_MEDIA, WRITE_DENIED: return partial_prefix && !reader_paid;
            READ_CFG_DENIED: return (mask === 4'hf) && !reader_paid;
            PROTOCOL, TRANSPORT: return (mask === 4'hf) || (partial_prefix && !reader_paid);
            default: return 1'b0;
        endcase
    endfunction

    wire live = CONFIG_OK && (reset === 1'b0);
    wire old_active = (state_q === ACTIVE_OLD);
    wire new_active = (state_q === ACTIVE_NEXT);
    wire report = (state_q === REPORT);
    wire open_known = (read_window_open === 1'b1);
    wire closed = (read_window_open === 1'b0);
    wire admitted = (old_page_booked === 1'b1) && (old_page_epoch === page_epoch_q);
    wire draining = (state_q === DRAIN) || (state_q === REVOKE_OFFER)
        || (state_q === REVOKE_WAIT) || (state_q === CHECK_CLOSED)
        || (state_q === SEED_OFFER) || (state_q === SEED_WAIT) || report;
    wire draining_identity = (old_page_booked === 1'b1) && (old_page_epoch === from_epoch_q);
    wire old_drained = draining_identity && (old_page_drained === 1'b1);
    wire rotate_shape = (rotate_from_epoch === page_epoch_q) && known(^rotate_to_epoch)
        && (rotate_to_epoch > page_epoch_q);

    // This is the pulse from the original, actually paid cold activation.
    // It neither admits a descriptor nor books a second cold command.
    wire cold_shape = (state_q === COLD) && known(^cold_activate_epoch)
        && (cold_activate_epoch != 32'd0) && open_known;
    wire cold_bad = (cold_activate_fire !== 1'b0)
        && ((cold_activate_fire !== 1'b1) || !cold_shape);

    // Share the P38 route only during our held offer and registered debt.
    // An exposed offer retains its original ownership across later faults.
    assign owns_rd_revoke = live && ((state_q === REVOKE_OFFER) || (state_q === REVOKE_WAIT));
    assign old_read_close_scope = live && close_scope_q;
    assign rd_cfg_valid = live && (state_q === REVOKE_OFFER);
    assign rd_cfg_enable = 1'b0;
    assign rd_cfg_allow_read = 1'b1;
    assign rd_cfg_allow_write = 1'b0;
    assign rd_cfg_window_base = CONFIG_OK ? META_BASE[31:0] : '0;
    assign rd_cfg_window_end = CONFIG_OK ? META_END[31:0] : '0;
    assign rd_cfg_tag = REVOKE_CFG_TAG;
    wire revoke_take = rd_cfg_valid && (rd_cfg_ready === 1'b1);

    wire cfg_owned = (state_q === REVOKE_WAIT) && (rd_cfg_rsp_tag === REVOKE_CFG_TAG)
        && (rd_cfg_rsp_status === REVOKED);
    assign rd_cfg_rsp_ready = live && cfg_owned && !cfg_refused_q;
    wire revoke_pay = rd_cfg_rsp_ready && (rd_cfg_rsp_valid === 1'b1);
    wire cfg_bad = (rd_cfg_rsp_valid !== 1'b0) && ((rd_cfg_rsp_valid !== 1'b1) || !cfg_owned);

    assign seed_start_valid = live && (state_q === SEED_OFFER);
    assign seed_start_epoch = seed_start_valid ? to_epoch_q : '0;
    wire seed_take = seed_start_valid && (seed_start_ready === 1'b1);
    wire seed_owned = (state_q === SEED_WAIT) && (seed_rsp_epoch === to_epoch_q)
        && seed_shape(seed_rsp_status, seed_rsp_paid_mask, seed_rsp_write_cfg_paid, seed_rsp_read_cfg_paid);
    assign seed_rsp_ready = live && seed_owned && !seed_refused_q;
    wire seed_pay = seed_rsp_ready && (seed_rsp_valid === 1'b1);
    wire seed_bad = (seed_rsp_valid !== 1'b0) && ((seed_rsp_valid !== 1'b1) || !seed_owned);

    // P38 can show closed from cfg_valid before cfg pay. Only the later
    // CHECK_CLOSED edge after authentic REVOKED pay authorizes handoff.
    wire grant_lost = (old_active || new_active || (state_q === DRAIN)
        || (report && (status_q === OK))) && !open_known;
    wire not_closed = ((state_q === CHECK_CLOSED) || (state_q === SEED_OFFER)) && !closed;
    wire seed_terminal_bad = seed_pay && (!known(read_window_open)
        || ((seed_rsp_status === OK) && !open_known)
        || ((seed_rsp_read_cfg_paid === 1'b0) && !closed));
    wire protocol_now = cold_bad || cfg_bad || seed_bad || grant_lost || not_closed
        || seed_terminal_bad || (draining && (!draining_identity || (drain_earned_q && !old_drained)));
    wire transport_now = (independent_fault !== 1'b0);
    wire protocol_active = protocol_q || protocol_now;
    wire fault_active = protocol_active || transport_q || transport_now;
    wire [3:0] local_failure = protocol_active ? PROTOCOL : TRANSPORT;

    assign rotate_ready = live && old_active && admitted && rotate_shape && !fault_active;
    wire rotate_take = rotate_ready && (rotate_valid === 1'b1);
    // Do not connect this qualifier to old request/response handshakes.
    assign page_active = live && (old_active || new_active) && !fault_active && !rotate_take;
    assign page_epoch = live ? page_epoch_q : '0;

    assign rotate_rsp_valid = live && report;
    assign rotate_rsp_from_epoch = rotate_rsp_valid ? from_epoch_q : '0;
    assign rotate_rsp_to_epoch = rotate_rsp_valid ? to_epoch_q : '0;
    assign rotate_rsp_status = rotate_rsp_valid ? status_q : '0;
    assign rotate_rsp_paid_mask = rotate_rsp_valid ? write_mask_q : '0;
    assign rotate_rsp_revoke_paid = rotate_rsp_valid && revoke_paid_q;
    assign rotate_rsp_install_paid = rotate_rsp_valid && install_paid_q;
    wire report_pay = rotate_rsp_valid && (rotate_rsp_ready === 1'b1);
    assign rotate_activate_fire = report_pay && (status_q === OK) && revoke_paid_q
        && install_paid_q && (write_mask_q === 4'hf) && open_known && old_drained && !fault_active;
    assign busy = live && draining;
    assign parked = live && ((state_q === PARK) || fault_active || (report && (status_q !== OK)));
    assign protocol_fault = live && protocol_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= COLD;
            {page_epoch_q, from_epoch_q, to_epoch_q, status_q, write_mask_q} <= '0;
            {drain_earned_q, close_scope_q, revoke_paid_q, install_paid_q} <= '0;
            {cfg_refused_q, seed_refused_q, protocol_q, transport_q} <= '0;
        end else if (live) begin
            // A refused asserted head cannot acquire authority from later
            // changes in tags or state; only a sampled low delimits it.
            if (rd_cfg_rsp_valid === 1'b0) cfg_refused_q <= 1'b0;
            else if (cfg_bad) cfg_refused_q <= 1'b1;
            if (seed_rsp_valid === 1'b0) seed_refused_q <= 1'b0;
            else if (seed_bad) seed_refused_q <= 1'b1;
            if (protocol_now) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;

            case (state_q)
                COLD: begin
                    if (fault_active) state_q <= PARK;
                    else if (cold_activate_fire === 1'b1) begin
                        page_epoch_q <= cold_activate_epoch;
                        state_q <= ACTIVE_OLD;
                    end
                end
                ACTIVE_OLD: begin
                    if (fault_active) state_q <= PARK;
                    else if (rotate_take) begin
                        from_epoch_q <= page_epoch_q;
                        to_epoch_q <= rotate_to_epoch;
                        state_q <= DRAIN;
                    end
                end
                DRAIN: begin
                    if (fault_active) begin
                        status_q <= local_failure;
                        state_q <= REPORT;
                    end else if (old_drained) begin
                        drain_earned_q <= 1'b1;
                        close_scope_q <= 1'b1;
                        state_q <= REVOKE_OFFER;
                    end
                end
                REVOKE_OFFER: if (revoke_take) state_q <= REVOKE_WAIT;
                REVOKE_WAIT: if (revoke_pay) begin
                    revoke_paid_q <= 1'b1;
                    if (fault_active) begin
                        status_q <= local_failure;
                        state_q <= REPORT;
                    end else state_q <= CHECK_CLOSED;
                end
                CHECK_CLOSED: begin
                    if (fault_active) begin
                        status_q <= local_failure;
                        state_q <= REPORT;
                    end else state_q <= SEED_OFFER;
                end
                SEED_OFFER: if (seed_take) begin
                    close_scope_q <= 1'b0;
                    state_q <= SEED_WAIT;
                end
                SEED_WAIT: if (seed_pay) begin
                    write_mask_q <= seed_rsp_paid_mask;
                    install_paid_q <= seed_rsp_read_cfg_paid;
                    status_q <= fault_active ? local_failure : seed_rsp_status;
                    state_q <= REPORT;
                end
                REPORT: if (report_pay) begin
                    if (rotate_activate_fire) begin
                        page_epoch_q <= to_epoch_q;
                        state_q <= ACTIVE_NEXT;
                    end else state_q <= PARK;
                end
                ACTIVE_NEXT: if (fault_active) state_q <= PARK;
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
        rotate_take |-> !page_active && !rd_cfg_valid && !seed_start_valid);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(rd_cfg_valid) |-> $past(state_q === DRAIN && old_drained && !fault_active));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rd_cfg_valid && !revoke_take |=> rd_cfg_valid && owns_rd_revoke && old_read_close_scope
        && $stable({rd_cfg_enable,rd_cfg_allow_read,rd_cfg_allow_write,rd_cfg_window_base,rd_cfg_window_end,rd_cfg_tag}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        revoke_take |-> !revoke_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        seed_start_valid |-> revoke_paid_q && old_read_close_scope && !owns_rd_revoke);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(seed_start_valid) |-> $past(state_q === CHECK_CLOSED && closed && old_drained && !fault_active));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $fell(old_read_close_scope) |-> $past(seed_take));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        seed_start_valid && !seed_take |=> seed_start_valid && $stable(seed_start_epoch));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        seed_take |-> !seed_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rotate_rsp_valid && !report_pay |=> rotate_rsp_valid
        && $stable({rotate_rsp_from_epoch,rotate_rsp_to_epoch,rotate_rsp_status,rotate_rsp_paid_mask,
                    rotate_rsp_revoke_paid,rotate_rsp_install_paid}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rotate_activate_fire |-> report_pay && revoke_paid_q && install_paid_q
        && (write_mask_q === 4'hf) && open_known && !page_active);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rotate_activate_fire |=> page_epoch == $past(rotate_rsp_to_epoch));
`endif
endmodule
