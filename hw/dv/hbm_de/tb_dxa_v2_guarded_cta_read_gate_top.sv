// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Verification: actual guarded DXA completion drives a separate read gate
// on LSU block 0 of each real CTA bank. Test-only block 1 seeds/checks
// canaries and can contend without manufacturing a gated result.
module tb_dxa_v2_guarded_cta_read_gate_top
    import VX_gpu_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire [7:0] cmd_tag,
    input wire [2:0] cmd_rank,
    input wire [1:0] cmd_elem_log2,
    input wire [31:0] cmd_source_base,
    input wire [12:0] cmd_lmem_base,
    input wire [4:0][7:0] cmd_shape,
    input wire [4:0][7:0] cmd_extent,
    input wire [4:0][8:0] cmd_origin,
    input wire [4:0][31:0] cmd_strides,
    input wire [2:0] cmd_cta_mask,
    input wire [13:0] cmd_expected_bytes,
    input wire [63:0] cmd_oob_fill,
    input wire [1:0] cmd_swizzle,
    input wire cmd_im2col,
    input wire [7:0] cmd_batch,
    input wire [1:0][7:0] cmd_step,
    input wire [1:0][7:0] cmd_dilation,
    input wire [1:0][7:0] cmd_pad,
    input wire cmd_decompress,
    input wire [1:0] cmd_codec,
    input wire [31:0] cmd_input_bytes,

    output wire launch_fire,
    output wire engine_launch_fire,
    output wire expect_valid,
    output wire expect_ready,
    output wire expect_fire,
    output wire [7:0] expect_tag,
    output wire [2:0] expect_cta_mask,
    output wire [13:0] expect_bytes,
    output wire done_valid,
    output wire done_ready,
    output wire done_fire,
    output wire [7:0] done_tag,
    output wire [2:0] done_cta_mask,
    output wire [3:0] done_status,
    output wire [2:0] done_codec_status,
    output wire [13:0] done_bytes [3],
    output wire retire_valid,
    output wire retire_ready,
    output wire retire_fire,
    output wire [7:0] retire_tag,
    output wire [2:0] retire_cta_mask,
    output wire [1:0] retire_outcome,
    output wire [3:0] retire_status,
    output wire [2:0] retire_codec_status,
    output wire [13:0] retire_bytes [3],

    output wire [2:0] cta_valid,
    input wire [2:0] cta_ready,
    output wire [7:0] cta_tag [3],
    output wire [1:0] cta_outcome [3],
    output wire [13:0] cta_bytes [3],
    output wire agg_valid,
    input wire agg_ready,
    output wire [7:0] agg_tag,
    output wire [2:0] agg_cta_mask,
    output wire [2:0] agg_notified_mask,
    output wire [1:0] agg_outcome,
    output wire [3:0] agg_status,
    output wire [2:0] agg_codec_status,
    output wire [13:0] agg_bytes [3],

    output wire src_valid,
    output wire src_ready,
    output wire [31:0] src_addr,
    output wire [1:0] src_size,
    output wire src_rsp_valid,
    output wire src_rsp_ready,
    output wire [63:0] src_rsp_data,
    output wire src_rsp_corrected,
    output wire src_rsp_error,
    output wire guard_req_valid,
    output wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [7:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    output wire guard_rsp_valid,
    output wire guard_rsp_ready,
    output wire [1:0] guard_rsp_op,
    output wire [7:0] guard_rsp_tag,
    output wire [511:0] guard_rsp_data,
    output wire guard_rsp_write,
    output wire guard_rsp_corrected,
    output wire guard_rsp_error,
    output wire hbm_corrected_pulse,
    output wire service_guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault,
    output wire service_read_pending,
    output wire service_read_poison,

    // Separate test-only pulse; normally all three inputs are zero.
    input wire inject_wrong_echo,
    input wire [1:0] inject_rsp_op,
    input wire [7:0] inject_rsp_tag,
    output wire inject_wrong_echo_fire,

    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire guard_protocol_fault,

    output wire ingress_valid,
    output wire ingress_ready,
    output wire [1:0] ingress_id,
    output wire [7:0] ingress_row,
    output wire [31:0] ingress_strb,
    output wire [255:0] ingress_data,
    output wire commit_valid,
    output wire commit_ready,
    output wire [1:0] commit_id,
    output wire commit_error,

    output wire [2:0] bank_valid,
    output wire [2:0] bank_ready,
    output wire [2:0] bank_fire,
    output wire [6:0] bank_row [3],
    output wire [31:0] bank_strb [3],
    output wire [255:0] bank_data [3],
    output wire [3:0] bank_write_mask [3],

    input wire [2:0] gate_req_valid,
    output wire [2:0] gate_req_ready,
    input wire [7:0] gate_req_job_tag [3],
    input wire [7:0] gate_req_tag [3],
    input wire [12:0] gate_req_offset [3],
    output wire [2:0] gate_rsp_valid,
    input wire [2:0] gate_rsp_ready,
    output wire [7:0] gate_rsp_job_tag [3],
    output wire [7:0] gate_rsp_tag [3],
    output wire [2:0] gate_rsp_status [3],
    output wire [63:0] gate_rsp_data [3],
    input wire gate_release_valid,
    output wire gate_release_ready,
    input wire [7:0] gate_release_tag,
    output wire gate_protocol_fault,

    output wire [2:0] gate_lsu_valid,
    output wire [2:0] gate_lsu_ready,
    output wire [2:0] gate_lsu_write,
    output wire [8:0] gate_lsu_word [3],
    output wire [7:0] gate_lsu_tag [3],
    output wire [3:0] gate_lsu_mask [3],
    output wire [2:0] gate_lsu_rsp_valid,
    output wire [2:0] gate_lsu_rsp_ready,

    // Seed and read the same SRAM by its independent test-only block 1.
    input wire [2:0] lsu_valid,
    output wire [2:0] lsu_ready,
    input wire lsu_write,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    input wire [255:0] lsu_wdata,
    output wire [2:0] lsu_rsp_valid,
    input wire [2:0] lsu_rsp_ready,
    output wire [7:0] lsu_rsp_tag [3],
    output wire [3:0] lsu_rsp_mask [3],
    output wire [255:0] lsu_rsp_data [3]
);
    localparam int DMA_TAG_W = UUID_WIDTH + 1;
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma_ports[3]();

    VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) gated_lsu[3]();
    wire service_cmd_ready, gate_launch_ready;
    wire [2:0][7:0] gate_req_job_tag_p, gate_req_tag_p, gate_rsp_job_tag_p, gate_rsp_tag_p;
    wire [2:0][12:0] gate_req_offset_p;
    wire [2:0][2:0] gate_rsp_status_p;
    wire [2:0][63:0] gate_rsp_data_p;
    assign cmd_ready = service_cmd_ready && gate_launch_ready;

    wire [2:0][7:0] svc_cta_tag;
    wire [2:0][1:0] svc_cta_outcome;
    wire [2:0][13:0] svc_cta_bytes, svc_agg_bytes;
    wire [511:0] guard_data [3];
    wire [1:0] guard_op [3];
    wire [7:0] guard_tag [3];
    wire [2:0] hbm_read_ready, hbm_response_valid, hbm_response_corrected, hbm_response_error;
    wire [575:0] unused_phy_wcode [2];

    wire svc_guard_rsp_valid, svc_guard_rsp_ready, svc_guard_rsp_corrected, svc_guard_rsp_error;
    wire [1:0] svc_guard_rsp_op;
    wire [7:0] svc_guard_rsp_tag;
    wire [511:0] svc_guard_rsp_data;

    // The conditioned pulse has no path in normal mode. During the
    // separate test-only pulse do not accept any raw guard result; the
    // genuine READ and token remain independently owed by the PHY model.
    assign guard_rsp_ready = !inject_wrong_echo && svc_guard_rsp_ready;
    assign inject_wrong_echo_fire = inject_wrong_echo && svc_guard_rsp_ready;
    assign {svc_guard_rsp_valid, svc_guard_rsp_op, svc_guard_rsp_tag,
            svc_guard_rsp_data, svc_guard_rsp_corrected, svc_guard_rsp_error} =
        inject_wrong_echo ? {1'b1, inject_rsp_op, inject_rsp_tag, 512'b0, 1'b0, 1'b0} :
                            {guard_rsp_valid, guard_rsp_op, guard_rsp_tag,
                             guard_rsp_data, guard_rsp_corrected, guard_rsp_error};

    VX_dxa_v2_guarded_cta_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3),
        .TAG_WIDTH(8), .DE_HISTORY_BYTES(512), .HBM_ADDR_WIDTH(25), .HBM_TAG_WIDTH(8),
        .LMEM_ROW_BYTES(32), .LMEM_ENDPOINT_ROWS(128)
    ) u_service (
        .clk, .reset, .cmd_valid(cmd_valid && gate_launch_ready),
        .cmd_ready(service_cmd_ready), .cmd_tag, .cmd_rank, .cmd_elem_log2,
        .cmd_source_base, .cmd_lmem_base, .cmd_shape, .cmd_extent, .cmd_origin, .cmd_strides,
        .cmd_cta_mask, .cmd_expected_bytes, .cmd_oob_fill, .cmd_swizzle, .cmd_im2col, .cmd_batch,
        .cmd_step, .cmd_dilation, .cmd_pad, .cmd_decompress, .cmd_codec, .cmd_input_bytes,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid(svc_guard_rsp_valid), .guard_rsp_ready(svc_guard_rsp_ready),
        .guard_rsp_op(svc_guard_rsp_op), .guard_rsp_tag(svc_guard_rsp_tag), .guard_rsp_data(svc_guard_rsp_data),
        .guard_rsp_corrected(svc_guard_rsp_corrected), .guard_rsp_error(svc_guard_rsp_error), .dma_bus_if(dma_ports),
        .cta_valid, .cta_ready, .cta_tag(svc_cta_tag), .cta_outcome(svc_cta_outcome), .cta_bytes(svc_cta_bytes),
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask, .agg_outcome,
        .agg_status, .agg_codec_status, .agg_bytes(svc_agg_bytes), .hbm_corrected_pulse,
        .guard_protocol_fault(service_guard_protocol_fault), .receiver_protocol_fault, .dispatch_protocol_fault
    );

    // Shared acceptance is the service's real joined command fire. These
    // event observations never drive either old endpoint's READY.
    VX_dxa_v2_cta_lmem_read_gate #(
        .NUM_CTA(3), .TAG_WIDTH(8), .LMEM_ADDR_WIDTH(13), .ENDPOINT_ROWS(128), .LSU_TAG_WIDTH(8)
    ) u_read_gate (
        .clk, .reset, .launch_ready(gate_launch_ready), .launch_fire,
        .launch_tag(cmd_tag), .launch_rank(cmd_rank), .launch_cta_mask(cmd_cta_mask),
        .launch_lmem_base(cmd_lmem_base), .launch_expected_bytes(cmd_expected_bytes),
        .launch_swizzle(cmd_swizzle),
        .cta_fire(cta_valid & cta_ready), .cta_tag(svc_cta_tag),
        .cta_outcome(svc_cta_outcome), .cta_bytes(svc_cta_bytes),
        .agg_fire(agg_valid && agg_ready), .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes(svc_agg_bytes),
        .release_valid(gate_release_valid), .release_ready(gate_release_ready), .release_tag(gate_release_tag),
        .read_req_valid(gate_req_valid), .read_req_ready(gate_req_ready),
        .read_req_job_tag(gate_req_job_tag_p), .read_req_tag(gate_req_tag_p), .read_req_offset(gate_req_offset_p),
        .read_rsp_valid(gate_rsp_valid), .read_rsp_ready(gate_rsp_ready),
        .read_rsp_job_tag(gate_rsp_job_tag_p), .read_rsp_tag(gate_rsp_tag_p),
        .read_rsp_status(gate_rsp_status_p), .read_rsp_data(gate_rsp_data_p),
        .protocol_fault(gate_protocol_fault), .lsu_m(gated_lsu)
    );

    // The typed guard command and all returns come from the actual
    // service and shared guard. Clients 1 and 2 are unbound and inactive.
    VX_hbm3e_guarded_top u_guard (
        .clk, .reset,
        .req_valid({2'b00, guard_req_valid}), .req_ready(hbm_read_ready),
        .req_op('{guard_req_op, 2'b00, 2'b00}), .req_beat('{guard_req_beat, 25'd0, 25'd0}),
        .req_tag('{guard_req_tag, 8'd0, 8'd0}), .req_data('{guard_req_data, 512'd0, 512'd0}),
        .req_strobe('{guard_req_strobe, 64'd0, 64'd0}),
        .rsp_valid(hbm_response_valid), .rsp_ready({2'b00, guard_rsp_ready}),
        .rsp_op(guard_op), .rsp_tag(guard_tag), .rsp_data(guard_data),
        .rsp_corrected(hbm_response_corrected), .rsp_error(hbm_response_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode(unused_phy_wcode),
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
    assign guard_req_ready = hbm_read_ready[0];
    assign guard_rsp_valid = hbm_response_valid[0];
    assign guard_rsp_op = guard_op[0];
    assign guard_rsp_tag = guard_tag[0];
    assign guard_rsp_data = guard_data[0];
    assign guard_rsp_write = guard_op[0] != 2'b00;
    assign guard_rsp_corrected = hbm_response_corrected[0];
    assign guard_rsp_error = hbm_response_error[0];
    `UNUSED_VAR (hbm_read_ready[2:1])
    `UNUSED_VAR (hbm_response_corrected[2:1])
    `UNUSED_VAR (hbm_response_error[2:1])
    `UNUSED_VAR (unused_phy_wcode[0])
    `UNUSED_VAR (unused_phy_wcode[1])
    for (genvar port_id = 1; port_id < 3; ++port_id) begin : g_unbound
        `UNUSED_VAR (guard_data[port_id])
        `UNUSED_VAR (guard_op[port_id])
        `UNUSED_VAR (guard_tag[port_id])
    end

    // Passive taps only. Ingress is not the commit point, and the
    // engine terminal and receiver retirement do not imply CTA delivery.
    assign launch_fire = u_service.launch_fire;
    assign engine_launch_fire = u_service.u_hbm.cmd_valid && u_service.u_hbm.cmd_ready;
    assign expect_valid = u_service.expect_valid;
    assign expect_ready = u_service.expect_ready;
    assign expect_fire = u_service.expect_fire;
    assign expect_tag = u_service.expect_tag;
    assign expect_cta_mask = u_service.expect_cta_mask;
    assign expect_bytes = u_service.expect_bytes;
    assign done_valid = u_service.terminal_valid;
    assign done_ready = u_service.terminal_ready;
    assign done_fire = done_valid && done_ready;
    assign done_tag = u_service.terminal_tag;
    assign done_cta_mask = u_service.terminal_cta_mask;
    assign done_status = u_service.terminal_status;
    assign done_codec_status = u_service.terminal_codec_status;
    assign retire_valid = u_service.retire_valid;
    assign retire_ready = u_service.retire_ready;
    assign retire_fire = retire_valid && retire_ready;
    assign retire_tag = u_service.retire_tag;
    assign retire_cta_mask = u_service.retire_cta_mask;
    assign retire_outcome = u_service.retire_outcome;
    assign retire_status = u_service.retire_status;
    assign retire_codec_status = u_service.retire_codec_status;
    assign ingress_valid = u_service.row_req_valid;
    assign ingress_ready = u_service.row_req_ready;
    assign ingress_id = u_service.row_req_id;
    assign ingress_row = u_service.row_req_row;
    assign ingress_strb = u_service.row_req_strb;
    assign ingress_data = u_service.row_req_data;
    assign commit_valid = u_service.row_commit_valid;
    assign commit_ready = u_service.row_commit_ready;
    assign commit_id = u_service.row_commit_id;
    assign commit_error = u_service.row_commit_error;
    assign src_valid = u_service.u_hbm.gmem_req_valid;
    assign src_ready = u_service.u_hbm.gmem_req_ready;
    assign src_addr = u_service.u_hbm.gmem_req_addr;
    assign src_size = u_service.u_hbm.gmem_req_size;
    assign src_rsp_valid = u_service.u_hbm.gmem_rsp_valid;
    assign src_rsp_ready = u_service.u_hbm.gmem_rsp_ready;
    assign src_rsp_data = u_service.u_hbm.gmem_rsp_data;
    assign src_rsp_corrected = u_service.u_hbm.gmem_rsp_corrected;
    assign src_rsp_error = u_service.u_hbm.gmem_rsp_error;
    assign service_read_pending = u_service.read_pending_r;
    assign service_read_poison = u_service.read_poison_r;

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) hbm_response_valid[2:1] == '0);
    assert property (@(posedge clk) disable iff (reset) inject_wrong_echo |-> !guard_rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        inject_wrong_echo |-> inject_rsp_op != 2'b00 || inject_rsp_tag != 8'hd0);
`else
    `UNUSED_VAR (hbm_response_valid[2:1])
`endif

    for (genvar i = 0; i < 3; ++i) begin : g_cta
        VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu_port[2]();
        VX_lmem_unit #(
            .SIZE(4096), .NUM_BLOCKS(2), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
            .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_W), .AMO_ENABLE(0)
        ) u_lmem (
            .clk, .reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN (lmem_perf),
`endif
            .lsu_mem_if(lsu_port), .dma_bus_if(dma_ports[i])
        );
        assign done_bytes[i] = u_service.terminal_bytes[i];
        assign retire_bytes[i] = u_service.retire_bytes[i];
        assign cta_tag[i] = svc_cta_tag[i];
        assign cta_outcome[i] = svc_cta_outcome[i];
        assign cta_bytes[i] = svc_cta_bytes[i];
        assign agg_bytes[i] = svc_agg_bytes[i];
        assign bank_valid[i] = dma_ports[i].req_valid;
        assign bank_ready[i] = dma_ports[i].req_ready;
        assign bank_fire[i] = u_lmem.dma_fire;
        assign bank_row[i] = dma_ports[i].req_data.addr;
        assign bank_strb[i] = dma_ports[i].req_data.byteen;
        assign bank_data[i] = dma_ports[i].req_data.data;

        assign gate_req_job_tag_p[i] = gate_req_job_tag[i];
        assign gate_req_tag_p[i] = gate_req_tag[i];
        assign gate_req_offset_p[i] = gate_req_offset[i];
        assign gate_rsp_job_tag[i] = gate_rsp_job_tag_p[i];
        assign gate_rsp_tag[i] = gate_rsp_tag_p[i];
        assign gate_rsp_status[i] = gate_rsp_status_p[i];
        assign gate_rsp_data[i] = gate_rsp_data_p[i];

        assign lsu_port[0].req_valid = gated_lsu[i].req_valid;
        assign lsu_port[0].req_data = gated_lsu[i].req_data;
        assign gated_lsu[i].req_ready = lsu_port[0].req_ready;
        assign gated_lsu[i].rsp_valid = lsu_port[0].rsp_valid;
        assign gated_lsu[i].rsp_data = lsu_port[0].rsp_data;
        assign lsu_port[0].rsp_ready = gated_lsu[i].rsp_ready;
        assign gate_lsu_valid[i] = lsu_port[0].req_valid;
        assign gate_lsu_ready[i] = lsu_port[0].req_ready;
        assign gate_lsu_write[i] = lsu_port[0].req_data.rw;
        assign gate_lsu_word[i] = lsu_port[0].req_data.addr[0];
        assign gate_lsu_tag[i] = lsu_port[0].req_data.tag;
        assign gate_lsu_mask[i] = lsu_port[0].req_data.mask;
        assign gate_lsu_rsp_valid[i] = lsu_port[0].rsp_valid;
        assign gate_lsu_rsp_ready[i] = lsu_port[0].rsp_ready;

        assign lsu_port[1].req_valid = lsu_valid[i];
        assign lsu_port[1].req_data.rw = lsu_write;
        assign lsu_port[1].req_data.mask = '1;
        assign lsu_port[1].req_data.user = '0;
        assign lsu_port[1].req_data.tag = lsu_tag;
        assign lsu_port[1].req_data.byteen = '1;
        assign lsu_port[1].req_data.data = lsu_wdata;
        assign lsu_ready[i] = lsu_port[1].req_ready;
        assign lsu_rsp_valid[i] = lsu_port[1].rsp_valid;
        assign lsu_rsp_tag[i] = lsu_port[1].rsp_data.tag;
        assign lsu_rsp_mask[i] = lsu_port[1].rsp_data.mask;
        assign lsu_rsp_data[i] = lsu_port[1].rsp_data.data;
        assign lsu_port[1].rsp_ready = lsu_rsp_ready[i];
        for (genvar bank = 0; bank < 4; ++bank) begin : g_bank
            assign lsu_port[1].req_data.addr[bank] = {lsu_row, 2'(bank)};
            assign bank_write_mask[i][bank] = u_lmem.g_data_store[bank].dma_wr_b;
        end
    end
endmodule
