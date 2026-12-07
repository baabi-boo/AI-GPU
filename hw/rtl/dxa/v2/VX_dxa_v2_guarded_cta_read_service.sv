// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in guarded DXA transfer and CTA-local read owner. Bind both typed
// endpoint arrays at index c to the same dedicated physical CTA memory.
// No observer pulses are accepted from the caller: only the shared command
// acceptance and the actual dispatched receipt acceptances reach the gate.
module VX_dxa_v2_guarded_cta_read_service #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    parameter integer NUM_CTA = 8,
    parameter integer TAG_WIDTH = 8,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter integer HBM_TAG_WIDTH = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] HBM_READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer LSU_TAG_WIDTH = 8,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                         clk,
    input  wire                                         reset,

    input  wire                                         cmd_valid,
    output wire                                         cmd_ready,
    input  wire [TAG_WIDTH-1:0]                         cmd_tag,
    input  wire [2:0]                                   cmd_rank,
    input  wire [1:0]                                   cmd_elem_log2,
    input  wire [ADDR_WIDTH-1:0]                        cmd_source_base,
    input  wire [LMEM_ADDR_WIDTH-1:0]                   cmd_lmem_base,
    input  wire [4:0][DIM_WIDTH-1:0]                    cmd_shape,
    input  wire [4:0][DIM_WIDTH-1:0]                    cmd_extent,
    input  wire [4:0][DIM_WIDTH:0]                      cmd_origin,
    input  wire [4:0][ADDR_WIDTH-1:0]                   cmd_strides,
    input  wire [NUM_CTA-1:0]                           cmd_cta_mask,
    input  wire [COUNT_WIDTH-1:0]                       cmd_expected_bytes,
    input  wire [63:0]                                  cmd_oob_fill,
    input  wire [1:0]                                   cmd_swizzle,
    input  wire                                         cmd_im2col,
    input  wire [DIM_WIDTH-1:0]                         cmd_batch,
    input  wire [1:0][DIM_WIDTH-1:0]                    cmd_step,
    input  wire [1:0][DIM_WIDTH-1:0]                    cmd_dilation,
    input  wire [1:0][DIM_WIDTH-1:0]                    cmd_pad,
    input  wire                                         cmd_decompress,
    input  wire [1:0]                                   cmd_codec,
    input  wire [31:0]                                  cmd_input_bytes,

    // A dedicated normalized physical-beat READ client; no HBM write path.
    output wire                                         guard_req_valid,
    input  wire                                         guard_req_ready,
    output wire [1:0]                                   guard_req_op,
    output wire [24:0]                                  guard_req_beat,
    output wire [HBM_TAG_WIDTH-1:0]                     guard_req_tag,
    output wire [511:0]                                 guard_req_data,
    output wire [63:0]                                  guard_req_strobe,
    input  wire                                         guard_rsp_valid,
    output wire                                         guard_rsp_ready,
    input  wire [1:0]                                   guard_rsp_op,
    input  wire [HBM_TAG_WIDTH-1:0]                     guard_rsp_tag,
    input  wire [511:0]                                 guard_rsp_data,
    input  wire                                         guard_rsp_corrected,
    input  wire                                         guard_rsp_error,

    // No buffering at these grants: DMA READY denotes the real 32-byte
    // banked write, and that write emits no bus response. The LSU endpoint
    // has four 64-bit lanes and a registered response, used here for a
    // single aligned 64-bit read. Other writers must not modify the leased
    // interval. Width checks cannot establish the caller's physical mapping.
    VX_mem_bus_if.master dma_bus_if [NUM_CTA],
    VX_lsu_mem_if.master lsu_m [NUM_CTA],

    // CTA events and aggregate retain the frozen service's independent
    // readiness and typed results. Do not wait for read/release readiness
    // before accepting these records: their accepted edges authorize or
    // cancel the consumer's demand.
    output wire [NUM_CTA-1:0]                           cta_valid,
    input  wire [NUM_CTA-1:0]                           cta_ready,
    output wire [NUM_CTA-1:0][TAG_WIDTH-1:0]            cta_tag,
    output wire [NUM_CTA-1:0][1:0]                      cta_outcome,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]          cta_bytes,
    output wire                                         agg_valid,
    input  wire                                         agg_ready,
    output wire [TAG_WIDTH-1:0]                         agg_tag,
    output wire [NUM_CTA-1:0]                           agg_cta_mask,
    output wire [NUM_CTA-1:0]                           agg_notified_mask,
    output wire [1:0]                                   agg_outcome,
    output wire [3:0]                                   agg_status,
    output wire [2:0]                                   agg_codec_status,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]          agg_bytes,

    // Match the live successful owner's tag to release it after all
    // pending/held reads have drained. A foreign release can be accepted
    // for diagnosis; it never closes the owner. Offer the matching release
    // only after submitting the desired reads (it stops new demands).
    input  wire                                         release_valid,
    output wire                                         release_ready,
    input  wire [TAG_WIDTH-1:0]                         release_tag,

    input  wire [NUM_CTA-1:0]                           read_req_valid,
    output wire [NUM_CTA-1:0]                           read_req_ready,
    input  wire [NUM_CTA-1:0][TAG_WIDTH-1:0]            read_req_job_tag,
    input  wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]        read_req_tag,
    input  wire [NUM_CTA-1:0][LMEM_ADDR_WIDTH-1:0]      read_req_offset,
    output wire [NUM_CTA-1:0]                           read_rsp_valid,
    input  wire [NUM_CTA-1:0]                           read_rsp_ready,
    output wire [NUM_CTA-1:0][TAG_WIDTH-1:0]            read_rsp_job_tag,
    output wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]        read_rsp_tag,
    output wire [NUM_CTA-1:0][2:0]                      read_rsp_status,
    output wire [NUM_CTA-1:0][63:0]                     read_rsp_data,

    // The correction pulse describes consumed source data, not aggregate
    // success. Protocol diagnostics are sticky and identify their source;
    // normal media/transfer/consumer errors have their own typed status.
    output wire                                         hbm_corrected_pulse,
    output wire                                         guard_protocol_fault,
    output wire                                         receiver_protocol_fault,
    output wire                                         dispatch_protocol_fault,
    output wire                                         read_protocol_fault
);
    localparam integer LMEM_ROW_BITS = LMEM_ADDR_WIDTH - 5;

    // Intersection of the frozen geometry contracts. In a debug profile
    // with a wider LSU UUID, configure the tag and port widths together.
    if ((NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8)
        || ADDR_WIDTH < 32 || ADDR_WIDTH > 64 || DIM_WIDTH < 1 || DIM_WIDTH > 32
        || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30 || TAG_WIDTH < 1
        || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << LMEM_ROW_BITS)
        || (LMEM_ENDPOINT_ROWS & (LMEM_ENDPOINT_ROWS - 1)) != 0
        || (HBM_TAG_WIDTH != 7 && HBM_TAG_WIDTH != 8) || LSU_TAG_WIDTH <= VX_gpu_pkg::UUID_WIDTH
        || DE_HISTORY_BYTES < 2 || DE_HISTORY_BYTES > 65536
        || (DE_HISTORY_BYTES & (DE_HISTORY_BYTES - 1)) != 0) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_cta_read_service: unsupported paired endpoint geometry");
    end

    wire service_cmd_ready, gate_launch_ready;
    assign cmd_ready = service_cmd_ready && gate_launch_ready;
    wire launch_fire = cmd_valid && cmd_ready;
    // The frozen children both expose state-only launch readiness. A
    // private command pulse on the common acceptance cannot be stranded
    // as a stalled offer in only one of the children.
    wire service_cmd_valid = launch_fire;
    wire [NUM_CTA-1:0] cta_fire = cta_valid & cta_ready;
    wire agg_fire = agg_valid && agg_ready;

    VX_dxa_v2_guarded_cta_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512), .HBM_TAG_WIDTH(HBM_TAG_WIDTH), .HBM_READ_TAG(HBM_READ_TAG),
        .LMEM_ROW_BYTES(32), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_service (
        .clk, .reset,
        .cmd_valid(service_cmd_valid), .cmd_ready(service_cmd_ready),
        .cmd_tag, .cmd_rank, .cmd_elem_log2, .cmd_source_base, .cmd_lmem_base,
        .cmd_shape, .cmd_extent, .cmd_origin, .cmd_strides, .cmd_cta_mask,
        .cmd_expected_bytes, .cmd_oob_fill, .cmd_swizzle, .cmd_im2col, .cmd_batch,
        .cmd_step, .cmd_dilation, .cmd_pad, .cmd_decompress, .cmd_codec, .cmd_input_bytes,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
        .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error, .dma_bus_if,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .hbm_corrected_pulse, .guard_protocol_fault, .receiver_protocol_fault, .dispatch_protocol_fault
    );

    // Only rank-one, unswizzled, wholly mapped contiguous destinations can
    // grant one fully contained aligned word per selected physical CTA.
    // Other descriptors still follow the frozen transfer ABI.
    // A typed failure (even with a full committed count) cannot grant a
    // word. A failed lease closes only after its accepted failure record
    // and drainage; any existing bank writes are not rolled back. A bad
    // owned aggregate quarantines the mapping until coordinated reset.
    // There is no equal-tag replay protection; reset must flush guard and
    // LSU responses as well. No stock barrier or default binding.
    VX_dxa_v2_cta_lmem_read_gate #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
        .ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .LSU_TAG_WIDTH(LSU_TAG_WIDTH)
    ) u_read_gate (
        .clk, .reset, .launch_ready(gate_launch_ready), .launch_fire,
        .launch_tag(cmd_tag), .launch_cta_mask(cmd_cta_mask), .launch_rank(cmd_rank),
        .launch_lmem_base(cmd_lmem_base), .launch_expected_bytes(cmd_expected_bytes), .launch_swizzle(cmd_swizzle),
        .cta_fire, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_fire, .agg_tag, .agg_cta_mask, .agg_notified_mask, .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .release_valid, .release_ready, .release_tag,
        .read_req_valid, .read_req_ready, .read_req_job_tag, .read_req_tag, .read_req_offset,
        .read_rsp_valid, .read_rsp_ready, .read_rsp_job_tag, .read_rsp_tag, .read_rsp_status, .read_rsp_data,
        .protocol_fault(read_protocol_fault), .lsu_m
    );

`ifndef SYNTHESIS
    for (genvar c = 0; c < NUM_CTA; ++c) begin : g_paired_width
        initial begin
            if ($bits(dma_bus_if[c].req_data.data) != 256
                || $bits(lsu_m[c].req_data.addr[0]) != $bits(dma_bus_if[c].req_data.addr) + 2)
                $fatal(1, "VX_dxa_v2_guarded_cta_read_service: LMEM DMA row and LSU word ports do not pair");
        end
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (service_cmd_valid && service_cmd_ready) == launch_fire);
    assert property (@(posedge clk) disable iff (reset)
        launch_fire |-> cta_fire == '0 && !agg_fire);
`endif
endmodule
