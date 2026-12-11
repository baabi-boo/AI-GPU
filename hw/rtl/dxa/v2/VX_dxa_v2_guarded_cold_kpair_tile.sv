// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Fixed, optional RV64 K-pair cold tile. The production composition owns
// the real stock guard, stock TMEM, and all authority links. Externally
// visible phase indicators are not substitutes for paying the typed reports.
module VX_dxa_v2_guarded_cold_kpair_tile
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter bit ALLOW_VERIFIED_READ_ERROR_CLOSE = 1'b0,
    parameter bit ALLOW_EXPORT_WRITE_MEDIA_CLOSE = 1'b0,
    parameter bit ENABLE_HOST_RESULT = 1'b0,
    parameter bit ENABLE_PAID_LEASE_RETIRE = 1'b0,
    parameter bit ENABLE_PAID_SOURCE_RETIRE = 1'b0,
    parameter bit ENABLE_PAID_BOOT_REARM = 1'b0,
    parameter bit ENABLE_SECOND_STOCK_LEASE = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_SLOT = 1'b0,
    parameter bit REQUIRE_IMPORT_WRITE_ORIGIN = 1'b0,
    parameter integer RAW_RECORD_PROFILE = 0,
    localparam integer ADDR_WIDTH = 48
) (
    input  wire clk,
    input  wire reset,
    output wire allocation_live,

    // Cold source provision. The stock report has the original READY input.
    input  wire phy_platform_ready,
    input  wire boot_start_valid,
    output wire boot_start_ready,
    input  wire [31:0] boot_start_id,
    input  wire boot_data_valid,
    output wire boot_data_ready,
    input  wire [31:0] boot_data_id, boot_data_addr,
    input  wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,
    output wire boot_rsp_valid,
    input  wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,
    output wire source_open,
    input wire rearm_request_valid,
    input wire [31:0] rearm_retired_id,
    output wire rearm_request_ready,
    output wire second_boot_lifetime,
    output wire second_stock_lease_confirmed,
    output wire [31:0] second_stock_lease_prepare_id, second_stock_lease_boot_id,

    // Fixed stock TMEM setup: the cookie is distinct from the job epoch.
    input  wire prepare_valid,
    output wire prepare_ready,
    input  wire [31:0] prepare_id,
    output wire prepare_rsp_valid,
    input  wire prepare_rsp_ready,
    output wire [31:0] prepare_rsp_id,
    output wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen,
    output wire tmem_status_e prepare_rsp_alloc_status, prepare_rsp_query_status,


    input  wire import_valid,
    output wire import_ready,
    input  wire [TMEM_TAG_W-1:0] import_tag,
    input  wire [31:0] import_epoch,
    input  wire [ADDR_WIDTH-1:0] import_base,
    input  wire [31:0] import_bytes,

    output wire result_valid,
    input  wire result_ready,
    output wire [TMEM_TAG_W-1:0] result_tag,
    output wire [31:0] result_epoch,
    output wire [1:0] result_status, result_de_status,
    output wire result_de_paid,
    output wire [2:0] result_gzip_status, result_raw_error,
    output wire result_source_prefix_corrected,
    output wire [1:0] result_tmem_paid, result_row_qualified,
    output wire tmem_status_e [1:0] result_tmem_status,
    output wire [1:0][7:0] result_write_mask,
    output wire published,
    output wire [31:0] published_epoch,

    input  wire compute_valid,
    output wire compute_ready,
    input  wire [31:0] compute_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] compute_desc_id,

    output wire write_rsp_valid,
    input  wire write_rsp_ready,
    output wire [31:0] write_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] write_rsp_desc_id,
    output wire [1:0] write_rsp_status,
    output wire write_rsp_tile_paid,
    output wire [1:0] write_rsp_tile_status,
    output wire tcu_v2_fp_flags_t write_rsp_tile_flags,
    output wire [1:0] write_rsp_tile_ld_paid,
    output wire tmem_status_e [1:0] write_rsp_tile_ld_status,
    output wire [1:0] write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue,
    output wire [1:0] write_rsp_tile_uop_paid,
    output wire write_rsp_tile_array_paid,
    output wire write_rsp_st_paid,
    output wire tmem_status_e write_rsp_st_status,
    output wire [7:0] write_rsp_write_mask,

    input  wire auth_valid,
    output wire auth_ready,
    input  wire [31:0] auth_epoch,
    output wire auth_rsp_valid,
    input  wire auth_rsp_ready,
    output wire [31:0] auth_rsp_epoch,
    output wire [7:0] auth_rsp_tag,
    output wire [1:0] auth_rsp_status,
    output wire auth_rsp_cfg_paid,
    output wire [1:0] auth_rsp_cfg_status,
    output wire dest_grant_live,

    input  wire export_cmd_valid,
    output wire export_cmd_ready,
    input  wire [31:0] export_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] export_cmd_desc_id,
    input  wire [7:0] export_cmd_tag,
    output wire export_rsp_valid,
    input  wire export_rsp_ready,
    output wire [31:0] export_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] export_rsp_desc_id,
    output wire [7:0] export_rsp_tag,
    output wire [63:0] export_rsp_dst,
    output wire [2:0] export_rsp_status,
    output wire [6:0] export_rsp_verified_bytes,
    output wire export_rsp_read_paid,
    output wire [1:0] export_rsp_read_status,
    output wire export_rsp_ld_paid,
    output wire tmem_status_e export_rsp_ld_status,
    output wire [7:0] export_rsp_ld_lane_mask,
    output wire export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue,
    output wire export_rsp_write_paid,
    output wire [2:0] export_rsp_write_status,
    output wire export_rsp_write_error, export_rsp_write_corrected,

    output wire write_close_complete,
    input  wire verify_cmd_valid,
    output wire verify_cmd_ready,
    input  wire [31:0] verify_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] verify_cmd_desc_id,
    input  wire [7:0] verify_cmd_export_tag, verify_cmd_tag,
    output wire verify_rsp_valid,
    input  wire verify_rsp_ready,
    output wire [31:0] verify_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] verify_rsp_desc_id,
    output wire [7:0] verify_rsp_export_tag, verify_rsp_tag,
    output wire [63:0] verify_rsp_dst,
    output wire [2:0] verify_rsp_status,
    output wire [6:0] verify_rsp_verified_bytes,
    output wire verify_rsp_cfg_paid,
    output wire [1:0] verify_rsp_cfg_status,
    output wire verify_rsp_read_paid,
    output wire [2:0] verify_rsp_read_status,
    output wire verify_rsp_read_error, verify_rsp_read_corrected,

    // Native modeled memory boundary. No application-facing raw guard port.
    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire protocol_fault,

    output wire host_result_valid,
    input  wire host_result_ready,
    output wire [31:0] host_result_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] host_result_desc_id,
    output wire [7:0] host_result_export_tag, host_result_verify_tag,
    output wire [63:0] host_result_dst,
    output wire [511:0] host_result_payload,
    output wire host_result_protocol_fault,
    input wire auth_secondary_slot,

    input wire [31:0] import_expected_crc32,
    output wire result_verified_raw_codec_paid,
    output wire [2:0] result_verified_raw_codec_status,
    output wire result_verified_raw_decoder_paid,
    output wire [2:0] result_verified_raw_decoder_status,

    input wire [1:0] import_codec,
    input wire import_crc_present,
    output wire [1:0] result_record_codec,

    output wire lease_retire_rsp_valid,
    input wire lease_retire_rsp_ready,
    output wire [31:0] lease_retire_rsp_id, lease_retire_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] lease_retire_rsp_desc,
    output wire [1:0] lease_retire_rsp_status, lease_retire_rsp_stock_seen,

    output wire source_retire_rsp_valid,
    input wire source_retire_rsp_ready,
    output wire [31:0] source_retire_rsp_boot_id, source_retire_rsp_epoch
);
    wire [63:0] auth_span_base, auth_span_end, booked_destination;
    wire result_slot_protocol_fault;
    wire st_req_valid, st_req_ready, st_ack_valid, st_ack_ready;
    wire ld_valid, ld_ready, ld_rsp_valid, ld_rsp_ready;
    tile_store_t st_req;
    tile_store_ack_t st_ack;
    tile_load_t ld_req;
    tile_load_rsp_t ld_rsp;
    tile_full_commit_t full_write_commit;
    tile_commit_origin_t full_write_origin;
    wire bounds_fault, deadlock_fault, lease_protocol_fault, cold_protocol_fault, cold_import_identity_fault;
    wire route_fault, import_protocol_fault, compute_protocol_fault, retirement_protocol_fault;
    wire grant_protocol_fault, export_protocol_fault, close_identity_fault, verify_protocol_fault;

    wire [4:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [4:0][1:0] guard_req_op, guard_rsp_op;
    wire [4:0][24:0] guard_req_beat;
    wire [4:0][7:0] guard_req_tag, guard_rsp_tag;
    wire [4:0][511:0] guard_req_data, guard_rsp_data;
    wire [4:0][63:0] guard_req_strobe;
    wire [4:0] guard_rsp_corrected, guard_rsp_error;
    wire [2:0] guard_protocol_fault;
    wire [1:0] phy_protocol_fault, refresh_overdue;
    wire backend_fault, source_protocol_fault;
    wire [1:0] req_op [5], rsp_op [5];
    wire [24:0] req_beat [5];
    wire [7:0] req_tag [5], rsp_tag [5];
    wire [511:0] req_data [5], rsp_data [5];
    wire [63:0] req_strobe [5];
    for (genvar c=0;c<5;++c) begin : g_guard
        assign req_op[c]=guard_req_op[c];
        assign req_beat[c]=guard_req_beat[c];
        assign req_tag[c]=guard_req_tag[c];
        assign req_data[c]=guard_req_data[c];
        assign req_strobe[c]=guard_req_strobe[c];
        assign guard_rsp_op[c]=rsp_op[c];
        assign guard_rsp_tag[c]=rsp_tag[c];
        assign guard_rsp_data[c]=rsp_data[c];
    end
    // Only independent memory/PHY evidence feeds the cold provider.
    // The outward advisory OR is never fed back into an owner.
    wire memory_fabric_fault = backend_fault || (|phy_protocol_fault) || (|refresh_overdue);
    wire tmem_path_fault = bounds_fault || deadlock_fault || lease_protocol_fault
        || cold_protocol_fault || cold_import_identity_fault;
    wire independent_job_fault = result_slot_protocol_fault || memory_fabric_fault || tmem_path_fault
        || (|guard_protocol_fault) || route_fault || import_protocol_fault || compute_protocol_fault
        || retirement_protocol_fault || grant_protocol_fault || export_protocol_fault
        || close_identity_fault || verify_protocol_fault;
    wire base_protocol_fault = independent_job_fault || source_protocol_fault;

    VX_hbm3e_guarded_top #(.CLIENTS(5), .CLIENT_TAG_BITS(8)) u_memory (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault(backend_fault)
    );

    wire stock_prepare_ready, setup_scope_open, terminal_take, terminal_ready;
    wire [31:0] terminal_epoch;
    wire retire_valid, retire_ready, retire_drained, retire_rsp_valid, retire_rsp_ready;
    wire [31:0] retire_id, retire_rsp_id;
    wire [1:0] retire_rsp_status, retire_rsp_stock_seen;
    wire retire_fault, stock_boot_mount_fire;
    wire second_stock_valid, second_stock_ready, second_stock_fault;
    assign prepare_ready = setup_scope_open ? stock_prepare_ready : second_stock_ready;
    assign protocol_fault = base_protocol_fault || retire_fault || second_stock_fault;

    if (ENABLE_SECOND_STOCK_LEASE) begin : g_second_lease
        if (!ENABLE_PAID_BOOT_REARM) begin : g_bad_options
            initial $fatal(1, "a second stock lease needs the paid second boot");
        end
        wire first_stock_close_paid = lease_retire_rsp_valid && lease_retire_rsp_ready
            && (lease_retire_rsp_status === 2'd0) && (lease_retire_rsp_stock_seen === 2'b11);
        // The stock owner's bad-setup output can depend on our request.
        // It gates that owner itself on the current edge and reaches this
        // observer after the edge; independent fabric faults veto now.
        logic stock_fault_q;
        always_ff @(posedge clk)
            if (reset) stock_fault_q <= 1'b0;
            else stock_fault_q <= stock_fault_q || lease_protocol_fault || retire_fault
                || cold_protocol_fault || cold_import_identity_fault;
        VX_dxa_v2_second_stock_lease_authority u_second (
            .clk, .reset, .independent_fault(stock_fault_q || memory_fabric_fault
                || (|guard_protocol_fault) || host_result_protocol_fault),
            .first_close_paid(first_stock_close_paid), .first_close_id(lease_retire_rsp_id),
            .second_boot_paid(second_boot_lifetime && stock_boot_mount_fire), .second_boot_id(boot_rsp_id),
            .prepare_valid(prepare_valid && second_boot_lifetime), .prepare_id,
            .prepare_ready(second_stock_ready), .stock_prepare_valid(second_stock_valid),
            .stock_prepare_ready, .stock_allocation_live(allocation_live),
            .stock_prepare_rsp_paid(second_boot_lifetime && prepare_rsp_valid && prepare_rsp_ready),
            .stock_prepare_rsp_id(prepare_rsp_id), .stock_prepare_rsp_status(prepare_rsp_status),
            .stock_prepare_rsp_seen(prepare_rsp_stock_seen),
            .second_lease_confirmed(second_stock_lease_confirmed),
            .confirmed_prepare_id(second_stock_lease_prepare_id), .confirmed_boot_id(second_stock_lease_boot_id),
            .protocol_fault(second_stock_fault)
        );
    end else begin : g_first_lease_only
        assign {second_stock_valid, second_stock_ready, second_stock_fault,
                second_stock_lease_confirmed, second_stock_lease_prepare_id, second_stock_lease_boot_id} = '0;
        wire unused_boot_mount = &{1'b0,stock_boot_mount_fire};
    end

    VX_dxa_v2_stock_tmem_kpair_endpoint #(
        .ENABLE_LEASE_RELEASE(ENABLE_PAID_LEASE_RETIRE),
        .EXPORT_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN)
    ) u_stock (
        .clk, .reset, .prepare_valid((prepare_valid && setup_scope_open) || second_stock_valid), .prepare_ready(stock_prepare_ready), .prepare_id,
        .retire_valid, .retire_ready, .retire_id, .retire_drained, .retire_rsp_valid, .retire_rsp_ready,
        .retire_rsp_id, .retire_rsp_status, .retire_rsp_stock_seen,
        .prepare_rsp_valid, .prepare_rsp_ready, .prepare_rsp_id,
        .prepare_rsp_status, .prepare_rsp_stock_seen, .prepare_rsp_alloc_status, .prepare_rsp_query_status,
        .allocation_live, .lease_protocol_fault, .deadlock_fault, .bounds_fault,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp, .full_write_commit, .full_write_origin
    );

    wire import_job_valid, import_job_ready;
    wire [7:0] import_job_tag;
    wire [31:0] import_job_epoch, import_job_bytes, import_job_window_base, import_job_window_end;
    wire [47:0] import_job_base;

    wire source_retire_valid, source_retire_ready, source_retire_clients_idle, source_use_take;
    wire [31:0] source_retire_boot_id, source_retire_epoch, source_use_epoch;
    if (ENABLE_PAID_SOURCE_RETIRE && ENABLE_PAID_LEASE_RETIRE && ENABLE_HOST_RESULT) begin : g_source_close
        logic offered_q, spent_q;
        logic boot_paid_q;
        logic [31:0] boot_id_q, epoch_q;
        wire boot_accept = boot_rsp_valid && boot_rsp_ready && (boot_rsp_status === 4'd0) &&
                           (boot_rsp_committed_beats === 8'd3) && (boot_rsp_verified_beats === 8'd3) &&
                           (boot_rsp_fault_addr_valid === 1'b0);
        wire lease_accept = lease_retire_rsp_valid && lease_retire_rsp_ready &&
                            (lease_retire_rsp_status === 2'd0) && (lease_retire_rsp_stock_seen === 2'b11);
        assign source_retire_valid = offered_q;
        assign source_retire_boot_id = offered_q ? boot_id_q : '0;
        assign source_retire_epoch = offered_q ? epoch_q : '0;
        assign source_retire_clients_idle = ({guard_req_valid,guard_rsp_valid} === '0) &&
                                           !independent_job_fault && !host_result_protocol_fault && !retire_fault;
        assign source_use_take = import_job_valid && import_job_ready;
        assign source_use_epoch = import_job_epoch;
        always_ff @(posedge clk) begin
            if (reset) begin
                {offered_q,spent_q,boot_paid_q,boot_id_q,epoch_q} <= '0;
            end else begin
                if (boot_accept && !boot_paid_q) begin
                    boot_paid_q <= 1'b1;
                    boot_id_q <= boot_rsp_id;
                end
                if (lease_accept && boot_paid_q && !offered_q && !spent_q) begin
                    epoch_q <= lease_retire_rsp_epoch;
                    offered_q <= 1'b1;
                end else if (offered_q && source_retire_ready) begin
                    offered_q <= 1'b0;
                    spent_q <= 1'b1;
                end
            end
        end
    end else begin : g_no_source_close
        if (ENABLE_PAID_SOURCE_RETIRE) begin : g_invalid_tuple
            initial $fatal(1,"source retirement requires original host result and paid stock close");
        end
        assign {source_retire_valid,source_retire_boot_id,source_retire_epoch,source_retire_clients_idle,
                source_use_take,source_use_epoch} = '0;
        wire unused_source_retire_ready = &{1'b0,source_retire_ready};
    end

    wire rearm_transport_idle = ({guard_req_valid,guard_rsp_valid} === '0)
        && (!allocation_live && !published && !dest_grant_live && !host_result_valid)
        && (!independent_job_fault && !host_result_protocol_fault && !retire_fault);
    VX_dxa_v2_guarded_tensor_cold_source_service #(
        .ENABLE_PAID_SOURCE_RETIRE(ENABLE_PAID_SOURCE_RETIRE), .ENABLE_BOOT_REARM(ENABLE_PAID_BOOT_REARM)
    ) u_cold (
        .rearm_request_valid, .rearm_retired_id, .rearm_transport_idle, .rearm_request_ready, .second_boot_lifetime,
        .source_use_take, .source_use_epoch,
        .retire_valid(source_retire_valid), .retire_ready(source_retire_ready), .retire_boot_id(source_retire_boot_id),
        .retire_epoch(source_retire_epoch), .retire_job_paid(source_retire_valid), .retire_client_idle(source_retire_clients_idle),
        .retire_rsp_valid(source_retire_rsp_valid), .retire_rsp_ready(source_retire_rsp_ready),
        .retire_rsp_boot_id(source_retire_rsp_boot_id), .retire_rsp_epoch(source_retire_rsp_epoch),
        .clk, .reset, .phy_platform_ready,
        .fabric_protocol_fault(memory_fabric_fault),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_token,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .boot_start_valid, .boot_start_ready, .boot_start_id,
        .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data,
        .boot_next_addr, .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid,
        .boot_rsp_fault_addr, .boot_mount_fire(stock_boot_mount_fire), `UNUSED_PIN(boot_mounted), `UNUSED_PIN(boot_quarantined),
        `UNUSED_PIN(boot_protocol_fault), `UNUSED_PIN(boot_guard_active), `UNUSED_PIN(phy_witness_fault), `UNUSED_PIN(native_debt_clear),
        `UNUSED_PIN(source_prepared), .source_open, .protocol_fault(cold_protocol_fault),
        .guard_req_valid(guard_req_valid[4]),
        .guard_req_ready(guard_req_ready[4]),
        .guard_req_op(guard_req_op[4]),
        .guard_req_beat(guard_req_beat[4]),
        .guard_req_tag(guard_req_tag[4]),
        .guard_req_data(guard_req_data[4]),
        .guard_req_strobe(guard_req_strobe[4]),
        .guard_rsp_valid(guard_rsp_valid[4]),
        .guard_rsp_ready(guard_rsp_ready[4]),
        .guard_rsp_op(guard_rsp_op[4]),
        .guard_rsp_tag(guard_rsp_tag[4]),
        .guard_rsp_data(guard_rsp_data[4]),
        .guard_rsp_corrected(guard_rsp_corrected[4]),
        .guard_rsp_error(guard_rsp_error[4])
    );
    VX_dxa_v2_guarded_cold_import_gate u_admission (
        .clk, .reset, .source_open, .source_protocol_fault(cold_protocol_fault),
        // The old import certificate observes exactly one boot receipt.
        // Second boot is a host-visible proof, not an import authorization.
        .boot_rsp_valid(boot_rsp_valid && !second_boot_lifetime), .boot_rsp_ready,
        .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid,
        .import_valid, .import_ready, .import_tag, .import_epoch, .import_bytes, .import_base,
        .job_valid(import_job_valid), .job_ready(import_job_ready),
        .job_tag(import_job_tag), .job_epoch(import_job_epoch), .job_bytes(import_job_bytes),
        .job_base(import_job_base), .job_window_base(import_job_window_base),
        .job_window_end(import_job_window_end), .identity_fault(cold_import_identity_fault)
    );
    VX_dxa_v2_cold_result_slot #(.ENABLE_SECOND_SLOT(ENABLE_SECOND_RESULT_SLOT)) u_result_slot (
        .clk, .reset, .auth_valid, .auth_ready, .auth_epoch, .secondary_slot(auth_secondary_slot),
        .auth_base(auth_span_base), .auth_end(auth_span_end),
        `UNUSED_PIN(slot_booked), `UNUSED_PIN(booked_epoch),
        .booked_base(booked_destination), `UNUSED_PIN(booked_end),
        .protocol_fault(result_slot_protocol_fault)
    );

    if (ENABLE_PAID_LEASE_RETIRE && ENABLE_HOST_RESULT) begin : g_paid_retire
        logic terminal_closed_q, physical_quiet_q, base_fault_q, stock_retire_offer_q;
        logic [31:0] stock_retire_id_q;
        wire lower_offer, lower_drained;
        wire [31:0] observer_lower_id;
        wire physical_quiet = write_close_complete && (dest_grant_live === 1'b0) &&
            ({st_req_valid,st_ack_valid,ld_valid,ld_rsp_valid} === '0) && (full_write_commit.valid === '0);
        // Keep diagnostic flow one way: the observer can present a held
        // release without combinational feedback from its stock recipient.
        // The actual logical take also rechecks today's quiescence and scope.
        assign terminal_take = lower_offer && lower_drained && !terminal_closed_q && terminal_ready &&
                               physical_quiet && !base_protocol_fault && !host_result_protocol_fault;
        always_ff @(posedge clk) begin
            if (reset) begin
                terminal_closed_q <= 1'b0;
                physical_quiet_q <= 1'b0;
                base_fault_q <= 1'b0;
                stock_retire_offer_q <= 1'b0;
                stock_retire_id_q <= '0;
            end else begin
                physical_quiet_q <= physical_quiet;
                base_fault_q <= base_protocol_fault || host_result_protocol_fault;
                if (terminal_take) begin
                    terminal_closed_q <= 1'b1;
                    stock_retire_offer_q <= 1'b1;
                    stock_retire_id_q <= observer_lower_id;
                end else if (retire_ready && stock_retire_offer_q) begin
                    stock_retire_offer_q <= 1'b0;
                end
            end
        end
        assign retire_valid = stock_retire_offer_q;
        assign retire_id = stock_retire_offer_q ? stock_retire_id_q : '0;
        assign retire_drained = stock_retire_offer_q;
        VX_dxa_v2_paid_result_lease_retire #(.DESC_BITS(TCU_V2_DESC_ID_W)) u_owner (
            .clk,.reset,.independent_fault(base_fault_q),.backend_quiet(physical_quiet_q),
            .setup_scope_open,.setup_take(prepare_rsp_valid && prepare_rsp_ready && !second_boot_lifetime),
            .setup_id(prepare_rsp_id),.setup_status(prepare_rsp_status),.setup_stock_seen(prepare_rsp_stock_seen),
            .import_take(import_job_valid && import_job_ready),.import_epoch(import_job_epoch),
            .compute_take(compute_valid && compute_ready),.compute_epoch,.compute_desc(compute_desc_id),
            .result_take(host_result_valid && host_result_ready),.result_epoch(host_result_epoch),.result_desc(host_result_desc_id),
            .lower_valid(lower_offer),.lower_ready(retire_ready && stock_retire_offer_q),
            .lower_id(observer_lower_id),.lower_epoch(terminal_epoch),.lower_drained,
            .lower_rsp_valid(retire_rsp_valid),.lower_rsp_ready(retire_rsp_ready),.lower_rsp_id(retire_rsp_id),
            .lower_rsp_status(retire_rsp_status),.lower_rsp_stock_seen(retire_rsp_stock_seen),
            .rsp_valid(lease_retire_rsp_valid),.rsp_ready(lease_retire_rsp_ready),.rsp_id(lease_retire_rsp_id),
            .rsp_epoch(lease_retire_rsp_epoch),.rsp_desc(lease_retire_rsp_desc),.rsp_status(lease_retire_rsp_status),
            .rsp_stock_seen(lease_retire_rsp_stock_seen),.protocol_fault(retire_fault)
        );
    end else begin : g_no_paid_retire
        if (ENABLE_PAID_LEASE_RETIRE) begin : g_missing_result
            initial $fatal(1,"paid lease retirement requires the host result");
        end
        assign setup_scope_open = !ENABLE_PAID_LEASE_RETIRE;
        assign {terminal_take,terminal_epoch,retire_valid,retire_drained,retire_id,retire_rsp_ready,
                lease_retire_rsp_valid,lease_retire_rsp_id,lease_retire_rsp_epoch,lease_retire_rsp_desc,
                lease_retire_rsp_status,lease_retire_rsp_stock_seen,retire_fault} = '0;
        wire unused_retire = &{1'b0,terminal_ready,retire_ready,retire_rsp_valid,retire_rsp_id,
                                 retire_rsp_status,retire_rsp_stock_seen,lease_retire_rsp_ready};
    end

    VX_dxa_v2_guarded_kpair_export_service #(
        .ALLOW_VERIFIED_READ_ERROR_CLOSE(ALLOW_VERIFIED_READ_ERROR_CLOSE),
        .ALLOW_EXPORT_WRITE_MEDIA_CLOSE(ALLOW_EXPORT_WRITE_MEDIA_CLOSE),
        .ENABLE_HOST_RESULT(ENABLE_HOST_RESULT), .RAW_RECORD_PROFILE(RAW_RECORD_PROFILE),
        .REQUIRE_IMPORT_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN)
    ) u_export_service (
        .clk, .reset, .allocation_live, .tmem_protocol_fault(tmem_path_fault),
        .terminal_take, .terminal_epoch, .terminal_ready,
        .memory_protocol_fault(memory_fabric_fault), .import_valid(import_job_valid),
        .import_ready(import_job_ready), .import_tag(import_job_tag), .import_epoch(import_job_epoch),
        .import_base(import_job_base), .import_bytes(import_job_bytes),
        .import_window_base(import_job_window_base), .import_window_end(import_job_window_end),
        .source_terminal_allow(1'b1), .gzip_terminal_allow(1'b1), .record_terminal_allow(1'b1),
        .store_terminal_allow(1'b1), .result_valid, .result_ready, .result_tag, .result_epoch, .result_status,
        .import_codec, .import_crc_present, .result_record_codec,
        .import_expected_crc32, .result_verified_raw_codec_paid, .result_verified_raw_codec_status,
        .result_verified_raw_decoder_paid, .result_verified_raw_decoder_status,
        .result_de_status, .result_de_paid, .result_gzip_status, .result_raw_error,
        .result_source_prefix_corrected, .result_tmem_paid, .result_row_qualified, .result_tmem_status,
        .result_write_mask, .published, .published_epoch, `UNUSED_PIN(import_busy), `UNUSED_PIN(import_parked),
        .import_protocol_fault, .guard_req_valid(guard_req_valid[3:0]), .guard_req_ready(guard_req_ready[3:0]),
        .guard_req_op(guard_req_op[3:0]), .guard_req_beat(guard_req_beat[3:0]),
        .guard_req_tag(guard_req_tag[3:0]), .guard_req_data(guard_req_data[3:0]),
        .guard_req_strobe(guard_req_strobe[3:0]), .guard_rsp_valid(guard_rsp_valid[3:0]),
        .guard_rsp_ready(guard_rsp_ready[3:0]), .guard_rsp_op(guard_rsp_op[3:0]),
        .guard_rsp_tag(guard_rsp_tag[3:0]), .guard_rsp_data(guard_rsp_data[3:0]),
        .guard_rsp_corrected(guard_rsp_corrected[3:0]), .guard_rsp_error(guard_rsp_error[3:0]),
        .guard_protocol_fault, .source_protocol_fault, `UNUSED_PIN(write_destination_route),
        `UNUSED_PIN(readback_destination_route), .route_fault, .st_req_valid, .st_req_ready, .st_req,
        .st_ack_valid, .st_ack_ready, .st_ack, .full_write_commit, .full_write_origin, .ld_valid, .ld_ready, .ld_req,
        .ld_rsp_valid, .ld_rsp_ready, .ld_rsp, .compute_valid, .compute_ready, .tile_terminal_allow(1'b1),
        .write_store_terminal_allow(1'b1), .readback_terminal_allow(1'b1), .compute_epoch, .compute_desc_id,
        .ld_terminal_allow(1'b1), .array_terminal_allow(1'b1), .write_rsp_valid, .write_rsp_ready,
        .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status, .write_rsp_tile_paid, .write_rsp_tile_status,
        .write_rsp_tile_flags, .write_rsp_tile_ld_paid, .write_rsp_tile_ld_status, .write_rsp_tile_ld_ecc_ce,
        .write_rsp_tile_ld_ecc_ue, .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid, .write_rsp_st_paid,
        .write_rsp_st_status, .write_rsp_write_mask, `UNUSED_PIN(write_retired), `UNUSED_PIN(result_access),
        `UNUSED_PIN(compute_busy), `UNUSED_PIN(compute_parked), .compute_protocol_fault,
        `UNUSED_PIN(retirement_busy), `UNUSED_PIN(retirement_parked), .retirement_protocol_fault, .auth_valid,
        .auth_ready, .auth_epoch, .auth_base(auth_span_base), .auth_end(auth_span_end), .cfg_terminal_allow(1'b1),
        .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status, .auth_rsp_cfg_paid,
        .auth_rsp_cfg_status, .dest_grant_live, .grant_protocol_fault, .export_cmd_valid, .export_cmd_ready,
        .export_cmd_epoch, .export_cmd_desc_id, .export_cmd_tag, .export_cmd_dst(booked_destination),
        .read_terminal_allow(1'b1), .write_terminal_allow(1'b1), .export_rsp_valid, .export_rsp_ready,
        .export_rsp_epoch, .export_rsp_desc_id, .export_rsp_tag, .export_rsp_dst, .export_rsp_status,
        .export_rsp_verified_bytes, .export_rsp_read_paid, .export_rsp_read_status, .export_rsp_ld_paid,
        .export_rsp_ld_status, .export_rsp_ld_lane_mask, .export_rsp_ld_ecc_ce, .export_rsp_ld_ecc_ue,
        .export_rsp_write_paid, .export_rsp_write_status, .export_rsp_write_error, .export_rsp_write_corrected,
        `UNUSED_PIN(export_busy), `UNUSED_PIN(export_parked), .export_protocol_fault,
        .write_close_terminal_allow(1'b1), `UNUSED_PIN(write_close_busy), .write_close_complete,
        .close_identity_fault, .verify_cmd_valid, .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id,
        .verify_cmd_export_tag, .verify_cmd_tag, .verify_cmd_dst(booked_destination), .verify_cfg_terminal_allow(1'b1),
        .verify_read_terminal_allow(1'b1), .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch,
        .verify_rsp_desc_id, .verify_rsp_export_tag, .verify_rsp_tag, .verify_rsp_dst, .verify_rsp_status,
        .verify_rsp_verified_bytes, .verify_rsp_cfg_paid, .verify_rsp_cfg_status, .verify_rsp_read_paid,
        .verify_rsp_read_status, .verify_rsp_read_error, .verify_rsp_read_corrected, `UNUSED_PIN(verify_busy),
        `UNUSED_PIN(verify_parked), .verify_protocol_fault,
        .host_result_valid, .host_result_ready, .host_result_epoch, .host_result_desc_id,
        .host_result_export_tag, .host_result_verify_tag, .host_result_dst, .host_result_payload,
        .host_result_protocol_fault
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        second_boot_lifetime |-> !source_open && !import_ready && !published && !dest_grant_live
            && (ENABLE_SECOND_STOCK_LEASE || !allocation_live));
    assert property (@(posedge clk) disable iff (reset)
        second_stock_lease_confirmed |-> second_boot_lifetime && allocation_live && !prepare_ready);
`endif
endmodule
