// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One private RV64 core with an explicit pre-cache mailbox route. This is
// not a socket, scheduler, cache, MMU, clock crossing, or lease authority.
module VX_dxa_v2_guarded_role_island import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
    parameter `STRING INSTANCE_ID = "",
    parameter logic [`VX_CFG_MEM_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter integer ORDINARY_READ_SLOTS = LSU_QUEUE_OUT_SIZE * DCACHE_MEM_BATCHES + 1,
    parameter integer IFETCH_MAX_PENDING = `VX_CFG_NUM_WARPS * (`VX_CFG_IBUF_SIZE + 2) + 2,
    parameter integer DMA_MAX_PENDING = 2
) (
    `SCOPE_IO_DECL

    input wire clk,
    input wire reset,

`ifdef PERF_ENABLE
    input sysmem_perf_t sysmem_perf,
`endif

    VX_kmu_bus_if.slave kmu_bus_if,
    VX_dcr_bus_if.slave dcr_bus_if,
    VX_mem_bus_if.master icache_bus_if [ICACHE_NUM_REQS],
    VX_mem_bus_if.master ordinary_bus_if [DCACHE_NUM_REQS],
    VX_mem_bus_if.master mailbox_bus_if,
    VX_mem_bus_if.slave dxa_lmem_bus_if,
    VX_warp_shared_if.master guarded_wctl_if,
    VX_warp_shared_if.slave  guarded_shared_if,
    VX_txbar_bus_if.slave guarded_txbar_if,

    // This input is only the link to the ordinary cache, never that
    // cache's writeback/posted-store or eventual DCR flush completion.
    input wire ordinary_path_empty,

    // The current owner's last downstream work must already have retired.
    // The board, not this core veneer, attests those boundaries.
    input wire ordinary_owner_drained,
    input wire instruction_owner_drained,
    input wire dma_owner_drained,
    input wire control_owner_drained,

    output wire kmu_admit_fire,
    output wire core_busy,
    output wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] lsu_busy,
    output wire dcache_path_empty,
    output wire instruction_path_idle,
    output wire dma_path_idle,
    output wire transport_drained,

    output wire legacy_dxa_req_valid,
    output wire legacy_dxa_req_ready,
    output wire legacy_txbar_valid,
    output wire legacy_txbar_ready,
    output wire [BAR_ADDR_W-1:0] legacy_txbar_addr,
    output wire legacy_txbar_done,
    output wire global_wctl_offer,
    output wire global_fabric_req_valid,
    output wire aperture_protocol_fault,
    output logic island_protocol_fault
);
    localparam integer DMA_TRACKER = ICACHE_NUM_REQS;
    localparam integer TRACKERS = ICACHE_NUM_REQS + 1;
    if (`VX_CFG_XLEN != 64 || `VX_CFG_NUM_SFU_BLOCKS != 1
        || `VX_CFG_NUM_CORES != 1 || `VX_CFG_NUM_CLUSTERS != 1
        || `VX_CFG_VM_ENABLED != 0 || `EXT_GFX_ANY_ENABLED != 0 || `VX_CFG_TCU_WGMMA_ENABLED != 0
        || MMIO_BASE == 0 || ORDINARY_READ_SLOTS < 1 || IFETCH_MAX_PENDING < 1 || DMA_MAX_PENDING < 1) begin : g_invalid
        initial $fatal(1, "unsupported guarded-role core island configuration");
    end
