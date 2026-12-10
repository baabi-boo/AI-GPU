// SPDX-License-Identifier: Apache-2.0

// Two guarded boot images through one stock provisioner and one live guard.
// Reinitializes only the idle leaf. The transport, controller and native
// guard never see the leaf's private reset. The guard tag banks are disjoint.
module VX_hbm3e_guarded_boot_rearm #(
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [2:0][31:0] WINDOW_BASE = '0,
    parameter logic [2:0][31:0] WINDOW_END = '0,
    localparam integer COUNT_WIDTH = GUARD_TAG_WIDTH,
    localparam integer LEAF_TAG_WIDTH = GUARD_TAG_WIDTH - 1
) (
    input wire clk,
    input wire reset,

    // Link readiness is not proof that stored data has been prepared.
    // A real transport fault, or readiness loss after start, is fatal.
    input wire transport_ready,
    input wire transport_fault,

    // The owner may offer only an exact already paid retirement. Idle is
    // independent lower-side debt evidence, not the absence of an RTL offer.
    input wire rearm_valid,
    output wire rearm_ready,
    input wire [31:0] rearm_retired_id,
    input wire lower_idle,

    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,

    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id,
    input wire [31:0] boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,

    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [COUNT_WIDTH-1:0] boot_rsp_committed_beats,
    output wire [COUNT_WIDTH-1:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,

    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output logic boot_protocol_fault,
    output wire boot_guard_active,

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
    input wire guard_rsp_error
);

    if (GUARD_TAG_WIDTH < 4 || GUARD_TAG_WIDTH > 8) begin : g_bad_tag_shape
        initial $fatal(1, "guarded boot rearm needs one bank bit plus a legal stock tag");
    end

    typedef enum logic [1:0] { FIRST, REINIT, SECOND } era_t;
    era_t era_q;
    logic started_q, fatal_q, bank_fault_q;
    logic [31:0] accepted_id_q;
    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction
    wire live = reset === 1'b0;
    wire second_bank = era_q === SECOND;
    wire reinitializing = era_q === REINIT;
    wire first_bank = era_q === FIRST;
    wire phase_known = first_bank || reinitializing || second_bank;
    wire response_known = known(^{guard_rsp_tag,guard_rsp_op});
    wire same_bank = (guard_rsp_tag[GUARD_TAG_WIDTH-1] === second_bank) && response_known;
    wire response_offered = guard_rsp_valid === 1'b1;
    wire bank_fault_now = live && (guard_rsp_valid !== 1'b0)
        && (!response_offered || reinitializing || !same_bank);
    wire healthy_transport = (transport_ready === 1'b1) && (transport_fault === 1'b0);
    wire lifetime_fault_now = live && (bank_fault_now || !phase_known
        || (transport_fault !== 1'b0) || (started_q && !healthy_transport));
    wire lifetime_fault = fatal_q || lifetime_fault_now;
    // Unknown platform reset never resets just this leaf: that could
    // recycle a bank or erase a real outstanding guard response. Suspend
    // visible handshakes until reset is known; keep the shared debt intact.
    wire leaf_reset = (reset === 1'b1) || reinitializing;
    wire pins_live = live && !reinitializing;
    wire leaf_mounted, leaf_start_ready, leaf_quarantined, leaf_fault, leaf_active;
    wire leaf_req_valid, leaf_rsp_ready, leaf_data_ready, leaf_boot_rsp_valid, leaf_mount_fire;
    wire [31:0] leaf_next_addr, leaf_boot_rsp_id, leaf_fault_addr;
    wire [3:0] leaf_boot_status;
    wire [LEAF_TAG_WIDTH-1:0] leaf_committed_beats, leaf_verified_beats;
    wire leaf_fault_addr_valid;
    wire [1:0] leaf_req_op;
    wire [24:0] leaf_req_beat;
    wire [511:0] leaf_req_data;
    wire [63:0] leaf_req_strobe;
    wire [LEAF_TAG_WIDTH-1:0] leaf_req_tag;

    assign rearm_ready = live && first_bank && (leaf_mounted === 1'b1) && !lifetime_fault
        && healthy_transport && (lower_idle === 1'b1) && (leaf_active === 1'b0)
        && (guard_rsp_valid === 1'b0) && known(^rearm_retired_id)
        && (rearm_retired_id === accepted_id_q);
    wire rearm_fire = (rearm_valid === 1'b1) && rearm_ready;
    wire start_eligible = pins_live && !lifetime_fault && healthy_transport
        && known(^boot_start_id) && (first_bank || (second_bank && (boot_start_id > accepted_id_q)));
    wire start_offer = (boot_start_valid === 1'b1) && start_eligible;
    assign boot_start_ready = start_eligible && leaf_start_ready;
    assign boot_mounted = pins_live && leaf_mounted && !lifetime_fault;
    assign boot_quarantined = live && (leaf_quarantined || lifetime_fault);
    assign boot_protocol_fault = live && (leaf_fault || bank_fault_q || bank_fault_now || !phase_known);
    assign boot_guard_active = pins_live && leaf_active;
    assign boot_data_ready = pins_live && leaf_data_ready;
    assign boot_next_addr = boot_data_ready ? leaf_next_addr : '0;
    assign boot_mount_fire = pins_live && leaf_mount_fire;
    assign boot_rsp_valid = pins_live && leaf_boot_rsp_valid;
    assign boot_rsp_id = boot_rsp_valid ? leaf_boot_rsp_id : '0;
    assign boot_rsp_status = boot_rsp_valid ? leaf_boot_status : '0;
    assign boot_rsp_committed_beats = boot_rsp_valid ? {1'b0,leaf_committed_beats} : '0;
    assign boot_rsp_verified_beats = boot_rsp_valid ? {1'b0,leaf_verified_beats} : '0;
    assign boot_rsp_fault_addr_valid = boot_rsp_valid && leaf_fault_addr_valid;
    assign boot_rsp_fault_addr = boot_rsp_fault_addr_valid ? leaf_fault_addr : '0;

    // Even after a fault, keep an actual admitted offer/terminal drainable.
    // Wrong-bank echoes never reach the stock leaf's debt comparison.
    assign guard_req_valid = pins_live && leaf_req_valid;
    assign guard_req_op = guard_req_valid ? leaf_req_op : '0;
    assign guard_req_beat = guard_req_valid ? leaf_req_beat : '0;
    assign guard_req_data = guard_req_valid ? leaf_req_data : '0;
    assign guard_req_strobe = guard_req_valid ? leaf_req_strobe : '0;
    assign guard_req_tag = guard_req_valid ? {second_bank, leaf_req_tag} : '0;
    assign guard_rsp_ready = live && ((reinitializing || !same_bank) || leaf_rsp_ready);
    wire exact_bank_rsp_valid = pins_live && same_bank && response_offered;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            era_q <= FIRST;
            accepted_id_q <= '0;
            started_q <= 1'b0;
            fatal_q <= 1'b0;
            bank_fault_q <= 1'b0;
        end else if (live) begin
            if (lifetime_fault_now)
                fatal_q <= 1'b1;
            if (bank_fault_now || !phase_known)
                bank_fault_q <= 1'b1;
            if (start_offer && boot_start_ready) begin
                accepted_id_q <= boot_start_id;
                started_q <= 1'b1;
            end
            if (rearm_fire)
                era_q <= REINIT;
            else if (reinitializing)
                era_q <= SECOND;
        end
    end

    VX_hbm3e_guarded_boot_provisioner #(
        .GUARD_TAG_WIDTH(LEAF_TAG_WIDTH),
        .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_one_image (
        .clk, .reset(leaf_reset), .transport_ready, .transport_fault(lifetime_fault),
        .boot_start_valid(start_offer), .boot_start_ready(leaf_start_ready), .boot_start_id,
        .boot_data_valid(pins_live && boot_data_valid), .boot_data_ready(leaf_data_ready),
        .boot_data_id, .boot_data_addr, .boot_data, .boot_next_addr(leaf_next_addr),
        .boot_rsp_valid(leaf_boot_rsp_valid), .boot_rsp_ready(pins_live && boot_rsp_ready),
        .boot_rsp_id(leaf_boot_rsp_id), .boot_rsp_status(leaf_boot_status),
        .boot_rsp_committed_beats(leaf_committed_beats), .boot_rsp_verified_beats(leaf_verified_beats),
        .boot_rsp_fault_addr_valid(leaf_fault_addr_valid), .boot_rsp_fault_addr(leaf_fault_addr),
        .boot_mount_fire(leaf_mount_fire), .boot_mounted(leaf_mounted), .boot_quarantined(leaf_quarantined),
        .boot_protocol_fault(leaf_fault), .boot_guard_active(leaf_active),
        .guard_req_valid(leaf_req_valid), .guard_req_ready(pins_live && guard_req_ready),
        .guard_req_op(leaf_req_op), .guard_req_beat(leaf_req_beat),
        .guard_req_tag(leaf_req_tag), .guard_req_data(leaf_req_data), .guard_req_strobe(leaf_req_strobe),
        .guard_rsp_valid(exact_bank_rsp_valid), .guard_rsp_ready(leaf_rsp_ready),
        .guard_rsp_op, .guard_rsp_tag(guard_rsp_tag[LEAF_TAG_WIDTH-1:0]),
        .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rearm_fire |-> boot_mounted && !boot_guard_active && !guard_rsp_valid);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rearm_fire |=> reinitializing && !boot_mounted && !boot_guard_active
                    && !boot_start_ready && !guard_req_valid && $stable(accepted_id_q));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        second_bank |=> second_bank && !rearm_ready);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        bank_fault_now |-> !exact_bank_rsp_valid && !boot_mounted && !rearm_ready);
`endif
endmodule
