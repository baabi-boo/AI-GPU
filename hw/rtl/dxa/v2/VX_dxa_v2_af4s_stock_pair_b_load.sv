// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in AF4S v1 N8/K32 B delivery to two stock private LMEMs. The existing
// B publisher forms the 128-byte B image and its adjacent 32-byte layout-v1
// MX_B metadata. One actual checked publication is the only source of a
// new raw DXA bind. The stock cores do not decode AF4S or execute MXFP4 here.
module VX_dxa_v2_af4s_stock_pair_b_load import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
    parameter `STRING INSTANCE_ID = "",
    parameter logic [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter logic [1:0][BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [1:0][NW_WIDTH-1:0] RESIDENT_WID = '0,
    // All HBM regions are private and use aligned physical beats. IMAGE_BASE
    // reserves three beats; only 160 bytes belong to the logical image.
    parameter logic [31:0] SOURCE_WINDOW_BASE = '0,
    parameter logic [31:0] SOURCE_WINDOW_END = '0,
    parameter logic [31:0] IMAGE_BASE = '0,
    parameter logic [31:0] SCALE_SCRATCH_BASE = '0,
    parameter logic [31:0] DESCRIPTOR_BASE = '0,
    parameter logic [`VX_CFG_LMEM_LOG_SIZE-1:0] LMEM_BASE = '0,
    localparam integer TAG_WIDTH = 32,
    localparam integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    `SCOPE_IO_DECL
    input wire clk,
    input wire reset,

`ifdef PERF_ENABLE
    input sysmem_perf_t sysmem_perf [2],