`ifndef VX_CFG_LMEM_ENABLE
    initial $fatal(1, "guarded-role island requires the stock LMEM interface");
`endif
`ifndef VX_CFG_EXT_DXA_ENABLE
    initial $fatal(1, "guarded-role island requires stock DXA support");
`endif

    `STATIC_ASSERT($bits(dxa_lmem_bus_if.req_data.addr) == DXA_LMEM_ADDR_W
                   && $bits(dxa_lmem_bus_if.req_data.data) == DXA_LMEM_WORD_SIZE * 8
                   && $bits(dxa_lmem_bus_if.req_data.byteen) == DXA_LMEM_WORD_SIZE
                   && $bits(dxa_lmem_bus_if.req_data.tag) == DXA_LMEM_OUT_TAG_W
                   && $bits(dxa_lmem_bus_if.rsp_data.tag) == DXA_LMEM_OUT_TAG_W
                   && $bits(dxa_lmem_bus_if.req_data.attr) == DXA_LMEM_ATTR_W,
                   ("guarded-role island LMEM DMA interface shape mismatch"))

    VX_mem_bus_if #(
        .DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)
    ) core_dcache_if [DCACHE_NUM_REQS] ();
    VX_warp_shared_if core_wctl_if [`VX_CFG_NUM_SFU_BLOCKS] ();
    VX_warp_shared_if core_shared_if [`VX_CFG_NUM_SFU_BLOCKS] ();
    VX_dxa_req_bus_if legacy_dxa_if();
    VX_gbar_bus_if core_gbar_if();

    // Single-world stock global fabric is disabled, so its pin alone
    // cannot diagnose a decoded global WCTL. Refuse it before either hop.
    wire execute_global = core_wctl_if[0].req_valid
                        && core_wctl_if[0].req_data.kind == WSH_BAR && core_wctl_if[0].req_data.bar.is_global;
    wire shared_global = guarded_shared_if.req_valid
                       && guarded_shared_if.req_data.kind == WSH_BAR && guarded_shared_if.req_data.bar.is_global;
    assign global_wctl_offer = !reset && (execute_global || shared_global);
    assign guarded_wctl_if.req_valid = !reset && core_wctl_if[0].req_valid && !execute_global;
    assign guarded_wctl_if.req_data = core_wctl_if[0].req_data;
    assign core_wctl_if[0].req_ready = !reset && guarded_wctl_if.req_ready && !execute_global;
    assign core_wctl_if[0].rsp_valid = !reset && guarded_wctl_if.rsp_valid && !execute_global;
    assign core_wctl_if[0].rsp_phase = guarded_wctl_if.rsp_phase;
    assign core_shared_if[0].req_valid = !reset && guarded_shared_if.req_valid && !shared_global;
    assign core_shared_if[0].req_data = guarded_shared_if.req_data;
    assign guarded_shared_if.req_ready = !reset && core_shared_if[0].req_ready && !shared_global;
    assign guarded_shared_if.rsp_valid = !reset && core_shared_if[0].rsp_valid && !shared_global;
    assign guarded_shared_if.rsp_phase = core_shared_if[0].rsp_phase;

    assign legacy_dxa_if.req_ready = 1'b0;
    assign legacy_dxa_req_valid = legacy_dxa_if.req_valid;
    assign legacy_dxa_req_ready = legacy_dxa_if.req_ready;
    `UNUSED_VAR (legacy_dxa_if.req_data)
    assign core_gbar_if.req_ready = 1'b0;
    assign core_gbar_if.rsp_valid = 1'b0;
    assign core_gbar_if.rsp_data = '0;
    assign global_fabric_req_valid = core_gbar_if.req_valid;
    `UNUSED_VAR ({core_gbar_if.req_data, core_gbar_if.rsp_ready})

    wire aperture_idle, d_transport_drained;
    VX_dxa_v2_rv64_mailbox_aperture #(
        .NUM_PORTS(DCACHE_NUM_REQS), .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH),
        .BUS_DATA_BYTES(DCACHE_WORD_SIZE), .BUS_TAG_BITS(DCACHE_TAG_WIDTH),
        .ORDINARY_READ_SLOTS(ORDINARY_READ_SLOTS), .MMIO_BASE(MMIO_BASE)
    ) u_aperture (
        .clk, .reset, .core_bus_if(core_dcache_if), .ordinary_bus_if, .mailbox_bus_if,
        .ordinary_owner_drained, .router_idle(aperture_idle),
        .owner_transport_drained(d_transport_drained), .protocol_fault(aperture_protocol_fault)
    );

    // Stock's DCR injector launches from its local pipeline, not from the
    // eventual completion of those same posted transactions in the cache.
    assign dcache_path_empty = !reset && aperture_idle && ordinary_path_empty;
    VX_core_guarded_role #(
        .INSTANCE_ID(INSTANCE_ID)
    ) u_core (
    `ifdef SCOPE
        .scope_reset, .scope_bus_in, .scope_bus_out,
    `endif
        .clk, .reset, .core_id(CORE_ID_WIDTH'(0)),
    `ifdef PERF_ENABLE
        .sysmem_perf,
    `endif
        .dcr_bus_if, .icache_bus_if, .dcache_bus_if(core_dcache_if), .dcache_path_drained(dcache_path_empty),
        .dxa_req_bus_if(legacy_dxa_if), .dxa_lmem_bus_if,
        .guarded_wctl_if(core_wctl_if), .guarded_shared_if(core_shared_if), .guarded_txbar_if,
        .legacy_txbar_valid, .legacy_txbar_ready, .legacy_txbar_addr, .legacy_txbar_done,
        .kmu_bus_if, .gbar_bus_if(core_gbar_if), .lsu_busy, .busy(core_busy)
    );
    assign kmu_admit_fire = !reset && kmu_bus_if.valid && kmu_bus_if.ready;

    wire [TRACKERS-1:0] read_take, req_offer, rsp_offer, rsp_take, path_idle, debt_fault;
    wire [ICACHE_NUM_REQS-1:0] instruction_write;
    for (genvar i = 0; i < ICACHE_NUM_REQS; ++i) begin : g_ifetch
        `STATIC_ASSERT($bits(icache_bus_if[i].req_data.addr) == ICACHE_ADDR_WIDTH
                       && $bits(icache_bus_if[i].req_data.data) == ICACHE_WORD_SIZE * 8
                       && $bits(icache_bus_if[i].req_data.byteen) == ICACHE_WORD_SIZE
                       && $bits(icache_bus_if[i].req_data.tag) == ICACHE_TAG_WIDTH
                       && $bits(icache_bus_if[i].rsp_data.tag) == ICACHE_TAG_WIDTH
                       && $bits(icache_bus_if[i].req_data.attr) == MEM_ATTR_WIDTH,
                       ("guarded-role island I-cache interface shape mismatch"))
        assign req_offer[i] = icache_bus_if[i].req_valid;
        assign rsp_offer[i] = icache_bus_if[i].rsp_valid;
        assign instruction_write[i] = req_offer[i] && icache_bus_if[i].req_data.rw;
        assign read_take[i] = req_offer[i] && icache_bus_if[i].req_ready && !icache_bus_if[i].req_data.rw;
        assign rsp_take[i] = rsp_offer[i] && icache_bus_if[i].rsp_ready;
    end

    assign req_offer[DMA_TRACKER] = dxa_lmem_bus_if.req_valid;
    assign rsp_offer[DMA_TRACKER] = dxa_lmem_bus_if.rsp_valid;
    assign read_take[DMA_TRACKER] = req_offer[DMA_TRACKER] && dxa_lmem_bus_if.req_ready && !dxa_lmem_bus_if.req_data.rw;
    assign rsp_take[DMA_TRACKER] = rsp_offer[DMA_TRACKER] && dxa_lmem_bus_if.rsp_ready;

    // Passive counts supplement the board attestations without changing
    // stock I/DMA order or requiring unique I-cache tags (which may repeat).
    for (genvar p = 0; p < TRACKERS; ++p) begin : g_debt
        localparam integer LIMIT = (p == DMA_TRACKER) ? DMA_MAX_PENDING : IFETCH_MAX_PENDING;
        localparam integer DEPTH_W = `LOG2UP(LIMIT + 1);
        logic [DEPTH_W-1:0] pending_q;
        wire empty = pending_q == 0;
        wire full = pending_q == DEPTH_W'(LIMIT);
        assign path_idle[p] = !reset && empty && !req_offer[p] && !rsp_offer[p];
        assign debt_fault[p] = (rsp_offer[p] && empty && !read_take[p])
                            || (read_take[p] && !rsp_take[p] && full);
        always_ff @(posedge clk) begin
            if (reset)
                pending_q <= '0;
            else if (read_take[p] && !rsp_take[p] && !full)
                pending_q <= pending_q + DEPTH_W'(1);
            else if (rsp_take[p] && !read_take[p] && !empty)
                pending_q <= pending_q - DEPTH_W'(1);
        end
    end
    assign instruction_path_idle = &path_idle[ICACHE_NUM_REQS-1:0];
    assign dma_path_idle = path_idle[DMA_TRACKER];

    wire unsupported = legacy_dxa_req_valid || legacy_txbar_valid || global_wctl_offer || global_fabric_req_valid;
    wire fault_now = unsupported || (|debt_fault) || (|instruction_write) || aperture_protocol_fault;
    wire quiet = !reset && !core_busy && !(|lsu_busy) && !kmu_bus_if.valid
              && !dcr_bus_if.req_valid && !dcr_bus_if.rsp_valid
              && !core_wctl_if[0].req_valid && !core_wctl_if[0].rsp_valid
              && !guarded_shared_if.req_valid && !guarded_shared_if.rsp_valid && !guarded_txbar_if.valid
              && dcache_path_empty && d_transport_drained && instruction_path_idle && dma_path_idle
              && instruction_owner_drained && dma_owner_drained && control_owner_drained
              && !island_protocol_fault && !fault_now;
    logic quiet_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            quiet_q <= 1'b0;
            island_protocol_fault <= 1'b0;
        end else begin
            quiet_q <= quiet;
            if (fault_now)
                island_protocol_fault <= 1'b1;
        end
    end
    assign transport_drained = quiet && quiet_q;

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        execute_global |-> !guarded_wctl_if.req_valid && !core_wctl_if[0].req_ready && !core_wctl_if[0].rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        shared_global |-> !core_shared_if[0].req_valid && !guarded_shared_if.req_ready && !guarded_shared_if.rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        !legacy_dxa_req_ready && !legacy_txbar_ready && !core_gbar_if.req_ready);
    assert property (@(posedge clk) disable iff (reset)
        transport_drained |-> $past(quiet) && dcache_path_empty && ordinary_owner_drained
        && instruction_owner_drained && dma_owner_drained && control_owner_drained);
    assert property (@(posedge clk) disable iff (reset)
        kmu_admit_fire |-> !transport_drained);
    assert property (@(posedge clk) disable iff (reset)
        fault_now |=> island_protocol_fault && !transport_drained);
`endif
endmodule
