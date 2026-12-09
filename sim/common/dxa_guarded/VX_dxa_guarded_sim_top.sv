// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Standalone modeled profile. No hierarchy taps, legacy CP traffic,
// fixture-only handshakes, or arbitrary host address decoder.
module VX_dxa_guarded_sim_top
    import VX_gpu_pkg::*;
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
    import VX_dxa_v2_b2_guarded_transport_pkg::*;
#(
    parameter bit WIDE_LMEM_WINDOW = 1'b0
) (
    input wire clk,
    input wire reset,
    input wire stop_new,

    input wire command_valid,
    output wire command_ready,
    input wire [2:0] command_kind,
    input wire [15:0] command_token,
    input wire [63:0] command_ticket,
    input wire [31:0] command_epoch,
    input wire [7:0] command_tag,
    input wire [2:0] command_index,
    input wire [511:0] command_data,

    output wire disposition_valid,
    input wire disposition_ready,
    output wire [1:0] disposition_status,
    output wire [2:0] disposition_kind,
    output wire [15:0] disposition_token,
    output wire initialization_valid,
    input wire initialization_ready,
    output wire [15:0] initialization_token,
    output wire [3:0] initialization_mask,
    output wire [1:0] initialization_bresp,
    output wire initialization_interrupted,
    output wire boot_result_valid,
    input wire boot_result_ready,
    output wire [15:0] boot_result_token,
    output wire [31:0] boot_result_epoch,
    output wire [3:0] boot_result_status,
    output wire [3:0] boot_result_mask,
    output wire boot_result_write_configured,
    output wire boot_result_read_configured,
    output wire metadata_activated,
    output wire ingest_result_valid,
    input wire ingest_result_ready,
    output wire [15:0] ingest_result_token,
    output wire [63:0] ingest_result_ticket,
    output wire [31:0] ingest_result_epoch,
    output wire [7:0] ingest_result_tag,
    output wire [3:0] ingest_result_status,
    output wire [1:0] ingest_result_beats,
    output wire ingest_result_stage_paid,
    output wire post_result_valid,
    input wire post_result_ready,
    output wire [15:0] post_result_token,
    output wire post_result_high_word,
    output wire [1:0] post_result_bresp,

    output wire completion_valid,
    input wire completion_ready,
    output wire [63:0] completion_ticket,
    output wire [31:0] completion_epoch,
    output wire [7:0] completion_tag,
    output wire completion_success,
    output wire [1:0] completion_b0,
    output wire [1:0] completion_b1,
    output wire [2:0] service_publish_status,
    output wire [7:0] service_publish_committed_bytes,
    output wire service_fetch_valid,
    output wire [2:0] service_fetch_status,
    output wire [1:0] service_fetch_meta_beats,
    output wire service_fetch_corrected,
    output wire service_child_valid,
    output wire [2:0] service_cta_mask,
    output wire [2:0] service_notified_mask,
    output wire [1:0] service_aggregate_outcome,
    output wire [3:0] service_aggregate_status,
    output wire [2:0] service_codec_status,
    output wire [13:0] service_bytes [3],
    output wire service_lease_fault,

    output wire [3:0] metadata_phy_cmd_valid,
    input wire [3:0] metadata_phy_cmd_ready,
    output wire [2:0] metadata_phy_cmd_op [4],
    output wire [2:0] metadata_phy_cmd_bank [4],
    output wire [14:0] metadata_phy_cmd_row [4],
    output wire [5:0] metadata_phy_cmd_col [4],
    output wire [5:0] metadata_phy_cmd_token [4],
    output wire [575:0] metadata_phy_cmd_wcode [4],
    input wire [3:0] metadata_phy_cpl_valid,
    output wire [3:0] metadata_phy_cpl_ready,
    input wire [5:0] metadata_phy_cpl_token [4],
    input wire [575:0] metadata_phy_cpl_rcode [4],
    input wire [3:0] metadata_phy_cpl_error,

    // Passive observation of the original stock payload READ boundaries.
    output wire payload_guard_take,
    output wire [1:0] payload_guard_req_op,
    output wire [24:0] payload_guard_req_beat,
    output wire [7:0] payload_guard_req_tag,
    output wire payload_guard_pay,
    output wire [1:0] payload_guard_rsp_op,
    output wire [7:0] payload_guard_rsp_tag,
    output wire payload_guard_rsp_corrected,
    output wire payload_guard_rsp_error,

    output wire [1:0] device_phy_cmd_valid,
    input wire [1:0] device_phy_cmd_ready,
    output wire [2:0] device_phy_cmd_op [2],
    output wire [2:0] device_phy_cmd_bank [2],
    output wire [14:0] device_phy_cmd_row [2],
    output wire [5:0] device_phy_cmd_col [2],
    output wire [5:0] device_phy_cmd_token [2],
    output wire [575:0] device_phy_cmd_wcode [2],
    input wire [1:0] device_phy_cpl_valid,
    output wire [1:0] device_phy_cpl_ready,
    input wire [5:0] device_phy_cpl_token [2],
    input wire [575:0] device_phy_cpl_rcode [2],
    input wire [1:0] device_phy_cpl_error,

    output wire completion_awvalid,
    input wire completion_awready,
    output wire [63:0] completion_awaddr,
    output wire [5:0] completion_awid,
    output wire [7:0] completion_awlen,
    output wire [2:0] completion_awsize,
    output wire [1:0] completion_awburst,
    output wire completion_wvalid,
    input wire completion_wready,
    output wire [511:0] completion_wdata,
    output wire [63:0] completion_wstrb,
    output wire completion_wlast,
    input wire completion_bvalid,
    output wire completion_bready,
    input wire [5:0] completion_bid,
    input wire [1:0] completion_bresp,

    input wire [511:0] preload_data,
    output wire [575:0] preload_code,
    input wire [2:0] lsu_valid,
    output wire [2:0] lsu_ready,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    output wire [2:0] lsu_rsp_valid,
    input wire [2:0] lsu_rsp_ready,
    output wire [7:0] lsu_rsp_tag [3],
    output wire [3:0] lsu_rsp_mask [3],
    output wire [255:0] lsu_rsp_data [3],

    output wire tr_parked,
    output wire ingress_parked,
    output wire queue_parked,
    output wire fault,
    output wire queue_busy,
    output wire [63:0] staged_tail,
    output wire [63:0] qualified_tail,
    output wire [63:0] retired_tail,
    output wire [1:0] slot_live
);
    localparam int DMA_TAG_W = UUID_WIDTH + 1;
    VX_cp_axil_s_if #(.ADDR_W(16)) axil();
    VX_mem_axi_if #(.ADDR_W(64),.DATA_W(512),.ID_W(6)) cmp();
    VX_mem_bus_if #(.DATA_SIZE(32),.TAG_WIDTH(DMA_TAG_W),.ADDR_WIDTH(7)) dma[3]();

    command_t command;
    disposition_t disposition;
    initialization_receipt_t initialization;
    boot_receipt_t boot_result;
    ingest_receipt_t ingest_result;
    post_receipt_t post_result;
    completion_header_t completion, host;
    service_report_t service, host_service;

    assign command = {command_kind,command_token,command_ticket,command_epoch,command_tag,command_index,command_data};
    assign {disposition_status,disposition_kind,disposition_token} = disposition;
    assign {initialization_token,initialization_mask,initialization_bresp,initialization_interrupted} = initialization;
    assign {boot_result_token,boot_result_epoch,boot_result_status,boot_result_mask,
            boot_result_write_configured,boot_result_read_configured} = boot_result;
    assign {ingest_result_token,ingest_result_ticket,ingest_result_epoch,ingest_result_tag,
            ingest_result_status,ingest_result_beats,ingest_result_stage_paid} = ingest_result;
    assign {post_result_token,post_result_high_word,post_result_bresp} = post_result;
    assign {completion_ticket,completion_epoch,completion_tag,completion_success,completion_b0,completion_b1} = completion;
    assign service_publish_status = service.publish_status;
    assign service_publish_committed_bytes = service.publish_committed_bytes;
    assign service_fetch_valid = service.fetch_valid;
    assign service_fetch_status = service.fetch_status;
    assign service_fetch_meta_beats = service.fetch_meta_beats;
    assign service_fetch_corrected = service.fetch_corrected;
    assign service_child_valid = service.child_valid;
    assign service_cta_mask = service.agg_cta_mask;
    assign service_notified_mask = service.agg_notified_mask;
    assign service_aggregate_outcome = service.agg_outcome;
    assign service_aggregate_status = service.agg_status;
    assign service_codec_status = service.agg_codec_status;
    assign service_lease_fault = service.lease_protocol_fault;

    wire boot_valid, boot_ready, seed_valid, seed_ready, boot_rsp_valid, boot_rsp_ready;
    wire [31:0] boot_epoch, seed_epoch, boot_rsp_epoch;
    wire [2:0] seed_index;
    wire [511:0] seed_data;
    wire [3:0] boot_rsp_status, boot_rsp_paid_mask;
    wire boot_rsp_write_cfg_paid, boot_rsp_read_cfg_paid;
    wire ingest_valid, ingest_ready, ingest_rsp_valid, ingest_rsp_ready;
    wire [63:0] ingest_ticket, ingest_rsp_ticket;
    wire [31:0] ingest_epoch, ingest_rsp_epoch;
    wire [7:0] ingest_tag, ingest_rsp_tag;
    wire [3:0] ingest_rsp_status;
    wire [1:0] ingest_rsp_meta_beats;
    wire ingest_rsp_stage_paid;
    wire host_valid, host_ready;
    wire tr_protocol_fault, ingress_protocol_fault, metadata_protocol_fault, queue_protocol_fault;
    wire [1:0] device_phy_protocol_fault;
    wire device_guard_protocol_fault;
    wire metadata_busy, metadata_parked, dispatch_owed;
    wire [3:0] metadata_refresh_overdue;
    wire [1:0] device_refresh_overdue;
    assign fault = tr_protocol_fault || ingress_protocol_fault || metadata_protocol_fault || queue_protocol_fault
                   || (|device_phy_protocol_fault) || device_guard_protocol_fault
                   || (|metadata_refresh_overdue) || (|device_refresh_overdue) || cmp.arvalid;

    VX_dxa_v2_b2_guarded_host_transport transport (
        .clk,.reset,.trusted_enable(1'b1),.stop_new,
        .command_valid,.command_ready,.command,.disposition_valid,.disposition_ready,.disposition,
        .initialization_valid,.initialization_ready,.initialization,
        .boot_result_valid,.boot_result_ready,.boot_result,.ingest_result_valid,.ingest_result_ready,.ingest_result,
        .post_result_valid,.post_result_ready,.post_result,.completion_valid,.completion_ready,.completion,
        .completion_service(service),.boot_valid,.boot_ready,.boot_epoch,.seed_valid,.seed_ready,.seed_epoch,
        .seed_index,.seed_data,.boot_rsp_valid,.boot_rsp_ready,.boot_rsp_epoch,.boot_rsp_status,.boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid,.boot_rsp_read_cfg_paid,.metadata_activated,.ingest_valid,.ingest_ready,
        .ingest_ticket,.ingest_epoch,.ingest_tag,.ingest_rsp_valid,.ingest_rsp_ready,.ingest_rsp_ticket,.ingest_rsp_epoch,
        .ingest_rsp_tag,.ingest_rsp_status,.ingest_rsp_meta_beats,.ingest_rsp_stage_paid,
        .host_valid,.host_ready,.host,.host_service,.axil,.parked(tr_parked),.protocol_fault(tr_protocol_fault)
    );

    wire [2:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_corrected, rsp_error;
    wire [1:0] req_op [3], rsp_op [3];
    wire [24:0] req_beat [3];
    wire [7:0] req_tag [3], rsp_tag [3];
    wire [511:0] req_data [3], rsp_data [3];
    wire [63:0] req_strobe [3];
    assign payload_guard_take = req_valid[2] && req_ready[2];
    assign payload_guard_req_op = req_op[2];
    assign payload_guard_req_beat = req_beat[2];
    assign payload_guard_req_tag = req_tag[2];
    assign payload_guard_pay = rsp_valid[2] && rsp_ready[2];
    assign payload_guard_rsp_op = rsp_op[2];
    assign payload_guard_rsp_tag = rsp_tag[2];
    assign payload_guard_rsp_corrected = rsp_corrected[2];
    assign payload_guard_rsp_error = rsp_error[2];

    wire [2:0] unused_cta_valid;
    wire [2:0][7:0] unused_cta_tag;
    wire [2:0][1:0] unused_cta_outcome;
    wire [2:0][13:0] unused_cta_bytes;
    wire unused_stage_obs_valid, unused_stage_obs_ready;
    wire [63:0] unused_stage_obs_ticket;
    wire [31:0] unused_stage_obs_epoch;
    wire [7:0] unused_stage_obs_tag;
    wire unused_retire_obs_fire, unused_retire_obs_nonreusable;
    wire [63:0] unused_retire_obs_ticket;
    wire [31:0] unused_retire_obs_epoch;
    wire unused_dispatch_obs_valid, unused_dispatch_obs_ready;
    wire [63:0] unused_dispatch_obs_ticket;
    wire [31:0] unused_dispatch_obs_epoch;
    wire [7:0] unused_dispatch_obs_tag;

    VX_dxa_v2_b2_banked_descriptor_queue #(
        .DE_HISTORY_BYTES(512),.HOST_ID(6'h19),.WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW)
    ) queue (
        .clk,.reset,.trusted_profile_enabled(1'b1),.stop_new,.axil,.completion_axi(cmp),.ingress_enabled(1'b1),
        .ingest_valid,.ingest_ready,.ingest_ticket,.ingest_epoch,.ingest_tag,.ingest_rsp_valid,.ingest_rsp_ready,
        .ingest_rsp_ticket,.ingest_rsp_epoch,.ingest_rsp_tag,.ingest_rsp_status,.ingest_rsp_meta_beats,
        .ingest_rsp_stage_paid,.ingress_parked,.ingress_protocol_fault,
        .boot_valid,.boot_ready,.boot_epoch,.seed_valid,.seed_ready,.seed_epoch,.seed_index,.seed_data,
        .boot_rsp_valid,.boot_rsp_ready,.boot_rsp_epoch,.boot_rsp_status,.boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid,.boot_rsp_read_cfg_paid,.metadata_activated,.metadata_busy,.metadata_parked,
        .metadata_protocol_fault,.metadata_phy_cmd_valid,.metadata_phy_cmd_ready,.metadata_phy_cmd_op,
        .metadata_phy_cmd_bank,.metadata_phy_cmd_row,.metadata_phy_cmd_col,.metadata_phy_cmd_token,.metadata_phy_cmd_wcode,
        .metadata_phy_cpl_valid,.metadata_phy_cpl_ready,.metadata_phy_cpl_token,.metadata_phy_cpl_rcode,
        .metadata_phy_cpl_error,.metadata_refresh_overdue,
        .publish_terminal_allow(1'b1),.aggregate_terminal_allow(1'b1),
        .publish_guard_req_valid(req_valid[0]),.publish_guard_req_ready(req_ready[0]),.publish_guard_req_op(req_op[0]),
        .publish_guard_req_beat(req_beat[0]),.publish_guard_req_tag(req_tag[0]),.publish_guard_req_data(req_data[0]),
        .publish_guard_req_strobe(req_strobe[0]),.publish_guard_rsp_valid(rsp_valid[0]),.publish_guard_rsp_ready(rsp_ready[0]),
        .publish_guard_rsp_op(rsp_op[0]),.publish_guard_rsp_tag(rsp_tag[0]),.publish_guard_rsp_data(rsp_data[0]),
        .publish_guard_rsp_corrected(rsp_corrected[0]),.publish_guard_rsp_error(rsp_error[0]),
        .fetch_guard_req_valid(req_valid[1]),.fetch_guard_req_ready(req_ready[1]),.fetch_guard_req_op(req_op[1]),
        .fetch_guard_req_beat(req_beat[1]),.fetch_guard_req_tag(req_tag[1]),.fetch_guard_req_data(req_data[1]),
        .fetch_guard_req_strobe(req_strobe[1]),.fetch_guard_rsp_valid(rsp_valid[1]),.fetch_guard_rsp_ready(rsp_ready[1]),
        .fetch_guard_rsp_op(rsp_op[1]),.fetch_guard_rsp_tag(rsp_tag[1]),.fetch_guard_rsp_data(rsp_data[1]),
        .fetch_guard_rsp_corrected(rsp_corrected[1]),.fetch_guard_rsp_error(rsp_error[1]),
        .payload_guard_req_valid(req_valid[2]),.payload_guard_req_ready(req_ready[2]),.payload_guard_req_op(req_op[2]),
        .payload_guard_req_beat(req_beat[2]),.payload_guard_req_tag(req_tag[2]),.payload_guard_req_data(req_data[2]),
        .payload_guard_req_strobe(req_strobe[2]),.payload_guard_rsp_valid(rsp_valid[2]),.payload_guard_rsp_ready(rsp_ready[2]),
        .payload_guard_rsp_op(rsp_op[2]),.payload_guard_rsp_tag(rsp_tag[2]),.payload_guard_rsp_data(rsp_data[2]),
        .payload_guard_rsp_corrected(rsp_corrected[2]),.payload_guard_rsp_error(rsp_error[2]),
        .cta_valid(unused_cta_valid),.cta_ready(3'b111),.cta_tag(unused_cta_tag),
        .cta_outcome(unused_cta_outcome),.cta_bytes(unused_cta_bytes),.dma_bus_if(dma),
        .host_valid,.host_ready,.host_ticket(host.ticket),.host_epoch(host.epoch),.host_tag(host.tag),
        .host_report(host_service),.host_success(host.success),
        .host_first_bresp(host.first_bresp),.host_second_bresp(host.second_bresp),
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,
        .busy(queue_busy),.parked(queue_parked),.protocol_fault(queue_protocol_fault),
        .stage_obs_valid(unused_stage_obs_valid),.stage_obs_ready(unused_stage_obs_ready),
        .stage_obs_ticket(unused_stage_obs_ticket),.stage_obs_epoch(unused_stage_obs_epoch),
        .stage_obs_tag(unused_stage_obs_tag),
        .retire_obs_fire(unused_retire_obs_fire),.retire_obs_nonreusable(unused_retire_obs_nonreusable),
        .retire_obs_ticket(unused_retire_obs_ticket),.retire_obs_epoch(unused_retire_obs_epoch),
        .dispatch_obs_valid(unused_dispatch_obs_valid),.dispatch_obs_ready(unused_dispatch_obs_ready),
        .dispatch_obs_ticket(unused_dispatch_obs_ticket),.dispatch_obs_epoch(unused_dispatch_obs_epoch),
        .dispatch_obs_tag(unused_dispatch_obs_tag)
    );
    `UNUSED_VAR({unused_cta_valid,unused_cta_tag,unused_cta_outcome,unused_cta_bytes,
                 metadata_busy,metadata_parked,dispatch_owed,unused_stage_obs_valid,unused_stage_obs_ready,
                 unused_stage_obs_ticket,unused_stage_obs_epoch,unused_stage_obs_tag,
                 unused_retire_obs_fire,unused_retire_obs_nonreusable,unused_retire_obs_ticket,unused_retire_obs_epoch,
                 unused_dispatch_obs_valid,unused_dispatch_obs_ready,unused_dispatch_obs_ticket,
                 unused_dispatch_obs_epoch,unused_dispatch_obs_tag});

    VX_hbm3e_guarded_top #(.CLIENTS(3),.CLIENT_TAG_BITS(8),.NATIVE_TAG_BITS(8)) device_guard (
        .clk,.reset,.req_valid,.req_ready,.req_op,.req_beat,.req_tag,.req_data,.req_strobe,
        .rsp_valid,.rsp_ready,.rsp_op,.rsp_tag,.rsp_data,.rsp_corrected,.rsp_error,
        .phy_cmd_valid(device_phy_cmd_valid),.phy_cmd_ready(device_phy_cmd_ready),.phy_cmd_op(device_phy_cmd_op),
        .phy_cmd_bank(device_phy_cmd_bank),.phy_cmd_row(device_phy_cmd_row),.phy_cmd_col(device_phy_cmd_col),
        .phy_cmd_token(device_phy_cmd_token),.phy_cmd_wcode(device_phy_cmd_wcode),
        .phy_cpl_valid(device_phy_cpl_valid),.phy_cpl_ready(device_phy_cpl_ready),.phy_cpl_token(device_phy_cpl_token),
        .phy_cpl_rcode(device_phy_cpl_rcode),.phy_cpl_error(device_phy_cpl_error),
        .refresh_overdue(device_refresh_overdue),.phy_protocol_fault(device_phy_protocol_fault),
        .guard_protocol_fault(device_guard_protocol_fault)
    );

    assign completion_awvalid = cmp.awvalid;
    assign cmp.awready = completion_awready;
    assign completion_awaddr = cmp.awaddr;
    assign completion_awid = cmp.awid;
    assign completion_awlen = cmp.awlen;
    assign completion_awsize = cmp.awsize;
    assign completion_awburst = cmp.awburst;
    assign completion_wvalid = cmp.wvalid;
    assign cmp.wready = completion_wready;
    assign completion_wdata = cmp.wdata;
    assign completion_wstrb = cmp.wstrb;
    assign completion_wlast = cmp.wlast;
    assign cmp.bvalid = completion_bvalid;
    assign completion_bready = cmp.bready;
    assign cmp.bid = completion_bid;
    assign cmp.bresp = completion_bresp;
    assign cmp.arready = 1'b0;
    assign cmp.rvalid = 1'b0;
    assign cmp.rdata = '0;
    assign cmp.rid = '0;
    assign cmp.rresp = '0;
    assign cmp.rlast = 1'b0;
    `UNUSED_VAR({cmp.araddr,cmp.arid,cmp.arlen,cmp.arsize,cmp.arburst,cmp.rready});

    for (genvar n=0;n<8;++n) begin : g_preload_encoder
        wire [63:0] unused_decoded;
        wire [71:0] unused_repaired;
        wire unused_corrected, unused_uncorrectable;
        VX_hbm3e_secded preload_encoder (
            .data_in(preload_data[n*64+:64]),.encoded(preload_code[n*72+:72]),.code_in('0),
            .decoded(unused_decoded),.corrected_code(unused_repaired),
            .corrected(unused_corrected),.uncorrectable(unused_uncorrectable)
        );
        `UNUSED_VAR({unused_decoded,unused_repaired,unused_corrected,unused_uncorrectable});
    end

    for (genvar c=0;c<3;++c) begin : g_cta
        VX_lsu_mem_if #(.NUM_LANES(4),.DATA_SIZE(8),.TAG_WIDTH(8),.ADDR_WIDTH(9)) port_lsu[1]();
        VX_lmem_unit #(.SIZE(4096),.NUM_BLOCKS(1),.NUM_LANES(4),.NUM_BANKS(4),.WORD_SIZE(8),
            .ADDR_WIDTH(9),.TAG_WIDTH(8),.DMA_ENABLE(1),.DMA_TAG_WIDTH(DMA_TAG_W),.AMO_ENABLE(0)) lmem (
            .clk,.reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN(lmem_perf),
`endif
            .lsu_mem_if(port_lsu),.dma_bus_if(dma[c])
        );
        assign service_bytes[c] = service.agg_bytes[c];
        assign port_lsu[0].req_valid = lsu_valid[c];
        assign port_lsu[0].req_data.rw = 1'b0;
        assign port_lsu[0].req_data.mask = '1;
        assign port_lsu[0].req_data.user = '0;
        assign port_lsu[0].req_data.tag = lsu_tag;
        assign port_lsu[0].req_data.byteen = '1;
        assign port_lsu[0].req_data.data = '0;
        assign lsu_ready[c] = port_lsu[0].req_ready;
        assign lsu_rsp_valid[c] = port_lsu[0].rsp_valid;
        assign lsu_rsp_tag[c] = port_lsu[0].rsp_data.tag;
        assign lsu_rsp_mask[c] = port_lsu[0].rsp_data.mask;
        assign lsu_rsp_data[c] = port_lsu[0].rsp_data.data;
        assign port_lsu[0].rsp_ready = lsu_rsp_ready[c];
        for (genvar bank=0;bank<4;++bank) begin : g_words
            assign port_lsu[0].req_data.addr[bank] = {lsu_row,2'(bank)};
        end
    end
endmodule
