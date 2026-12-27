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
    parameter bit ENABLE_SECOND_IMPORT = 1'b0,
    parameter bit ENABLE_SECOND_READBACK = 1'b0,
    parameter bit ENABLE_SECOND_COMPUTE = 1'b0,
    parameter bit ENABLE_SECOND_WRITEBACK = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_READBACK = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_AUTH = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_WRITE = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_SLOT = 1'b0,
    parameter bit REQUIRE_IMPORT_WRITE_ORIGIN = 1'b0,
    parameter integer RAW_RECORD_PROFILE = 0,
    parameter bit ENABLE_SECOND_RESULT_VERIFY = 1'b0,
    parameter bit ENABLE_SECOND_RESULT_WRITE_CLOSE = 1'b0,
    parameter bit ENABLE_SECOND_HOST_RESULT = 1'b0,
    parameter bit ENABLE_SECOND_TMEM_LEASE_RETIRE = 1'b0,
    parameter bit ENABLE_SECOND_SOURCE_WINDOWS = 1'b0,
    parameter bit ENABLE_SECOND_READ_FAILURE        = 1'b0,
    parameter bit ENABLE_SECOND_SOURCE_ERROR_REVOKE = 1'b0,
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


    // A distinct import-only context; neither first-job publication nor
    // its result slot may observe this second descriptor or receipt.
    input wire second_import_valid,
    output wire second_import_ready,
    input wire [7:0] second_import_tag,
    input wire [31:0] second_import_epoch, second_import_bytes,
    input wire [ADDR_WIDTH-1:0] second_import_base,
    input wire [1:0] second_import_codec,
    input wire second_import_crc_present,
    input wire [31:0] second_import_crc32,
    output wire second_import_rsp_valid,
    input wire second_import_rsp_ready,
    output wire [7:0] second_import_rsp_tag,
    output wire [31:0] second_import_rsp_epoch,
    output wire [1:0] second_import_rsp_status, second_import_tmem_paid,
    output wire [1:0][7:0] second_import_write_mask,
    output wire second_import_published,

    input wire second_readback_valid,
    output wire second_readback_ready,
    input wire [31:0] second_readback_epoch, second_readback_prepare_id,
    input wire [7:0] second_readback_tag,
    output wire second_readback_rsp_valid,
    input wire second_readback_rsp_ready,
    output wire [31:0] second_readback_rsp_epoch, second_readback_rsp_prepare_id,
    output wire [7:0] second_readback_rsp_tag,
    output wire [1:0] second_readback_rsp_status, second_readback_rsp_paid, second_readback_rsp_corrected,
    output wire [1023:0] second_readback_rsp_rows,

    input wire second_compute_valid,
    output wire second_compute_ready,
    input wire [31:0] second_compute_epoch,
    input wire [TCU_V2_DESC_ID_W-1:0] second_compute_desc_id,
    input wire second_compute_abort_valid,
    output wire second_compute_abort_ready,
    input wire [31:0] second_compute_abort_epoch,
    input wire [7:0] second_compute_abort_desc_id,
    output wire second_compute_cancel_pending,
    output wire second_compute_native_commit,
    output wire second_tile_canceled,
    output wire second_tile_valid,
    input wire second_tile_ready,
    output wire [31:0] second_tile_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] second_tile_desc_id,
    output wire [1:0] second_tile_status,
    output wire [3:0][3:0][31:0] second_tile_data,
    output wire tcu_v2_fp_flags_t second_tile_flags,
    output wire [1:0] second_tile_ld_paid, second_tile_ld_ecc_ce, second_tile_ld_ecc_ue, second_tile_uop_paid,
    output wire tmem_status_e [1:0] second_tile_ld_status,
    output wire second_tile_array_paid,

    input wire [7:0] second_result_store_tag,
    output wire second_write_rsp_valid,
    input wire second_write_rsp_ready,
    output wire [31:0] second_write_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] second_write_rsp_desc_id,
    output wire [1:0] second_write_rsp_status,
    output wire second_write_rsp_st_paid,
    output wire tmem_status_e second_write_rsp_st_status,
    output wire [7:0] second_write_rsp_write_mask,
    output wire [3:0][3:0][31:0] second_write_rsp_tile_data,

    input wire second_result_readback_valid,
    output wire second_result_readback_ready,
    input wire [31:0] second_result_readback_epoch, second_result_readback_prepare_id,
    input wire [TCU_V2_DESC_ID_W-1:0] second_result_readback_desc_id,
    input wire [7:0] second_result_readback_tag,
    output wire second_result_readback_rsp_valid,
    input wire second_result_readback_rsp_ready,
    output wire [31:0] second_result_readback_rsp_epoch, second_result_readback_rsp_prepare_id,
    output wire [TCU_V2_DESC_ID_W-1:0] second_result_readback_rsp_desc_id,
    output wire [7:0] second_result_readback_rsp_tag,
    output wire [1:0] second_result_readback_rsp_status,
    output wire second_result_readback_rsp_paid,
    output tmem_status_e second_result_readback_rsp_ld_status,
    output wire second_result_readback_rsp_ce, second_result_readback_rsp_ue,
    output wire [511:0] second_result_readback_rsp_bytes,

    input wire second_auth_valid,
    output wire second_auth_ready,
    input wire [31:0] second_auth_epoch, second_auth_prepare_id,
    input wire [7:0] second_auth_desc, second_auth_tag,
    output wire second_auth_rsp_valid,
    input wire second_auth_rsp_ready,
    output wire [31:0] second_auth_rsp_epoch, second_auth_rsp_prepare_id,
    output wire [7:0] second_auth_rsp_desc, second_auth_rsp_tag,
    output wire [1:0] second_auth_rsp_status, second_auth_rsp_cfg_status,
    output wire second_auth_rsp_cfg_paid,
    output wire second_dest_grant_live,
    output wire [31:0] second_dest_grant_epoch,
    output wire [63:0] second_dest_grant_base, second_dest_grant_end,

    input wire second_result_write_valid,
    output wire second_result_write_ready,
    input wire [31:0] second_result_write_epoch, second_result_write_prepare_id,
    input wire [7:0] second_result_write_desc, second_result_write_tag,
    output wire second_result_write_rsp_valid,
    input wire second_result_write_rsp_ready,
    output wire [31:0] second_result_write_rsp_epoch, second_result_write_rsp_prepare_id,
    output wire [7:0] second_result_write_rsp_desc, second_result_write_rsp_tag,
    output wire [63:0] second_result_write_rsp_destination,
    output wire [1:0] second_result_write_rsp_status,
    output wire second_result_write_rsp_paid,
    output wire [2:0] second_result_write_rsp_write_status,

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
    output wire [31:0] source_retire_rsp_boot_id, source_retire_rsp_epoch,

    // This second verification receipt is internal evidence, not host output.
    input wire second_result_verify_valid,
    output wire second_result_verify_ready,
    input wire [31:0] second_result_verify_epoch, second_result_verify_prepare_id,
    input wire [7:0] second_result_verify_desc, second_result_verify_write_tag, second_result_verify_read_tag,
    output wire second_result_verify_rsp_valid,
    input wire second_result_verify_rsp_ready,
    output wire [31:0] second_result_verify_rsp_epoch, second_result_verify_rsp_prepare_id,
    output wire [7:0] second_result_verify_rsp_desc, second_result_verify_rsp_write_tag, second_result_verify_rsp_read_tag,
    output wire [63:0] second_result_verify_rsp_destination,
    output wire [1:0] second_result_verify_rsp_status,
    output wire second_result_verify_rsp_install_paid, second_result_verify_rsp_read_paid, second_result_verify_rsp_revoke_paid,
    output wire [2:0] second_result_verify_rsp_read_status,
    output wire second_result_verify_rsp_read_corrected,
    output wire [6:0] second_result_verify_rsp_verified_bytes,
    output wire [511:0] second_result_verify_rsp_verified_payload,
    // Evidence only. These pulse on the actual native stock CFG payment.
    output wire second_result_verify_cfg_paid,
    output wire [1:0] second_result_verify_cfg_status,
    output wire [7:0] second_result_verify_cfg_tag,
    output wire second_result_verify_cfg_enable, second_result_verify_cfg_allow_read, second_result_verify_cfg_allow_write,
    output wire [31:0] second_result_verify_cfg_base, second_result_verify_cfg_end,

    // Distinct second WRITE-window close. No host packet or lease retirement.
    input wire second_result_write_close_valid,
    output wire second_result_write_close_ready,
    input wire [31:0] second_result_write_close_epoch, second_result_write_close_prepare_id,
    input wire [7:0] second_result_write_close_desc, second_result_write_close_install_tag,
    input wire [7:0] second_result_write_close_write_tag, second_result_write_close_read_tag,
    output wire second_result_write_close_rsp_valid,
    input wire second_result_write_close_rsp_ready,
    output wire [31:0] second_result_write_close_rsp_epoch, second_result_write_close_rsp_prepare_id,
    output wire [7:0] second_result_write_close_rsp_desc, second_result_write_close_rsp_install_tag,
    output wire [7:0] second_result_write_close_rsp_write_tag, second_result_write_close_rsp_read_tag,
    output wire [7:0] second_result_write_close_rsp_close_tag,
    output wire [63:0] second_result_write_close_rsp_base, second_result_write_close_rsp_end,
    output wire [1:0] second_result_write_close_rsp_status, second_result_write_close_rsp_cfg_status,
    output wire second_result_write_close_rsp_cfg_paid,
    output wire second_result_write_close_fenced, second_result_write_close_complete,
    output wire second_result_write_close_actual_revoke,
    output wire second_result_write_close_cfg_paid,
    output wire [1:0] second_result_write_close_cfg_status,
    output wire [7:0] second_result_write_close_cfg_tag,
    output wire second_result_write_close_cfg_enable, second_result_write_close_cfg_allow_read,
    output wire second_result_write_close_cfg_allow_write,
    output wire [31:0] second_result_write_close_cfg_base, second_result_write_close_cfg_end,

    // Dedicated optional secondary packet; this never multiplexes old host READY.
    input wire second_host_cmd_valid,
    output wire second_host_cmd_ready,
    input wire [31:0] second_host_cmd_epoch, second_host_cmd_prepare_id,
    input wire [7:0] second_host_cmd_desc, second_host_cmd_install_tag, second_host_cmd_write_tag,
    input wire [7:0] second_host_cmd_read_tag, second_host_cmd_close_tag,
    output wire second_host_result_valid,
    input wire second_host_result_ready,
    output wire [31:0] second_host_result_epoch, second_host_result_prepare_id,
    output wire [7:0] second_host_result_desc, second_host_result_install_tag, second_host_result_write_tag,
    output wire [7:0] second_host_result_read_tag, second_host_result_close_tag,
    output wire [63:0] second_host_result_destination,
    output wire [511:0] second_host_result_payload,
    output wire second_host_result_protocol_fault,

    input wire second_tmem_retire_cmd_valid,
    output wire second_tmem_retire_cmd_ready,
    input wire [31:0] second_tmem_retire_cmd_epoch, second_tmem_retire_cmd_prepare_id,
    input wire [7:0] second_tmem_retire_cmd_desc,
    input wire [TMEM_REGION_ID_W-1:0] second_tmem_retire_cmd_region,
    input wire [4:0] second_tmem_retire_cmd_owner,
    output wire second_tmem_retire_rsp_valid,
    input wire second_tmem_retire_rsp_ready,
    output wire [31:0] second_tmem_retire_rsp_epoch, second_tmem_retire_rsp_prepare_id,
    output wire [7:0] second_tmem_retire_rsp_desc,
    output wire [TMEM_REGION_ID_W-1:0] second_tmem_retire_rsp_region,
    output wire [4:0] second_tmem_retire_rsp_owner,
    output wire [1:0] second_tmem_retire_rsp_status, second_tmem_retire_rsp_stock_seen,
    output wire second_tmem_retire_rsp_lower_paid,
    output wire second_tmem_retire_fenced, second_tmem_retire_stock_empty,
    output wire second_tmem_retire_reuse_witness,
    output wire second_tmem_replay_row_fault, second_tmem_native_lease_fault, second_tmem_raw_access_active,

    // Passive allocator and lower typed-retire audit. Zero when disabled.
    output wire second_tmem_native_take,
    output wire [2:0] second_tmem_native_op,
    output wire tmem_alloc_req_t second_tmem_native_req,
    output wire tmem_alloc_rsp_t second_tmem_native_rsp,
    output wire second_tmem_native_query_valid,
    output wire tmem_region_entry_t second_tmem_native_query_entry,
    output wire second_tmem_lower_cmd_take, second_tmem_lower_rsp_take,
    output wire [31:0] second_tmem_lower_cmd_id, second_tmem_lower_rsp_id,
    output wire [1:0] second_tmem_lower_rsp_status, second_tmem_lower_rsp_stock_seen,

    // Optional one-shot paired stock SOURCE policy on Guard clients 0/1.
    input wire second_source_install_cmd_valid, second_source_install_rsp_ready,
    output wire second_source_install_cmd_ready, second_source_install_rsp_valid,
    input wire [31:0] second_source_install_cmd_epoch, second_source_install_cmd_prepare,
    input wire [1:0][7:0] second_source_install_cmd_tag,
    output wire [31:0] second_source_install_rsp_epoch, second_source_install_rsp_prepare,
    output wire [1:0][7:0] second_source_install_rsp_install_tag,
    output wire [1:0] second_source_install_rsp_status, second_source_install_rsp_install_seen,
    output wire [1:0] second_source_install_rsp_rolled_back,
    input wire [1:0] second_source_cfg_terminal_allow,

    input wire second_source_close_cmd_valid, second_source_close_rsp_ready,
    output wire second_source_close_cmd_ready, second_source_close_rsp_valid,
    input wire [31:0] second_source_close_cmd_epoch, second_source_close_cmd_prepare,
    input wire [7:0] second_source_close_cmd_tag,
    output wire [31:0] second_source_close_rsp_epoch, second_source_close_rsp_prepare,
    output wire [7:0] second_source_close_rsp_source_tag, second_source_close_rsp_p245_desc,
    output wire [1:0][7:0] second_source_close_rsp_install_tag, second_source_close_rsp_revoke_tag,
    output wire [1:0] second_source_close_rsp_status, second_source_close_rsp_native_revoked,
    output wire second_source_closed, second_source_close_ack, second_source_protocol_fault,
    output wire [31:0] second_source_closed_epoch, second_source_closed_prepare,

    // Direct transport audits; an observed command or held reply is not a pay.
    output wire [1:0] second_source_cfg_req_take, second_source_cfg_rsp_valid, second_source_cfg_rsp_take,
    output wire [1:0] second_source_cfg_enable, second_source_cfg_read, second_source_cfg_write,
    output wire [1:0][31:0] second_source_cfg_base, second_source_cfg_end,
    output wire [1:0][7:0] second_source_cfg_tag, second_source_cfg_rsp_tag,
    output wire [1:0][1:0] second_source_cfg_rsp_status,
    output wire [1:0] second_source_actual_install, second_source_actual_rollback, second_source_actual_revoke,
    output wire second_source_cfg_close_selected, second_source_data_active, second_source_data_quiet,
    output wire second_source_consumed, second_source_phy_quiet,
    output wire [55:0] second_source_feed_audit,
    output wire [1:0] second_source_guard_req_take, second_source_guard_rsp_take, second_source_foreign_head,
    output wire [1:0][7:0] second_source_guard_req_tag, second_source_guard_rsp_tag,
    output wire [1:0][24:0] second_source_guard_req_beat,
    output wire [1:0][255:0] second_source_retired_guard_full,
    output wire [1:0][255:0] second_source_current_guard_full,

    // Opt-in diagnostic on the second verify command. Receipt payment
    // does not acknowledge retirement or authorize another operation.
    input  wire              second_read_failure_enable,
    output wire [3:0]        second_read_failure_verify_owed,
    output wire              second_read_failure_quarantined,
    output wire              second_read_failure_protocol_fault,
    output wire              second_read_failure_rsp_valid,
    input  wire              second_read_failure_rsp_ready,
    output wire [31:0]       second_read_failure_rsp_epoch,
    output wire [31:0]       second_read_failure_rsp_prepare,
    output wire [7:0]        second_read_failure_rsp_source_tag,
    output wire [7:0]        second_read_failure_rsp_desc,
    output wire [7:0]        second_read_failure_rsp_write_tag,
    output wire [7:0]        second_read_failure_rsp_read_tag,
    output wire [63:0]       second_read_failure_rsp_destination,
    output wire [1:0]        second_read_failure_rsp_op,
    output wire [2:0]        second_read_failure_rsp_read_status,
    output wire [1:0]        second_read_failure_rsp_installed,
    output wire [1:0]        second_read_failure_rsp_revoked,
    output wire [1:0]        second_read_failure_rsp_cfg_owed,
    output wire [1:0]        second_read_failure_rsp_guard_owed,
    output wire [3:0]        second_read_failure_rsp_verify_owed,
    output wire              second_read_failure_rsp_data_fenced,
    output wire              second_read_failure_rsp_read_revoked,
    output wire              second_read_failure_rsp_write_grant_live,
    output wire              second_read_failure_rsp_host_visible,
    output wire              second_read_failure_rsp_tmem_live,
    output wire              second_read_failure_rsp_reuse,
    output wire              second_read_failure_rsp_reset_required,
    output wire              second_read_failure_rsp_ownership_known,
    output wire              second_read_failure_rsp_cleanup_fault,

    // Optional removal of spent source permissions only. This command
    // follows the paid read failure and leaves the allocation quarantined.
    input  wire              second_source_error_cmd_valid,
    output wire              second_source_error_cmd_ready,
    input  wire [31:0]       second_source_error_cmd_epoch,
    input  wire [31:0]       second_source_error_cmd_prepare,
    input  wire [7:0]        second_source_error_cmd_tag,
    output wire              second_source_error_active,
    output wire              second_source_error_protocol_fault,
    output wire [1:0]        second_source_error_booked,
    output wire [1:0]        second_source_error_cfg_owed,
    output wire [1:0]        second_source_error_known,
    output wire [1:0]        second_source_error_revoked,
    output wire              second_source_error_rsp_valid,
    input  wire              second_source_error_rsp_ready,
    output wire [31:0]       second_source_error_rsp_epoch,
    output wire [31:0]       second_source_error_rsp_prepare,
    output wire [7:0]        second_source_error_rsp_source_tag,
    output wire [1:0][7:0]   second_source_error_rsp_install_tag,
    output wire [1:0][7:0]   second_source_error_rsp_revoke_tag,
    output wire [2:0]        second_source_error_rsp_read_status,
    output wire [1:0]        second_source_error_rsp_booked,
    output wire [1:0]        second_source_error_rsp_known,
    output wire [1:0]        second_source_error_rsp_revoked,
    output wire              second_source_error_rsp_cleanup_fault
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
    wire old_write_req_valid, old_write_req_ready, old_write_rsp_valid, old_write_rsp_ready;
    wire [1:0] old_write_req_op, old_write_rsp_op;
    wire [24:0] old_write_req_beat;
    wire [7:0] old_write_req_tag, old_write_rsp_tag;
    wire [511:0] old_write_req_data, old_write_rsp_data;
    wire [63:0] old_write_req_strobe;
    wire old_write_rsp_corrected, old_write_rsp_error;
    wire old_destination_revoke_paid;
    wire [31:0] old_destination_revoke_epoch;
    wire [63:0] old_destination_revoke_base, old_destination_revoke_end;
    wire second_auth_fault, second_verify_fault;
    wire old_verify_req_valid, old_verify_req_ready, old_verify_rsp_valid, old_verify_rsp_ready;
    wire [1:0] old_verify_req_op, old_verify_rsp_op;
    wire [24:0] old_verify_req_beat;
    wire [7:0] old_verify_req_tag, old_verify_rsp_tag;
    wire [511:0] old_verify_req_data, old_verify_rsp_data;
    wire [63:0] old_verify_req_strobe;
    wire old_verify_rsp_corrected, old_verify_rsp_error;
    wire old_verify_cfg_pay;
    wire [1:0] old_verify_cfg_status;
    wire [7:0] old_verify_cfg_tag;
    wire [31:0] old_verify_cfg_epoch;
    wire [63:0] old_verify_cfg_base, old_verify_cfg_end;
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

    wire second_close_fault;
    wire [127:0] second_close_previous_classes, second_close_reserved_classes;
    wire [127:0] second_source_cfg_reservations;
    wire second_source_retire_transport_ready, stock_native_phy_idle;
    wire source_fence_valid;
    wire [31:0] source_fence_epoch, source_fence_prepare;
    wire [7:0] source_fence_tag;
    wire [1:0] source_installed, source_revoked, source_guard_owed, source_cfg_owed;
    wire source_revoke_permit, source_revoke_fault_sample;
    wire [31:0] source_revoke_epoch, source_revoke_prepare;
    wire [7:0] source_revoke_tag;
    wire [2:0] source_revoke_status;
    wire source_revoke_take = second_source_error_cmd_valid === 1'b1 && second_source_error_cmd_ready;
    wire stock_prepare_ready, setup_scope_open, terminal_take, terminal_ready;
    wire [31:0] terminal_epoch;
    wire retire_valid, retire_ready, retire_drained, retire_rsp_valid, retire_rsp_ready;
    wire [31:0] retire_id, retire_rsp_id;
    wire [1:0] retire_rsp_status, retire_rsp_stock_seen;
    wire first_retire_valid, first_retire_drained, first_retire_rsp_ready;
    wire [31:0] first_retire_id;
    wire second_retire_mux, second_local_take, second_real_retire_take, second_tmem_close_fault;
    wire second_import_terminal_ready, second_writer_terminal_ready, second_writer_access;
    wire stock_ep_st_valid, stock_ep_st_ready, stock_ep_ld_valid, stock_ep_ld_ready, stock_ep_prepare_ready;
    wire stock_native_alloc_take, stock_native_query_valid;
    wire [2:0] stock_native_alloc_op;
    tmem_alloc_req_t stock_native_alloc_req;
    tmem_alloc_rsp_t stock_native_alloc_rsp;
    tmem_region_entry_t stock_native_query_entry;
    wire stock_ingress_open = second_tmem_retire_fenced===1'b0;
    assign stock_ep_st_valid = stock_ingress_open && st_req_valid;
    assign stock_ep_ld_valid = stock_ingress_open && ld_valid;
    assign st_req_ready = stock_ingress_open && stock_ep_st_ready;
    assign ld_ready = stock_ingress_open && stock_ep_ld_ready;
    assign stock_prepare_ready = stock_ingress_open && stock_ep_prepare_ready;
    wire retire_fault, stock_boot_mount_fire;
    wire second_stock_valid, second_stock_ready, second_stock_fault;
    assign prepare_ready = setup_scope_open ? stock_prepare_ready : second_stock_ready;
    wire second_import_fault, first_terminal_closed_observed, second_readback_fault;
    wire second_compute_fault, second_consumer_fault, second_writeback_fault;
    wire result_row_scope, result_row_fault, result_row_ld_valid, result_row_ld_rsp_ready;
    tile_load_t result_row_ld_req;
    logic [127:0] accepted_stock_store_classes_q, accepted_stock_load_classes_q;
    logic active_tag_error_q;
    wire second_result_tag_available;
    wire second_compute_ld_valid, second_compute_ld_ready, second_compute_ld_rsp_valid, second_compute_ld_rsp_ready;
    tile_load_t second_compute_ld_req;
    tile_load_rsp_t second_compute_ld_rsp;
    wire gated_second_compute_valid, gated_second_compute_ready;
    wire compute_cancel_valid, compute_cancel_ready;
    wire [31:0] compute_cancel_epoch;
    wire [7:0] compute_cancel_desc_id;
    assign compute_cancel_ready = compute_cancel_valid && second_tile_ready===1'b1;
    assign second_tile_canceled = compute_cancel_valid;
    assign second_compute_native_commit = gated_second_compute_valid && gated_second_compute_ready;
    wire [31:0] gated_second_compute_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] gated_second_compute_desc_id;
    wire [127:0] previous_load_tag_classes;
    wire second_compute_route_live;
    wire lower_protocol_fault = base_protocol_fault || retire_fault || second_stock_fault
        || second_import_fault || second_readback_fault || second_compute_fault || second_consumer_fault
        || second_writeback_fault || result_row_fault || second_auth_fault || second_verify_fault || second_close_fault;
    assign protocol_fault = lower_protocol_fault || second_host_result_protocol_fault || second_tmem_close_fault;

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

    localparam bit SECOND_IMPORT_CONFIGURED = ENABLE_SECOND_STOCK_LEASE
        && ENABLE_PAID_BOOT_REARM && ENABLE_PAID_SOURCE_RETIRE && ENABLE_PAID_LEASE_RETIRE
        && ENABLE_HOST_RESULT && REQUIRE_IMPORT_WRITE_ORIGIN && RAW_RECORD_PROFILE == 3;
    localparam bit SECOND_COMPUTE_CONFIGURED = ENABLE_SECOND_COMPUTE && ENABLE_SECOND_READBACK
        && ENABLE_SECOND_IMPORT && SECOND_IMPORT_CONFIGURED;
    localparam bit SECOND_WRITEBACK_CONFIGURED = ENABLE_SECOND_WRITEBACK && SECOND_COMPUTE_CONFIGURED;
    localparam bit SECOND_RESULT_READBACK_CONFIGURED = ENABLE_SECOND_RESULT_READBACK && SECOND_WRITEBACK_CONFIGURED;
    localparam bit SECOND_RESULT_AUTH_CONFIGURED = ENABLE_SECOND_RESULT_AUTH && SECOND_RESULT_READBACK_CONFIGURED
        && !ENABLE_SECOND_RESULT_SLOT;
    localparam bit SECOND_RESULT_WRITE_CONFIGURED = ENABLE_SECOND_RESULT_WRITE && SECOND_RESULT_AUTH_CONFIGURED;
    localparam bit SECOND_RESULT_VERIFY_CONFIGURED = ENABLE_SECOND_RESULT_VERIFY && SECOND_RESULT_WRITE_CONFIGURED;
    localparam bit SECOND_RESULT_WRITE_CLOSE_CONFIGURED = ENABLE_SECOND_RESULT_WRITE_CLOSE && SECOND_RESULT_VERIFY_CONFIGURED;
    localparam bit SECOND_HOST_RESULT_CONFIGURED = ENABLE_SECOND_HOST_RESULT && SECOND_RESULT_WRITE_CLOSE_CONFIGURED;
    localparam bit SECOND_TMEM_LEASE_RETIRE_CONFIGURED = ENABLE_SECOND_TMEM_LEASE_RETIRE && SECOND_HOST_RESULT_CONFIGURED;
    localparam bit SECOND_SOURCE_WINDOWS_CONFIGURED = ENABLE_SECOND_SOURCE_WINDOWS && SECOND_TMEM_LEASE_RETIRE_CONFIGURED;
    localparam bit SECOND_READ_FAILURE_CONFIGURED = ENABLE_SECOND_READ_FAILURE && SECOND_SOURCE_WINDOWS_CONFIGURED;
    localparam bit SECOND_SOURCE_ERROR_REVOKE_CONFIGURED =
        ENABLE_SECOND_SOURCE_ERROR_REVOKE && SECOND_READ_FAILURE_CONFIGURED;

    VX_dxa_v2_stock_tmem_kpair_endpoint #(
        .ENABLE_LEASE_RELEASE(ENABLE_PAID_LEASE_RETIRE),
        .EXPORT_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN),
        .EXPORT_LEASE_EVIDENCE(ENABLE_SECOND_TMEM_LEASE_RETIRE),
        .REGISTER_RETIRE_REQUEST_DIAGNOSTIC(SECOND_TMEM_LEASE_RETIRE_CONFIGURED)
    ) u_stock (
        .clk, .reset, .prepare_valid(stock_ingress_open && ((prepare_valid && setup_scope_open) || second_stock_valid)),
        .prepare_ready(stock_ep_prepare_ready), .prepare_id,
        .retire_valid, .retire_ready, .retire_id, .retire_drained, .retire_rsp_valid, .retire_rsp_ready,
        .retire_rsp_id, .retire_rsp_status, .retire_rsp_stock_seen,
        .prepare_rsp_valid, .prepare_rsp_ready, .prepare_rsp_id,
        .prepare_rsp_status, .prepare_rsp_stock_seen, .prepare_rsp_alloc_status, .prepare_rsp_query_status,
        .allocation_live, .lease_protocol_fault, .deadlock_fault, .bounds_fault,
        .st_req_valid(stock_ep_st_valid), .st_req_ready(stock_ep_st_ready), .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .ld_valid(stock_ep_ld_valid), .ld_ready(stock_ep_ld_ready), .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp,
        .full_write_commit, .full_write_origin,
        .native_alloc_take(stock_native_alloc_take), .native_alloc_op(stock_native_alloc_op),
        .native_alloc_req(stock_native_alloc_req), .native_alloc_rsp(stock_native_alloc_rsp),
        .native_alloc_query_valid(stock_native_query_valid), .native_alloc_query_entry(stock_native_query_entry)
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
        `UNUSED_PIN(boot_protocol_fault), `UNUSED_PIN(boot_guard_active), `UNUSED_PIN(phy_witness_fault),  .native_debt_clear(stock_native_phy_idle),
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
        assign first_terminal_closed_observed = terminal_closed_q;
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
                end else if (!second_retire_mux && retire_ready && stock_retire_offer_q) begin
                    stock_retire_offer_q <= 1'b0;
                end
            end
        end
        assign first_retire_valid = stock_retire_offer_q;
        assign first_retire_id = stock_retire_offer_q ? stock_retire_id_q : '0;
        assign first_retire_drained = stock_retire_offer_q;
        VX_dxa_v2_paid_result_lease_retire #(.DESC_BITS(TCU_V2_DESC_ID_W)) u_owner (
            .clk,.reset,.independent_fault(base_fault_q),.backend_quiet(physical_quiet_q),
            .setup_scope_open,.setup_take(prepare_rsp_valid && prepare_rsp_ready && !second_boot_lifetime),
            .setup_id(prepare_rsp_id),.setup_status(prepare_rsp_status),.setup_stock_seen(prepare_rsp_stock_seen),
            .import_take(import_job_valid && import_job_ready),.import_epoch(import_job_epoch),
            .compute_take(compute_valid && compute_ready),.compute_epoch,.compute_desc(compute_desc_id),
            .result_take(host_result_valid && host_result_ready),.result_epoch(host_result_epoch),.result_desc(host_result_desc_id),
            .lower_valid(lower_offer),.lower_ready(!second_retire_mux && retire_ready && stock_retire_offer_q),
            .lower_id(observer_lower_id),.lower_epoch(terminal_epoch),.lower_drained,
            .lower_rsp_valid(!second_retire_mux && retire_rsp_valid),.lower_rsp_ready(first_retire_rsp_ready),.lower_rsp_id(retire_rsp_id),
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
        assign first_terminal_closed_observed = 1'b0;
        assign {terminal_take,terminal_epoch,first_retire_valid,first_retire_drained,first_retire_id,first_retire_rsp_ready,
                lease_retire_rsp_valid,lease_retire_rsp_id,lease_retire_rsp_epoch,lease_retire_rsp_desc,
                lease_retire_rsp_status,lease_retire_rsp_stock_seen,retire_fault} = '0;
        wire unused_retire = &{1'b0,terminal_ready,retire_ready,retire_rsp_valid,retire_rsp_id,
                                 retire_rsp_status,retire_rsp_stock_seen,lease_retire_rsp_ready};
    end

    wire [1:0] first_guard_req_valid, first_guard_req_ready;
    wire [1:0][1:0] first_guard_req_op, first_guard_rsp_op;
    wire [1:0][24:0] first_guard_req_beat;
    wire [1:0][7:0] first_guard_req_tag, first_guard_rsp_tag;
    wire [1:0][511:0] first_guard_req_data, first_guard_rsp_data;
    wire [1:0][63:0] first_guard_req_strobe;
    wire [1:0] first_guard_rsp_valid, first_guard_rsp_ready, first_guard_rsp_corrected, first_guard_rsp_error;
    wire first_st_req_valid, first_st_req_ready, first_st_ack_valid, first_st_ack_ready;
    tile_store_t first_st_req;
    tile_store_ack_t first_st_ack;
    tile_full_commit_t first_full_commit;
    tile_commit_origin_t first_full_origin;
    wire first_ld_valid, first_ld_ready, first_ld_rsp_valid, first_ld_rsp_ready;
    tile_load_t first_ld_req;
    tile_load_rsp_t first_ld_rsp;
    wire physical_second_route;
    if (ENABLE_SECOND_SOURCE_ERROR_REVOKE && !SECOND_SOURCE_ERROR_REVOKE_CONFIGURED) begin : g_bad_source_error
        initial $fatal(1, "source error revoke requires paired second read failure reporting");
    end
    if (ENABLE_SECOND_READ_FAILURE && !SECOND_READ_FAILURE_CONFIGURED) begin : g_bad_second_read_failure
        initial $fatal(1, "second read failure reporting requires paired source windows");
    end
    if (!SECOND_READ_FAILURE_CONFIGURED) begin : g_second_read_failure_off
        assign {source_revoke_permit,source_revoke_epoch,source_revoke_prepare,
                source_revoke_tag,source_revoke_status,source_revoke_fault_sample} = '0;
        assign {second_read_failure_verify_owed,second_read_failure_quarantined,
                second_read_failure_protocol_fault,second_read_failure_rsp_valid,
                second_read_failure_rsp_epoch,second_read_failure_rsp_prepare,
                second_read_failure_rsp_source_tag,second_read_failure_rsp_desc,
                second_read_failure_rsp_write_tag,second_read_failure_rsp_read_tag,
                second_read_failure_rsp_destination,second_read_failure_rsp_op,
                second_read_failure_rsp_read_status,second_read_failure_rsp_installed,
                second_read_failure_rsp_revoked,second_read_failure_rsp_cfg_owed,
                second_read_failure_rsp_guard_owed,second_read_failure_rsp_verify_owed,
                second_read_failure_rsp_data_fenced,second_read_failure_rsp_read_revoked,
                second_read_failure_rsp_write_grant_live,second_read_failure_rsp_host_visible,
                second_read_failure_rsp_tmem_live,second_read_failure_rsp_reuse,
                second_read_failure_rsp_reset_required,second_read_failure_rsp_ownership_known,
                second_read_failure_rsp_cleanup_fault} = '0;
        wire unused_failure_options = &{1'b0,second_read_failure_enable,second_read_failure_rsp_ready,
            source_fence_valid,source_fence_epoch,source_fence_prepare,source_fence_tag,
            source_installed,source_revoked,source_guard_owed,source_cfg_owed,source_revoke_take};
    end
    if (ENABLE_SECOND_SOURCE_WINDOWS && !SECOND_SOURCE_WINDOWS_CONFIGURED) begin : g_bad_second_source_windows
        initial $fatal(1, "second source stock windows require the full paid second retirement chain");
    end
    if (ENABLE_SECOND_TMEM_LEASE_RETIRE && !SECOND_TMEM_LEASE_RETIRE_CONFIGURED) begin : g_bad_second_tmem_retire
        initial $fatal(1, "second stock TMEM retirement requires the distinct paid second host result");
    end
    if (ENABLE_SECOND_HOST_RESULT && !SECOND_HOST_RESULT_CONFIGURED) begin : g_bad_second_host_result_options
        initial $fatal(1, "second host result requires the actual paid second guarded WRITE close");
    end
    if (ENABLE_SECOND_RESULT_WRITE_CLOSE && !SECOND_RESULT_WRITE_CLOSE_CONFIGURED) begin : g_bad_second_result_write_close_options
        initial $fatal(1,"second write close requires the exact paid second read and read-window revoke");
    end
    if (ENABLE_SECOND_RESULT_VERIFY && !SECOND_RESULT_VERIFY_CONFIGURED) begin : g_bad_second_result_verify_options
        initial $fatal(1, "second result verification requires the actual second guarded write and its predecessors");
    end
    if (ENABLE_SECOND_RESULT_WRITE && !SECOND_RESULT_WRITE_CONFIGURED) begin : g_bad_second_result_write_options
        initial $fatal(1, "second result WRITE requires its distinct stock authorization");
    end
    if (ENABLE_SECOND_RESULT_AUTH && !SECOND_RESULT_AUTH_CONFIGURED) begin : g_bad_second_result_auth_options
        initial $fatal(1, "second authorization needs paid second result readback and a fixed primary first destination");
    end
    if (ENABLE_SECOND_RESULT_READBACK && !SECOND_RESULT_READBACK_CONFIGURED) begin : g_bad_result_readback_options
        initial $fatal(1, "the second result readback requires paid second native writeback");
    end
    if (ENABLE_SECOND_WRITEBACK && !SECOND_WRITEBACK_CONFIGURED) begin : g_bad_writeback_options
        initial $fatal(1,"second writeback requires the confirmed second compute");
    end
    if (ENABLE_SECOND_COMPUTE && !SECOND_COMPUTE_CONFIGURED) begin : g_bad_second_compute_options
        initial $fatal(1,"second compute needs the proved second import and readback");
    end
    if (ENABLE_SECOND_IMPORT && !SECOND_IMPORT_CONFIGURED) begin : g_bad_second_import_options
        initial $fatal(1,"second import requires the paid lifecycle, stock origin and selectable codec");
    end
    if (!SECOND_SOURCE_WINDOWS_CONFIGURED) begin : g_second_source_windows_off
        assign {second_source_error_cmd_ready,second_source_error_active,second_source_error_protocol_fault,
                second_source_error_booked,second_source_error_cfg_owed,second_source_error_known,
                second_source_error_revoked,second_source_error_rsp_valid,second_source_error_rsp_epoch,
                second_source_error_rsp_prepare,second_source_error_rsp_source_tag,second_source_error_rsp_install_tag,
                second_source_error_rsp_revoke_tag,second_source_error_rsp_read_status,second_source_error_rsp_booked,
                second_source_error_rsp_known,second_source_error_rsp_revoked,second_source_error_rsp_cleanup_fault} = '0;
        wire unused_source_error = &{1'b0,second_source_error_cmd_epoch,second_source_error_cmd_prepare,
            second_source_error_cmd_tag,second_source_error_rsp_ready,source_revoke_permit,
            source_revoke_epoch,source_revoke_prepare,source_revoke_tag,source_revoke_status,source_revoke_fault_sample};
        assign {source_fence_valid,source_fence_epoch,source_fence_prepare,source_fence_tag,
                source_installed,source_revoked,source_guard_owed,source_cfg_owed} = '0;
        assign {second_source_cfg_reservations,
            second_source_install_cmd_ready,second_source_install_rsp_valid,second_source_install_rsp_epoch,
            second_source_install_rsp_prepare,second_source_install_rsp_install_tag,
            second_source_install_rsp_status,second_source_install_rsp_install_seen,
            second_source_install_rsp_rolled_back,second_source_close_cmd_ready,second_source_close_rsp_valid,
            second_source_close_rsp_epoch,second_source_close_rsp_prepare,second_source_close_rsp_source_tag,
            second_source_close_rsp_p245_desc,second_source_close_rsp_install_tag,
            second_source_close_rsp_revoke_tag,second_source_close_rsp_status,
            second_source_close_rsp_native_revoked,second_source_closed,second_source_close_ack,
            second_source_protocol_fault,second_source_closed_epoch,second_source_closed_prepare,
            second_source_cfg_req_take,second_source_cfg_rsp_valid,second_source_cfg_rsp_take,
            second_source_cfg_enable,second_source_cfg_read,second_source_cfg_write,second_source_cfg_base,
            second_source_cfg_end,second_source_cfg_tag,second_source_cfg_rsp_tag,second_source_cfg_rsp_status,
            second_source_actual_install,second_source_actual_rollback,second_source_actual_revoke,
            second_source_cfg_close_selected,second_source_data_active,second_source_data_quiet,
            second_source_consumed,second_source_phy_quiet,second_source_feed_audit,second_source_guard_req_take,
            second_source_guard_rsp_take,second_source_foreign_head,second_source_guard_req_tag,
            second_source_guard_rsp_tag,second_source_guard_req_beat,second_source_retired_guard_full,
            second_source_current_guard_full} = '0;
        assign second_source_retire_transport_ready = 1'b1;
        wire unused_source_options = &{1'b0,stock_native_phy_idle,
            second_source_cfg_reservations,second_source_retire_transport_ready,
            second_source_install_cmd_valid,second_source_install_rsp_ready,second_source_install_cmd_epoch,
            second_source_install_cmd_prepare,second_source_install_cmd_tag,second_source_cfg_terminal_allow,
            second_source_close_cmd_valid,second_source_close_rsp_ready,second_source_close_cmd_epoch,
            second_source_close_cmd_prepare,second_source_close_cmd_tag};
    end

    // Invalid combinations remain electrically inactive even if a
    // downstream synthesis tool ignores the simulation diagnostic.
    if (SECOND_WRITEBACK_CONFIGURED) begin : g_record_native_tag_classes
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                accepted_stock_store_classes_q<='0;
                accepted_stock_load_classes_q<='0;
                active_tag_error_q<=1'b0;
            end else if (reset===1'b0) begin
                if (st_req_valid===1'b1 && st_req_ready===1'b1) begin
                    if ((^st_req.tag)!==1'bx)
                        accepted_stock_store_classes_q[st_req.tag[6:0]]<=1'b1;
                    else
                        active_tag_error_q<=1'b1;
                end
                if (ld_valid===1'b1 && ld_ready===1'b1) begin
                    if ((^ld_req.tag)!==1'bx)
                        accepted_stock_load_classes_q[ld_req.tag[6:0]]<=1'b1;
                    else
                        active_tag_error_q<=1'b1;
                end
            end
        end
    end else begin : g_no_native_tag_tracking
        assign {accepted_stock_store_classes_q,accepted_stock_load_classes_q,active_tag_error_q}='0;
    end
    wire second_writer_begin_ready;
    wire second_writer_compute_valid = gated_second_compute_valid && second_writer_begin_ready;
    wire second_writer_compute_take = second_writer_compute_valid && gated_second_compute_ready;

    if (ENABLE_SECOND_IMPORT && SECOND_IMPORT_CONFIGURED) begin : g_second_import
        wire route_live, route_fault_local, admission_fault, second_job_valid, second_job_ready;
        assign physical_second_route = route_live;
        wire owner_fault, reader_fault;
        wire [1:0] second_guard_fault;
        wire [31:0] second_job_epoch, second_job_bytes, second_job_crc, second_job_prepare_id;
        wire [47:0] second_job_base;
        wire [7:0] second_job_tag;
        wire [1:0] second_job_codec;
        wire second_job_crc_present;
        wire path_input_fault = memory_fabric_fault || tmem_path_fault || retire_fault || second_stock_fault;
        assign second_import_fault = route_fault_local || admission_fault || owner_fault
            || reader_fault || (|second_guard_fault) || second_source_protocol_fault;

        VX_dxa_v2_second_cold_import_admission u_admission (
            .clk, .reset, .independent_fault(path_input_fault || route_fault_local),
            .first_import_take(import_job_valid && import_job_ready),
            .first_epoch(import_job_epoch), .first_tag(import_job_tag), .second_boot_lifetime,
            .second_lease_confirmed(second_stock_lease_confirmed),
            .confirmed_boot_id(second_stock_lease_boot_id), .confirmed_prepare_id(second_stock_lease_prepare_id),
            .allocation_live, .import_route_idle(route_live),
            .desc_valid(second_import_valid), .desc_ready(second_import_ready),
            .desc_epoch(second_import_epoch), .desc_bytes(second_import_bytes), .desc_tag(second_import_tag),
            .desc_base(second_import_base), .desc_codec(second_import_codec),
            .desc_crc_present(second_import_crc_present), .desc_crc(second_import_crc32),
            .job_ready(second_job_ready), .job_valid(second_job_valid), .job_epoch(second_job_epoch),
            .job_bytes(second_job_bytes), .job_prepare_id(second_job_prepare_id), .job_crc(second_job_crc),
            .job_tag(second_job_tag), .job_base(second_job_base), .job_codec(second_job_codec),
            .job_crc_present(second_job_crc_present), .protocol_fault(admission_fault)
        );

        wire [1:0] owner_st_valid, owner_st_ready, owner_ack_valid, owner_ack_ready;
        tile_store_t owner_store[2];
        tile_store_ack_t owner_ack[2];
        tile_full_commit_t owner_commit[2];
        tile_commit_origin_t owner_origin[2];
        wire [1:0][1:0] owner_guard_req_valid, owner_guard_req_ready, owner_guard_rsp_valid, owner_guard_rsp_ready;
        wire [1:0][1:0][1:0] owner_guard_req_op, owner_guard_rsp_op;
        wire [1:0][1:0][24:0] owner_guard_req_beat;
        wire [1:0][1:0][7:0] owner_guard_req_tag, owner_guard_rsp_tag;
        wire [1:0][1:0][511:0] owner_guard_req_data, owner_guard_rsp_data;
        wire [1:0][1:0][63:0] owner_guard_req_strobe;
        wire [1:0][1:0] owner_guard_rsp_corrected, owner_guard_rsp_error;

        wire import_st_valid, import_st_ready, import_ack_valid, import_ack_ready;
        tile_store_t import_st;
        tile_store_ack_t import_ack;
        tile_full_commit_t import_commit;
        tile_commit_origin_t import_origin;
        wire raw_tile_ready;
        wire public_native_tile = !SECOND_WRITEBACK_CONFIGURED;
        assign owner_st_valid[0] = first_st_req_valid;
        assign first_st_req_ready = owner_st_ready[0];
        assign owner_store[0] = first_st_req;
        assign first_st_ack_valid = owner_ack_valid[0];
        assign owner_ack_ready[0] = first_st_ack_ready;
        assign first_st_ack = owner_ack[0];
        assign first_full_commit = owner_commit[0];
        assign first_full_origin = owner_origin[0];
        assign owner_guard_req_valid[0] = first_guard_req_valid;
        assign first_guard_req_ready = owner_guard_req_ready[0];
        assign owner_guard_req_op[0] = first_guard_req_op;
        assign owner_guard_req_beat[0] = first_guard_req_beat;
        assign owner_guard_req_tag[0] = first_guard_req_tag;
        assign owner_guard_req_data[0] = first_guard_req_data;
        assign owner_guard_req_strobe[0] = first_guard_req_strobe;
        assign first_guard_rsp_valid = owner_guard_rsp_valid[0];
        assign owner_guard_rsp_ready[0] = first_guard_rsp_ready;
        assign first_guard_rsp_op = owner_guard_rsp_op[0];
        assign first_guard_rsp_tag = owner_guard_rsp_tag[0];
        assign first_guard_rsp_data = owner_guard_rsp_data[0];
        assign first_guard_rsp_corrected = owner_guard_rsp_corrected[0];
        assign first_guard_rsp_error = owner_guard_rsp_error[0];

        VX_dxa_v2_second_cold_import_route u_route (
            .clk, .reset, .first_terminal_closed(first_terminal_closed_observed),
            .second_lease_confirmed(second_stock_lease_confirmed), .independent_fault(path_input_fault),
            .second_lease_retire_take(second_real_retire_take), .first_load_valid(first_ld_valid), .stock_load_rsp_valid(first_ld_rsp_valid),
            .second_route_live(route_live), .protocol_fault(route_fault_local),
            .owner_st_valid, .owner_ack_ready, .owner_st_ready, .owner_ack_valid, .owner_store,
            .owner_ack, .owner_commit, .owner_origin, .stock_st_valid(st_req_valid),
            .stock_st_ready(st_req_ready), .stock_store(st_req), .stock_ack_valid(st_ack_valid),
            .stock_ack_ready(st_ack_ready), .stock_ack(st_ack), .stock_commit(full_write_commit),
            .stock_origin(full_write_origin), .owner_guard_req_valid, .owner_guard_rsp_ready,
            .owner_guard_req_ready, .owner_guard_rsp_valid, .owner_guard_req_op, .owner_guard_req_beat,
            .owner_guard_req_tag, .owner_guard_req_data, .owner_guard_req_strobe, .owner_guard_rsp_op,
            .owner_guard_rsp_tag, .owner_guard_rsp_data, .owner_guard_rsp_corrected, .owner_guard_rsp_error,
            .guard_req_valid(guard_req_valid[1:0]), .guard_rsp_ready(guard_rsp_ready[1:0]),
            .guard_req_ready(guard_req_ready[1:0]), .guard_rsp_valid(guard_rsp_valid[1:0]),
            .guard_req_op(guard_req_op[1:0]), .guard_req_beat(guard_req_beat[1:0]), .guard_req_tag(guard_req_tag[1:0]),
            .guard_req_data(guard_req_data[1:0]), .guard_req_strobe(guard_req_strobe[1:0]),
            .guard_rsp_op(guard_rsp_op[1:0]), .guard_rsp_tag(guard_rsp_tag[1:0]), .guard_rsp_data(guard_rsp_data[1:0]),
            .guard_rsp_corrected(guard_rsp_corrected[1:0]), .guard_rsp_error(guard_rsp_error[1:0])
        );

        wire native_second_tile_valid;
        wire [31:0] native_second_tile_epoch;
        wire [TCU_V2_DESC_ID_W-1:0] native_second_tile_desc_id;
        wire [1:0] native_second_tile_status;
        wire [3:0][3:0][31:0] native_second_tile_data;
        tcu_v2_fp_flags_t native_second_tile_flags;
        wire [1:0] native_second_tile_ld_paid, native_second_tile_ld_ecc_ce, native_second_tile_ld_ecc_ue,
                   native_second_tile_uop_paid;
        tmem_status_e [1:0] native_second_tile_ld_status;
        wire native_second_tile_array_paid;
        assign second_tile_valid = compute_cancel_valid || (public_native_tile && native_second_tile_valid);
        assign second_tile_epoch = compute_cancel_valid ? compute_cancel_epoch : (public_native_tile ? native_second_tile_epoch : '0);
        assign second_tile_desc_id = compute_cancel_valid ? compute_cancel_desc_id : (public_native_tile ? native_second_tile_desc_id : '0);
        assign second_tile_status = compute_cancel_valid ? 2'd2 : (public_native_tile ? native_second_tile_status : '0);
        assign second_tile_data = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_data : '0);
        assign second_tile_flags = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_flags : '0);
        assign second_tile_ld_paid = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_ld_paid : '0);
        assign second_tile_ld_ecc_ce = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_ld_ecc_ce : '0);
        assign second_tile_ld_ecc_ue = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_ld_ecc_ue : '0);
        assign second_tile_uop_paid = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_uop_paid : '0);
        for (genvar lane=0; lane<2; lane++) begin : g_second_tile_ld_status
            assign second_tile_ld_status[lane] = compute_cancel_valid ? TMEM_STATUS_OK : (public_native_tile ? native_second_tile_ld_status[lane] : TMEM_STATUS_OK);
        end
        assign second_tile_array_paid = compute_cancel_valid ? '0 : (public_native_tile ? native_second_tile_array_paid : '0);

        wire native_second_job_ready;
        wire [1:0] source_req_valid, source_req_ready, source_rsp_valid, source_rsp_ready;
        wire [1:0][1:0] source_req_op, source_rsp_op;
        wire [1:0][24:0] source_req_beat;
        wire [1:0][7:0] source_req_tag, source_rsp_tag;
        wire [1:0][511:0] source_req_data, source_rsp_data;
        wire [1:0][63:0] source_req_strobe;
        wire [1:0] source_rsp_corrected, source_rsp_error;
        wire [55:0] source_feed;
        wire source_data_fault;

        if (SECOND_SOURCE_WINDOWS_CONFIGURED) begin : g_second_source_windows
            wire first_source_pay = source_retire_rsp_valid===1'b1 && source_retire_rsp_ready===1'b1;
            wire first_stock_pay = lease_retire_rsp_valid===1'b1 && lease_retire_rsp_ready===1'b1;
            wire second_boot_pay = second_boot_lifetime && boot_rsp_valid===1'b1 && boot_rsp_ready===1'b1;
            wire second_mount = second_boot_lifetime && stock_boot_mount_fire;
            wire second_prepare_pay = second_boot_lifetime && prepare_rsp_valid===1'b1 && prepare_rsp_ready===1'b1;
            wire p245_pay = second_tmem_retire_rsp_valid===1'b1 && second_tmem_retire_rsp_ready===1'b1;
            wire namespace_ready, budget_ok, ns_fault, pair_fault, install_fault, close_fault_local;
            wire pair_start_ready, source_allow, close_handoff_allowed, pair_quiet, switch_ready;
            wire [1:0] namespace_slot_idle, phy_no_offer;
            wire [1:0][127:0] old_guard_classes;
            logic [127:0] boot_classes_q, exclusion_q;
            logic install_booked_q, external_fault_q;
            wire [127:0] previous = 128'd1 | second_close_previous_classes | boot_classes_q
                | old_guard_classes[0] | old_guard_classes[1];
            wire [127:0] exclusions = install_booked_q ? exclusion_q : previous;
            wire install_take = second_source_install_cmd_ready && second_source_install_cmd_valid===1'b1;
            wire actual_source_take = second_job_valid===1'b1 && second_job_ready===1'b1;
            always_ff @(posedge clk) begin
                if (reset===1'b1) begin
                    {boot_classes_q,exclusion_q,install_booked_q,external_fault_q}<='0;
                end else if (reset===1'b0) begin
                    if (guard_req_valid[4]===1'b1 && guard_req_ready[4]===1'b1 && (^guard_req_tag[4])!==1'bx)
                        boot_classes_q[guard_req_tag[4][6:0]]<=1'b1;
                    if (install_take) {install_booked_q,exclusion_q}<={1'b1,previous};
                    // Do not make a new offer depend on the faults that
                    // same offer can diagnose. Foreign returns have their
                    // separate combinational reply-only gate below.
                    external_fault_q<=external_fault_q || path_input_fault || route_fault_local;
                end
            end

            for (genvar lane=0;lane<2;++lane) begin : g_source_phy
                wire maintenance = phy_cmd_op[lane]===3'd0 || phy_cmd_op[lane]===3'd1 || phy_cmd_op[lane]===3'd4;
                assign phy_no_offer[lane] = (phy_cmd_valid[lane]===1'b0 ||
                    (phy_cmd_valid[lane]===1'b1 && maintenance)) && phy_cpl_valid[lane]===1'b0;
            end
            // The existing cold service independently accounts for real
            // per-channel full native PHY token takes and payments. A
            // pending or merely offered data command/response is not idle.
            assign second_source_phy_quiet = stock_native_phy_idle===1'b1 && phy_no_offer===2'b11;
            assign second_source_data_quiet = pair_quiet && namespace_slot_idle===2'b11
                && source_feed[55:54]===2'b00;
            assign second_source_retire_transport_ready = second_source_cfg_close_selected
                && second_source_data_quiet && !second_source_data_active;
            assign second_source_consumed = actual_source_take;
            assign second_source_feed_audit = source_feed;
            assign second_source_protocol_fault = install_fault || close_fault_local || pair_fault || ns_fault;
            assign source_data_fault = pair_fault || ns_fault || external_fault_q;
            assign second_job_ready = native_second_job_ready && pair_start_ready;

            wire [1:0] i_valid,i_ready,i_enable,i_read,i_write,i_rsp_ready;
            wire [1:0] c_valid,c_enable,c_read,c_write,c_rsp_ready;
            wire [1:0][31:0] i_base,i_end,c_base,c_end;
            wire [1:0][7:0] i_tag,c_tag;
            wire [1:0][1:0] cfg_ready_by_owner;
            wire [127:0] close_reservations,unused_close_guard_classes;
            wire [1:0] install_owed,unused_install_raw_grants,close_owed;
            assign source_cfg_owed = install_owed | close_owed;
            wire unused_install_pinned,unused_source_used,unused_close_pinned;
            assign i_ready = cfg_ready_by_owner[0];

            VX_dxa_v2_second_source_window_install_owner #(.ENABLE_INSTALL(1'b1)) u_source_install (
                .clk,.reset,.independent_fault(external_fault_q || ns_fault || pair_fault),
                .first_retire_take(first_stock_pay),.first_close_take(first_source_pay),
                .first_retire_epoch(lease_retire_rsp_epoch),.first_retire_prepare(lease_retire_rsp_id),
                .first_retire_status(lease_retire_rsp_status),.first_retire_seen(lease_retire_rsp_stock_seen),
                .first_close_epoch(source_retire_rsp_epoch),.first_close_boot(source_retire_rsp_boot_id),
                .second_boot_take(second_boot_pay),.second_mount_fire(second_mount),.second_boot_epoch(boot_rsp_id),
                .second_boot_status(boot_rsp_status),.second_boot_committed(boot_rsp_committed_beats),
                .second_boot_verified(boot_rsp_verified_beats),.second_boot_fault_address(boot_rsp_fault_addr_valid),
                .second_prepare_take(second_prepare_pay),.second_prepare_id(prepare_rsp_id),
                .second_prepare_status(prepare_rsp_status),.second_prepare_seen(prepare_rsp_stock_seen),
                .second_alloc_status({1'b0,prepare_rsp_alloc_status}),.second_query_status({1'b0,prepare_rsp_query_status}),
                .second_lease_confirmed(second_stock_lease_confirmed),.second_lease_epoch(second_stock_lease_boot_id),
                .second_lease_prepare(second_stock_lease_prepare_id),
                .stock_route_owned(route_live && namespace_ready && !second_source_cfg_close_selected),
                .source_path_quiet(second_source_data_quiet && second_source_phy_quiet),
                .excluded_cfg_classes(exclusions),
                .cmd_valid(second_source_install_cmd_valid),.cmd_ready(second_source_install_cmd_ready),
                .cmd_epoch(second_source_install_cmd_epoch),.cmd_prepare(second_source_install_cmd_prepare),
                .cmd_base(32'h240),.cmd_end(32'h300),.cmd_install_tag(second_source_install_cmd_tag),
                .cfg_native_take(second_source_cfg_req_take),.cfg_native_rsp_valid(second_source_cfg_rsp_valid),
                .cfg_native_rsp_take(second_source_cfg_rsp_take),
                .cfg_native_enable(second_source_cfg_enable),.cfg_native_read(second_source_cfg_read),
                .cfg_native_write(second_source_cfg_write),.cfg_native_base(second_source_cfg_base),
                .cfg_native_end(second_source_cfg_end),.cfg_native_tag(second_source_cfg_tag),
                .cfg_native_rsp_tag(second_source_cfg_rsp_tag),.cfg_native_rsp_status(second_source_cfg_rsp_status),
                .cfg_req_ready(i_ready),.cfg_terminal_allow(second_source_cfg_terminal_allow),
                .cfg_req_valid(i_valid),.cfg_rsp_ready(i_rsp_ready),
                .cfg_req_enable(i_enable),.cfg_req_read(i_read),.cfg_req_write(i_write),
                .cfg_req_base(i_base),.cfg_req_end(i_end),.cfg_req_tag(i_tag),
                .cfg_pinned (unused_install_pinned),
                .cfg_owed   (install_owed),
                .actual_install_paid(second_source_actual_install),.actual_rollback_paid(second_source_actual_rollback),
                .native_installed(unused_install_raw_grants),.reserved_cfg_classes(second_source_cfg_reservations),
                .rsp_valid(second_source_install_rsp_valid),.rsp_ready(second_source_install_rsp_ready),
                .rsp_epoch(second_source_install_rsp_epoch),.rsp_prepare(second_source_install_rsp_prepare),
                .rsp_install_tag(second_source_install_rsp_install_tag),.rsp_status(second_source_install_rsp_status),
                .rsp_install_seen(second_source_install_rsp_install_seen),.rsp_rolled_back(second_source_install_rsp_rolled_back),
                .source_take(actual_source_take),.source_epoch(second_job_epoch),.source_prepare(second_job_prepare_id),
                .source_bytes(second_job_bytes),.source_base(second_job_base),.source_tag(second_job_tag),
                .source_allow,.source_used(unused_source_used),.close_handoff_allowed,.protocol_fault(install_fault)
            );

            wire [1:0] adapter_req_valid,adapter_req_ready,adapter_rsp_valid,adapter_rsp_ready;
            wire [1:0][1:0] adapter_req_op,adapter_rsp_op;
            wire [1:0][24:0] adapter_req_beat;
            wire [1:0][7:0] adapter_req_tag,adapter_rsp_tag;
            wire [1:0][511:0] adapter_req_data,adapter_rsp_data;
            wire [1:0][63:0] adapter_req_strobe;
            wire [1:0] adapter_rsp_corrected,adapter_rsp_error;
            wire feed_success = source_feed[34:33]===2'd0 && source_feed[0]===1'b0;
            VX_dxa_v2_second_source_window_pair #(.ENABLE_WINDOWS(1'b1)) u_source_pair (
                .clk,.reset,.start_take(actual_source_take),.start_ready(pair_start_ready),
                .start_allowed(source_allow && budget_ok && second_source_phy_quiet),
                .independent_data_fault(external_fault_q || ns_fault || (|second_source_foreign_head)),
                .feed_terminal_take(source_feed[43]),.feed_terminal_success(feed_success),
                .installer_release(close_handoff_allowed),
                .close_switch_valid(second_source_phy_quiet && namespace_slot_idle===2'b11 && source_feed[55:54]===2'b00),
                .close_switch_ready(switch_ready),.close_selected(second_source_cfg_close_selected),
                .data_active(second_source_data_active),.data_quiet(pair_quiet),.protocol_fault(pair_fault),
                .install_cfg_valid(i_valid),.closer_cfg_valid(c_valid),.owner_cfg_rsp_ready({c_rsp_ready,i_rsp_ready}),
                .owner_cfg_ready(cfg_ready_by_owner),.owner_cfg_enable({c_enable,i_enable}),.owner_cfg_read({c_read,i_read}),
                .owner_cfg_write({c_write,i_write}),.owner_cfg_base({c_base,i_base}),.owner_cfg_end({c_end,i_end}),
                .owner_cfg_tag({c_tag,i_tag}),.cfg_native_take(second_source_cfg_req_take),
                .cfg_native_rsp_valid(second_source_cfg_rsp_valid),.cfg_native_rsp_take(second_source_cfg_rsp_take),
                .cfg_native_enable(second_source_cfg_enable),.cfg_native_read(second_source_cfg_read),
                .cfg_native_write(second_source_cfg_write),.cfg_native_base(second_source_cfg_base),
                .cfg_native_end(second_source_cfg_end),.cfg_native_tag(second_source_cfg_tag),
                .cfg_native_rsp_tag(second_source_cfg_rsp_tag),.cfg_native_rsp_status(second_source_cfg_rsp_status),
                .client_req_valid(source_req_valid),.client_rsp_ready(source_rsp_ready),.client_req_ready(source_req_ready),
                .client_rsp_valid(source_rsp_valid),.client_req_op(source_req_op),.client_req_beat(source_req_beat),
                .client_req_tag(source_req_tag),.client_req_data(source_req_data),.client_req_strobe(source_req_strobe),
                .client_rsp_op(source_rsp_op),.client_rsp_tag(source_rsp_tag),.client_rsp_data(source_rsp_data),
                .client_rsp_corrected(source_rsp_corrected),.client_rsp_error(source_rsp_error),
                .guard_req_valid(adapter_req_valid),.guard_rsp_ready(adapter_rsp_ready),
                .guard_req_ready(adapter_req_ready),.guard_rsp_valid(adapter_rsp_valid),.guard_req_op(adapter_req_op),
                .guard_req_beat(adapter_req_beat),.guard_req_tag(adapter_req_tag),.guard_req_data(adapter_req_data),
                .guard_req_strobe(adapter_req_strobe),.guard_rsp_op(adapter_rsp_op),.guard_rsp_tag(adapter_rsp_tag),
                .guard_rsp_data(adapter_rsp_data),.guard_rsp_corrected(adapter_rsp_corrected),.guard_rsp_error(adapter_rsp_error)
            );

            VX_dxa_v2_second_source_guard_namespace u_source_namespace (
                .clk,.reset,.first_close_take(first_source_pay),.second_route_live(route_live),
                .first_req_valid(guard_req_valid[1:0]),.first_req_take(guard_req_valid[1:0] & guard_req_ready[1:0]),
                .first_rsp_valid(guard_rsp_valid[1:0]),.first_rsp_take(guard_rsp_valid[1:0] & guard_rsp_ready[1:0]),
                .first_req_op(guard_req_op[1:0]),.first_rsp_op(guard_rsp_op[1:0]),
                .first_req_tag(guard_req_tag[1:0]),.first_rsp_tag(guard_rsp_tag[1:0]),
                .source_start_take(actual_source_take),.source_bytes(second_job_bytes),
                .source_cfg_classes(second_source_cfg_reservations),.first_namespace_ready(namespace_ready),
                .source_budget_ok(budget_ok),.protocol_fault(ns_fault),.retired_guard_full(second_source_retired_guard_full),
                .current_guard_full(second_source_current_guard_full),.retired_guard_classes(old_guard_classes),
                .slot_idle(namespace_slot_idle),.foreign_head(second_source_foreign_head),
                .adapter_req_valid,.adapter_rsp_ready,.adapter_req_ready,.adapter_rsp_valid,
                .adapter_req_op,.adapter_req_beat,.adapter_req_tag,.adapter_req_data,.adapter_req_strobe,
                .adapter_rsp_op,.adapter_rsp_tag,.adapter_rsp_data,.adapter_rsp_corrected,.adapter_rsp_error,
                .guard_req_valid(owner_guard_req_valid[1]),.guard_rsp_ready(owner_guard_rsp_ready[1]),
                .guard_req_ready(owner_guard_req_ready[1]),.guard_rsp_valid(owner_guard_rsp_valid[1]),
                .guard_req_op(owner_guard_req_op[1]),.guard_req_beat(owner_guard_req_beat[1]),
                .guard_req_tag(owner_guard_req_tag[1]),.guard_req_data(owner_guard_req_data[1]),
                .guard_req_strobe(owner_guard_req_strobe[1]),.guard_rsp_op(owner_guard_rsp_op[1]),
                .guard_rsp_tag(owner_guard_rsp_tag[1]),.guard_rsp_data(owner_guard_rsp_data[1]),
                .guard_rsp_corrected(owner_guard_rsp_corrected[1]),.guard_rsp_error(owner_guard_rsp_error[1])
            );

            // Owner 1 stays selected after the independent TMEM free. Expose
            // actual taps *after* u_route, on the existing Guard-client side.
            wire [1:0] source_guard_req_valid = route_live ? guard_req_valid[1:0] : '0;
            wire [1:0] source_guard_rsp_valid = route_live ? guard_rsp_valid[1:0] : '0;
            assign second_source_guard_req_take = source_guard_req_valid & guard_req_ready[1:0];
            assign second_source_guard_rsp_take = source_guard_rsp_valid & guard_rsp_ready[1:0];
            assign second_source_guard_req_tag = route_live ? guard_req_tag[1:0] : '0;
            assign second_source_guard_rsp_tag = route_live ? guard_rsp_tag[1:0] : '0;
            assign second_source_guard_req_beat = route_live ? guard_req_beat[1:0] : '0;
            wire previous_routes_fenced = {source_open,import_ready,published,dest_grant_live,
                    second_import_published,second_writer_access,second_dest_grant_live} === '0
                && {first_terminal_closed_observed,write_close_complete,second_tmem_retire_fenced,
                    second_result_write_close_fenced,second_result_write_close_complete} === 5'b11111;

            // Keep the launch veto independent of post-mux CFG events.
            // The installer handoff and complete no-admission checks are
            // required at command acceptance, before a disable can issue.
            // The paid result-row owner is already DONE. Its stale VALID
            // and any unexpected C3 return must veto on this same edge,
            // before the respective sticky diagnoses become visible.
            wire error_scope_live = {install_booked_q,unused_source_used,first_terminal_closed_observed,
                    write_close_complete,allocation_live,second_dest_grant_live,second_import_published,
                    second_writer_access,second_read_failure_quarantined,second_source_data_quiet} === '1
                && {unused_install_pinned,install_owed,source_allow,second_source_data_active,
                    second_result_write_close_fenced,second_result_write_close_complete,second_tmem_retire_fenced,
                    second_read_failure_protocol_fault,second_read_failure_verify_owed,second_read_failure_rsp_valid,
                    guard_rsp_valid[3],second_result_readback_valid} === '0
                && second_dest_grant_epoch === second_stock_lease_boot_id
                && {second_dest_grant_base,second_dest_grant_end} === {64'h340,64'h380}
                && close_reservations === second_source_cfg_reservations;
            VX_dxa_v2_second_source_window_close_owner #(
                .ENABLE_CLOSE        (1'b1),
                .ENABLE_ERROR_REVOKE (SECOND_SOURCE_ERROR_REVOKE_CONFIGURED)
            ) u_source_close (
                .clk,.reset,.independent_fault(external_fault_q || ns_fault || pair_fault || install_fault),
                .first_source_close_take(first_source_pay),.first_closed_boot_id(source_retire_rsp_boot_id),
                .first_closed_epoch(source_retire_rsp_epoch),.second_boot_take(second_mount),.second_boot_id(boot_rsp_id),
                .second_lease_confirmed(second_stock_lease_confirmed),.second_lease_epoch(second_stock_lease_boot_id),
                .second_lease_prepare(second_stock_lease_prepare_id),.excluded_cfg_classes(exclusions),
                .retired_guard_classes(old_guard_classes),.retired_guard_frozen(namespace_ready),
                .cfg_native_take(second_source_cfg_req_take),.cfg_native_rsp_valid(second_source_cfg_rsp_valid),
                .cfg_native_rsp_take(second_source_cfg_rsp_take),.cfg_native_enable(second_source_cfg_enable),
                .cfg_native_read(second_source_cfg_read),.cfg_native_write(second_source_cfg_write),
                .cfg_native_base(second_source_cfg_base),.cfg_native_end(second_source_cfg_end),
                .cfg_native_tag(second_source_cfg_tag),.cfg_native_rsp_tag(second_source_cfg_rsp_tag),
                .cfg_native_rsp_status(second_source_cfg_rsp_status),
                .consume_take(actual_source_take),.consume_epoch(second_job_epoch),.consume_prepare(second_job_prepare_id),
                .consume_tag(second_job_tag),.consume_base(second_job_base),.consume_bytes(second_job_bytes),
                .source_byte_take(source_feed[53]),.source_byte_last(source_feed[52]),.source_terminal_take(source_feed[43]),
                .source_terminal_tag(source_feed[42:35]),.source_terminal_status(source_feed[34:33]),
                .source_terminal_bytes(source_feed[32:1]),.source_terminal_corrected(source_feed[0]),
                .guard_req_valid(source_guard_req_valid),.guard_req_take(second_source_guard_req_take),
                .guard_rsp_valid(source_guard_rsp_valid),.guard_rsp_take(second_source_guard_rsp_take),
                .guard_req_op(guard_req_op[1:0]),.guard_rsp_op(guard_rsp_op[1:0]),
                .guard_req_beat(second_source_guard_req_beat),.guard_req_tag(second_source_guard_req_tag),
                .guard_rsp_tag(second_source_guard_rsp_tag),.guard_req_strobe(guard_req_strobe[1:0]),
                .guard_rsp_error(guard_rsp_error[1:0]),.guard_rsp_corrected(guard_rsp_corrected[1:0]),
                .source_slot_idle(namespace_slot_idle & ~source_feed[55:54]),.source_phy_idle(second_source_phy_quiet),
                .p245_take(p245_pay),.p245_epoch(second_tmem_retire_rsp_epoch),.p245_prepare(second_tmem_retire_rsp_prepare_id),
                .p245_desc(second_tmem_retire_rsp_desc),.p245_region(second_tmem_retire_rsp_region),
                .p245_owner(second_tmem_retire_rsp_owner),.p245_status(second_tmem_retire_rsp_status),
                .p245_seen(second_tmem_retire_rsp_stock_seen),.p245_lower_paid(second_tmem_retire_rsp_lower_paid),
                .p245_stock_empty(second_tmem_retire_stock_empty),.p245_reuse_witness(second_tmem_retire_reuse_witness),
                .previous_routes_fenced,.cmd_valid(second_source_close_cmd_valid),.cmd_ready(second_source_close_cmd_ready),
                .cmd_epoch(second_source_close_cmd_epoch),.cmd_prepare(second_source_close_cmd_prepare),
                .cmd_source_tag(second_source_close_cmd_tag),.cfg_route_owned({2{second_source_cfg_close_selected && route_live}}),
                .cfg_req_ready(cfg_ready_by_owner[1]),.cfg_terminal_allow(second_source_cfg_terminal_allow),
                .cfg_req_valid(c_valid),.cfg_rsp_ready(c_rsp_ready),.cfg_req_tag(c_tag),
                .cfg_req_enable(c_enable),.cfg_req_read(c_read),.cfg_req_write(c_write),.cfg_req_base(c_base),.cfg_req_end(c_end),
                .cfg_route_pinned (unused_close_pinned),
                .cfg_owed         (close_owed),
                .actual_revoke_paid(second_source_actual_revoke),.reserved_cfg_classes(close_reservations),
                .accepted_guard_classes(unused_close_guard_classes),
                .rsp_valid(second_source_close_rsp_valid),.rsp_ready(second_source_close_rsp_ready),
                .rsp_epoch(second_source_close_rsp_epoch),.rsp_prepare(second_source_close_rsp_prepare),
                .rsp_source_tag(second_source_close_rsp_source_tag),.rsp_p245_desc(second_source_close_rsp_p245_desc),
                .rsp_install_tag(second_source_close_rsp_install_tag),.rsp_revoke_tag(second_source_close_rsp_revoke_tag),
                .rsp_status(second_source_close_rsp_status),.rsp_native_revoked(second_source_close_rsp_native_revoked),
                .source_closed(second_source_closed),.source_close_ack(second_source_close_ack),.protocol_fault(close_fault_local),
                .second_closed_epoch     (second_source_closed_epoch),
                .second_closed_prepare   (second_source_closed_prepare),
                .source_fence_valid,
                .source_fence_epoch,
                .source_fence_prepare,
                .source_fence_tag,
                .source_installed,
                .source_revoked,
                .source_guard_owed,
                .error_permit            (source_revoke_permit),
                .error_permit_epoch      (source_revoke_epoch),
                .error_permit_prepare    (source_revoke_prepare),
                .error_permit_tag        (source_revoke_tag),
                .error_permit_status     (source_revoke_status),
                .error_fault_sample      (source_revoke_fault_sample),
                .error_scope_live,
                .error_handoff_ok        (close_handoff_allowed),
                .error_cmd_valid         (second_source_error_cmd_valid),
                .error_cmd_ready         (second_source_error_cmd_ready),
                .error_cmd_epoch         (second_source_error_cmd_epoch),
                .error_cmd_prepare       (second_source_error_cmd_prepare),
                .error_cmd_tag           (second_source_error_cmd_tag),
                .error_active            (second_source_error_active),
                .error_protocol_fault    (second_source_error_protocol_fault),
                .error_booked            (second_source_error_booked),
                .error_cfg_owed          (second_source_error_cfg_owed),
                .error_known             (second_source_error_known),
                .error_revoked           (second_source_error_revoked),
                .error_rsp_valid         (second_source_error_rsp_valid),
                .error_rsp_ready         (second_source_error_rsp_ready),
                .error_rsp_epoch         (second_source_error_rsp_epoch),
                .error_rsp_prepare       (second_source_error_rsp_prepare),
                .error_rsp_source_tag    (second_source_error_rsp_source_tag),
                .error_rsp_install_tag   (second_source_error_rsp_install_tag),
                .error_rsp_revoke_tag    (second_source_error_rsp_revoke_tag),
                .error_rsp_read_status   (second_source_error_rsp_read_status),
                .error_rsp_booked        (second_source_error_rsp_booked),
                .error_rsp_known         (second_source_error_rsp_known),
                .error_rsp_revoked       (second_source_error_rsp_revoked),
                .error_rsp_cleanup_fault (second_source_error_rsp_cleanup_fault)
            );

            // CFG remains physically owned after retirement. Its selector
            // cannot be substituted by the lease or the local data fence.
`ifdef ASSERTIONS
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                actual_source_take |-> namespace_ready && budget_ok && pair_start_ready && second_source_phy_quiet);
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                switch_ready |-> second_source_data_quiet && source_feed[55:54] == 2'b00);
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                second_source_cfg_close_selected |-> route_live && close_reservations===second_source_cfg_reservations);
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                second_real_retire_take |-> second_source_cfg_close_selected && second_source_data_quiet && !second_source_data_active);
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                second_source_closed |-> second_source_cfg_close_selected && !second_source_data_active
                    && source_guard_req_valid===2'b00 && second_source_actual_revoke===2'b00);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                source_revoke_take |-> error_scope_live && close_handoff_allowed && source_fence_valid
                    && source_revoke_permit && !second_real_retire_take && source_cfg_owed == 0);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_source_error_active |-> second_read_failure_quarantined && second_source_cfg_close_selected
                    && unused_close_pinned && !second_source_closed && !second_source_close_ack
                    && !second_source_close_rsp_valid && !second_source_install_rsp_valid
                    && !second_host_cmd_ready && !second_host_result_valid && !host_result_valid
                    && !rearm_request_ready && !second_tmem_retire_reuse_witness);
            for (genvar lane=0; lane<2; ++lane) begin : g_error_receipt
                logic [7:0] installed_tag_q;
                always_ff @(posedge clk) begin
                    if (reset === 1'b1) begin
                        installed_tag_q <= '0;
                    end else if (second_source_actual_install[lane]) begin
                        installed_tag_q <= second_source_cfg_rsp_tag[lane];
                    end
                end
                assert property (@(posedge clk) disable iff (reset !== 1'b0)
                    second_source_error_active && second_source_cfg_req_take[lane]
                    |-> {second_source_cfg_enable[lane],second_source_cfg_read[lane],second_source_cfg_write[lane],
                         second_source_cfg_base[lane],second_source_cfg_end[lane]} === '0
                        && second_source_cfg_tag[lane] == (installed_tag_q ^ 8'h3d));
                assert property (@(posedge clk) disable iff (reset !== 1'b0)
                    second_source_error_active && second_source_cfg_rsp_take[lane]
                    |-> second_source_cfg_rsp_valid[lane] && second_source_error_cfg_owed[lane]);
                assert property (@(posedge clk) disable iff (reset !== 1'b0)
                    second_source_error_active && second_source_actual_revoke[lane]
                    |-> second_source_cfg_rsp_take[lane] && second_source_error_cfg_owed[lane]
                        && second_source_cfg_rsp_tag[lane] == (installed_tag_q ^ 8'h3d)
                        && second_source_cfg_rsp_status[lane] == 1);
            end
`endif
            wire unused_source_aux = &{1'b0,switch_ready,close_reservations};
        end else begin : g_legacy_second_source
            assign second_job_ready = native_second_job_ready;
            assign source_data_fault = 1'b0;
            // Original second direct data leg, no active interception.
            assign {owner_guard_req_valid[1],owner_guard_req_op[1],owner_guard_req_beat[1],
                owner_guard_req_tag[1],owner_guard_req_data[1],owner_guard_req_strobe[1],owner_guard_rsp_ready[1]} =
                {source_req_valid,source_req_op,source_req_beat,source_req_tag,source_req_data,source_req_strobe,source_rsp_ready};
            assign {source_req_ready,source_rsp_valid,source_rsp_op,source_rsp_tag,source_rsp_data,
                source_rsp_corrected,source_rsp_error} = {owner_guard_req_ready[1],owner_guard_rsp_valid[1],
                owner_guard_rsp_op[1],owner_guard_rsp_tag[1],owner_guard_rsp_data[1],
                owner_guard_rsp_corrected[1],owner_guard_rsp_error[1]};
            wire unused_disabled_source_audit=&{1'b0,source_feed,second_job_prepare_id};
        end

        VX_dxa_v2_guarded_gzip128_tmem_i8_kpair #(
            .READ_TAG(8'hc0), .RAW_RECORD_PROFILE(3), .REQUIRE_IMPORT_WRITE_ORIGIN(1'b1),
            .ENABLE_COMPUTE(SECOND_COMPUTE_CONFIGURED),
            .ATOMIC_COMPUTE_INTAKE(SECOND_COMPUTE_CONFIGURED)
        ) u_owner (
            .source_feed_audit(source_feed),
            .clk, .reset, .allocation_live(allocation_live && route_live),
            .tmem_protocol_fault(path_input_fault || route_fault_local || admission_fault || source_data_fault),
            .import_valid(second_job_valid), .import_ready(native_second_job_ready),
            .import_tag(second_job_tag), .import_epoch(second_job_epoch),
            .import_base(second_job_base), .import_bytes(second_job_bytes),
            .import_window_base(32'h240), .import_window_end(32'h300),
            .source_terminal_allow(1'b1), .gzip_terminal_allow(1'b1),
            .record_terminal_allow(1'b1), .store_terminal_allow(1'b1),
            .result_valid(second_import_rsp_valid), .result_ready(second_import_rsp_ready),
            .result_tag(second_import_rsp_tag), .result_epoch(second_import_rsp_epoch),
            .result_status(second_import_rsp_status), .result_tmem_paid(second_import_tmem_paid),
            .result_write_mask(second_import_write_mask), .published(second_import_published),
            `UNUSED_PIN(result_de_status), `UNUSED_PIN(result_de_paid), `UNUSED_PIN(result_gzip_status),
            `UNUSED_PIN(result_raw_error), `UNUSED_PIN(result_source_prefix_corrected),
            `UNUSED_PIN(result_row_qualified), `UNUSED_PIN(result_tmem_status), `UNUSED_PIN(published_epoch),
            `UNUSED_PIN(import_busy), `UNUSED_PIN(import_parked), .import_protocol_fault(owner_fault),
            .guard_req_valid(source_req_valid), .guard_req_ready(source_req_ready),
            .guard_req_op(source_req_op), .guard_req_beat(source_req_beat),
            .guard_req_tag(source_req_tag), .guard_req_data(source_req_data),
            .guard_req_strobe(source_req_strobe), .guard_rsp_valid(source_rsp_valid),
            .guard_rsp_ready(source_rsp_ready), .guard_rsp_op(source_rsp_op),
            .guard_rsp_tag(source_rsp_tag), .guard_rsp_data(source_rsp_data),
            .guard_rsp_corrected(source_rsp_corrected), .guard_rsp_error(source_rsp_error),
            .guard_protocol_fault(second_guard_fault), .source_protocol_fault(reader_fault),
            .st_req_valid(import_st_valid), .st_req_ready(import_st_ready), .st_req(import_st),
            .st_ack_valid(import_ack_valid), .st_ack_ready(import_ack_ready), .st_ack(import_ack),
            .full_write_commit(import_commit), .full_write_origin(import_origin),
            .ld_valid(second_compute_ld_valid), .ld_ready(second_compute_ld_ready), .ld_req(second_compute_ld_req),
            .ld_rsp_valid(second_compute_ld_rsp_valid), .ld_rsp_ready(second_compute_ld_rsp_ready),
            .ld_rsp(second_compute_ld_rsp), .compute_valid(second_writer_compute_valid),
            .compute_ready(gated_second_compute_ready), .compute_epoch(gated_second_compute_epoch),
            .compute_desc_id(gated_second_compute_desc_id),
            .ld_terminal_allow(1'b1), .array_terminal_allow(1'b1),
            .tile_valid(native_second_tile_valid), .tile_ready(raw_tile_ready),
            .tile_epoch(native_second_tile_epoch), .tile_desc_id(native_second_tile_desc_id),
            .tile_status(native_second_tile_status), .tile_data(native_second_tile_data), .tile_flags(native_second_tile_flags),
            .tile_ld_paid(native_second_tile_ld_paid), .tile_ld_ecc_ce(native_second_tile_ld_ecc_ce),
            .tile_ld_ecc_ue(native_second_tile_ld_ecc_ue), .tile_uop_paid(native_second_tile_uop_paid),
            .tile_ld_status(native_second_tile_ld_status), .tile_array_paid(native_second_tile_array_paid),
            `UNUSED_PIN(compute_busy), `UNUSED_PIN(compute_parked), .compute_protocol_fault(second_consumer_fault),
            .import_expected_crc32(second_job_crc), `UNUSED_PIN(result_verified_raw_codec_paid),
            `UNUSED_PIN(result_verified_raw_codec_status), `UNUSED_PIN(result_verified_raw_decoder_paid),
            `UNUSED_PIN(result_verified_raw_decoder_status), .import_codec(second_job_codec),
            .import_crc_present(second_job_crc_present), `UNUSED_PIN(result_record_codec),
            .terminal_take(second_local_take), .terminal_epoch(second_stock_lease_boot_id),
            .terminal_ready(second_import_terminal_ready)
        );
        if (SECOND_WRITEBACK_CONFIGURED) begin : g_second_writeback
            logic writer_route_q, writer_tag_booked_q, writer_tag_fault_q;
            logic [7:0] result_store_tag_q, second_import_rsp_tag_at_pay;
            logic [3:0][3:0][31:0] writer_tile_q;
            assign second_write_rsp_tile_data = second_write_rsp_valid && second_write_rsp_status===2'd0
                ? writer_tile_q : '0;
            wire wb_st_valid, wb_ack_ready, wb_capacity, native_writer_fault;
            wire initial_tag_eligible = ((^{second_result_store_tag,second_compute_desc_id})!==1'bx)
                && second_result_store_tag[6:0]!=second_import_rsp_tag_at_pay[6:0]
                && (accepted_stock_store_classes_q[second_result_store_tag[6:0]]===1'b0)
                && (accepted_stock_load_classes_q[second_compute_desc_id[6:0]^7'h40]===1'b0);
            assign second_result_tag_available = !active_tag_error_q && !writer_tag_fault_q
                && (writer_tag_booked_q || initial_tag_eligible);
            assign second_writeback_fault = native_writer_fault || active_tag_error_q || writer_tag_fault_q;
            wire unused_legacy_tile_ready = &{1'b0,second_tile_ready};
            tile_store_t wb_st;
            wire second_port_quiet = (import_st_valid===1'b0) && (owner_ack_valid[1]===1'b0)
                && (owner_commit[1].valid==='0) && (owner_origin[1].valid==='0)
                && (owner_origin[1].conflict==='0);
            assign second_writer_begin_ready = wb_capacity && second_port_quiet && writer_tag_booked_q
                && !writer_tag_fault_q && !active_tag_error_q;
            // Capture the associated store tag on the *external* buffered
            // compute command edge, not from live pins at native intake.
            // The writer and native compute are booked only together.
            always_ff @(posedge clk) begin
                if (reset===1'b1) begin
                    {writer_route_q,writer_tag_booked_q,writer_tag_fault_q,result_store_tag_q,
                        second_import_rsp_tag_at_pay,writer_tile_q}<='0;
                end else if (reset===1'b0) begin
                    if (second_import_rsp_valid && second_import_rsp_ready && second_import_rsp_status===0)
                        second_import_rsp_tag_at_pay<=second_import_rsp_tag;
                    if (second_compute_valid===1'b1 && second_compute_ready===1'b1) begin
                        result_store_tag_q<=second_result_store_tag;
                        writer_tag_booked_q<=1'b1;
                    end
                    if (second_compute_route_live && second_import_published && !writer_tag_booked_q
                        && (second_compute_valid!==1'b0) && (!initial_tag_eligible || second_compute_valid!==1'b1))
                        writer_tag_fault_q<=1'b1;
                    if (native_second_tile_valid===1'b1 && raw_tile_ready===1'b1)
                        writer_tile_q<=native_second_tile_data;
                    if (second_writer_compute_take)
                        writer_route_q<=1'b1;
                end
            end
            assign owner_st_valid[1] = writer_route_q ? wb_st_valid : import_st_valid;
            assign owner_store[1] = writer_route_q ? wb_st : import_st;
            assign owner_ack_ready[1] = writer_route_q ? wb_ack_ready : import_ack_ready;
            assign import_st_ready = !writer_route_q && owner_st_ready[1];
            assign import_ack_valid = !writer_route_q && owner_ack_valid[1];
            assign import_ack = import_ack_valid ? owner_ack[1] : '0;
            assign import_commit = writer_route_q ? '0 : owner_commit[1];
            assign import_origin = writer_route_q ? '0 : owner_origin[1];

            VX_dxa_v2_tmem_i32_kpair_retire_owner #(
                .REQUIRE_RESULT_WRITE_ORIGIN(1'b1), .ALLOW_EXTERNAL_READBACK_TERMINAL(SECOND_TMEM_LEASE_RETIRE_CONFIGURED)
            ) u_writer (
                .clk, .reset, .published(second_import_published), .published_epoch(second_stock_lease_boot_id),
                .route_protocol_fault(route_fault_local || second_compute_fault || active_tag_error_q || writer_tag_fault_q
                    || (writer_route_q && import_st_valid!==1'b0)),
                .tile_protocol_fault(second_consumer_fault), .begin_ready(wb_capacity),
                .begin_fire(second_writer_compute_take), .begin_epoch(gated_second_compute_epoch),
                .begin_desc_id(gated_second_compute_desc_id), .begin_import_tag(second_import_rsp_tag_at_pay),
                .begin_result_store_tag(result_store_tag_q),
                .begin_used_store_classes(accepted_stock_store_classes_q),
                .begin_used_load_classes(accepted_stock_load_classes_q),
                .tile_terminal_allow(1'b1), .tile_valid(native_second_tile_valid), .tile_ready(raw_tile_ready),
                .tile_epoch(native_second_tile_epoch), .tile_desc_id(native_second_tile_desc_id),
                .tile_status(native_second_tile_status), .tile_data(native_second_tile_data), .tile_flags(native_second_tile_flags),
                .tile_ld_paid(native_second_tile_ld_paid), .tile_ld_status(native_second_tile_ld_status),
                .tile_ld_ecc_ce(native_second_tile_ld_ecc_ce), .tile_ld_ecc_ue(native_second_tile_ld_ecc_ue),
                .tile_uop_paid(native_second_tile_uop_paid), .tile_array_paid(native_second_tile_array_paid),
                .st_req_valid(wb_st_valid), .st_req_ready(writer_route_q && owner_st_ready[1]), .st_req(wb_st),
                .st_terminal_allow(1'b1), .st_ack_valid(writer_route_q && owner_ack_valid[1]),
                .st_ack_ready(wb_ack_ready), .st_ack(owner_ack[1]),
                .full_write_commit(writer_route_q ? owner_commit[1] : '0),
                .full_write_origin(writer_route_q ? owner_origin[1] : '0),
                .write_rsp_valid(second_write_rsp_valid), .write_rsp_ready(second_write_rsp_ready),
                .write_rsp_epoch(second_write_rsp_epoch), .write_rsp_desc_id(second_write_rsp_desc_id),
                .write_rsp_status(second_write_rsp_status), .write_rsp_st_paid(second_write_rsp_st_paid),
                .write_rsp_st_status(second_write_rsp_st_status), .write_rsp_write_mask(second_write_rsp_write_mask),
                `UNUSED_PIN(write_rsp_tile_paid), `UNUSED_PIN(write_rsp_tile_status), `UNUSED_PIN(write_rsp_tile_flags),
                `UNUSED_PIN(write_rsp_tile_ld_paid), `UNUSED_PIN(write_rsp_tile_ld_status),
                `UNUSED_PIN(write_rsp_tile_ld_ecc_ce), `UNUSED_PIN(write_rsp_tile_ld_ecc_ue),
                `UNUSED_PIN(write_rsp_tile_uop_paid), `UNUSED_PIN(write_rsp_tile_array_paid),
                `UNUSED_PIN(write_retired), .result_access(second_writer_access), .read_cmd_valid(1'b0),
                `UNUSED_PIN(read_cmd_ready), .read_cmd_epoch('0), .read_cmd_desc_id('0),
                `UNUSED_PIN(ld_valid), .ld_ready(1'b0), `UNUSED_PIN(ld_req),
                .ld_terminal_allow(1'b0), .ld_rsp_valid(1'b0), `UNUSED_PIN(ld_rsp_ready), .ld_rsp('0),
                `UNUSED_PIN(read_rsp_valid), .read_rsp_ready(1'b0), `UNUSED_PIN(read_rsp_epoch),
                `UNUSED_PIN(read_rsp_desc_id), `UNUSED_PIN(read_rsp_status), `UNUSED_PIN(read_rsp_data),
                `UNUSED_PIN(read_rsp_ld_paid), `UNUSED_PIN(read_rsp_ld_status), `UNUSED_PIN(read_rsp_ld_lane_mask),
                `UNUSED_PIN(read_rsp_ld_ecc_ce), `UNUSED_PIN(read_rsp_ld_ecc_ue),
                `UNUSED_PIN(busy), `UNUSED_PIN(parked), .protocol_fault(native_writer_fault),
                .terminal_take(second_local_take), .terminal_epoch(second_stock_lease_boot_id),
                .terminal_ready(second_writer_terminal_ready)
            );
        end else begin : g_no_second_writeback
            assign {second_writer_terminal_ready,second_writer_access}='0;
            assign raw_tile_ready = second_tile_ready && !compute_cancel_valid;
            assign owner_st_valid[1] = import_st_valid;
            assign import_st_ready = owner_st_ready[1];
            assign owner_store[1] = import_st;
            assign import_ack_valid = owner_ack_valid[1];
            assign owner_ack_ready[1] = import_ack_ready;
            assign import_ack = owner_ack[1];
            assign import_commit = owner_commit[1];
            assign import_origin = owner_origin[1];
            assign {second_write_rsp_valid,second_write_rsp_epoch,second_write_rsp_desc_id,second_write_rsp_status,
                second_write_rsp_st_paid,second_write_rsp_st_status,second_write_rsp_write_mask,second_write_rsp_tile_data,
                second_writeback_fault}='0;
            assign {second_writer_begin_ready,second_result_tag_available}=2'b11;
            wire unused_writer_inputs = &{1'b0,second_result_store_tag,second_write_rsp_ready,
                accepted_stock_store_classes_q,accepted_stock_load_classes_q,second_writer_compute_take,active_tag_error_q};
        end
    end else begin : g_no_second_import
        assign {second_import_terminal_ready,second_writer_terminal_ready,second_writer_access}='0;
        assign {second_write_rsp_valid,second_write_rsp_epoch,second_write_rsp_desc_id,second_write_rsp_status,
            second_write_rsp_st_paid,second_write_rsp_st_status,second_write_rsp_write_mask,second_write_rsp_tile_data,second_writeback_fault}='0;
        assign {second_writer_begin_ready,second_result_tag_available}=2'b11;
        wire unused_writer_inputs = &{1'b0,second_result_store_tag,second_write_rsp_ready,
            accepted_stock_store_classes_q,accepted_stock_load_classes_q,active_tag_error_q};
        assign physical_second_route = 1'b0;
        assign {second_compute_ld_valid,second_compute_ld_req,second_compute_ld_rsp_ready,
                gated_second_compute_ready,second_tile_valid,second_tile_epoch,second_tile_desc_id,
                second_tile_status,second_tile_data,second_tile_flags,second_tile_ld_paid,
                second_tile_ld_ecc_ce,second_tile_ld_ecc_ue,second_tile_uop_paid,second_tile_ld_status,
                second_tile_array_paid,second_consumer_fault} = '0;
        wire unused_second_consumer = &{1'b0,gated_second_compute_valid,gated_second_compute_epoch,
            gated_second_compute_desc_id,second_compute_ld_ready,second_compute_ld_rsp_valid,second_writer_compute_take,
            second_compute_ld_rsp,second_tile_ready};
        assign {second_import_ready,second_import_rsp_valid,second_import_rsp_tag,second_import_rsp_epoch,
            second_import_rsp_status,second_import_tmem_paid,second_import_write_mask,
            second_import_published,second_import_fault} = '0;
        wire unused_secondary = &{1'b0, second_import_valid, second_import_tag, second_import_epoch,
            second_import_bytes, second_import_base, second_import_codec, second_import_crc_present,
            second_import_crc32, second_import_rsp_ready, first_terminal_closed_observed};
        assign {st_req_valid,st_req,st_ack_ready} = {first_st_req_valid,first_st_req,first_st_ack_ready};
        assign {first_st_req_ready,first_st_ack_valid,first_st_ack} = {st_req_ready,st_ack_valid,st_ack};
        assign {first_full_commit,first_full_origin} = {full_write_commit,full_write_origin};
        assign guard_req_valid[1:0] = first_guard_req_valid;
        assign first_guard_req_ready = guard_req_ready[1:0];
        assign guard_req_op[1:0] = first_guard_req_op;
        assign guard_req_beat[1:0] = first_guard_req_beat;
        assign guard_req_tag[1:0] = first_guard_req_tag;
        assign guard_req_data[1:0] = first_guard_req_data;
        assign guard_req_strobe[1:0] = first_guard_req_strobe;
        assign first_guard_rsp_valid = guard_rsp_valid[1:0];
        assign guard_rsp_ready[1:0] = first_guard_rsp_ready;
        assign first_guard_rsp_op = guard_rsp_op[1:0];
        assign first_guard_rsp_tag = guard_rsp_tag[1:0];
        assign first_guard_rsp_data = guard_rsp_data[1:0];
        assign first_guard_rsp_corrected = guard_rsp_corrected[1:0];
        assign first_guard_rsp_error = guard_rsp_error[1:0];
    end

    localparam bit SECOND_READBACK_CONFIGURED = ENABLE_SECOND_IMPORT && SECOND_IMPORT_CONFIGURED;
    if (ENABLE_SECOND_READBACK && !SECOND_READBACK_CONFIGURED) begin : g_bad_readback_options
        initial $fatal(1,"second stock readback needs the second guarded import");
    end
    if (ENABLE_SECOND_READBACK && SECOND_READBACK_CONFIGURED) begin : g_second_readback
        logic [127:0] retired_load_tags_q;
        logic retired_tag_fault_q;
        wire readback_ld_valid, readback_ld_rsp_ready;
        tile_load_t readback_ld_req;

        // Capture all first-lifetime accepted real LD tag classes, rather
        // than assuming only a compute descriptor or one export tag was used.
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                retired_load_tags_q <= '0;
                retired_tag_fault_q <= 1'b0;
            end else if (reset===1'b0 && !physical_second_route
                     && first_ld_valid===1'b1 && first_ld_ready===1'b1) begin
                if (((^first_ld_req.tag)===1'b0) || ((^first_ld_req.tag)===1'b1))
                    retired_load_tags_q[first_ld_req.tag[6:0]] <= 1'b1;
                else
                    retired_tag_fault_q <= 1'b1;
            end
        end
        assign previous_load_tag_classes = retired_load_tags_q;
        assign ld_valid = result_row_scope ? result_row_ld_valid : second_compute_route_live ? second_compute_ld_valid
            : physical_second_route ? readback_ld_valid : first_ld_valid;
        assign ld_req = result_row_scope ? result_row_ld_req : second_compute_route_live ? second_compute_ld_req
            : physical_second_route ? readback_ld_req : first_ld_req;
        assign ld_rsp_ready = result_row_scope ? result_row_ld_rsp_ready : second_compute_route_live ? second_compute_ld_rsp_ready
            : physical_second_route ? readback_ld_rsp_ready : first_ld_rsp_ready;
        assign second_compute_ld_ready = !result_row_scope && second_compute_route_live && ld_ready;
        assign second_compute_ld_rsp_valid = !result_row_scope && second_compute_route_live && ld_rsp_valid;
        assign second_compute_ld_rsp = second_compute_ld_rsp_valid ? ld_rsp : '0;
        assign first_ld_ready = !physical_second_route && ld_ready;
        assign first_ld_rsp_valid = !physical_second_route && ld_rsp_valid;
        assign first_ld_rsp = first_ld_rsp_valid ? ld_rsp : '0;

        VX_dxa_v2_second_import_readback_owner u_readback (
            .clk, .reset, .independent_fault(memory_fabric_fault || tmem_path_fault
                || second_import_fault || retired_tag_fault_q),
            .allocation_live(allocation_live && physical_second_route && second_stock_lease_confirmed),
            .second_import_take(second_import_rsp_valid && second_import_rsp_ready),
            .import_epoch(second_import_rsp_epoch), .confirmed_epoch(second_stock_lease_boot_id),
            .confirmed_prepare_id(second_stock_lease_prepare_id), .import_status(second_import_rsp_status),
            .import_tmem_paid(second_import_tmem_paid), .import_write_mask(second_import_write_mask),
            .second_published(second_import_published), .retired_read_tag_classes(retired_load_tags_q),
            .cmd_valid(second_readback_valid), .cmd_ready(second_readback_ready),
            .cmd_epoch(second_readback_epoch), .cmd_prepare_id(second_readback_prepare_id),
            .cmd_read_tag(second_readback_tag), .ld_valid(readback_ld_valid),
            .ld_ready(physical_second_route && !second_compute_route_live && ld_ready), .ld(readback_ld_req),
            .ld_rsp_valid(physical_second_route && !second_compute_route_live && ld_rsp_valid),
            .ld_rsp_ready(readback_ld_rsp_ready), .ld_rsp,
            .rsp_valid(second_readback_rsp_valid), .rsp_ready(second_readback_rsp_ready),
            .rsp_epoch(second_readback_rsp_epoch), .rsp_prepare_id(second_readback_rsp_prepare_id),
            .rsp_tag(second_readback_rsp_tag), .rsp_status(second_readback_rsp_status),
            .rsp_paid(second_readback_rsp_paid), .rsp_corrected(second_readback_rsp_corrected),
            .rsp_rows(second_readback_rsp_rows), .protocol_fault(second_readback_fault)
        );
    end else begin : g_no_second_readback
        assign {second_compute_ld_ready,second_compute_ld_rsp_valid,second_compute_ld_rsp,
                previous_load_tag_classes} = '0;
        wire unused_readback_consumer = &{1'b0,second_compute_ld_valid,second_compute_ld_req,
                 second_compute_ld_rsp_ready,second_compute_route_live,result_row_scope,
                 result_row_ld_valid,result_row_ld_req,result_row_ld_rsp_ready};
        assign {ld_valid,ld_req,ld_rsp_ready} = {first_ld_valid,first_ld_req,first_ld_rsp_ready};
        assign {first_ld_ready,first_ld_rsp_valid,first_ld_rsp} = {ld_ready,ld_rsp_valid,ld_rsp};
        assign {second_readback_ready,second_readback_rsp_valid,second_readback_rsp_epoch,
                second_readback_rsp_prepare_id,second_readback_rsp_tag,second_readback_rsp_status,
                second_readback_rsp_paid,second_readback_rsp_corrected,second_readback_rsp_rows,
                second_readback_fault} = '0;
        wire unused_readback = &{1'b0,physical_second_route,second_readback_valid,
            second_readback_epoch,second_readback_prepare_id,second_readback_tag,second_readback_rsp_ready};
    end

    if (SECOND_COMPUTE_CONFIGURED) begin : g_second_compute
        wire audited_readback;
        logic compute_route_q;
        logic compute_lower_idle_q;
        wire lower_idle = (ld_valid===1'b0) && (ld_rsp_valid===1'b0) && (second_readback_rsp_valid===1'b0);
        assign second_compute_route_live = (reset===1'b0) && compute_route_q;
        // Switch only at a settled no-debt boundary, not while any
        // readback command or held terminal can still pay.
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                compute_route_q<=1'b0;
                compute_lower_idle_q<=1'b0;
            end else if (reset===1'b0) begin
                compute_lower_idle_q<=physical_second_route && lower_idle;
                if (physical_second_route && audited_readback && lower_idle && compute_lower_idle_q)
                    compute_route_q<=1'b1;
            end
        end
        VX_dxa_v2_second_compute_admission u_grant (
            .clk, .reset, .independent_fault(memory_fabric_fault || tmem_path_fault
                || second_stock_fault || second_import_fault || second_readback_fault || second_consumer_fault),
            .second_lease_live(second_stock_lease_confirmed && allocation_live), .second_import_published,
            .confirmed_epoch(second_stock_lease_boot_id), .confirmed_prepare_id(second_stock_lease_prepare_id),
            .readback_take(second_readback_rsp_valid && second_readback_rsp_ready),
            .readback_epoch(second_readback_rsp_epoch), .readback_prepare_id(second_readback_rsp_prepare_id),
            .readback_tag(second_readback_rsp_tag), .readback_status(second_readback_rsp_status),
            .readback_stock_paid(second_readback_rsp_paid), .retired_read_tag_classes(previous_load_tag_classes),
            .cmd_valid(second_compute_valid), .cmd_ready(second_compute_ready),
            .cmd_epoch(second_compute_epoch), .cmd_desc_id(second_compute_desc_id),
            .stock_load_route_ready(second_compute_route_live && second_result_tag_available),
            .compute_ready(gated_second_compute_ready && second_writer_begin_ready),
            .compute_valid(gated_second_compute_valid), .compute_epoch(gated_second_compute_epoch),
            .compute_desc_id(gated_second_compute_desc_id), .abort_valid(second_compute_abort_valid),
            .abort_ready(second_compute_abort_ready), .abort_epoch(second_compute_abort_epoch),
            .abort_desc_id(second_compute_abort_desc_id), .cancel_pending(second_compute_cancel_pending),
            .cancel_valid(compute_cancel_valid),
            .cancel_ready(compute_cancel_ready), .cancel_epoch(compute_cancel_epoch),
            .cancel_desc_id(compute_cancel_desc_id), .readback_qualified(audited_readback),
            .protocol_fault(second_compute_fault)
        );
    end else begin : g_no_second_compute
        assign {second_compute_route_live,second_compute_ready,second_compute_fault,gated_second_compute_valid,
                gated_second_compute_epoch,gated_second_compute_desc_id,compute_cancel_valid,
                compute_cancel_epoch,compute_cancel_desc_id,second_compute_abort_ready,
                second_compute_cancel_pending} = '0;
        wire unused_compute_options = &{1'b0,second_compute_valid,second_compute_epoch,
            second_compute_abort_valid,second_compute_abort_epoch,second_compute_abort_desc_id,
            second_compute_desc_id,previous_load_tag_classes,gated_second_compute_ready,second_result_tag_available,
            compute_cancel_ready,compute_cancel_epoch,compute_cancel_desc_id};
    end

    if (SECOND_RESULT_READBACK_CONFIGURED) begin : g_second_result_readback
        wire first_readback_accept;
        logic write_paid_q, lower_quiet_q, result_row_route_q;
        logic writer_fault_q;
        wire owned_scope = second_stock_lease_confirmed && allocation_live && second_compute_route_live;
        wire lower_quiet = (second_compute_ld_valid===1'b0) && (ld_rsp_valid===1'b0)
            && (second_tile_valid===1'b0);
        wire store_take = second_write_rsp_valid===1'b1 && second_write_rsp_ready===1'b1;
        wire write_success = second_write_rsp_status===2'd0 && second_write_rsp_st_paid===1'b1
            && second_write_rsp_st_status===TMEM_STATUS_OK && second_write_rsp_write_mask===8'hff;
        // This selector changes only after the native compute and typed store
        // terminal paid and the actual load boundary was observed quiet twice.
        // It stays selected while an exposed LD request or return must drain.
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                {write_paid_q,lower_quiet_q,result_row_route_q,writer_fault_q}<='0;
            end else if (reset===1'b0) begin
                lower_quiet_q <= owned_scope && lower_quiet;
                writer_fault_q <= writer_fault_q || second_writeback_fault;
                if (store_take && write_success) write_paid_q<=1'b1;
                if (owned_scope && write_paid_q && lower_quiet && lower_quiet_q && !writer_fault_q)
                    result_row_route_q<=1'b1;
            end
        end
        assign result_row_scope = reset===1'b0 && result_row_route_q;
        assign second_result_readback_ready = first_readback_accept && result_row_scope;
        // Independently veto fresh reads on any late raw store activity;
        // the writer's diagnosis is sampled one cycle later.
        wire late_store_activity = result_row_scope &&
            (st_req_valid!==1'b0 || st_ack_valid!==1'b0 || full_write_commit.valid!=='0
             || full_write_origin.valid!=='0 || full_write_origin.conflict!=='0);
        VX_dxa_v2_second_result_readback_owner u_second_result_readback (
            .clk, .reset,
            .upstream_fault(memory_fabric_fault || tmem_path_fault || second_stock_fault || second_compute_fault
                || second_consumer_fault || writer_fault_q || late_store_activity || (result_row_scope && second_compute_ld_valid!==1'b0)),
            .allocation_live(owned_scope), .live_epoch(second_stock_lease_boot_id),
            .live_prepare_id(second_stock_lease_prepare_id), .store_paid_take(store_take),
            .store_epoch(second_write_rsp_epoch), .store_desc_id(second_write_rsp_desc_id),
            .store_status(second_write_rsp_status), .store_st_paid(second_write_rsp_st_paid),
            .store_st_status(second_write_rsp_st_status), .store_lane_evidence(second_write_rsp_write_mask),
            .store_tile_data(second_write_rsp_tile_data),
            .excluded_tag_classes(accepted_stock_store_classes_q | accepted_stock_load_classes_q),
            .cmd_valid(second_result_readback_valid && result_row_scope), .cmd_ready(first_readback_accept),
            .cmd_epoch(second_result_readback_epoch), .cmd_prepare_id(second_result_readback_prepare_id),
            .cmd_desc_id(second_result_readback_desc_id), .cmd_read_tag(second_result_readback_tag),
            .ld_valid(result_row_ld_valid), .ld_ready(result_row_scope && ld_ready), .ld(result_row_ld_req),
            .ld_rsp_valid(result_row_scope && ld_rsp_valid), .ld_rsp_ready(result_row_ld_rsp_ready), .ld_rsp,
            .rsp_valid(second_result_readback_rsp_valid), .rsp_ready(second_result_readback_rsp_ready),
            .rsp_epoch(second_result_readback_rsp_epoch), .rsp_prepare_id(second_result_readback_rsp_prepare_id),
            .rsp_desc_id(second_result_readback_rsp_desc_id), .rsp_read_tag(second_result_readback_rsp_tag),
            .rsp_status(second_result_readback_rsp_status), .rsp_ld_paid(second_result_readback_rsp_paid),
            .rsp_ld_status(second_result_readback_rsp_ld_status), .rsp_ld_ce(second_result_readback_rsp_ce),
            .rsp_ld_ue(second_result_readback_rsp_ue), .rsp_payload(second_result_readback_rsp_bytes),
            .protocol_fault(result_row_fault)
        );
    end else begin : g_no_second_result_readback
        assign {result_row_scope,result_row_fault,result_row_ld_valid,result_row_ld_req,result_row_ld_rsp_ready,
            second_result_readback_ready,second_result_readback_rsp_valid,second_result_readback_rsp_epoch,
            second_result_readback_rsp_prepare_id,second_result_readback_rsp_desc_id,second_result_readback_rsp_tag,
            second_result_readback_rsp_status,second_result_readback_rsp_paid,second_result_readback_rsp_ld_status,
            second_result_readback_rsp_ce,second_result_readback_rsp_ue,second_result_readback_rsp_bytes}='0;
        wire unused_row_read = &{1'b0,second_result_readback_valid,second_result_readback_epoch,
            second_result_readback_prepare_id,second_result_readback_desc_id,second_result_readback_tag,
            second_result_readback_rsp_ready};
    end

    if (SECOND_RESULT_AUTH_CONFIGURED) begin : g_second_result_auth
        logic host_seen_q, verified_seen_q, install_seen_q, revoke_seen_q, first_paid_q;
        logic old_quiet_q, second_window_q, route_fault_q;
        logic [31:0] host_epoch_q, verified_epoch_q, install_epoch_q, revoke_epoch_q;
        logic [63:0] host_dst_q, revoke_base_q, revoke_end_q;
        logic [7:0] install_tag_q;
        logic [6:0] verified_bytes_q;

        wire old_quiet = first_terminal_closed_observed && write_close_complete
            && (dest_grant_live===1'b0) && (old_write_req_valid===1'b0)
            && (guard_rsp_valid[2]===1'b0) && (guard_req_valid[3]===1'b0)
            && (guard_rsp_valid[3]===1'b0);
        wire first_close_qualified;
        wire first_candidate = !first_paid_q && host_seen_q && verified_seen_q
            && install_seen_q && revoke_seen_q && host_epoch_q===install_epoch_q
            && host_epoch_q===verified_epoch_q && host_epoch_q===revoke_epoch_q
            && host_dst_q===64'h300 && revoke_base_q===64'h300 && revoke_end_q===64'h340
            && verified_bytes_q===7'd64 && old_quiet && old_quiet_q
            && {base_protocol_fault,host_result_protocol_fault,retire_fault,second_stock_fault,result_row_fault}==='0;
        wire window_selected = reset===1'b0 && second_window_q;
        wire second_window_req_valid, second_window_rsp_ready;
        wire [1:0] second_window_req_op;
        wire [24:0] second_window_req_beat;
        wire [7:0] second_window_req_tag;
        wire [511:0] second_window_req_data;
        wire [63:0] second_window_req_strobe;
        wire cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write;
        wire [31:0] cfg_base, cfg_end;
        wire [7:0] cfg_tag,cfg_rsp_tag;
        wire cfg_rsp_valid,cfg_rsp_ready;
        wire [1:0] cfg_rsp_status;
        wire authority_fault, window_fault, auth_scoped_ready, second_data_fault;
        wire auth_cfg_valid, auth_cfg_ready, auth_cfg_enable, auth_cfg_allow_read, auth_cfg_allow_write;
        wire auth_cfg_rsp_valid, auth_cfg_rsp_ready;
        wire [31:0] auth_cfg_base, auth_cfg_end;
        wire [7:0] auth_cfg_tag, auth_cfg_rsp_tag;
        wire [1:0] auth_cfg_rsp_status;
        wire raw_grant_live;
        wire [31:0] raw_grant_epoch;
        wire [63:0] raw_grant_base, raw_grant_end;
        // Mask the public ability to write when the closer takes ownership.
        // The closer observes the unmasked P240 lifetime on its own input.
        assign {second_dest_grant_live,second_dest_grant_epoch,second_dest_grant_base,second_dest_grant_end} =
            second_result_write_close_fenced ? '0 : {raw_grant_live,raw_grant_epoch,raw_grant_base,raw_grant_end};
        wire data_req_valid, data_req_ready, data_rsp_valid, data_rsp_ready;
        wire [1:0] data_req_op, data_rsp_op;
        wire [24:0] data_req_beat;
        wire [7:0] data_req_tag, data_rsp_tag;
        wire [511:0] data_req_data, data_rsp_data;
        wire [63:0] data_req_strobe;
        wire data_rsp_corrected, data_rsp_error;
        wire [2:0] data_rsp_status;

        // Old and new window adapters never overlap on the physical lane.
        // Once switched, an unsolicited old write can only report a fault.
        assign guard_req_valid[2] = window_selected ? second_window_req_valid : old_write_req_valid;
        assign guard_req_op[2] = window_selected ? second_window_req_op : old_write_req_op;
        assign guard_req_beat[2] = window_selected ? second_window_req_beat : old_write_req_beat;
        assign guard_req_tag[2] = window_selected ? second_window_req_tag : old_write_req_tag;
        assign guard_req_data[2] = window_selected ? second_window_req_data : old_write_req_data;
        assign guard_req_strobe[2] = window_selected ? second_window_req_strobe : old_write_req_strobe;
        assign guard_rsp_ready[2] = window_selected ? second_window_rsp_ready : old_write_rsp_ready;
        assign old_write_req_ready = !window_selected && guard_req_ready[2];
        assign old_write_rsp_valid = !window_selected && guard_rsp_valid[2];
        assign {old_write_rsp_op,old_write_rsp_tag,old_write_rsp_data,old_write_rsp_corrected,old_write_rsp_error} =
            old_write_rsp_valid ? {guard_rsp_op[2],guard_rsp_tag[2],guard_rsp_data[2],guard_rsp_corrected[2],guard_rsp_error[2]} : '0;
        wire source_auth_tag_allowed = !SECOND_SOURCE_WINDOWS_CONFIGURED
            || ((^second_auth_tag)!==1'bx && (second_source_cfg_reservations &
                ((128'd1 << second_auth_tag[6:0]) | (128'd1 << (second_auth_tag[6:0] ^ 7'h3d)))) === '0);
        assign second_auth_ready = window_selected && auth_scoped_ready && source_auth_tag_allowed;
        assign second_auth_fault = authority_fault || window_fault || route_fault_q || second_data_fault;
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                {host_seen_q,verified_seen_q,install_seen_q,revoke_seen_q,first_paid_q,
                 old_quiet_q,second_window_q,route_fault_q,host_epoch_q,verified_epoch_q,install_epoch_q,
                 revoke_epoch_q,host_dst_q,revoke_base_q,revoke_end_q,install_tag_q,verified_bytes_q}<='0;
            end else if (reset===1'b0) begin
                old_quiet_q<=old_quiet;
                if (auth_rsp_valid===1'b1 && auth_rsp_ready===1'b1 && auth_rsp_status===2'd0
                    && auth_rsp_cfg_paid===1'b1 && auth_rsp_cfg_status===2'd0) begin
                    install_seen_q<=1'b1;
                    {install_epoch_q,install_tag_q}<={auth_rsp_epoch,auth_rsp_tag};
                end
                if (verify_rsp_valid===1'b1 && verify_rsp_ready===1'b1 && verify_rsp_status===3'd0
                    && verify_rsp_read_paid===1'b1 && {verify_rsp_read_error,verify_rsp_read_corrected}===2'b00) begin
                    verified_seen_q<=1'b1;
                    {verified_epoch_q,verified_bytes_q}<={verify_rsp_epoch,verify_rsp_verified_bytes};
                end
                if (host_result_valid===1'b1 && host_result_ready===1'b1) begin
                    host_seen_q<=1'b1;
                    {host_epoch_q,host_dst_q}<={host_result_epoch,host_result_dst};
                end
                if (old_destination_revoke_paid===1'b1) begin
                    revoke_seen_q<=1'b1;
                    {revoke_epoch_q,revoke_base_q,revoke_end_q}
                        <={old_destination_revoke_epoch,old_destination_revoke_base,old_destination_revoke_end};
                end
                if (first_close_qualified) begin
                    first_paid_q<=1'b1;
                    second_window_q<=1'b1;
                end
                if (window_selected && old_write_req_valid!==1'b0) route_fault_q<=1'b1;
            end
        end

        VX_dxa_v2_second_result_write_authority u_auth (
            .clk, .reset, .independent_fault(memory_fabric_fault || tmem_path_fault || second_stock_fault
                || result_row_fault || route_fault_q || window_fault),
            .first_close_take(first_candidate), .first_close_qualified, .first_host_paid(host_seen_q),
            .first_host_epoch(host_epoch_q), .first_close_epoch(revoke_epoch_q),
            .first_closed_base(revoke_base_q), .first_closed_end(revoke_end_q), .first_verified_bytes(verified_bytes_q),
            // The consumed native revoke above is exact-match-checked on
            // the first grant's captured install tag XOR 0x3d by its owner.
            .first_install_tag(install_tag_q), .first_revoke_tag(install_tag_q ^ 8'h3d),
            .cfg_window_idle(window_selected && guard_rsp_valid[2]===1'b0 && second_window_req_valid===1'b0),
            .lease_live(second_stock_lease_confirmed && allocation_live),
            .lease_epoch(second_stock_lease_boot_id), .lease_prepare_id(second_stock_lease_prepare_id),
            .row_take(second_result_readback_rsp_valid && second_result_readback_rsp_ready),
            .row_epoch(second_result_readback_rsp_epoch), .row_prepare_id(second_result_readback_rsp_prepare_id),
            .row_desc(second_result_readback_rsp_desc_id), .row_tag(second_result_readback_rsp_tag),
            .row_status(second_result_readback_rsp_status), .row_ld_paid(second_result_readback_rsp_paid),
            .row_ecc_ce(second_result_readback_rsp_ce), .row_ecc_ue(second_result_readback_rsp_ue),
            .row_ld_status(second_result_readback_rsp_ld_status), .row_bytes(second_result_readback_rsp_bytes),
            .auth_valid(window_selected && second_auth_valid && source_auth_tag_allowed), .auth_ready(auth_scoped_ready),
            .auth_epoch(second_auth_epoch), .auth_prepare_id(second_auth_prepare_id),
            .auth_desc(second_auth_desc), .auth_tag(second_auth_tag),
            .cfg_terminal_allow(1'b1), .cfg_valid(auth_cfg_valid), .cfg_ready(auth_cfg_ready),
            .cfg_enable(auth_cfg_enable), .cfg_allow_read(auth_cfg_allow_read), .cfg_allow_write(auth_cfg_allow_write),
            .cfg_window_base(auth_cfg_base), .cfg_window_end(auth_cfg_end), .cfg_tag(auth_cfg_tag),
            .cfg_rsp_valid(auth_cfg_rsp_valid), .cfg_rsp_ready(auth_cfg_rsp_ready),
            .cfg_rsp_tag(auth_cfg_rsp_tag), .cfg_rsp_status(auth_cfg_rsp_status),
            .auth_rsp_valid(second_auth_rsp_valid), .auth_rsp_ready(second_auth_rsp_ready),
            .auth_rsp_epoch(second_auth_rsp_epoch), .auth_rsp_prepare_id(second_auth_rsp_prepare_id),
            .auth_rsp_desc(second_auth_rsp_desc), .auth_rsp_tag(second_auth_rsp_tag),
            .auth_rsp_status(second_auth_rsp_status), .auth_rsp_cfg_status(second_auth_rsp_cfg_status),
            .auth_rsp_cfg_paid(second_auth_rsp_cfg_paid), .dest_grant_live(raw_grant_live),
            .dest_grant_epoch(raw_grant_epoch), .dest_grant_base(raw_grant_base),
            .dest_grant_end(raw_grant_end), .protocol_fault(authority_fault),
            .lease_retire_take(second_real_retire_take)
        );

        if (SECOND_RESULT_WRITE_CONFIGURED) begin : g_write_data
            logic [6:0] first_export_class_q, first_verify_class_q;
            always_ff @(posedge clk) begin
                if (reset===1'b1) {first_export_class_q,first_verify_class_q}<='0;
                else if (host_result_valid===1'b1 && host_result_ready===1'b1)
                    {first_export_class_q,first_verify_class_q}<={host_result_export_tag[6:0],host_result_verify_tag[6:0]};
            end
            wire [127:0] forbidden_classes = (128'b1 << first_export_class_q)
                | (128'b1 << first_verify_class_q) | second_close_reserved_classes | second_source_cfg_reservations;
            VX_dxa_v2_second_guarded_result_write_owner u_write (
                .clk, .reset,
                .independent_fault(memory_fabric_fault || tmem_path_fault || second_stock_fault || result_row_fault
                    || authority_fault || window_fault || route_fault_q),
                .lease_live(second_stock_lease_confirmed && allocation_live),
                .lease_epoch(second_stock_lease_boot_id), .lease_prepare_id(second_stock_lease_prepare_id),
                .row_take(second_result_readback_rsp_valid && second_result_readback_rsp_ready),
                .row_epoch(second_result_readback_rsp_epoch), .row_prepare_id(second_result_readback_rsp_prepare_id),
                .row_desc(second_result_readback_rsp_desc_id), .row_tag(second_result_readback_rsp_tag),
                .row_status(second_result_readback_rsp_status), .row_ld_paid(second_result_readback_rsp_paid),
                .row_ecc_ce(second_result_readback_rsp_ce), .row_ecc_ue(second_result_readback_rsp_ue),
                .row_ld_status(second_result_readback_rsp_ld_status), .row_bytes(second_result_readback_rsp_bytes),
                .grant_take(second_auth_rsp_valid && second_auth_rsp_ready), .grant_epoch(second_auth_rsp_epoch),
                .grant_prepare_id(second_auth_rsp_prepare_id), .grant_desc(second_auth_rsp_desc),
                .grant_tag(second_auth_rsp_tag), .grant_status(second_auth_rsp_status),
                .grant_cfg_status(second_auth_rsp_cfg_status), .grant_cfg_paid(second_auth_rsp_cfg_paid),
                .grant_live(second_dest_grant_live), .live_grant_epoch(second_dest_grant_epoch),
                .live_grant_base(second_dest_grant_base), .live_grant_end(second_dest_grant_end),
                .excluded_data_tag_classes(forbidden_classes),
                .cmd_valid(second_result_write_valid && window_selected), .cmd_ready(second_result_write_ready),
                .cmd_epoch(second_result_write_epoch), .cmd_prepare_id(second_result_write_prepare_id),
                .cmd_desc(second_result_write_desc), .cmd_tag(second_result_write_tag),
                .req_valid(data_req_valid), .req_ready(data_req_ready), .req_op(data_req_op),
                .req_beat(data_req_beat), .req_tag(data_req_tag), .req_data(data_req_data), .req_strobe(data_req_strobe),
                .wnd_rsp_valid(data_rsp_valid), .wnd_rsp_ready(data_rsp_ready), .wnd_rsp_op(data_rsp_op),
                .wnd_rsp_tag(data_rsp_tag), .wnd_rsp_data(data_rsp_data), .wnd_rsp_status(data_rsp_status),
                .wnd_rsp_error(data_rsp_error), .wnd_rsp_corrected(data_rsp_corrected),
                .rsp_valid(second_result_write_rsp_valid), .rsp_ready(second_result_write_rsp_ready),
                .rsp_epoch(second_result_write_rsp_epoch), .rsp_prepare_id(second_result_write_rsp_prepare_id),
                .rsp_desc(second_result_write_rsp_desc), .rsp_tag(second_result_write_rsp_tag),
                .rsp_destination(second_result_write_rsp_destination), .rsp_status(second_result_write_rsp_status),
                .rsp_write_paid(second_result_write_rsp_paid), .rsp_write_status(second_result_write_rsp_write_status),
                .protocol_fault(second_data_fault)
            );
        end else begin : g_no_write_data
            assign {data_req_valid,data_req_op,data_req_beat,data_req_tag,data_req_data,data_req_strobe,
                data_rsp_ready,second_data_fault,second_result_write_ready,second_result_write_rsp_valid,
                second_result_write_rsp_epoch,second_result_write_rsp_prepare_id,second_result_write_rsp_desc,
                second_result_write_rsp_tag,second_result_write_rsp_destination,second_result_write_rsp_status,
                second_result_write_rsp_paid,second_result_write_rsp_write_status}='0;
            wire unused_data_ports = &{1'b0,data_req_ready,data_rsp_valid,data_rsp_op,data_rsp_tag,data_rsp_data,
                second_close_reserved_classes,
                data_rsp_status,data_rsp_corrected,data_rsp_error,second_result_write_valid,second_result_write_epoch,
                second_result_write_prepare_id,second_result_write_desc,second_result_write_tag,second_result_write_rsp_ready};
        end

        if (SECOND_RESULT_WRITE_CLOSE_CONFIGURED) begin : g_close_write
            // Observe the actual paid c3 revoke (not a policy flag or the
            // old first job closure) and retire its exact read tag separately.
            logic read_revoke_q, close_w_install_seen_q;
            logic [7:0] read_revoke_tag_q;
            logic [6:0] close_reserved_tag_q;
            logic offered_enable_q, offered_read_q, offered_write_q;
            logic [31:0] offered_base_q, offered_end_q;
            wire verify_take = second_result_verify_rsp_valid===1'b1 && second_result_verify_rsp_ready===1'b1;
            wire exact_c3_revoke = second_result_verify_cfg_paid===1'b1 && second_result_verify_cfg_status===2'd1
                && {second_result_verify_cfg_enable,second_result_verify_cfg_allow_read,second_result_verify_cfg_allow_write}===3'b000
                && {second_result_verify_cfg_base,second_result_verify_cfg_end}==='0
                && (^second_result_verify_cfg_tag)!==1'bx;
            wire wrong_read_revoke = verify_take && second_result_verify_rsp_status===2'd0
                && (!read_revoke_q || read_revoke_tag_q!==(second_result_verify_rsp_read_tag ^ 8'h20));
            wire c2_data_quiet = data_req_valid===1'b0 && data_rsp_valid===1'b0 && second_window_req_valid===1'b0
                && guard_rsp_valid[2]===1'b0 && old_write_req_valid===1'b0;
            assign second_result_write_close_cfg_paid = window_selected && cfg_rsp_valid===1'b1 && cfg_rsp_ready===1'b1;
            assign {second_result_write_close_cfg_status,second_result_write_close_cfg_tag,second_result_write_close_cfg_enable,
                second_result_write_close_cfg_allow_read,second_result_write_close_cfg_allow_write,
                second_result_write_close_cfg_base,second_result_write_close_cfg_end} = second_result_write_close_cfg_paid ?
                {cfg_rsp_status,cfg_rsp_tag,offered_enable_q,offered_read_q,offered_write_q,offered_base_q,offered_end_q} : '0;
            wire real_w_install = second_result_write_close_cfg_paid && cfg_rsp_status===2'd0
                && {offered_enable_q,offered_read_q,offered_write_q}===3'b101
                && offered_base_q===32'h340 && offered_end_q===32'h380 && (^cfg_rsp_tag)!==1'bx;
            // Reserve this derived class for P241/P242. The closer sees
            // the previous retired classes without its own reservation.
            assign second_close_reserved_classes = close_w_install_seen_q ? (128'b1 << close_reserved_tag_q) : '0;
            always_ff @(posedge clk) begin
                if (reset===1'b1)
                    {read_revoke_q,read_revoke_tag_q,close_w_install_seen_q,close_reserved_tag_q,
                        offered_enable_q,offered_read_q,offered_write_q,offered_base_q,offered_end_q}<='0;
                else if (reset===1'b0) begin
                    if (exact_c3_revoke) {read_revoke_q,read_revoke_tag_q}<={1'b1,second_result_verify_cfg_tag};
                    if (cfg_valid===1'b1 && cfg_ready===1'b1)
                        {offered_enable_q,offered_read_q,offered_write_q,offered_base_q,offered_end_q}
                            <={cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end};
                    if (real_w_install) {close_w_install_seen_q,close_reserved_tag_q}<={1'b1,cfg_rsp_tag[6:0] ^ 7'h3d};
                end
            end

            VX_dxa_v2_second_guarded_result_write_close_owner u_close (
                .clk, .reset,
                .independent_fault(base_protocol_fault || retire_fault || second_stock_fault || result_row_fault
                    || authority_fault || window_fault || route_fault_q || second_data_fault || second_verify_fault
                    || wrong_read_revoke),
                .write_route_owned(window_selected), .write_path_quiet(c2_data_quiet),
                .lease_live(allocation_live && second_stock_lease_confirmed), .lease_epoch(second_stock_lease_boot_id),
                .lease_prepare_id(second_stock_lease_prepare_id),
                .retired_tag_classes(second_close_previous_classes | second_source_cfg_reservations),
                .install_valid(auth_cfg_valid), .install_ready(auth_cfg_ready),
                .install_enable(auth_cfg_enable), .install_allow_read(auth_cfg_allow_read), .install_allow_write(auth_cfg_allow_write),
                .install_base(auth_cfg_base), .install_end(auth_cfg_end), .install_tag(auth_cfg_tag),
                .install_rsp_valid(auth_cfg_rsp_valid), .install_rsp_ready(auth_cfg_rsp_ready),
                .install_rsp_tag(auth_cfg_rsp_tag), .install_rsp_status(auth_cfg_rsp_status),
                .grant_take(second_auth_rsp_valid && second_auth_rsp_ready), .grant_epoch(second_auth_rsp_epoch),
                .grant_prepare_id(second_auth_rsp_prepare_id), .grant_desc(second_auth_rsp_desc), .grant_tag(second_auth_rsp_tag),
                .grant_status(second_auth_rsp_status), .grant_cfg_status(second_auth_rsp_cfg_status), .grant_cfg_paid(second_auth_rsp_cfg_paid),
                .grant_live(raw_grant_live), .live_grant_epoch(raw_grant_epoch), .live_grant_base(raw_grant_base), .live_grant_end(raw_grant_end),
                .write_take(second_result_write_rsp_valid && second_result_write_rsp_ready),
                .write_epoch(second_result_write_rsp_epoch), .write_prepare_id(second_result_write_rsp_prepare_id),
                .write_desc(second_result_write_rsp_desc), .write_tag(second_result_write_rsp_tag),
                .write_destination(second_result_write_rsp_destination), .write_status(second_result_write_rsp_status),
                .write_paid(second_result_write_rsp_paid), .write_window_status(second_result_write_rsp_write_status),
                .verify_take, .verify_epoch(second_result_verify_rsp_epoch), .verify_prepare_id(second_result_verify_rsp_prepare_id),
                .verify_desc(second_result_verify_rsp_desc), .verify_write_tag(second_result_verify_rsp_write_tag),
                .verify_read_tag(second_result_verify_rsp_read_tag), .verify_destination(second_result_verify_rsp_destination),
                .verify_status(second_result_verify_rsp_status), .verify_install_paid(second_result_verify_rsp_install_paid),
                .verify_read_paid(second_result_verify_rsp_read_paid), .verify_revoke_paid(second_result_verify_rsp_revoke_paid),
                .verify_read_status(second_result_verify_rsp_read_status), .verify_read_corrected(second_result_verify_rsp_read_corrected),
                .verify_bytes(second_result_verify_rsp_verified_bytes),
                .cmd_valid(second_result_write_close_valid), .cmd_ready(second_result_write_close_ready),
                .cmd_epoch(second_result_write_close_epoch), .cmd_prepare_id(second_result_write_close_prepare_id),
                .cmd_desc(second_result_write_close_desc), .cmd_install_tag(second_result_write_close_install_tag),
                .cmd_write_tag(second_result_write_close_write_tag), .cmd_read_tag(second_result_write_close_read_tag),
                .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write, .cfg_base, .cfg_end, .cfg_tag,
                .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
                .rsp_valid(second_result_write_close_rsp_valid), .rsp_ready(second_result_write_close_rsp_ready),
                .rsp_epoch(second_result_write_close_rsp_epoch), .rsp_prepare_id(second_result_write_close_rsp_prepare_id),
                .rsp_desc(second_result_write_close_rsp_desc), .rsp_install_tag(second_result_write_close_rsp_install_tag),
                .rsp_write_tag(second_result_write_close_rsp_write_tag), .rsp_read_tag(second_result_write_close_rsp_read_tag),
                .rsp_close_tag(second_result_write_close_rsp_close_tag), .rsp_base(second_result_write_close_rsp_base),
                .rsp_end(second_result_write_close_rsp_end), .rsp_status(second_result_write_close_rsp_status),
                .rsp_cfg_paid(second_result_write_close_rsp_cfg_paid), .rsp_cfg_status(second_result_write_close_rsp_cfg_status),
                .write_policy_fenced(second_result_write_close_fenced), .actual_revoke_paid(second_result_write_close_actual_revoke),
                .close_complete(second_result_write_close_complete), .protocol_fault(second_close_fault)
            );
`ifdef ASSERTIONS
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                second_result_write_close_actual_revoke |-> second_result_write_close_cfg_paid
                && second_result_write_close_fenced && second_result_write_close_cfg_status==2'd1
                && {second_result_write_close_cfg_enable,second_result_write_close_cfg_allow_read,
                    second_result_write_close_cfg_allow_write,second_result_write_close_cfg_base,
                    second_result_write_close_cfg_end}=='0);
            assert property (@(posedge clk) disable iff (reset!==1'b0)
                second_result_write_close_fenced |-> !second_dest_grant_live && !second_result_write_ready);
`endif
        end else begin : g_passthrough_close
            assign {cfg_valid,cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end,cfg_tag,cfg_rsp_ready} =
                {auth_cfg_valid,auth_cfg_enable,auth_cfg_allow_read,auth_cfg_allow_write,auth_cfg_base,auth_cfg_end,auth_cfg_tag,auth_cfg_rsp_ready};
            assign {auth_cfg_ready,auth_cfg_rsp_valid,auth_cfg_rsp_tag,auth_cfg_rsp_status} =
                {cfg_ready,cfg_rsp_valid,cfg_rsp_tag,cfg_rsp_status};
            assign {second_close_fault,second_close_reserved_classes,second_result_write_close_ready,
                second_result_write_close_rsp_valid,second_result_write_close_rsp_epoch,second_result_write_close_rsp_prepare_id,
                second_result_write_close_rsp_desc,second_result_write_close_rsp_install_tag,second_result_write_close_rsp_write_tag,
                second_result_write_close_rsp_read_tag,second_result_write_close_rsp_close_tag,second_result_write_close_rsp_base,
                second_result_write_close_rsp_end,second_result_write_close_rsp_status,second_result_write_close_rsp_cfg_status,
                second_result_write_close_rsp_cfg_paid,second_result_write_close_fenced,second_result_write_close_complete,
                second_result_write_close_actual_revoke,second_result_write_close_cfg_paid,second_result_write_close_cfg_status,
                second_result_write_close_cfg_tag,second_result_write_close_cfg_enable,second_result_write_close_cfg_allow_read,
                second_result_write_close_cfg_allow_write,second_result_write_close_cfg_base,second_result_write_close_cfg_end}='0;
            wire unused_close_inputs = &{1'b0,second_result_write_close_valid,second_result_write_close_epoch,second_result_write_close_prepare_id,
                second_result_write_close_desc,second_result_write_close_install_tag,second_result_write_close_write_tag,
                second_result_write_close_read_tag,second_result_write_close_rsp_ready,second_close_previous_classes};
        end

        VX_hbm3e_guarded_window_port #(.ADDR_BITS(25), .CLIENT_TAG_BITS(8)) u_window (
            .clk, .reset, .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
            .cfg_window_base(cfg_base), .cfg_window_end(cfg_end), .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready,
            .cfg_rsp_tag, .cfg_rsp_status,
            .client_req_valid(data_req_valid), .client_req_ready(data_req_ready), .client_req_op(data_req_op),
            .client_req_beat(data_req_beat), .client_req_tag(data_req_tag), .client_req_data(data_req_data),
            .client_req_strobe(data_req_strobe), .client_rsp_valid(data_rsp_valid), .client_rsp_ready(data_rsp_ready),
            .client_rsp_op(data_rsp_op), .client_rsp_tag(data_rsp_tag), .client_rsp_data(data_rsp_data),
            .client_rsp_corrected(data_rsp_corrected), .client_rsp_error(data_rsp_error), .client_rsp_status(data_rsp_status),
            .guard_req_valid(second_window_req_valid), .guard_req_ready(window_selected && guard_req_ready[2]),
            .guard_req_op(second_window_req_op), .guard_req_beat(second_window_req_beat),
            .guard_req_tag(second_window_req_tag), .guard_req_data(second_window_req_data),
            .guard_req_strobe(second_window_req_strobe),
            .guard_rsp_valid(window_selected && guard_rsp_valid[2]), .guard_rsp_ready(second_window_rsp_ready),
            .guard_rsp_op(guard_rsp_op[2]), .guard_rsp_tag(guard_rsp_tag[2]), .guard_rsp_data(guard_rsp_data[2]),
            .guard_rsp_corrected(guard_rsp_corrected[2]), .guard_rsp_error(guard_rsp_error[2]), .protocol_fault(window_fault)
        );
    end else begin : g_no_second_result_auth
        assign {guard_req_valid[2],guard_req_op[2],guard_req_beat[2],guard_req_tag[2],guard_req_data[2],
             guard_req_strobe[2],guard_rsp_ready[2]} =
            {old_write_req_valid,old_write_req_op,old_write_req_beat,old_write_req_tag,old_write_req_data,old_write_req_strobe,old_write_rsp_ready};
        assign {old_write_req_ready,old_write_rsp_valid,old_write_rsp_op,old_write_rsp_tag,old_write_rsp_data,
             old_write_rsp_corrected,old_write_rsp_error} =
            {guard_req_ready[2],guard_rsp_valid[2],guard_rsp_op[2],guard_rsp_tag[2],guard_rsp_data[2],
             guard_rsp_corrected[2],guard_rsp_error[2]};
        assign {second_auth_fault,second_auth_ready,second_auth_rsp_valid,second_auth_rsp_epoch,
             second_auth_rsp_prepare_id,second_auth_rsp_desc,second_auth_rsp_tag,second_auth_rsp_status,
             second_auth_rsp_cfg_paid,second_auth_rsp_cfg_status,second_dest_grant_live,
             second_dest_grant_epoch,second_dest_grant_base,second_dest_grant_end,second_result_write_ready,
             second_result_write_rsp_valid,second_result_write_rsp_epoch,second_result_write_rsp_prepare_id,
             second_result_write_rsp_desc,second_result_write_rsp_tag,second_result_write_rsp_destination,
             second_result_write_rsp_status,second_result_write_rsp_paid,second_result_write_rsp_write_status}='0;
        assign {second_close_fault,second_close_reserved_classes,second_result_write_close_ready,
                second_result_write_close_rsp_valid,second_result_write_close_rsp_epoch,second_result_write_close_rsp_prepare_id,
                second_result_write_close_rsp_desc,second_result_write_close_rsp_install_tag,second_result_write_close_rsp_write_tag,
                second_result_write_close_rsp_read_tag,second_result_write_close_rsp_close_tag,second_result_write_close_rsp_base,
                second_result_write_close_rsp_end,second_result_write_close_rsp_status,second_result_write_close_rsp_cfg_status,
                second_result_write_close_rsp_cfg_paid,second_result_write_close_fenced,second_result_write_close_complete,
                second_result_write_close_actual_revoke,second_result_write_close_cfg_paid,second_result_write_close_cfg_status,
                second_result_write_close_cfg_tag,second_result_write_close_cfg_enable,second_result_write_close_cfg_allow_read,
                second_result_write_close_cfg_allow_write,second_result_write_close_cfg_base,second_result_write_close_cfg_end}='0;
        wire unused_close_inputs = &{1'b0,second_result_write_close_valid,second_result_write_close_epoch,second_result_write_close_prepare_id,
                second_result_write_close_desc,second_result_write_close_install_tag,second_result_write_close_write_tag,
                second_result_write_close_read_tag,second_result_write_close_rsp_ready,second_close_previous_classes,second_close_reserved_classes};
        wire unused_second_auth = &{1'b0,second_auth_valid,second_auth_epoch,second_auth_prepare_id,
            second_auth_desc,second_auth_tag,second_auth_rsp_ready,old_destination_revoke_paid,
            old_destination_revoke_epoch,old_destination_revoke_base,old_destination_revoke_end,
            second_result_write_valid,second_result_write_epoch,second_result_write_prepare_id,second_result_write_desc,
            second_result_write_tag,second_result_write_rsp_ready};
    end

    if (SECOND_RESULT_VERIFY_CONFIGURED) begin : g_second_result_verify
        wire selected, retire_fault_local, owner_fault, window_fault, owner_ready;
        wire [127:0] first_classes;
        wire [7:0] native_xor;
        wire cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write;
        wire [31:0] cfg_base, cfg_end;
        wire [7:0] cfg_tag, cfg_rsp_tag;
        wire cfg_rsp_valid, cfg_rsp_ready;
        wire [1:0] cfg_rsp_status;
        wire read_valid, read_ready, read_rsp_valid, read_rsp_ready, read_rsp_error, read_rsp_corrected;
        wire [1:0] read_op, read_rsp_op;
        wire [24:0] read_beat;
        wire [7:0] read_tag, read_rsp_tag;
        wire [511:0] read_rsp_data;
        wire [2:0] read_rsp_status;
        wire new_req_valid, new_rsp_ready;
        wire [1:0] new_req_op;
        wire [24:0] new_req_beat;
        wire [7:0] new_req_tag;
        wire [511:0] new_req_data;
        wire [63:0] new_req_strobe;

        // Neither this owner's protocol_fault nor the global diagnostic is
        // fed back into new work. A later fault cannot move the physical
        // route back and steal an already owned second response or revoke.
        wire earlier_fault = base_protocol_fault || host_result_protocol_fault || retire_fault
            || second_stock_fault || second_import_fault || second_readback_fault || second_compute_fault
            || second_consumer_fault || second_writeback_fault || result_row_fault || second_auth_fault;

        VX_dxa_v2_second_verify_lane_handoff u_release_first (
            .clk, .reset, .independent_fault(earlier_fault), .first_terminal_closed(first_terminal_closed_observed),
            .cfg_take(old_verify_cfg_pay), .cfg_status(old_verify_cfg_status), .cfg_tag(old_verify_cfg_tag),
            .cfg_epoch(old_verify_cfg_epoch), .cfg_base(old_verify_cfg_base), .cfg_end(old_verify_cfg_end),
            .old_req_valid(old_verify_req_valid), .old_req_ready(old_verify_req_ready), .old_req_op(old_verify_req_op),
            .old_req_beat(old_verify_req_beat), .old_req_tag(old_verify_req_tag),
            .old_req_data(old_verify_req_data), .old_req_strobe(old_verify_req_strobe),
            .lane_rsp_valid(guard_rsp_valid[3]), .old_rsp_ready(old_verify_rsp_ready),
            .old_rsp_op(old_verify_rsp_op), .old_rsp_tag(old_verify_rsp_tag), .old_rsp_data(old_verify_rsp_data),
            .old_rsp_error(old_verify_rsp_error), .old_rsp_corrected(old_verify_rsp_corrected),
            .report_valid(verify_rsp_valid), .report_ready(verify_rsp_ready), .report_epoch(verify_rsp_epoch),
            .report_desc(verify_rsp_desc_id), .report_export_tag(verify_rsp_export_tag), .report_verify_tag(verify_rsp_tag),
            .report_dst(verify_rsp_dst), .report_status(verify_rsp_status), .report_bytes(verify_rsp_verified_bytes),
            .report_cfg_paid(verify_rsp_cfg_paid), .report_cfg_status(verify_rsp_cfg_status),
            .report_read_paid(verify_rsp_read_paid), .report_read_status(verify_rsp_read_status),
            .report_error(verify_rsp_read_error), .report_corrected(verify_rsp_read_corrected),
            .host_valid(host_result_valid), .host_ready(host_result_ready), .host_epoch(host_result_epoch),
            .host_desc(host_result_desc_id), .host_export_tag(host_result_export_tag), .host_verify_tag(host_result_verify_tag),
            .host_dst(host_result_dst), .second_selected(selected), .native_xor,
            .retired_tag_classes(first_classes), .protocol_fault(retire_fault_local)
        );

        assign {guard_req_valid[3],guard_req_op[3],guard_req_beat[3],guard_req_data[3],guard_req_strobe[3],guard_rsp_ready[3]} =
            selected ? {new_req_valid,new_req_op,new_req_beat,new_req_data,new_req_strobe,new_rsp_ready}
                     : {old_verify_req_valid,old_verify_req_op,old_verify_req_beat,old_verify_req_data,old_verify_req_strobe,old_verify_rsp_ready};
        assign guard_req_tag[3] = selected ? (new_req_valid ? new_req_tag ^ native_xor : '0) : old_verify_req_tag;
        assign old_verify_req_ready = !selected && guard_req_ready[3];
        assign old_verify_rsp_valid = !selected && guard_rsp_valid[3];
        assign {old_verify_rsp_op,old_verify_rsp_tag,old_verify_rsp_data,old_verify_rsp_corrected,old_verify_rsp_error} =
            old_verify_rsp_valid ? {guard_rsp_op[3],guard_rsp_tag[3],guard_rsp_data[3],guard_rsp_corrected[3],guard_rsp_error[3]} : '0;

        logic first_write_booked_q, second_grant_booked_q;
        logic [6:0] first_write_cfg_q, second_write_cfg_q;
        logic [7:0] second_write_desc_q;
        logic [31:0] second_write_epoch_q, second_write_cookie_q;
        wire first_grant_ok = auth_rsp_valid===1'b1 && auth_rsp_ready===1'b1 &&
            auth_rsp_status===2'd0 && auth_rsp_cfg_paid===1'b1 && auth_rsp_cfg_status===2'd0 && (^auth_rsp_tag)!==1'bx;
        wire second_grant_ok = second_auth_rsp_valid===1'b1 && second_auth_rsp_ready===1'b1
            && second_auth_rsp_status===2'd0 && second_auth_rsp_cfg_paid===1'b1 && second_auth_rsp_cfg_status===2'd0
            && (^{second_auth_rsp_epoch,second_auth_rsp_prepare_id,second_auth_rsp_desc,second_auth_rsp_tag})!==1'bx;
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                {first_write_booked_q,second_grant_booked_q,first_write_cfg_q,second_write_cfg_q,
                 second_write_desc_q,second_write_epoch_q,second_write_cookie_q}<='0;
            end else if (reset===1'b0) begin
                if (first_grant_ok) begin
                    first_write_booked_q<=1'b1; first_write_cfg_q<=auth_rsp_tag[6:0];
                end
                if (second_grant_ok) begin
                    second_grant_booked_q<=1'b1;
                    {second_write_epoch_q,second_write_cookie_q,second_write_desc_q,second_write_cfg_q}<=
                        {second_auth_rsp_epoch,second_auth_rsp_prepare_id,second_auth_rsp_desc,second_auth_rsp_tag[6:0]};
                end
            end
        end
        // In the first write owner the exact paid revoke is its install tag
        // XOR 0x3d; the first paid host receipt cannot precede that revoke.
        assign second_close_previous_classes = first_classes | accepted_stock_store_classes_q | accepted_stock_load_classes_q
            | (128'b1 << first_write_cfg_q) | (128'b1 << (first_write_cfg_q ^ 7'h3d))
            | (128'b1 << second_write_cfg_q);
        wire [127:0] excluded_classes = second_close_previous_classes | second_close_reserved_classes
            | second_source_cfg_reservations;
        wire row_take = second_result_readback_rsp_valid && second_result_readback_rsp_ready;
        wire row_inconsistent = row_take && second_result_readback_rsp_status===2'd0
            && (second_result_readback_rsp_ld_status!==TMEM_STATUS_OK
                || {second_result_readback_rsp_ce,second_result_readback_rsp_ue}!==2'b00);
        wire paid_write = second_result_write_rsp_valid && second_result_write_rsp_ready;
        wire booked_write = first_write_booked_q && second_grant_booked_q
            && second_result_write_rsp_epoch===second_write_epoch_q
            && second_result_write_rsp_prepare_id===second_write_cookie_q && second_result_write_rsp_desc===second_write_desc_q
            && second_dest_grant_live===1'b1 && second_dest_grant_epoch===second_write_epoch_q
            && second_dest_grant_base===64'h340 && second_dest_grant_end===64'h380;
        wire wrong_grant = paid_write && !booked_write;
        assign second_result_verify_ready = selected && owner_ready;
        assign second_verify_fault = retire_fault_local || owner_fault || window_fault;

        VX_dxa_v2_second_guarded_result_verify_owner u_verify (
            .clk, .reset, .independent_fault(retire_fault_local || window_fault || row_inconsistent || wrong_grant),
            .lease_live(second_stock_lease_confirmed && allocation_live), .lease_epoch(second_stock_lease_boot_id),
            .lease_prepare_id(second_stock_lease_prepare_id),
            .row_take, .row_epoch(second_result_readback_rsp_epoch), .row_prepare_id(second_result_readback_rsp_prepare_id),
            .row_desc(second_result_readback_rsp_desc_id), .row_tag(second_result_readback_rsp_tag),
            .row_status(second_result_readback_rsp_status), .row_ld_paid(second_result_readback_rsp_paid),
            .row_payload(second_result_readback_rsp_bytes),
            .write_take(paid_write), .write_epoch(second_result_write_rsp_epoch),
            .write_prepare_id(second_result_write_rsp_prepare_id), .write_desc(second_result_write_rsp_desc),
            .write_tag(second_result_write_rsp_tag), .write_destination(second_result_write_rsp_destination),
            .write_status(second_result_write_rsp_status), .write_paid(second_result_write_rsp_paid),
            .write_window_status(second_result_write_rsp_write_status), .retired_tag_classes(excluded_classes),
            .cmd_valid(selected && second_result_verify_valid), .cmd_ready(owner_ready),
            .cmd_epoch(second_result_verify_epoch), .cmd_prepare_id(second_result_verify_prepare_id),
            .cmd_desc(second_result_verify_desc), .cmd_write_tag(second_result_verify_write_tag), .cmd_read_tag(second_result_verify_read_tag),
            .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write, .cfg_base, .cfg_end,
            .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
            .read_valid, .read_ready, .read_op, .read_beat, .read_tag, .read_rsp_valid, .read_rsp_ready,
            .read_rsp_op, .read_rsp_tag, .read_rsp_payload(read_rsp_data), .read_rsp_status, .read_rsp_error, .read_rsp_corrected,
            .rsp_valid(second_result_verify_rsp_valid), .rsp_ready(second_result_verify_rsp_ready),
            .rsp_epoch(second_result_verify_rsp_epoch), .rsp_prepare_id(second_result_verify_rsp_prepare_id),
            .rsp_desc(second_result_verify_rsp_desc), .rsp_write_tag(second_result_verify_rsp_write_tag),
            .rsp_read_tag(second_result_verify_rsp_read_tag), .rsp_destination(second_result_verify_rsp_destination),
            .rsp_status(second_result_verify_rsp_status), .rsp_install_paid(second_result_verify_rsp_install_paid),
            .rsp_read_paid(second_result_verify_rsp_read_paid), .rsp_revoke_paid(second_result_verify_rsp_revoke_paid),
            .rsp_read_status(second_result_verify_rsp_read_status), .rsp_read_corrected(second_result_verify_rsp_read_corrected),
            .rsp_verified_bytes(second_result_verify_rsp_verified_bytes), .rsp_verified_payload(second_result_verify_rsp_verified_payload),
            .protocol_fault(owner_fault)
        );
        // Capture the real accepted CFG pins, then observe the native echo
        // only on its paid edge. This instrumentation cannot qualify a grant.
        logic cfg_enable_q, cfg_allow_read_q, cfg_allow_write_q;
        logic [31:0] cfg_base_q, cfg_end_q;
        always_ff @(posedge clk) begin
            if (reset===1'b1)
                {cfg_enable_q,cfg_allow_read_q,cfg_allow_write_q,cfg_base_q,cfg_end_q}<='0;
            else if (reset===1'b0 && cfg_valid===1'b1 && cfg_ready===1'b1)
                {cfg_enable_q,cfg_allow_read_q,cfg_allow_write_q,cfg_base_q,cfg_end_q}
                    <={cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end};
        end
        assign second_result_verify_cfg_paid = selected && cfg_rsp_valid===1'b1 && cfg_rsp_ready===1'b1;
        assign {second_result_verify_cfg_status,second_result_verify_cfg_tag,second_result_verify_cfg_enable,
                second_result_verify_cfg_allow_read,second_result_verify_cfg_allow_write,
                second_result_verify_cfg_base,second_result_verify_cfg_end} =
            second_result_verify_cfg_paid
                ? {cfg_rsp_status,cfg_rsp_tag,cfg_enable_q,cfg_allow_read_q,cfg_allow_write_q,cfg_base_q,cfg_end_q} : '0;

        // This adapter has no WRITE source, and no connection to host output.
        // It cannot revoke lane 2: its decommission pays on its own CFG bus.
        VX_hbm3e_guarded_window_port #(.ADDR_BITS(25), .CLIENT_TAG_BITS(8)) u_read_window (
            .clk, .reset, .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
            .cfg_window_base(cfg_base), .cfg_window_end(cfg_end), .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
            .client_req_valid(read_valid), .client_req_ready(read_ready), .client_req_op(read_op), .client_req_beat(read_beat),
            .client_req_tag(read_tag), .client_req_data(512'b0), .client_req_strobe(64'b0),
            .client_rsp_valid(read_rsp_valid), .client_rsp_ready(read_rsp_ready), .client_rsp_op(read_rsp_op), .client_rsp_tag(read_rsp_tag),
            .client_rsp_data(read_rsp_data), .client_rsp_status(read_rsp_status), .client_rsp_error(read_rsp_error),
            .client_rsp_corrected(read_rsp_corrected),
            .guard_req_valid(new_req_valid), .guard_req_ready(selected && guard_req_ready[3]), .guard_req_op(new_req_op),
            .guard_req_beat(new_req_beat), .guard_req_tag(new_req_tag), .guard_req_data(new_req_data), .guard_req_strobe(new_req_strobe),
            .guard_rsp_valid(selected && guard_rsp_valid[3]), .guard_rsp_ready(new_rsp_ready), .guard_rsp_op(guard_rsp_op[3]),
            .guard_rsp_tag(guard_rsp_tag[3] ^ native_xor), .guard_rsp_data(guard_rsp_data[3]),
            .guard_rsp_corrected(guard_rsp_corrected[3]), .guard_rsp_error(guard_rsp_error[3]), .protocol_fault(window_fault)
        );

        if (SECOND_READ_FAILURE_CONFIGURED) begin : g_read_failure
            // This independent diagnostic reads the settled native debts
            // and both kinds of permission. No return arc to old producers.
            wire no_admission = {prepare_ready,rearm_request_ready,second_import_ready,
                second_readback_ready,second_compute_ready,second_compute_native_commit,
                second_result_readback_ready,second_auth_ready,second_result_write_ready,
                second_result_verify_ready,second_result_write_close_ready,second_host_cmd_ready,
                second_tmem_retire_cmd_ready,second_source_install_cmd_ready,second_source_close_cmd_ready,
                boot_start_valid && boot_start_ready,import_valid && import_ready} === '0;
            wire c3_response = selected && guard_rsp_valid[3] && guard_rsp_ready[3];
            wire no_other_data = {guard_req_valid,guard_rsp_valid[4],guard_rsp_valid[2:0],
                stock_native_alloc_take,stock_native_alloc_rsp.valid,stock_native_query_valid,
                second_tmem_lower_cmd_take,second_tmem_lower_rsp_take,second_source_consumed,
                second_source_data_active,second_source_guard_req_take,second_source_guard_rsp_take,
                second_import_rsp_valid,second_readback_rsp_valid,second_tile_valid,second_write_rsp_valid,
                second_result_readback_rsp_valid,second_auth_rsp_valid,second_result_write_rsp_valid,
                second_result_write_close_rsp_valid,second_result_write_close_cfg_paid,
                second_result_write_close_actual_revoke,host_result_valid,second_host_result_valid,
                second_tmem_retire_rsp_valid,second_tmem_retire_fenced,second_tmem_retire_stock_empty,
                second_tmem_retire_reuse_witness,second_source_close_rsp_valid,
                second_source_closed,second_source_close_ack} === '0;
            wire transport_quiet = no_admission && no_other_data && physical_second_route === 1'b1
                && second_source_cfg_close_selected === 1'b1 && second_source_phy_quiet === 1'b1
                && second_source_data_quiet === 1'b1;
            wire no_late_data = no_other_data && {second_tmem_raw_access_active,guard_rsp_valid[3]} === '0;
            wire data_quiet = transport_quiet && no_late_data;
            VX_dxa_v2_second_read_failure_owner #(
                .ENABLE_FAILURE       (1'b1),
                .ENABLE_SOURCE_REVOKE (SECOND_SOURCE_ERROR_REVOKE_CONFIGURED)
            ) u_failure (
                .clk,
                .reset,
                .independent_fault          (protocol_fault),
                .source_fence_valid,
                .source_fence_epoch,
                .source_fence_prepare,
                .source_fence_tag,
                .source_installed,
                .source_revoked,
                .source_cfg_owed,
                .source_guard_owed,
                .data_quiet,
                .lease_live                 (allocation_live && second_stock_lease_confirmed),
                .lease_epoch                (second_stock_lease_boot_id),
                .lease_prepare              (second_stock_lease_prepare_id),
                .write_grant_live           (second_dest_grant_live),
                .write_grant_epoch          (second_dest_grant_epoch),
                .write_grant_base           (second_dest_grant_base),
                .write_grant_end            (second_dest_grant_end),
                .host_valid                 (second_host_result_valid),
                .reuse_witness              (second_tmem_retire_reuse_witness),
                .source_revoke_take,
                .source_revoke_active       (second_source_error_active),
                .source_revoke_known        (second_source_error_known),
                .source_revoke_permit,
                .source_revoke_epoch,
                .source_revoke_prepare,
                .source_revoke_tag,
                .source_revoke_status,
                .source_revoke_fault_sample,
                .write_pay                  (paid_write),
                .write_epoch                (second_result_write_rsp_epoch),
                .write_prepare              (second_result_write_rsp_prepare_id),
                .write_desc                 (second_result_write_rsp_desc),
                .write_tag                  (second_result_write_rsp_tag),
                .write_destination          (second_result_write_rsp_destination),
                .write_status               (second_result_write_rsp_status),
                .write_paid                 (second_result_write_rsp_paid),
                .write_window_status        (second_result_write_rsp_write_status),
                .cmd_take                   (second_result_verify_valid && second_result_verify_ready),
                .cmd_enable                 (second_read_failure_enable),
                .cmd_epoch                  (second_result_verify_epoch),
                .cmd_prepare                (second_result_verify_prepare_id),
                .cmd_desc                   (second_result_verify_desc),
                .cmd_write_tag              (second_result_verify_write_tag),
                .cmd_read_tag               (second_result_verify_read_tag),
                .cfg_take                   (cfg_valid && cfg_ready),
                .cfg_enable,
                .cfg_allow_read,
                .cfg_allow_write,
                .cfg_base,
                .cfg_end,
                .cfg_tag,
                .cfg_pay                    (second_result_verify_cfg_paid),
                .cfg_rsp_tag,
                .cfg_rsp_status,
                .read_take                  (read_valid && read_ready),
                .read_op,
                .read_beat,
                .read_tag,
                .guard_take                 (selected && guard_req_valid[3] && guard_req_ready[3]),
                .guard_op                   (guard_req_op[3]),
                .guard_beat                 (guard_req_beat[3]),
                .guard_tag                  (guard_req_tag[3]),
                .guard_pay                  (c3_response),
                .guard_rsp_tag              (guard_rsp_tag[3]),
                .guard_rsp_op               (guard_rsp_op[3]),
                .guard_rsp_error            (guard_rsp_error[3]),
                .guard_rsp_corrected        (guard_rsp_corrected[3]),
                .guard_rsp_zero             (guard_rsp_data[3] === '0),
                .read_pay                   (read_rsp_valid && read_rsp_ready),
                .read_rsp_op,
                .read_rsp_tag,
                .read_rsp_status,
                .read_rsp_error,
                .read_rsp_corrected,
                .read_rsp_zero              (read_rsp_data === '0),
                .verify_pay                 (second_result_verify_rsp_valid && second_result_verify_rsp_ready === 1'b1),
                .verify_epoch               (second_result_verify_rsp_epoch),
                .verify_prepare             (second_result_verify_rsp_prepare_id),
                .verify_desc                (second_result_verify_rsp_desc),
                .verify_write_tag           (second_result_verify_rsp_write_tag),
                .verify_read_tag            (second_result_verify_rsp_read_tag),
                .verify_destination         (second_result_verify_rsp_destination),
                .verify_status              (second_result_verify_rsp_status),
                .verify_install_paid        (second_result_verify_rsp_install_paid),
                .verify_read_paid           (second_result_verify_rsp_read_paid),
                .verify_revoke_paid         (second_result_verify_rsp_revoke_paid),
                .verify_read_status         (second_result_verify_rsp_read_status),
                .verify_corrected           (second_result_verify_rsp_read_corrected),
                .verify_empty               ({second_result_verify_rsp_verified_bytes,second_result_verify_rsp_verified_payload} === '0),
                .verify_full                (second_result_verify_rsp_verified_bytes === 7'd64),
                .verify_owed                (second_read_failure_verify_owed),
                .quarantined                (second_read_failure_quarantined),
                .protocol_fault             (second_read_failure_protocol_fault),
                .rsp_valid                  (second_read_failure_rsp_valid),
                .rsp_ready                  (second_read_failure_rsp_ready),
                .rsp_epoch                  (second_read_failure_rsp_epoch),
                .rsp_prepare                (second_read_failure_rsp_prepare),
                .rsp_source_tag             (second_read_failure_rsp_source_tag),
                .rsp_desc                   (second_read_failure_rsp_desc),
                .rsp_write_tag              (second_read_failure_rsp_write_tag),
                .rsp_read_tag               (second_read_failure_rsp_read_tag),
                .rsp_destination            (second_read_failure_rsp_destination),
                .rsp_op                     (second_read_failure_rsp_op),
                .rsp_read_status            (second_read_failure_rsp_read_status),
                .rsp_installed              (second_read_failure_rsp_installed),
                .rsp_revoked                (second_read_failure_rsp_revoked),
                .rsp_cfg_owed               (second_read_failure_rsp_cfg_owed),
                .rsp_guard_owed             (second_read_failure_rsp_guard_owed),
                .rsp_verify_owed            (second_read_failure_rsp_verify_owed),
                .rsp_data_fenced            (second_read_failure_rsp_data_fenced),
                .rsp_read_revoked           (second_read_failure_rsp_read_revoked),
                .rsp_write_grant_live       (second_read_failure_rsp_write_grant_live),
                .rsp_host_visible           (second_read_failure_rsp_host_visible),
                .rsp_tmem_live              (second_read_failure_rsp_tmem_live),
                .rsp_reuse                  (second_read_failure_rsp_reuse),
                .rsp_reset_required         (second_read_failure_rsp_reset_required),
                .rsp_ownership_known        (second_read_failure_rsp_ownership_known),
                .rsp_cleanup_fault          (second_read_failure_rsp_cleanup_fault)
            );
`ifdef ASSERTIONS
            // This adapter always accepts a stray C3 response. Require
            // both owners to diagnose it without any new request or debt.
            // Raw TMEM traffic is checked independently below, since its
            // aggregate busy indication includes every Guard return.
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined |-> no_admission && no_other_data && (no_late_data || c3_response));
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined && !second_source_error_active
                    |-> {second_source_cfg_req_take,second_source_cfg_rsp_valid,second_source_cfg_rsp_take} === '0);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                source_revoke_take |=> second_source_error_active && second_read_failure_quarantined
                    && second_read_failure_verify_owed == 0 && !source_revoke_permit);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined && c3_response
                    |=> window_fault && second_read_failure_protocol_fault && !second_read_failure_verify_owed[3]);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined && second_read_failure_verify_owed == 0
                    |-> transport_quiet && !second_result_verify_rsp_valid && !second_result_verify_cfg_paid);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined |-> !second_result_write_close_complete
                    && !second_tmem_retire_reuse_witness);
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                $rose(second_read_failure_rsp_valid) && !second_read_failure_rsp_cleanup_fault
                    |-> $past(second_dest_grant_live && second_stock_lease_confirmed && allocation_live));
            assert property (@(posedge clk) disable iff (reset !== 1'b0)
                second_read_failure_quarantined && !(second_dest_grant_live && second_stock_lease_confirmed && allocation_live)
                    |=> second_read_failure_protocol_fault);
`endif
        end
    end else begin : g_no_second_result_verify
        assign second_close_previous_classes='0;
        assign {guard_req_valid[3],guard_req_op[3],guard_req_beat[3],guard_req_tag[3],guard_req_data[3],
                guard_req_strobe[3],guard_rsp_ready[3]} =
               {old_verify_req_valid,old_verify_req_op,old_verify_req_beat,old_verify_req_tag,old_verify_req_data,
                old_verify_req_strobe,old_verify_rsp_ready};
        assign {old_verify_req_ready,old_verify_rsp_valid,old_verify_rsp_op,old_verify_rsp_tag,old_verify_rsp_data,
                old_verify_rsp_corrected,old_verify_rsp_error} =
               {guard_req_ready[3],guard_rsp_valid[3],guard_rsp_op[3],guard_rsp_tag[3],guard_rsp_data[3],
                guard_rsp_corrected[3],guard_rsp_error[3]};
        assign {second_verify_fault,second_result_verify_ready,second_result_verify_rsp_valid,
                second_result_verify_rsp_epoch,second_result_verify_rsp_prepare_id,second_result_verify_rsp_desc,
                second_result_verify_rsp_write_tag,second_result_verify_rsp_read_tag,second_result_verify_rsp_destination,
                second_result_verify_rsp_status,second_result_verify_rsp_install_paid,second_result_verify_rsp_read_paid,
                second_result_verify_rsp_revoke_paid,second_result_verify_rsp_read_status,second_result_verify_rsp_read_corrected,
                second_result_verify_rsp_verified_bytes,second_result_verify_rsp_verified_payload,
                second_result_verify_cfg_paid,second_result_verify_cfg_status,second_result_verify_cfg_tag,
                second_result_verify_cfg_enable,second_result_verify_cfg_allow_read,second_result_verify_cfg_allow_write,
                second_result_verify_cfg_base,second_result_verify_cfg_end}='0;
        wire unused_verify = &{1'b0,second_result_verify_valid,second_result_verify_epoch,second_result_verify_prepare_id,
            second_result_verify_desc,second_result_verify_write_tag,second_result_verify_read_tag,second_result_verify_rsp_ready,
            old_verify_cfg_pay,old_verify_cfg_status,old_verify_cfg_tag,old_verify_cfg_epoch,old_verify_cfg_base,old_verify_cfg_end};
    end

    if (SECOND_HOST_RESULT_CONFIGURED) begin : g_second_host_result
        // Separate observer only: the old host and lower owner READY pins
        // remain exactly as before. Do not feed the new aggregate diagnostic
        // back into the new owner (or any of the already paid stages).
        VX_dxa_v2_second_paid_host_result_owner u_second_host (
            .clk, .reset, .independent_fault(lower_protocol_fault || host_result_protocol_fault),
            .lease_live(second_stock_lease_confirmed && allocation_live), .lease_epoch(second_stock_lease_boot_id),
            .lease_prepare_id(second_stock_lease_prepare_id),
            .first_take(host_result_valid===1'b1 && host_result_ready===1'b1),
            .first_epoch(host_result_epoch), .first_desc(host_result_desc_id),
            .first_export_tag(host_result_export_tag), .first_verify_tag(host_result_verify_tag), .first_destination(host_result_dst),
            .cancel_take(compute_cancel_valid===1'b1 && compute_cancel_ready===1'b1),
            .cancel_epoch(compute_cancel_epoch), .cancel_desc(compute_cancel_desc_id),
            .auth_take(second_auth_rsp_valid===1'b1 && second_auth_rsp_ready===1'b1),
            .auth_epoch(second_auth_rsp_epoch), .auth_prepare_id(second_auth_rsp_prepare_id), .auth_desc(second_auth_rsp_desc),
            .auth_install_tag(second_auth_rsp_tag), .auth_status(second_auth_rsp_status),
            .auth_cfg_status(second_auth_rsp_cfg_status), .auth_cfg_paid(second_auth_rsp_cfg_paid),
            .verify_take(second_result_verify_rsp_valid===1'b1 && second_result_verify_rsp_ready===1'b1),
            .verify_epoch(second_result_verify_rsp_epoch), .verify_prepare_id(second_result_verify_rsp_prepare_id),
            .verify_desc(second_result_verify_rsp_desc), .verify_write_tag(second_result_verify_rsp_write_tag),
            .verify_read_tag(second_result_verify_rsp_read_tag), .verify_destination(second_result_verify_rsp_destination),
            .verify_status(second_result_verify_rsp_status), .verify_install_paid(second_result_verify_rsp_install_paid),
            .verify_read_paid(second_result_verify_rsp_read_paid), .verify_revoke_paid(second_result_verify_rsp_revoke_paid),
            .verify_read_status(second_result_verify_rsp_read_status), .verify_read_corrected(second_result_verify_rsp_read_corrected),
            .verify_bytes(second_result_verify_rsp_verified_bytes), .verify_payload(second_result_verify_rsp_verified_payload),
            .native_revoke_pay(second_result_write_close_actual_revoke && second_result_write_close_cfg_paid),
            .native_revoke_tag(second_result_write_close_cfg_tag), .native_revoke_status(second_result_write_close_cfg_status),
            .native_cfg_enable(second_result_write_close_cfg_enable), .native_cfg_allow_read(second_result_write_close_cfg_allow_read),
            .native_cfg_allow_write(second_result_write_close_cfg_allow_write), .native_cfg_base(second_result_write_close_cfg_base),
            .native_cfg_end(second_result_write_close_cfg_end), .write_policy_fenced(second_result_write_close_fenced),
            .write_close_complete(second_result_write_close_complete), .write_permission_live(second_dest_grant_live),
            .close_take(second_result_write_close_rsp_valid===1'b1 && second_result_write_close_rsp_ready===1'b1),
            .close_epoch(second_result_write_close_rsp_epoch), .close_prepare_id(second_result_write_close_rsp_prepare_id),
            .close_desc(second_result_write_close_rsp_desc), .close_install_tag(second_result_write_close_rsp_install_tag),
            .close_write_tag(second_result_write_close_rsp_write_tag), .close_read_tag(second_result_write_close_rsp_read_tag),
            .close_tag(second_result_write_close_rsp_close_tag), .close_base(second_result_write_close_rsp_base),
            .close_end(second_result_write_close_rsp_end), .close_status(second_result_write_close_rsp_status),
            .close_cfg_status(second_result_write_close_rsp_cfg_status), .close_cfg_paid(second_result_write_close_rsp_cfg_paid),
            .cmd_valid(second_host_cmd_valid), .cmd_ready(second_host_cmd_ready), .cmd_epoch(second_host_cmd_epoch),
            .cmd_prepare_id(second_host_cmd_prepare_id), .cmd_desc(second_host_cmd_desc), .cmd_install_tag(second_host_cmd_install_tag),
            .cmd_write_tag(second_host_cmd_write_tag), .cmd_read_tag(second_host_cmd_read_tag), .cmd_close_tag(second_host_cmd_close_tag),
            .result_valid(second_host_result_valid), .result_ready(second_host_result_ready), .result_epoch(second_host_result_epoch),
            .result_prepare_id(second_host_result_prepare_id), .result_desc(second_host_result_desc),
            .result_install_tag(second_host_result_install_tag), .result_write_tag(second_host_result_write_tag),
            .result_read_tag(second_host_result_read_tag), .result_close_tag(second_host_result_close_tag),
            .result_destination(second_host_result_destination), .result_payload(second_host_result_payload),
            .protocol_fault(second_host_result_protocol_fault)
        );
    end else begin : g_no_second_host_result
        assign {second_host_cmd_ready,second_host_result_valid,second_host_result_epoch,second_host_result_prepare_id,
                second_host_result_desc,second_host_result_install_tag,second_host_result_write_tag,second_host_result_read_tag,
                second_host_result_close_tag,second_host_result_destination,second_host_result_payload,
                second_host_result_protocol_fault}='0;
        wire unused_host_opts = &{1'b0,second_host_cmd_valid,second_host_cmd_epoch,second_host_cmd_prepare_id,
            second_host_cmd_desc,second_host_cmd_install_tag,second_host_cmd_write_tag,second_host_cmd_read_tag,second_host_cmd_close_tag,
            second_host_result_ready};
    end

    if (SECOND_TMEM_LEASE_RETIRE_CONFIGURED) begin : g_second_tmem_lease_retire
        logic select_q, second_boundary_closed_q, raw_access_fault_q;
        logic [(1<<TMEM_TAG_W)-1:0] st_debt_q, ld_debt_q;
        wire lower_valid, lower_drained, lower_rsp_ready;
        wire [31:0] lower_id;
        wire first_actual_paid = lease_retire_rsp_valid===1'b1 && lease_retire_rsp_ready===1'b1;
        wire first_closed = first_actual_paid && lease_retire_rsp_status===2'd0
            && lease_retire_rsp_stock_seen===2'b11 && allocation_live===1'b0
            && stock_native_alloc_take===1'b0 && stock_native_alloc_rsp.valid===1'b0
            && stock_native_query_valid===1'b0;
        assign second_retire_mux = select_q;
        // The retirement path takes ownership only after the genuine old
        // typed terminal. Neither second host delivery nor a fence can
        // reassign a lower response, or enable a third stock prepare.
        // Once the joint logical transfer has booked, the lower route is
        // pinned by registers. No late status/quiet fault may retract a
        // previously exposed raw retire VALID or its exact identity.
        wire second_transport = select_q && second_boundary_closed_q;
        assign retire_valid = select_q ? (second_transport && lower_valid) : first_retire_valid;
        assign retire_id = select_q ? (second_transport && lower_valid ? lower_id : '0) : first_retire_id;
        assign retire_drained = select_q ? (second_transport && lower_drained) : first_retire_drained;
        assign retire_rsp_ready = select_q ? lower_rsp_ready : first_retire_rsp_ready;
        assign second_real_retire_take = second_transport && lower_valid && retire_ready===1'b1;

        wire st_take=stock_ep_st_valid===1'b1 && stock_ep_st_ready===1'b1;
        wire st_pay=st_ack_valid===1'b1 && st_ack_ready===1'b1;
        wire ld_take=stock_ep_ld_valid===1'b1 && stock_ep_ld_ready===1'b1;
        wire ld_pay=ld_rsp_valid===1'b1 && ld_rsp_ready===1'b1;
        wire st_booked=st_take && (^st_req.tag)!==1'bx && st_req.warp_id===5'd2 && st_debt_q[st_req.tag]===1'b0;
        wire ld_booked=ld_take && (^ld_req.tag)!==1'bx && ld_debt_q[ld_req.tag]===1'b0;
        wire st_owned_pay=st_pay && (^st_ack.tag)!==1'bx && st_ack.warp_id===5'd2 && st_debt_q[st_ack.tag]===1'b1;
        wire ld_owned_pay=ld_pay && (^ld_rsp.tag)!==1'bx && ld_rsp.warp_id===5'd2 && ld_debt_q[ld_rsp.tag]===1'b1
            && (ld_rsp.last===1'b0 || ld_rsp.last===1'b1);
        wire raw_access_bad=(st_take && !st_booked) || (ld_take && !ld_booked)
            || (st_pay && !st_owned_pay) || (ld_pay && !ld_owned_pay);
        // Track full tags on accepted RAW wires, not queue VALID levels.
        // No bounds masking, empty-looking pin, intermediate LD response or
        // foreign ACK can erase a booked reservation.
        wire stock_data_quiet = {st_debt_q,ld_debt_q,st_req_valid,ld_valid,st_ack_valid,ld_rsp_valid,
            full_write_commit.valid,full_write_origin.valid,full_write_origin.conflict,guard_req_valid,guard_rsp_valid}==='0;
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset !== 1'b0)
            second_read_failure_quarantined |-> {st_debt_q,ld_debt_q,st_req_valid,ld_valid,st_ack_valid,ld_rsp_valid,
                full_write_commit.valid,full_write_origin.valid,full_write_origin.conflict} === '0);
`endif
        assign second_tmem_raw_access_active = !stock_data_quiet;
        wire producers_quiet = {second_import_rsp_valid,second_readback_rsp_valid,second_tile_valid,second_write_rsp_valid,
            second_result_readback_rsp_valid,second_auth_rsp_valid,second_result_write_rsp_valid,
            second_result_verify_rsp_valid,second_result_write_close_rsp_valid,second_host_result_valid}==='0;
        wire terminal_scope = second_boundary_closed_q ?
            (second_import_published===1'b0 && second_writer_access===1'b0) :
            (second_import_terminal_ready===1'b1 && second_writer_terminal_ready===1'b1);
        wire terminal_quiet = terminal_scope && stock_data_quiet && producers_quiet && !raw_access_bad && !raw_access_fault_q;
        // Both old local owners relinquish publication/read authority on
        // the P245 public booking edge while the real stock lease is live.
        // The physical lower command cannot take until both have released.
        assign second_local_take = second_tmem_retire_cmd_valid===1'b1 && second_tmem_retire_cmd_ready===1'b1;
        always_ff @(posedge clk) begin
            if (reset===1'b1) begin
                {select_q,second_boundary_closed_q,raw_access_fault_q,st_debt_q,ld_debt_q}<='0;
            end else if (reset===1'b0) begin
                if (first_closed) select_q<=1'b1;
                if (second_local_take) second_boundary_closed_q<=1'b1;
                if (raw_access_bad) raw_access_fault_q<=1'b1;
                if (st_owned_pay) st_debt_q[st_ack.tag]<=1'b0;
                if (ld_owned_pay && ld_rsp.last===1'b1) ld_debt_q[ld_rsp.tag]<=1'b0;
                if (st_booked) st_debt_q[st_req.tag]<=1'b1;
                if (ld_booked) ld_debt_q[ld_req.tag]<=1'b1;
            end
        end

        VX_dxa_v2_second_paid_tmem_lease_retire_owner u_lease_close (
            .clk, .reset,
            .independent_fault(lower_protocol_fault || host_result_protocol_fault || second_host_result_protocol_fault
                || raw_access_bad || raw_access_fault_q),
            .backend_quiet(terminal_quiet && second_source_retire_transport_ready),
            .stock_route_owned(select_q && physical_second_route),
            .allocation_live, .confirmed_lease(second_stock_lease_confirmed),
            .confirmed_epoch(second_stock_lease_boot_id), .confirmed_prepare_id(second_stock_lease_prepare_id),
            .first_retire_take(first_actual_paid), .first_retire_epoch(lease_retire_rsp_epoch), .first_retire_id(lease_retire_rsp_id),
            .first_retire_status(lease_retire_rsp_status), .first_retire_seen(lease_retire_rsp_stock_seen),
            .second_boot_take(second_boot_lifetime && stock_boot_mount_fire),
            .second_boot_epoch(boot_rsp_id),
            .prepare_cmd_take(second_stock_valid && stock_prepare_ready), .prepare_cmd_id(prepare_id),
            .prepare_take(second_boot_lifetime && prepare_rsp_valid && prepare_rsp_ready), .prepare_id(prepare_rsp_id),
            .prepare_status(prepare_rsp_status), .prepare_seen(prepare_rsp_stock_seen),
            .prepare_alloc_status(prepare_rsp_alloc_status), .prepare_query_status(prepare_rsp_query_status),
            .native_stock_take(stock_native_alloc_take), .native_stock_op(stock_native_alloc_op),
            .native_stock_req(stock_native_alloc_req), .native_stock_rsp(stock_native_alloc_rsp),
            .native_query_valid(stock_native_query_valid), .native_query_entry(stock_native_query_entry),
            .auth_take(second_auth_rsp_valid && second_auth_rsp_ready), .auth_epoch(second_auth_rsp_epoch),
            .auth_prepare_id(second_auth_rsp_prepare_id), .auth_desc(second_auth_rsp_desc), .auth_install_tag(second_auth_rsp_tag),
            .auth_status(second_auth_rsp_status), .auth_cfg_status(second_auth_rsp_cfg_status), .auth_cfg_paid(second_auth_rsp_cfg_paid),
            .c3_revoke_take(second_result_verify_cfg_paid && second_result_verify_cfg_status===2'd1),
            .c3_revoke_status(second_result_verify_cfg_status), .c3_revoke_tag(second_result_verify_cfg_tag),
            .c3_enable(second_result_verify_cfg_enable), .c3_allow_read(second_result_verify_cfg_allow_read),
            .c3_allow_write(second_result_verify_cfg_allow_write), .c3_base(second_result_verify_cfg_base), .c3_end(second_result_verify_cfg_end),
            .verify_take(second_result_verify_rsp_valid && second_result_verify_rsp_ready), .verify_epoch(second_result_verify_rsp_epoch),
            .verify_prepare_id(second_result_verify_rsp_prepare_id), .verify_desc(second_result_verify_rsp_desc),
            .verify_write_tag(second_result_verify_rsp_write_tag), .verify_read_tag(second_result_verify_rsp_read_tag),
            .verify_destination(second_result_verify_rsp_destination), .verify_status(second_result_verify_rsp_status),
            .verify_install_paid(second_result_verify_rsp_install_paid), .verify_read_paid(second_result_verify_rsp_read_paid),
            .verify_revoke_paid(second_result_verify_rsp_revoke_paid), .verify_read_status(second_result_verify_rsp_read_status),
            .verify_corrected(second_result_verify_rsp_read_corrected), .verify_bytes(second_result_verify_rsp_verified_bytes),
            .c2_revoke_take(second_result_write_close_actual_revoke && second_result_write_close_cfg_paid),
            .c2_revoke_status(second_result_write_close_cfg_status), .c2_revoke_tag(second_result_write_close_cfg_tag),
            .c2_enable(second_result_write_close_cfg_enable), .c2_allow_read(second_result_write_close_cfg_allow_read),
            .c2_allow_write(second_result_write_close_cfg_allow_write), .c2_base(second_result_write_close_cfg_base),
            .c2_end(second_result_write_close_cfg_end), .write_fenced(second_result_write_close_fenced),
            .write_window_closed(second_result_write_close_complete),
            // The P243 policy fence already masks the real public grant
            // to zero. Certify closure from that known fence rather than
            // feeding the lower take back through the grant's owner.
            .write_permission_live(second_result_write_close_fenced !== 1'b1),
            .write_close_take(second_result_write_close_rsp_valid && second_result_write_close_rsp_ready),
            .write_close_epoch(second_result_write_close_rsp_epoch), .write_close_prepare_id(second_result_write_close_rsp_prepare_id),
            .write_close_desc(second_result_write_close_rsp_desc), .write_close_install_tag(second_result_write_close_rsp_install_tag),
            .write_close_write_tag(second_result_write_close_rsp_write_tag), .write_close_read_tag(second_result_write_close_rsp_read_tag),
            .write_close_tag(second_result_write_close_rsp_close_tag), .write_close_base(second_result_write_close_rsp_base),
            .write_close_end(second_result_write_close_rsp_end), .write_close_status(second_result_write_close_rsp_status),
            .write_close_cfg_status(second_result_write_close_rsp_cfg_status), .write_close_cfg_paid(second_result_write_close_rsp_cfg_paid),
            .second_host_take(second_host_result_valid && second_host_result_ready), .second_host_epoch(second_host_result_epoch),
            .second_host_prepare_id(second_host_result_prepare_id), .second_host_desc(second_host_result_desc),
            .second_host_install_tag(second_host_result_install_tag), .second_host_write_tag(second_host_result_write_tag),
            .second_host_read_tag(second_host_result_read_tag), .second_host_close_tag(second_host_result_close_tag),
            .second_host_destination(second_host_result_destination),
            .cmd_valid(second_tmem_retire_cmd_valid), .cmd_ready(second_tmem_retire_cmd_ready),
            .cmd_epoch(second_tmem_retire_cmd_epoch), .cmd_prepare_id(second_tmem_retire_cmd_prepare_id),
            .cmd_desc(second_tmem_retire_cmd_desc), .cmd_region(second_tmem_retire_cmd_region), .cmd_owner(second_tmem_retire_cmd_owner),
            .lower_valid, .lower_ready(second_transport && retire_ready), .lower_id, .lower_drained,
            .lower_rsp_valid(select_q && retire_rsp_valid), .lower_rsp_ready, .lower_rsp_id(retire_rsp_id),
            .lower_rsp_status(retire_rsp_status), .lower_rsp_seen(retire_rsp_stock_seen),
            .rsp_valid(second_tmem_retire_rsp_valid), .rsp_ready(second_tmem_retire_rsp_ready),
            .rsp_epoch(second_tmem_retire_rsp_epoch), .rsp_prepare_id(second_tmem_retire_rsp_prepare_id),
            .rsp_desc(second_tmem_retire_rsp_desc), .rsp_region(second_tmem_retire_rsp_region), .rsp_owner(second_tmem_retire_rsp_owner),
            .rsp_status(second_tmem_retire_rsp_status), .rsp_raw_stock_seen(second_tmem_retire_rsp_stock_seen),
            .rsp_lower_paid(second_tmem_retire_rsp_lower_paid), .lease_fenced(second_tmem_retire_fenced),
            .raw_empty_proven(second_tmem_retire_stock_empty), .reuse_permitted(second_tmem_retire_reuse_witness),
            .protocol_fault(second_tmem_close_fault)
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            second_local_take |-> allocation_live && !second_tmem_retire_fenced && terminal_quiet
                && second_import_terminal_ready && second_writer_terminal_ready);
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            second_local_take |=> second_tmem_retire_fenced && !second_import_published && !second_writer_access);
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            !select_q |-> !second_real_retire_take && !second_local_take
                && {retire_valid,retire_id,retire_drained,retire_rsp_ready}
                === {first_retire_valid,first_retire_id,first_retire_drained,first_retire_rsp_ready});
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            second_real_retire_take |-> second_tmem_retire_fenced && second_transport
                && second_result_write_close_complete===1'b1 && second_result_write_close_fenced===1'b1
                && second_dest_grant_live===1'b0
                && {st_debt_q,ld_debt_q}==='0);
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            second_tmem_retire_fenced |-> !stock_ep_st_valid && !stock_ep_ld_valid && !stock_prepare_ready);
        assert property (@(posedge clk) disable iff (reset!==1'b0)
            second_tmem_retire_reuse_witness |-> second_tmem_retire_stock_empty && !allocation_live
                && !stock_prepare_ready && !prepare_ready);
`endif
    end else begin : g_no_second_tmem_lease_retire
        assign second_tmem_raw_access_active = 1'b0;
        assign {retire_valid,retire_id,retire_drained,retire_rsp_ready} =
            {first_retire_valid,first_retire_id,first_retire_drained,first_retire_rsp_ready};
        assign {second_retire_mux,second_local_take,second_real_retire_take,second_tmem_close_fault,
            second_tmem_retire_cmd_ready,second_tmem_retire_rsp_valid,second_tmem_retire_rsp_epoch,
            second_tmem_retire_rsp_prepare_id,second_tmem_retire_rsp_desc,second_tmem_retire_rsp_region,
            second_tmem_retire_rsp_owner,second_tmem_retire_rsp_status,second_tmem_retire_rsp_stock_seen,
            second_tmem_retire_rsp_lower_paid,second_tmem_retire_fenced,second_tmem_retire_stock_empty,
            second_tmem_retire_reuse_witness}='0;
        wire unused_opts = &{1'b0,second_local_take,second_tmem_retire_cmd_valid,second_tmem_retire_cmd_epoch,
            second_tmem_retire_cmd_prepare_id,second_tmem_retire_cmd_desc,second_tmem_retire_cmd_region,
            second_tmem_retire_cmd_owner,second_tmem_retire_rsp_ready,stock_native_alloc_take,stock_native_alloc_op,
            stock_native_alloc_req,stock_native_alloc_rsp,stock_native_query_valid,stock_native_query_entry,
            second_import_terminal_ready,second_writer_terminal_ready,second_writer_access};
    end

    // Output-only evidence from real stock request/response pins, and the
    // separate existing typed lease-retire channel. These never participate
    // in stock readiness, ownership decisions, or allocator commands.
    // Passive source-specific observations; they cannot drive the stock lease.
    assign second_tmem_replay_row_fault = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && result_row_fault;
    assign second_tmem_native_lease_fault = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && lease_protocol_fault;
    assign second_tmem_native_take = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && stock_native_alloc_take;
    assign {second_tmem_native_op,second_tmem_native_req} =
        second_tmem_native_take ? {stock_native_alloc_op,stock_native_alloc_req} : '0;
    assign second_tmem_native_rsp = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && stock_native_alloc_rsp.valid
        ? stock_native_alloc_rsp : '0;
    assign second_tmem_native_query_valid = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && stock_native_query_valid;
    assign second_tmem_native_query_entry = second_tmem_native_query_valid ? stock_native_query_entry : '0;
    assign second_tmem_lower_cmd_take = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && second_real_retire_take;
    assign second_tmem_lower_cmd_id = second_tmem_lower_cmd_take ? retire_id : '0;
    assign second_tmem_lower_rsp_take = SECOND_TMEM_LEASE_RETIRE_CONFIGURED && second_retire_mux
        && retire_rsp_valid===1'b1 && retire_rsp_ready===1'b1;
    assign {second_tmem_lower_rsp_id,second_tmem_lower_rsp_status,second_tmem_lower_rsp_stock_seen} =
        second_tmem_lower_rsp_take ? {retire_rsp_id,retire_rsp_status,retire_rsp_stock_seen} : '0;
    if (SECOND_TMEM_LEASE_RETIRE_CONFIGURED) begin : g_second_stock_audit_abi
        initial if ($bits(tmem_alloc_req_t)!=40 || $bits(tmem_alloc_rsp_t)!=36 || $bits(tmem_region_entry_t)!=57)
            $fatal(1, "unexpected native second stock audit widths");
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
        .import_protocol_fault, .guard_req_valid({old_verify_req_valid,old_write_req_valid,first_guard_req_valid}), .guard_req_ready({old_verify_req_ready,old_write_req_ready,first_guard_req_ready}),
        .guard_req_op({old_verify_req_op,old_write_req_op,first_guard_req_op}), .guard_req_beat({old_verify_req_beat,old_write_req_beat,first_guard_req_beat}),
        .guard_req_tag({old_verify_req_tag,old_write_req_tag,first_guard_req_tag}), .guard_req_data({old_verify_req_data,old_write_req_data,first_guard_req_data}),
        .guard_req_strobe({old_verify_req_strobe,old_write_req_strobe,first_guard_req_strobe}), .guard_rsp_valid({old_verify_rsp_valid,old_write_rsp_valid,first_guard_rsp_valid}),
        .guard_rsp_ready({old_verify_rsp_ready,old_write_rsp_ready,first_guard_rsp_ready}), .guard_rsp_op({old_verify_rsp_op,old_write_rsp_op,first_guard_rsp_op}),
        .guard_rsp_tag({old_verify_rsp_tag,old_write_rsp_tag,first_guard_rsp_tag}), .guard_rsp_data({old_verify_rsp_data,old_write_rsp_data,first_guard_rsp_data}),
        .guard_rsp_corrected({old_verify_rsp_corrected,old_write_rsp_corrected,first_guard_rsp_corrected}), .guard_rsp_error({old_verify_rsp_error,old_write_rsp_error,first_guard_rsp_error}),
        .guard_protocol_fault, .source_protocol_fault, `UNUSED_PIN(write_destination_route),
        `UNUSED_PIN(readback_destination_route), .route_fault, .st_req_valid(first_st_req_valid), .st_req_ready(first_st_req_ready), .st_req(first_st_req),
        .st_ack_valid(first_st_ack_valid), .st_ack_ready(first_st_ack_ready), .st_ack(first_st_ack), .full_write_commit(first_full_commit), .full_write_origin(first_full_origin), .ld_valid(first_ld_valid), .ld_ready(first_ld_ready), .ld_req(first_ld_req),
        .ld_rsp_valid(first_ld_rsp_valid), .ld_rsp_ready(first_ld_rsp_ready), .ld_rsp(first_ld_rsp), .compute_valid, .compute_ready, .tile_terminal_allow(1'b1),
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
        .actual_verify_cfg_pay(old_verify_cfg_pay), .actual_verify_cfg_status(old_verify_cfg_status),
        .actual_verify_cfg_tag(old_verify_cfg_tag), .actual_verify_cfg_epoch(old_verify_cfg_epoch),
        .actual_verify_cfg_base(old_verify_cfg_base), .actual_verify_cfg_end(old_verify_cfg_end),
        .close_identity_fault, .actual_destination_revoke_paid(old_destination_revoke_paid),
        .actual_destination_revoke_epoch(old_destination_revoke_epoch),
        .actual_destination_revoke_base(old_destination_revoke_base),
        .actual_destination_revoke_end(old_destination_revoke_end), .verify_cmd_valid, .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id,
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