`endif

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch,
    input wire [1:0][31:0] cmd_seq,
    input wire [1:0] cmd_phase,
    input wire [1:0][63:0] cmd_pc,
    input wire [1:0][63:0] cmd_entry,
    input wire [31:0] cmd_source_addr,
    input wire [31:0] cmd_source_bytes,

    VX_mem_bus_if.master icache_bus_if [2*ICACHE_NUM_REQS],
    VX_mem_bus_if.master ordinary_bus_if [2*DCACHE_NUM_REQS],
    VX_dcr_bus_if.slave dcr_bus_if [2],

    input wire [1:0] ordinary_path_empty,
    input wire [1:0] ordinary_owner_drained,
    input wire [1:0] instruction_owner_drained,
    input wire [1:0] dma_owner_drained,
    input wire [1:0] control_owner_drained,

    input wire [1:0] program_ack_allow,
    input wire [1:0] txbar_allow,
    input wire [1:0] owner_drain_valid,
    output wire [1:0] owner_drain_ready,
    input wire [1:0][TAG_WIDTH-1:0] owner_drain_epoch,
    input wire [1:0][31:0] owner_drain_seq,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch,
    output wire [2:0] rsp_status,
    // Original paid B-publisher receipt, not an independent lifetime grant.
    output wire rsp_prep_valid,
    output wire [31:0] rsp_prep_epoch,
    output wire [3:0] rsp_prep_error,
    output wire rsp_prep_publish,
    output wire [7:0] rsp_prep_layout_version,
    output wire [30:0] rsp_prep_b_base,
    output wire [31:0] rsp_prep_b_bytes,
    output wire [30:0] rsp_prep_mx_b_base,
    output wire [31:0] rsp_prep_mx_b_bytes,
    output wire rsp_prep_read_corrected,
    output wire rsp_group_valid,
    output wire rsp_success,
    output wire [1:0][31:0] rsp_member_seq,
    output wire [1:0][2:0] rsp_member_kind,
    output wire [1:0][7:0] rsp_member_status,
    output wire [1:0][31:0] rsp_member_bytes,
    output wire [1:0] rsp_member_projected,
    output wire [TAG_WIDTH-1:0] rsp_raw_tag,
    output wire [2:0] rsp_raw_publish_status,
    output wire [7:0] rsp_raw_publish_committed_bytes,
    output wire rsp_raw_fetch_valid,
    output wire [2:0] rsp_raw_fetch_status,
    output wire [1:0] rsp_raw_fetch_meta_beats,
    output wire rsp_raw_fetch_corrected,
    output wire rsp_raw_child_valid,
    output wire [2:0] rsp_raw_agg_cta_mask,
    output wire [2:0] rsp_raw_agg_notified_mask,
    output wire [1:0] rsp_raw_agg_outcome,
    output wire [3:0] rsp_raw_agg_status,
    output wire [2:0] rsp_raw_agg_codec_status,
    output wire [2:0][COUNT_WIDTH-1:0] rsp_raw_agg_bytes,
    output wire rsp_raw_lease_protocol_fault,

    // The P66 group lease and the wrapper's scratch lease are distinct.
    output wire scratch_lease_active,
    output wire [31:0] scratch_lease_epoch,
    output wire scratch_release_fire,
    output wire busy,
    output wire quarantined,
    output logic service_protocol_fault,
    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output wire [1:0][31:0] lease_member_seq,
    output wire [1:0] member_admitted,
    output wire [1:0] member_claimed,
    output wire [1:0] member_program_acked,
    output wire [1:0] member_owner_drained,
    output wire [1:0] member_expect_applied,
    output wire [1:0] member_arrive_applied,
    output wire [1:0] member_wait_applied,
    output wire [1:0] member_txbar_applied,
    output wire [1:0] member_quarantined,
    output wire [1:0] member_settled,
    output wire group_quarantined,
    output wire group_retire_fire,
    output logic group_protocol_fault,
    output wire [1:0] member_protocol_fault,
    output wire [1:0] mailbox_protocol_fault,
    output wire projector_protocol_fault,
    output wire service_lease_protocol_fault,
    output wire publish_protocol_fault,
    output wire fetch_protocol_fault,
    output wire payload_guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault,
    output wire payload_hbm_corrected_pulse,

    output wire [1:0] kmu_busy,
    output wire [1:0] kmu_admit_fire,
    output wire [1:0] core_busy,
    output wire [1:0][`VX_CFG_NUM_LSU_BLOCKS-1:0] lsu_busy,
    output wire [1:0] dcache_path_empty,
    output wire [1:0] instruction_path_idle,
    output wire [1:0] dma_path_idle,
    output wire [1:0] island_transport_drained,
    output wire [1:0] lane_sealed,
    output wire [1:0] owner_drain_fire,
    output wire [1:0] legacy_dxa_req_valid,
    output wire [1:0] legacy_dxa_req_ready,
    output wire [1:0] legacy_txbar_valid,
    output wire [1:0] legacy_txbar_ready,
    output wire [1:0][BAR_ADDR_W-1:0] legacy_txbar_addr,
    output wire [1:0] legacy_txbar_done,
    output wire [1:0] global_wctl_offer,
    output wire [1:0] global_fabric_req_valid,
    output wire [1:0] aperture_protocol_fault,
    output wire [1:0] island_protocol_fault,
    output logic [1:0] control_protocol_fault,
    output logic [1:0] drain_protocol_fault,
    output logic tile_protocol_fault,

    // Independently timed command/return ports. WR/RD produce one
    // explicit echoed-token result; maintenance commands do not.
    output wire [1:0]  phy_cmd_valid,
    input  wire [1:0]  phy_cmd_ready,
    output wire [2:0]            phy_cmd_op [2],
    output wire [2:0]  phy_cmd_bank [2],
    output wire [14:0]   phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0]  phy_cmd_wcode [2],
    input  wire [1:0]  phy_cpl_valid,
    output wire [1:0]  phy_cpl_ready,
    input  wire [5:0] phy_cpl_token [2],
    input  wire [575:0]  phy_cpl_rcode [2],
    input  wire [1:0]  phy_cpl_error,
    output wire [1:0]  refresh_overdue,
    output wire [1:0]  phy_protocol_fault,
    output wire                 guard_protocol_fault
);

    localparam [31:0] B_BYTES = 32'd128, MX_B_BYTES = 32'd32, SCALE_BYTES = 32'd8;
    localparam [31:0] IMAGE_BYTES = B_BYTES + MX_B_BYTES;
    localparam [32:0] HBM_END = 33'h0_8000_0000;
    localparam [32:0] IMAGE_END = {1'b0, IMAGE_BASE} + 33'd192;
    localparam [32:0] SCALE_END = {1'b0, SCALE_SCRATCH_BASE} + 33'd64;
    localparam [32:0] DESCRIPTOR_END = {1'b0, DESCRIPTOR_BASE} + 33'd128;
    localparam [32:0] LMEM_END = 33'(LMEM_BASE) + 33'(IMAGE_BYTES);
    localparam [30:0] MX_B_BASE = 31'(IMAGE_BASE + B_BYTES);
    localparam [4:0][7:0] BOUND_ELEMENTS = {32'd0, 8'd20};
    localparam [4:0][31:0] BOUND_STRIDES = {128'd0, 32'd8};
    localparam [2:0] GROUP_OK = 3'd0, BAD_SCOPE = 3'd1, PREP_FAIL = 3'd2,
                     GROUP_FAIL = 3'd3, SERVICE_PROTOCOL = 3'd4;

    function automatic logic disjoint(input logic [32:0] a, ae, b, be);
        return ae <= b || be <= a;
    endfunction
    // The full beats are private. There is no external writer to the
    // descriptor or to any of the protected allocations under this lease.
    localparam bit CONFIG_OK =
        LMEM_ADDR_WIDTH >= 8 && LMEM_ADDR_WIDTH <= 30
        && (33'(LMEM_BASE) & 33'd7) == 0 && LMEM_END <= (33'd1 << LMEM_ADDR_WIDTH)
        && SOURCE_WINDOW_BASE[5:0] == 0 && SOURCE_WINDOW_END[5:0] == 0
        && SOURCE_WINDOW_BASE < SOURCE_WINDOW_END && {1'b0, SOURCE_WINDOW_END} <= HBM_END
        && IMAGE_BASE[5:0] == 0 && IMAGE_END <= HBM_END
        && SCALE_SCRATCH_BASE[5:0] == 0 && SCALE_END <= HBM_END
        && DESCRIPTOR_BASE[5:0] == 0 && DESCRIPTOR_END <= HBM_END
        && disjoint({1'b0, SOURCE_WINDOW_BASE}, {1'b0, SOURCE_WINDOW_END}, {1'b0, IMAGE_BASE}, IMAGE_END)
        && disjoint({1'b0, SOURCE_WINDOW_BASE}, {1'b0, SOURCE_WINDOW_END}, {1'b0, SCALE_SCRATCH_BASE}, SCALE_END)
        && disjoint({1'b0, SOURCE_WINDOW_BASE}, {1'b0, SOURCE_WINDOW_END}, {1'b0, DESCRIPTOR_BASE}, DESCRIPTOR_END)
        && disjoint({1'b0, IMAGE_BASE}, IMAGE_END, {1'b0, SCALE_SCRATCH_BASE}, SCALE_END)
        && disjoint({1'b0, IMAGE_BASE}, IMAGE_END, {1'b0, DESCRIPTOR_BASE}, DESCRIPTOR_END)
        && disjoint({1'b0, SCALE_SCRATCH_BASE}, SCALE_END, {1'b0, DESCRIPTOR_BASE}, DESCRIPTOR_END);
    if (!CONFIG_OK) begin : g_bad_configuration
        initial $fatal(1, "AF4S stock B load: invalid protected HBM or LMEM scope");
    end

    typedef enum logic [3:0] {
        S_IDLE, S_PUBLISH_OFFER, S_PUBLISH_WAIT, S_PUBLISH_CHECK, S_BIND_OFFER,
        S_GROUP, S_RETIRE, S_RETIRE_CHECK, S_PREP_RESULT, S_PARKED
    } state_t;
    typedef struct packed {
        logic [31:0] epoch;
        logic [1:0][31:0] seq;
        logic [1:0] phase;
        logic [1:0][63:0] pc, entry;
    } pair_job_t;
    typedef struct packed {
        pair_job_t pair;
        logic [30:0] source_addr;
        logic [31:0] source_bytes;
    } job_t;
    typedef struct packed {
        logic [31:0] epoch;
        logic [3:0] error_code;
        logic published;
        logic [7:0] layout;
        logic [30:0] b_base;
        logic [31:0] b_bytes;
        logic [30:0] mx_b_base;
        logic [31:0] mx_b_bytes;
        logic corrected;
    } prep_receipt_t;

    state_t state_q;
    job_t job_q;
    prep_receipt_t prep_q;
    logic scratch_q, prep_seen_q, prep_offer_held_q, bind_offer_held_q;
    logic [2:0] prep_status_q;
    wire fault_now;
    wire pair_job_t candidate_pair = '{
        epoch: cmd_epoch, seq: cmd_seq, phase: cmd_phase, pc: cmd_pc, entry: cmd_entry
    };
    wire job_t candidate = '{
        pair: candidate_pair, source_addr: cmd_source_addr[30:0], source_bytes: cmd_source_bytes
    };
    // P66 READY may be inspected at VALID=0 to qualify the candidate's
    // identities and stock BAR phases. Only its later bind actually boots.
    wire pair_job_t tile_job = state_q == S_IDLE ? candidate_pair : job_q.pair;
    wire [32:0] source_end = {1'b0, cmd_source_addr} + {1'b0, cmd_source_bytes};
    wire context_ok = cmd_source_addr >= SOURCE_WINDOW_BASE && source_end <= {1'b0, SOURCE_WINDOW_END}
                   && cmd_source_bytes >= 32'd24 && cmd_source_bytes <= 32'd152
                   && cmd_epoch != 0 && cmd_seq[0] != 0 && cmd_seq[1] != 0 && cmd_seq[0] != cmd_seq[1];

    wire prep_cmd_ready, prep_rsp_valid;
    wire prep_receipt_t prep_live;
    wire paid_shape = prep_live.error_code == 0 && prep_live.published && prep_live.layout == 8'd1
                   && prep_live.b_base == IMAGE_BASE[30:0] && prep_live.b_bytes == B_BYTES
                   && prep_live.mx_b_base == MX_B_BASE && prep_live.mx_b_bytes == MX_B_BYTES;
    wire failed_shape = prep_live.error_code != 0 && prep_live.error_code <= 4'd13 && !prep_live.published
                     && {prep_live.layout, prep_live.b_base, prep_live.b_bytes,
                         prep_live.mx_b_base, prep_live.mx_b_bytes, prep_live.corrected} == '0;
    // Consume only an exact owned publisher receipt. A protocol diagnosis
    // may block a fresh offer, but cannot withdraw any already held offer.
    wire new_offer_ok = !service_protocol_fault && !fault_now;
    wire prep_cmd_valid = !reset && state_q == S_PUBLISH_OFFER && (prep_offer_held_q || new_offer_ok);
    wire prep_rsp_ready = !reset && state_q == S_PUBLISH_WAIT && scratch_q
                       && prep_live.epoch == job_q.pair.epoch && (paid_shape || failed_shape);
    wire prep_rsp_fire = prep_rsp_valid && prep_rsp_ready;

    wire tile_bind_ready, tile_rsp_valid;
    wire [31:0] tile_rsp_epoch;
    wire tile_rsp_success;
    wire [1:0][31:0] tile_rsp_member_seq;
    wire [1:0][2:0] tile_rsp_member_kind;
    wire [1:0][7:0] tile_rsp_member_status;
    wire [1:0][31:0] tile_rsp_member_bytes;
    wire [1:0] tile_rsp_member_projected;
    wire [TAG_WIDTH-1:0] tile_rsp_raw_tag;
    wire [2:0] tile_rsp_raw_publish_status;
    wire [7:0] tile_rsp_raw_publish_committed_bytes;
    wire tile_rsp_raw_fetch_valid;
    wire [2:0] tile_rsp_raw_fetch_status;
    wire [1:0] tile_rsp_raw_fetch_meta_beats;
    wire tile_rsp_raw_fetch_corrected;
    wire tile_rsp_raw_child_valid;
    wire [2:0] tile_rsp_raw_agg_cta_mask;
    wire [2:0] tile_rsp_raw_agg_notified_mask;
    wire [1:0] tile_rsp_raw_agg_outcome;
    wire [3:0] tile_rsp_raw_agg_status;
    wire [2:0] tile_rsp_raw_agg_codec_status;
    wire [2:0][COUNT_WIDTH-1:0] tile_rsp_raw_agg_bytes;
    wire tile_rsp_raw_lease_protocol_fault;
    wire tile_bind_valid = !reset && state_q == S_BIND_OFFER && (bind_offer_held_q || new_offer_ok);
    wire group_identity = lease_active && lease_epoch == job_q.pair.epoch && lease_member_seq == job_q.pair.seq;
    wire group_match = group_identity && tile_rsp_epoch == job_q.pair.epoch && tile_rsp_raw_tag == job_q.pair.epoch
                    && tile_rsp_member_seq == job_q.pair.seq;
    assign rsp_group_valid = !reset && state_q == S_GROUP && tile_rsp_valid && group_match;
    wire tile_rsp_ready = rsp_group_valid && rsp_ready;
    wire tile_rsp_fire = tile_rsp_valid && tile_rsp_ready;

    // Preserve the real response and do not acknowledge P66 independently
    // of the host. Separate sticky diagnostics never change a held receipt.
    assign rsp_valid = !reset && (state_q == S_PREP_RESULT || rsp_group_valid);
    assign rsp_epoch = rsp_group_valid ? tile_rsp_epoch : job_q.pair.epoch;
    assign rsp_status = rsp_group_valid ? (tile_rsp_success ? GROUP_OK : GROUP_FAIL) : prep_status_q;
    assign rsp_prep_valid = rsp_valid && prep_seen_q;
    assign rsp_prep_epoch = prep_q.epoch;
    assign rsp_prep_error = prep_q.error_code;
    assign rsp_prep_publish = prep_q.published;
    assign rsp_prep_layout_version = prep_q.layout;
    assign rsp_prep_b_base = prep_q.b_base;
    assign rsp_prep_b_bytes = prep_q.b_bytes;
    assign rsp_prep_mx_b_base = prep_q.mx_b_base;
    assign rsp_prep_mx_b_bytes = prep_q.mx_b_bytes;
    assign rsp_prep_read_corrected = prep_q.corrected;
    assign rsp_success = rsp_group_valid ? tile_rsp_success : '0;
    assign rsp_member_seq = rsp_group_valid ? tile_rsp_member_seq : '0;
    assign rsp_member_kind = rsp_group_valid ? tile_rsp_member_kind : '0;
    assign rsp_member_status = rsp_group_valid ? tile_rsp_member_status : '0;
    assign rsp_member_bytes = rsp_group_valid ? tile_rsp_member_bytes : '0;
    assign rsp_member_projected = rsp_group_valid ? tile_rsp_member_projected : '0;
    assign rsp_raw_tag = rsp_group_valid ? tile_rsp_raw_tag : '0;
    assign rsp_raw_publish_status = rsp_group_valid ? tile_rsp_raw_publish_status : '0;
    assign rsp_raw_publish_committed_bytes = rsp_group_valid ? tile_rsp_raw_publish_committed_bytes : '0;
    assign rsp_raw_fetch_valid = rsp_group_valid ? tile_rsp_raw_fetch_valid : '0;
    assign rsp_raw_fetch_status = rsp_group_valid ? tile_rsp_raw_fetch_status : '0;
    assign rsp_raw_fetch_meta_beats = rsp_group_valid ? tile_rsp_raw_fetch_meta_beats : '0;
    assign rsp_raw_fetch_corrected = rsp_group_valid ? tile_rsp_raw_fetch_corrected : '0;
    assign rsp_raw_child_valid = rsp_group_valid ? tile_rsp_raw_child_valid : '0;
    assign rsp_raw_agg_cta_mask = rsp_group_valid ? tile_rsp_raw_agg_cta_mask : '0;
    assign rsp_raw_agg_notified_mask = rsp_group_valid ? tile_rsp_raw_agg_notified_mask : '0;
    assign rsp_raw_agg_outcome = rsp_group_valid ? tile_rsp_raw_agg_outcome : '0;
    assign rsp_raw_agg_status = rsp_group_valid ? tile_rsp_raw_agg_status : '0;
    assign rsp_raw_agg_codec_status = rsp_group_valid ? tile_rsp_raw_agg_codec_status : '0;
    assign rsp_raw_agg_bytes = rsp_group_valid ? tile_rsp_raw_agg_bytes : '0;
    assign rsp_raw_lease_protocol_fault = rsp_group_valid ? tile_rsp_raw_lease_protocol_fault : '0;

    wire retire_owned = state_q == S_RETIRE && scratch_q && group_identity
                     && (&lane_sealed) && (&member_owner_drained);
    // No stage owns a data completion in these states. ACT/PRE/REF do
    // not owe data. Observe a foreign accepted return now, not one cycle
    // later when the child sticky diagnostic is visible. This is not a
    // token scoreboard or a way to invalidate authorized in-flight work.
    wire no_phy_debt = state_q == S_IDLE || state_q == S_PUBLISH_OFFER || state_q == S_PUBLISH_CHECK
                    || state_q == S_BIND_OFFER || state_q == S_PREP_RESULT || state_q == S_RETIRE_CHECK;
    wire unexpected_idle_completion = no_phy_debt && (|(phy_cpl_valid & phy_cpl_ready));
    wire unexpected_unowned_drain = no_phy_debt && !lease_active && (|owner_drain_valid);
    assign fault_now = unexpected_idle_completion || unexpected_unowned_drain || guard_protocol_fault
                   || (|phy_protocol_fault) || (|refresh_overdue)
                   || tile_protocol_fault || group_protocol_fault || (|member_protocol_fault)
                   || (|mailbox_protocol_fault) || projector_protocol_fault || service_lease_protocol_fault
                   || publish_protocol_fault || fetch_protocol_fault || payload_guard_protocol_fault
                   || receiver_protocol_fault || dispatch_protocol_fault
                   || (|aperture_protocol_fault) || (|island_protocol_fault)
                   || (|control_protocol_fault) || (|drain_protocol_fault)
                   || (prep_rsp_valid && !prep_rsp_ready)
                   || (tile_rsp_valid && !rsp_group_valid)
                   || ((state_q == S_GROUP || state_q == S_RETIRE) && !group_identity)
                   || (group_retire_fire && !retire_owned)
                   || (state_q == S_RETIRE_CHECK && lease_active);
    assign cmd_ready = !reset && CONFIG_OK && state_q == S_IDLE && new_offer_ok
                    && (!context_ok || tile_bind_ready);
    wire cmd_fire = cmd_valid && cmd_ready;
    assign scratch_lease_active = !reset && scratch_q;
    assign scratch_lease_epoch = scratch_lease_active ? job_q.pair.epoch : '0;
    // The receipt and exact old group-retire edge are distinct. Release
    // is itself a later checked edge, never a new host admission edge.
    assign scratch_release_fire = !reset && state_q == S_RETIRE_CHECK && scratch_q
                               && !lease_active && new_offer_ok;
    assign busy = !reset && state_q != S_IDLE;
    assign quarantined = !reset && (service_protocol_fault || group_quarantined || state_q == S_PARKED
                                  || (state_q == S_PREP_RESULT && scratch_q));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            job_q <= '0;
            prep_q <= '0;
            scratch_q <= 1'b0;
            prep_seen_q <= 1'b0;
            prep_offer_held_q <= 1'b0;
            bind_offer_held_q <= 1'b0;
            prep_status_q <= BAD_SCOPE;
            service_protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                service_protocol_fault <= 1'b1;
            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    job_q <= candidate;
                    prep_q <= '0;
                    scratch_q <= context_ok;
                    prep_seen_q <= 1'b0;
                    prep_status_q <= BAD_SCOPE;
                    state_q <= context_ok ? S_PUBLISH_OFFER : S_PREP_RESULT;
                end
                S_PUBLISH_OFFER: if (!prep_cmd_valid) begin
                    prep_status_q <= SERVICE_PROTOCOL;
                    state_q <= S_PREP_RESULT;
                end else if (prep_cmd_ready) begin
                    prep_offer_held_q <= 1'b0;
                    state_q <= S_PUBLISH_WAIT;
                end else begin
                    prep_offer_held_q <= 1'b1;
                end
                S_PUBLISH_WAIT: if (prep_rsp_fire) begin
                    prep_q <= prep_live;
                    prep_seen_q <= 1'b1;
                    state_q <= S_PUBLISH_CHECK;
                end
                S_PUBLISH_CHECK: if (!new_offer_ok) begin
                    prep_status_q <= SERVICE_PROTOCOL;
                    state_q <= S_PREP_RESULT;
                end else if (!prep_q.published) begin
                    prep_status_q <= PREP_FAIL;
                    state_q <= S_PREP_RESULT;
                end else begin
                    // Exact type/identity/length matching was required to
                    // accept the old publisher receipt in the first place.
                    state_q <= S_BIND_OFFER;
                end
                S_BIND_OFFER: if (!tile_bind_valid) begin
                    prep_status_q <= SERVICE_PROTOCOL;
                    state_q <= S_PREP_RESULT;
                end else if (tile_bind_ready) begin
                    bind_offer_held_q <= 1'b0;
                    state_q <= S_GROUP;
                end else begin
                    bind_offer_held_q <= 1'b1;
                end
                S_GROUP: if (tile_rsp_fire)
                    state_q <= tile_rsp_success ? S_RETIRE : S_PARKED;
                S_RETIRE: if (group_retire_fire)
                    state_q <= retire_owned ? S_RETIRE_CHECK : S_PARKED;
                S_RETIRE_CHECK: if (scratch_release_fire) begin
                    scratch_q <= 1'b0;
                    state_q <= S_IDLE;
                end else begin
                    state_q <= S_PARKED;
                end
                S_PREP_RESULT: if (rsp_ready)
                    state_q <= (scratch_q || !new_offer_ok) ? S_PARKED : S_IDLE;
                S_PARKED: begin end
                default: begin
                    state_q <= S_PARKED;
                    service_protocol_fault <= 1'b1;
                end
            endcase
        end
    end

    `SCOPE_IO_SWITCH (1);

    // Slots 0..4 retain the stock B publisher's client-local tags; slots
    // 5..7 are stock pair write/fetch/payload. The guard owns arbitration,
    // same-beat ordering, masked RMW, corrected reads and matching returns.
    wire [7:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [7:0] guard_rsp_corrected, guard_rsp_error;
    wire [1:0] guard_req_op [8], guard_rsp_op [8];
    wire [24:0] guard_req_beat [8];
    wire [7:0] guard_req_tag [8], guard_rsp_tag [8];
    wire [511:0] guard_req_data [8], guard_rsp_data [8];
    wire [63:0] guard_req_strobe [8];

    wire [2:0][1:0] group_req_op, group_rsp_op;
    wire [2:0][24:0] group_req_beat;
    wire [2:0][7:0] group_req_tag, group_rsp_tag;
    wire [2:0][511:0] group_req_data, group_rsp_data;
    wire [2:0][63:0] group_req_strobe;
    for (genvar r = 0; r < 3; ++r) begin : g_group_guard
        localparam integer C = 5 + r;
        assign guard_req_op[C] = group_req_op[r];
        assign guard_req_beat[C] = group_req_beat[r];
        assign guard_req_tag[C] = group_req_tag[r];
        assign guard_req_data[C] = group_req_data[r];
        assign guard_req_strobe[C] = group_req_strobe[r];
        assign group_rsp_op[r] = guard_rsp_op[C];
        assign group_rsp_tag[r] = guard_rsp_tag[C];
        assign group_rsp_data[r] = guard_rsp_data[C];
    end

    VX_de_fp4_b_publish #(
        .NATIVE_ADDR_BITS(25), .CLIENT_TAG_BITS(8), .JOB_TAG_BITS(32), .ENABLE_MULTI_SHAPE(1'b1)
    ) u_b_publish (
        .clk, .reset, .cmd_valid(prep_cmd_valid), .cmd_ready(prep_cmd_ready), .cmd_tag(job_q.pair.epoch),
        .cmd_n_columns(16'd8), .cmd_logical_k(16'd32),
        .cmd_source_base(job_q.source_addr), .cmd_input_bytes(job_q.source_bytes),
        .cmd_b_base(IMAGE_BASE[30:0]), .cmd_b_capacity(B_BYTES),
        .cmd_raw_scale_base(SCALE_SCRATCH_BASE[30:0]), .cmd_raw_scale_capacity(SCALE_BYTES),
        .cmd_mx_b_base(MX_B_BASE), .cmd_mx_b_capacity(MX_B_BYTES),
        .rsp_valid(prep_rsp_valid), .rsp_ready(prep_rsp_ready), .rsp_tag(prep_live.epoch),
        .rsp_error(prep_live.error_code), .rsp_publish(prep_live.published),
        .rsp_layout_version(prep_live.layout), .rsp_b_base(prep_live.b_base), .rsp_b_bytes(prep_live.b_bytes),
        .rsp_mx_b_base(prep_live.mx_b_base), .rsp_mx_b_bytes(prep_live.mx_b_bytes),
        .rsp_read_corrected(prep_live.corrected),
        .guard_req_valid(guard_req_valid[4:0]), .guard_req_ready(guard_req_ready[4:0]),
        .guard_req_op(guard_req_op[0:4]), .guard_req_beat(guard_req_beat[0:4]),
        .guard_req_tag(guard_req_tag[0:4]), .guard_req_data(guard_req_data[0:4]),
        .guard_req_strobe(guard_req_strobe[0:4]),
        .guard_rsp_valid(guard_rsp_valid[4:0]), .guard_rsp_ready(guard_rsp_ready[4:0]),
        .guard_rsp_op(guard_rsp_op[0:4]), .guard_rsp_tag(guard_rsp_tag[0:4]),
        .guard_rsp_data(guard_rsp_data[0:4]), .guard_rsp_corrected(guard_rsp_corrected[4:0]),
        .guard_rsp_error(guard_rsp_error[4:0])
    );

    VX_dxa_v2_rv64_guarded_role_pair_tile #(
        .INSTANCE_ID(INSTANCE_ID), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT), .RESIDENT_WID(RESIDENT_WID),
        .ADDR_WIDTH(32), .DIM_WIDTH(8), .GUARD_TAG_WIDTH(8), .DE_HISTORY_BYTES(512)
    ) u_tile (
        `SCOPE_IO_BIND(0)
        .clk, .reset,
`ifdef PERF_ENABLE
        .sysmem_perf,
`endif
        .bind_valid(tile_bind_valid), .bind_ready(tile_bind_ready),
        .bind_epoch(tile_job.epoch), .bind_seq(tile_job.seq), .bind_phase(tile_job.phase),
        .bind_pc(tile_job.pc), .bind_entry(tile_job.entry),
        .bind_desc_addr(DESCRIPTOR_BASE), .bind_desc_window_base(DESCRIPTOR_BASE),
        .bind_desc_window_end(32'(DESCRIPTOR_END)), .bind_payload_window_base(IMAGE_BASE),
        .bind_payload_window_end(32'(IMAGE_END)),
        .bind_lmem_base(LMEM_BASE), .bind_lmem_window_base(COUNT_WIDTH'(LMEM_BASE)),
        .bind_lmem_window_end(COUNT_WIDTH'(LMEM_END)),
        .bind_rank(3'd1), .bind_elem_log2(2'd3), .bind_source_base(IMAGE_BASE),
        .bind_shape(BOUND_ELEMENTS), .bind_extent(BOUND_ELEMENTS), .bind_origin('0),
        .bind_strides(BOUND_STRIDES), .bind_expected_bytes(COUNT_WIDTH'(IMAGE_BYTES)),
        .bind_oob_fill(64'd0), .bind_swizzle(2'd0), .bind_im2col(1'b0),
        .bind_batch(8'd0), .bind_step('0), .bind_dilation('0),
        .bind_pad('0), .bind_decompress(1'b0), .bind_codec(2'd0), .bind_input_bytes(32'd0),
        .icache_bus_if, .ordinary_bus_if, .dcr_bus_if, .ordinary_path_empty, .ordinary_owner_drained,
        .instruction_owner_drained, .dma_owner_drained, .control_owner_drained,
        .guard_req_valid(guard_req_valid[7:5]), .guard_req_ready(guard_req_ready[7:5]),
        .guard_req_op(group_req_op), .guard_req_beat(group_req_beat), .guard_req_tag(group_req_tag),
        .guard_req_data(group_req_data), .guard_req_strobe(group_req_strobe),
        .guard_rsp_valid(guard_rsp_valid[7:5]), .guard_rsp_ready(guard_rsp_ready[7:5]),
        .guard_rsp_op(group_rsp_op), .guard_rsp_tag(group_rsp_tag), .guard_rsp_data(group_rsp_data),
        .guard_rsp_corrected(guard_rsp_corrected[7:5]), .guard_rsp_error(guard_rsp_error[7:5]),
        .program_ack_allow, .txbar_allow,
        .owner_drain_valid, .owner_drain_ready, .owner_drain_epoch, .owner_drain_seq,
        .rsp_valid(tile_rsp_valid), .rsp_ready(tile_rsp_ready), .rsp_epoch(tile_rsp_epoch),
        .rsp_success(tile_rsp_success), .rsp_member_seq(tile_rsp_member_seq),
        .rsp_member_kind(tile_rsp_member_kind), .rsp_member_status(tile_rsp_member_status),
        .rsp_member_bytes(tile_rsp_member_bytes), .rsp_member_projected(tile_rsp_member_projected),
        .rsp_raw_tag(tile_rsp_raw_tag), .rsp_raw_publish_status(tile_rsp_raw_publish_status),
        .rsp_raw_publish_committed_bytes(tile_rsp_raw_publish_committed_bytes),
        .rsp_raw_fetch_valid(tile_rsp_raw_fetch_valid),
        .rsp_raw_fetch_status(tile_rsp_raw_fetch_status),
        .rsp_raw_fetch_meta_beats(tile_rsp_raw_fetch_meta_beats),
        .rsp_raw_fetch_corrected(tile_rsp_raw_fetch_corrected),
        .rsp_raw_child_valid(tile_rsp_raw_child_valid),
        .rsp_raw_agg_cta_mask(tile_rsp_raw_agg_cta_mask),
        .rsp_raw_agg_notified_mask(tile_rsp_raw_agg_notified_mask),
        .rsp_raw_agg_outcome(tile_rsp_raw_agg_outcome), .rsp_raw_agg_status(tile_rsp_raw_agg_status),
        .rsp_raw_agg_codec_status(tile_rsp_raw_agg_codec_status),
        .rsp_raw_agg_bytes(tile_rsp_raw_agg_bytes),
        .rsp_raw_lease_protocol_fault(tile_rsp_raw_lease_protocol_fault), .lease_active, .lease_epoch,
        .lease_member_seq, .member_admitted, .member_claimed, .member_program_acked,
        .member_owner_drained, .member_expect_applied, .member_arrive_applied, .member_wait_applied,
        .member_txbar_applied, .member_quarantined, .member_settled, .group_quarantined,
        .group_retire_fire, .group_protocol_fault, .member_protocol_fault, .mailbox_protocol_fault,
        .projector_protocol_fault, .service_lease_protocol_fault, .publish_protocol_fault,
        .fetch_protocol_fault, .payload_guard_protocol_fault, .receiver_protocol_fault,
        .dispatch_protocol_fault, .payload_hbm_corrected_pulse, .kmu_busy, .kmu_admit_fire, .core_busy,
        .lsu_busy, .dcache_path_empty, .instruction_path_idle, .dma_path_idle,
        .island_transport_drained, .lane_sealed, .owner_drain_fire, .legacy_dxa_req_valid,
        .legacy_dxa_req_ready, .legacy_txbar_valid, .legacy_txbar_ready, .legacy_txbar_addr,
        .legacy_txbar_done, .global_wctl_offer, .global_fabric_req_valid, .aperture_protocol_fault,
        .island_protocol_fault, .control_protocol_fault, .drain_protocol_fault, .tile_protocol_fault
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(8), .CHANNELS(2), .BANKS(8), .GROUPS(4), .ROW_BITS(15), .COL_BITS(6),
        .DATA_BITS(512), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8), .GUARD_DEPTH(8),
        .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_guarded (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (unexpected_idle_completion || unexpected_unowned_drain) |-> !cmd_ready && !scratch_release_fire
            && (!prep_cmd_valid || prep_offer_held_q) && (!tile_bind_valid || bind_offer_held_q));
    assert property (@(posedge clk) disable iff (reset)
        (unexpected_idle_completion || unexpected_unowned_drain) |=> service_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        prep_rsp_fire |=> prep_seen_q && $stable(scratch_lease_epoch));
    assert property (@(posedge clk) disable iff (reset)
        $rose(tile_bind_valid) |-> $past(state_q == S_PUBLISH_CHECK && prep_seen_q
            && prep_q.published && new_offer_ok));
    assert property (@(posedge clk) disable iff (reset)
        tile_bind_valid |-> scratch_q && prep_seen_q && prep_q.epoch == job_q.pair.epoch
            && prep_q.error_code == 0 && prep_q.published && prep_q.layout == 8'd1
            && prep_q.b_base == IMAGE_BASE[30:0] && prep_q.b_bytes == B_BYTES
            && prep_q.mx_b_base == MX_B_BASE && prep_q.mx_b_bytes == MX_B_BYTES);
    assert property (@(posedge clk) disable iff (reset)
        prep_cmd_valid && !prep_cmd_ready |=> prep_cmd_valid && $stable(job_q));
    assert property (@(posedge clk) disable iff (reset)
        tile_bind_valid && !tile_bind_ready |=> tile_bind_valid && $stable(job_q.pair));
    assert property (@(posedge clk) disable iff (reset)
        (state_q == S_PREP_RESULT && scratch_q) |-> !tile_bind_valid && !scratch_release_fire);
    assert property (@(posedge clk) disable iff (reset)
        scratch_lease_active && !scratch_release_fire |=> scratch_lease_active && $stable(scratch_lease_epoch));
    assert property (@(posedge clk) disable iff (reset)
        scratch_release_fire |-> !cmd_ready && $past(group_retire_fire && retire_owned));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_epoch, rsp_status, rsp_prep_valid, prep_q, rsp_group_valid,
                 rsp_success, rsp_member_seq, rsp_member_kind, rsp_member_status, rsp_member_bytes,
                 rsp_member_projected, rsp_raw_tag, rsp_raw_publish_status, rsp_raw_publish_committed_bytes,
                 rsp_raw_fetch_valid, rsp_raw_fetch_status, rsp_raw_fetch_meta_beats,
                 rsp_raw_fetch_corrected, rsp_raw_child_valid, rsp_raw_agg_cta_mask,
                 rsp_raw_agg_notified_mask, rsp_raw_agg_outcome, rsp_raw_agg_status,
                 rsp_raw_agg_codec_status, rsp_raw_agg_bytes, rsp_raw_lease_protocol_fault}));
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid[4:0]) |-> scratch_q && state_q == S_PUBLISH_WAIT && !lease_active);
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid[7:5]) |-> scratch_q && group_identity && (state_q == S_GROUP || state_q == S_RETIRE));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[0] |-> guard_req_op[0] == 2'd0
            && (33'(guard_req_beat[0]) << 6) >= {1'b0, SOURCE_WINDOW_BASE}
            && (33'(guard_req_beat[0]) << 6) < {1'b0, SOURCE_WINDOW_END});
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[1] |-> guard_req_op[1] == 2'd1
            && (guard_req_beat[1] == IMAGE_BASE[30:6] || guard_req_beat[1] == IMAGE_BASE[30:6] + 25'd1)
            && $countones(guard_req_strobe[1]) == 16);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[2] |-> guard_req_op[2] == 2'd1 && guard_req_beat[2] == SCALE_SCRATCH_BASE[30:6]
            && guard_req_strobe[2][63:8] == '0 && $onehot(guard_req_strobe[2][7:0]));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[3] |-> guard_req_op[3] == 2'd0 && guard_req_beat[3] == SCALE_SCRATCH_BASE[30:6]);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[4] |-> guard_req_op[4] == 2'd1 && guard_req_beat[4] == MX_B_BASE[30:6]
            && guard_req_strobe[4] == 64'h00000000ffffffff);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[5] |-> guard_req_op[5] == 2'd1 && (&guard_req_strobe[5])
            && (guard_req_beat[5] == DESCRIPTOR_BASE[30:6] || guard_req_beat[5] == DESCRIPTOR_BASE[30:6] + 25'd1));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[6] |-> guard_req_op[6] == 2'd0
            && (guard_req_beat[6] == DESCRIPTOR_BASE[30:6] || guard_req_beat[6] == DESCRIPTOR_BASE[30:6] + 25'd1));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[7] |-> guard_req_op[7] == 2'd0
            && guard_req_beat[7] >= IMAGE_BASE[30:6] && guard_req_beat[7] <= IMAGE_BASE[30:6] + 25'd2);
`endif
endmodule
