// SPDX-License-Identifier: Apache-2.0
//
// Verification-only board. Normal BAR commands enter the unchanged stock
// WCTL execute interface; the other ordinary client enters the stock TXBAR
// interface. The projected WSU is the only driver of the actual barrier RAM.

`include "VX_define.vh"

module tb_dxa_reserved_barrier_discard_store_top import VX_gpu_pkg::*; #(
    localparam integer EVENT_W = `CLOG2(`VX_CFG_MAX_BAR_EVENTS + 1),
    localparam integer COUNT_W = `MAX(NW_WIDTH, CORE_ID_WIDTH)
) (
    input  wire                            clk,
    input  wire                            reset,
    input  wire [`VX_CFG_NUM_WARPS-1:0]    active_warps,

    input  wire                            wctl_valid,
    output wire                            wctl_ready,
    input  wire                            wctl_arrive,
    input  wire                            wctl_sync,
    input  wire [15:0]                     wctl_pc,
    input  wire [`VX_CFG_XLEN-1:0]         wctl_rs1,
    input  wire [`VX_CFG_XLEN-1:0]         wctl_rs2,
    output wire                            wctl_result_valid,
    input  wire                            wctl_result_ready,
    output wire [15:0]                     wctl_result_pc,
    output wire [`VX_CFG_XLEN-1:0]         wctl_result_data,

    input  wire                            txbar_valid,
    output wire                            txbar_ready,
    input  wire [BAR_ADDR_W-1:0]           txbar_slot,
    input  wire                            txbar_done,

    input  wire                            discard_scope_live,
    input  wire                            discard_valid,
    output wire                            discard_ready,
    input  wire [31:0]                     discard_group_epoch,
    input  wire [1:0]                      discard_role,
    input  wire [31:0]                     discard_member_seq,
    input  wire [BAR_ADDR_W-1:0]           discard_bar_slot,
    input  wire                            discard_bar_phase,
    output wire                            discard_ack_valid,
    input  wire                            discard_ack_ready,
    output wire [31:0]                     discard_ack_group_epoch,
    output wire [1:0]                      discard_ack_role,
    output wire [31:0]                     discard_ack_member_seq,
    output wire [BAR_ADDR_W-1:0]           discard_ack_bar_slot,
    output wire                            discard_ack_bar_phase,
    output wire [1:0]                      discard_ack_status,
    output wire                            discard_ack_state_write,
    output wire                            discard_ack_phase_unchanged,
    output wire                            discard_ack_wake,
    output wire                            discard_probe_fire,
    output wire                            discard_state_fire,

    output wire                            normal_offer,
    output wire                            normal_fire,
    output wire [1:0]                      normal_kind,
    output wire [NW_WIDTH-1:0]             normal_wid,
    output wire [BAR_ADDR_W-1:0]           normal_slot,
    output wire [NB_WIDTH-1:0]             normal_id,
    output wire [BAR_SIZE_W-1:0]           normal_size_m1,
    output wire                            normal_event,
    output wire                            normal_global,
    output wire                            normal_arrive,
    output wire                            normal_sync,
    output wire                            normal_phase,
    output wire                            normal_has_rsp,
    output wire                            normal_phase_valid,
    output wire                            normal_rsp_phase,
    output wire                            registered_wctl_apply,
    output wire                            registered_txbar_apply,

    output wire                            physical_state_write,
    output wire [BAR_ADDR_W-1:0]           physical_state_waddr,
    output wire [BAR_ADDR_W-1:0]           physical_state_raddr,
    output wire [`VX_CFG_NUM_WARPS-1:0]    state_wmask,
    output wire [COUNT_W-1:0]              state_wcount,
    output wire [EVENT_W-1:0]              state_wevents,
    output wire                            physical_phase_write,
    output wire [BAR_ADDR_W-1:0]           physical_phase_waddr,
    output wire                            physical_phase_wdata,
    output wire                            selected_state_valid,
    output wire                            selected_phase,
    output wire [`VX_CFG_NUM_WARPS-1:0]    selected_mask,
    output wire [COUNT_W-1:0]              selected_count,
    output wire [EVENT_W-1:0]              selected_events,

    output wire [1:0]                      raw_valid,
    output wire [1:0]                      raw_phase,
    output wire [`VX_CFG_NUM_WARPS-1:0]    raw_mask [2],
    output wire [COUNT_W-1:0]              raw_count [2],
    output wire [EVENT_W-1:0]              raw_events [2],
    output wire                            unlock_valid,
    output wire [`VX_CFG_NUM_WARPS-1:0]    unlock_mask,
    output wire                            unexpected_shared_action
);
    localparam integer RESERVED = 3;
    localparam integer NEIGHBOR = 2;
    if (`VX_CFG_XLEN != 64 || `VX_CFG_NUM_SFU_BLOCKS != 1 || `VX_CFG_NUM_CORES != 1
        || `VX_CFG_NUM_CLUSTERS != 1 || `VX_CFG_NUM_BARRIERS <= RESERVED
        || BAR_ID_SHIFT != 8 || BAR_SIZE_W < 2 || `VX_CFG_NUM_WARPS > 32) begin : g_profile
        initial $fatal(1, "P120 lower fixture requires the frozen single-SFU warp-0 lower geometry");
    end

    VX_execute_if #(.data_t(sfu_execute_t)) exec_if();
    VX_result_if #(.data_t(sfu_result_t)) result_if();
    VX_warp_ctl_if warp_ctl_if();
    VX_warp_shared_if shared_if[1]();
    VX_txbar_bus_if txbar_if();
    VX_gbar_bus_if gbar_if();

    sfu_execute_t instruction;
    always_comb begin
        instruction = '0;
        instruction.header.tmask[0] = 1'b1;
        instruction.header.sop = 1'b1;
        instruction.header.eop = 1'b1;
        instruction.header.PC = PC_BITS'(wctl_pc);
        instruction.header.wb = wctl_arrive;
        instruction.op_type = INST_OP_BITS'(INST_SFU_BAR);
        instruction.op_args.wctl.is_bar_arrive = wctl_arrive;
        instruction.op_args.wctl.is_sync_bar = wctl_sync;
        instruction.rs1_data[0] = wctl_rs1;
        instruction.rs2_data[0] = wctl_rs2;
    end
    assign exec_if.valid = wctl_valid;
    assign exec_if.data = instruction;
    assign wctl_ready = exec_if.ready;
    assign result_if.ready = wctl_result_ready;
    assign wctl_result_valid = result_if.valid;
    assign wctl_result_pc = 16'(result_if.data.header.PC);
    assign wctl_result_data = result_if.data.data[0];

    assign warp_ctl_if.warp_pending_alm_empty = '1;
    assign warp_ctl_if.lsu_sched_empty = '1;
    assign warp_ctl_if.mmu_empty = 1'b1;
    assign warp_ctl_if.dvstack_ptr = '0;
    assign warp_ctl_if.mscratch = '0;

    VX_wctl_unit #(.INSTANCE_ID("p120-dv-wctl"), .NUM_LANES(`VX_CFG_NUM_SFU_LANES)) u_wctl (
        .clk, .reset, .execute_if(exec_if), .warp_ctl_if, .warp_shared_if(shared_if[0]), .result_if
    );

    assign txbar_if.valid = txbar_valid;
    assign txbar_if.data = '{addr: txbar_slot, is_done: txbar_done};
    assign txbar_ready = txbar_if.ready;
    assign gbar_if.req_ready = 1'b1;
    assign gbar_if.rsp_valid = 1'b0;
    assign gbar_if.rsp_data = '0;

    wire wspawn_apply, wspawn_pending, warp_done;
    VX_warp_shared_unit_reserved_discard #(
        .INSTANCE_ID("p120-dv-wsu"), .NUM_REQS(1), .ROLE_ID(2'd0),
        .RESERVED_BAR_SLOT(BAR_ADDR_W'(RESERVED))
    ) u_wsu (
        .clk, .reset, .core_id('0), .warp_shared_if(shared_if),
        .txbar_bus_if(txbar_if), .active_warps,
        .bar_unlock_valid(unlock_valid), .bar_unlock_mask(unlock_mask), .gbar_bus_if(gbar_if),
        .wspawn_apply, `UNUSED_PIN (wspawn_wmask), `UNUSED_PIN (wspawn_pc), `UNUSED_PIN (wspawn_wid),
        `UNUSED_PIN (wspawn_mscratch), .warp_done, `UNUSED_PIN (warp_done_wid), .wspawn_pending,
        .discard_scope_live, .discard_valid, .discard_ready,
        .discard_group_epoch, .discard_role, .discard_member_seq, .discard_bar_slot, .discard_bar_phase,
        .discard_ack_valid, .discard_ack_ready, .discard_ack_group_epoch, .discard_ack_role,
        .discard_ack_member_seq, .discard_ack_bar_slot, .discard_ack_bar_phase, .discard_ack_status,
        .discard_ack_state_write, .discard_ack_phase_unchanged, .discard_ack_wake,
        .discard_probe_fire, .discard_state_fire
    );

    assign normal_offer = u_wsu.discard_normal_offer;
    assign normal_fire = shared_if[0].req_valid && shared_if[0].req_ready;
    assign normal_kind = shared_if[0].req_data.kind;
    assign normal_wid = shared_if[0].req_data.wid;
    assign normal_slot = shared_if[0].req_data.bar_addr;
    assign normal_id = shared_if[0].req_data.bar.id;
    assign normal_size_m1 = shared_if[0].req_data.bar.size_m1;
    assign normal_event = shared_if[0].req_data.bar.is_event;
    assign normal_global = shared_if[0].req_data.bar.is_global;
    assign normal_arrive = shared_if[0].req_data.bar.is_arrive;
    assign normal_sync = shared_if[0].req_data.bar.is_sync;
    assign normal_phase = shared_if[0].req_data.bar.phase;
    assign normal_has_rsp = shared_if[0].req_data.has_rsp;
    assign normal_phase_valid = shared_if[0].rsp_valid;
    assign normal_rsp_phase = shared_if[0].rsp_phase;
    assign registered_wctl_apply = u_wsu.bar_valid_r;
    assign registered_txbar_apply = u_wsu.txbar_req_valid;

    // Read the physical child port, not a duplicate of its intended write.
    assign physical_state_write = u_wsu.bar_unit.barrier_state_store.write;
    assign physical_state_waddr = u_wsu.bar_unit.barrier_state_store.waddr;
    assign physical_state_raddr = u_wsu.bar_unit.barrier_state_store.raddr;
    assign {state_wmask, state_wcount, state_wevents} = u_wsu.bar_unit.barrier_state_store.wdata;
    assign physical_phase_write = u_wsu.bar_unit.barrier_phase_store.write;
    assign physical_phase_waddr = u_wsu.bar_unit.barrier_phase_store.waddr;
    assign physical_phase_wdata = u_wsu.bar_unit.barrier_phase_store.wdata;
    assign selected_state_valid = u_wsu.bar_unit.store_state_valid;
    assign selected_phase = u_wsu.bar_unit.phase_r;
    assign selected_mask = u_wsu.bar_unit.mask_r;
    assign selected_count = u_wsu.bar_unit.count_r;
    assign selected_events = u_wsu.bar_unit.events_r;

    for (genvar i = 0; i < 2; ++i) begin : g_raw
        localparam integer ADDR = (i == 0) ? RESERVED : NEIGHBOR;
        assign raw_valid[i] = u_wsu.bar_unit.store_valids[ADDR];
        assign raw_phase[i] = u_wsu.bar_unit.barrier_phase_store.ram[ADDR];
        assign {raw_mask[i], raw_count[i], raw_events[i]} = u_wsu.bar_unit.barrier_state_store.ram[ADDR];
    end
    assign unexpected_shared_action = wspawn_apply || wspawn_pending || warp_done || gbar_if.req_valid;
endmodule
