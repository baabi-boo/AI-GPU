// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in zlib-to-CTA service with typed local read authorization. A frame
// can populate all selected banks before the Adler trailer is checked;
// those writes alone grant nothing through this consumer. No other bank
// port is controlled here, and an Adler check is not authentication.
module VX_dxa_v2_zlib_cta_read_service #(
    parameter integer NUM_CTA = 8,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer HBM_TAG_WIDTH = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] HBM_READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    parameter integer LSU_TAG_WIDTH = 8,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                         clk,
    input  wire                                         reset,

    input  wire                                         cmd_valid,
    output wire                                         cmd_ready,
    input  wire [7:0]                                   cmd_tag,
    input  wire [NUM_CTA-1:0]                           cmd_cta_mask,
    input  wire [31:0]                                  cmd_source_base,
    input  wire [31:0]                                  cmd_source_window_base,
    input  wire [31:0]                                  cmd_source_window_end,
    input  wire [31:0]                                  cmd_input_bytes,
    input  wire [LMEM_ADDR_WIDTH-1:0]                   cmd_lmem_base,
    input  wire [COUNT_WIDTH-1:0]                       cmd_output_bytes,

    // Each full physical beat read is bounded by the unchanged source's
    // trusted aligned window. Bind a dedicated, genuinely typed guard client.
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

    // Each physical CTA must bind directly to the stock DMA-enabled LMEM:
    // its write acceptance is the actual bank grant, with no bus reply.
    // Bind the LSU at the same index to that stock memory's exclusive
    // registered read port and preserve the mapping until lease closure.
    // Width agreement cannot establish the physical association. No
    // rollback, coherent/stock binding or exact-tag replay protection.
    VX_mem_bus_if.master dma_bus_if [NUM_CTA],
    VX_lsu_mem_if.master lsu_m [NUM_CTA],

    output wire [NUM_CTA-1:0]                           cta_valid,
    input  wire [NUM_CTA-1:0]                           cta_ready,
    output wire [NUM_CTA-1:0][7:0]                      cta_tag,
    output wire [NUM_CTA-1:0][1:0]                      cta_outcome,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]          cta_bytes,
    output wire                                         agg_valid,
    input  wire                                         agg_ready,
    output wire [7:0]                                   agg_tag,
    output wire [NUM_CTA-1:0]                           agg_cta_mask,
    output wire [NUM_CTA-1:0]                           agg_notified_mask,
    output wire [1:0]                                   agg_outcome,
    output wire [3:0]                                   agg_status,
    output wire [2:0]                                   agg_codec_status,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]          agg_bytes,

    // These supplement (not replace) the typed aggregate. Source fields
    // report a genuine matched source terminal, even if the sink failed.
    // Accepted source bytes can include discarded data; agg_bytes are only
    // real committed bytes at the corresponding CTA. All sidebands are
    // zero when there is no source record, including local destination reject.
    output wire                                         agg_source_valid,
    output wire [2:0]                                   agg_source_status,
    output wire [2:0]                                   agg_zlib_status,
    output wire [2:0]                                   agg_raw_error,
    output wire [31:0]                                  agg_source_transferred_bytes,
    output wire                                         agg_source_corrected,

    // A matching release stops new read admissions while it waits for
    // success and drained receipts. Submit desired reads before offering
    // that release. A foreign release only consumes a diagnostic request.
    input  wire                                         release_valid,
    output wire                                         release_ready,
    input  wire [7:0]                                   release_tag,

    input  wire [NUM_CTA-1:0]                           read_req_valid,
    output wire [NUM_CTA-1:0]                           read_req_ready,
    input  wire [NUM_CTA-1:0][7:0]                      read_req_job_tag,
    input  wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]        read_req_tag,
    input  wire [NUM_CTA-1:0][LMEM_ADDR_WIDTH-1:0]      read_req_offset,
    output wire [NUM_CTA-1:0]                           read_rsp_valid,
    input  wire [NUM_CTA-1:0]                           read_rsp_ready,
    output wire [NUM_CTA-1:0][7:0]                      read_rsp_job_tag,
    output wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]        read_rsp_tag,
    output wire [NUM_CTA-1:0][2:0]                      read_rsp_status,
    output wire [NUM_CTA-1:0][63:0]                     read_rsp_data,

    // Sticky protocol diagnostics identify the child and are kept apart
    // from ordinary typed source, transfer and consumer results.

    output wire                                         guard_protocol_fault,
    output wire                                         receiver_protocol_fault,
    output wire                                         dispatch_protocol_fault,
    output wire                                         store_protocol_fault,
    output wire                                         read_protocol_fault
);
    localparam integer LMEM_ROW_BITS = LMEM_ADDR_WIDTH - 5;

    // Shared physical geometry: 32-byte DMA rows and four 64-bit stock
    // LSU lanes at the same CTA index. In a debug profile with a wider
    // UUID configure the LSU token and interface widths together.
    if ((NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8)
        || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
        || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << LMEM_ROW_BITS)
        || (LMEM_ENDPOINT_ROWS & (LMEM_ENDPOINT_ROWS - 1)) != 0
        || (HBM_TAG_WIDTH != 7 && HBM_TAG_WIDTH != 8)
        || LSU_TAG_WIDTH <= VX_gpu_pkg::UUID_WIDTH) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_zlib_cta_read_service: incompatible paired LMEM geometry");
    end

    wire service_cmd_ready, gate_launch_ready;
    assign cmd_ready = service_cmd_ready && gate_launch_ready;
    wire launch_fire = cmd_valid && cmd_ready;
    // Both frozen ready signals depend only on booked state. Do not offer
    // a private command until both children are taking the same edge.
    wire service_cmd_valid = launch_fire;
    wire [NUM_CTA-1:0] cta_fire = cta_valid & cta_ready;
    wire agg_fire = agg_valid && agg_ready;

    VX_dxa_v2_zlib_cta_service #(
        .NUM_CTA(NUM_CTA), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS),
        .HBM_TAG_WIDTH(HBM_TAG_WIDTH), .HBM_READ_TAG(HBM_READ_TAG)
    ) u_service (
        .clk, .reset, .cmd_valid(service_cmd_valid), .cmd_ready(service_cmd_ready),
        .cmd_tag, .cmd_cta_mask, .cmd_source_base, .cmd_source_window_base, .cmd_source_window_end,
        .cmd_input_bytes, .cmd_lmem_base, .cmd_output_bytes,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data,
        .guard_rsp_corrected, .guard_rsp_error, .dma_bus_if,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .agg_source_valid, .agg_source_status, .agg_zlib_status, .agg_raw_error,
        .agg_source_transferred_bytes, .agg_source_corrected,
        .guard_protocol_fault, .receiver_protocol_fault, .dispatch_protocol_fault, .store_protocol_fault
    );

    // The zlib service writes one contiguous unswizzled interval, independently
    // validated against the same physical capacity. Only actual consumed
    // typed records flow into the gate. Neither source diagnostics nor
    // offered CTA/aggregate valid signals are a substitute for acceptance.
    // The existing endpoints set their own ready. A selected consumer can
    // use a single aligned word after its own qualified success. Failure
    // cancels waiting reads; a successful lease holds until accepted
    // aggregate, matching release and drained actual LSU/read receipts.
    VX_dxa_v2_cta_lmem_read_gate #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(8), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
        .ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .LSU_TAG_WIDTH(LSU_TAG_WIDTH)
    ) u_read_gate (
        .clk, .reset, .launch_ready(gate_launch_ready), .launch_fire,
        .launch_tag(cmd_tag), .launch_cta_mask(cmd_cta_mask), .launch_rank(3'd1),
        .launch_lmem_base(cmd_lmem_base), .launch_expected_bytes(cmd_output_bytes), .launch_swizzle(2'd0),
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
                $fatal(1, "VX_dxa_v2_zlib_cta_read_service: LMEM DMA row and LSU word ports do not pair");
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
