#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the detached native P66 tile witness from the immutable P64 witness."""
from hashlib import sha256
from pathlib import Path
import sys

OLD = 'tb_dxa_v2_rv64_guarded_role_pair_service'
NEW = 'tb_dxa_v2_rv64_guarded_role_pair_tile'
PINS = {'_top.sv': '95163db7ee33bf0a1bef4e6348acdfbeb8d00e0c3dbd8799159dad83e530da88',
        '.cpp': '0d2477b9d79bdf12603ef9f961918a9252b03c632b2579f217f190b49b500de3'}


def pinned(root, suffix):
    data = (root / 'hw/dv/hbm_de' / (OLD + suffix)).read_bytes()
    if sha256(data).hexdigest() != PINS[suffix]:
        raise ValueError('P64 reference changed: ' + suffix)
    return data.decode('ascii')


def one(s, a, b):
    if s.count(a) != 1:
        raise ValueError('expected one source anchor: ' + repr(a[:120]))
    return s.replace(a, b)


def bounds(s, a, b):
    if s.count(a) != 1 or s.count(b) != 1:
        raise ValueError('ambiguous source block: ' + repr((a, b)))
    lo = s.index(a)
    return lo, s.index(b, lo + len(a))


def between(s, a, b):
    lo, hi = bounds(s, a, b)
    return s[lo:hi]


def span(s, a, b, replacement):
    lo, hi = bounds(s, a, b)
    return s[:lo] + replacement + s[hi:]


SV_BOARD = r'''    for(genvar ROLE=0;ROLE<2;++ROLE) begin : g_board
        assign ack_allow_p[ROLE] = program_ack_allow[ROLE];
        assign tx_allow_p[ROLE] = txbar_allow[ROLE];
        assign seq_p[ROLE] = submit_seq[ROLE];
        assign phase_p[ROLE] = submit_phase[ROLE];
        assign owner_valid_p[ROLE] = owner_drain_allow[ROLE];
        assign owner_epoch_p[ROLE] = drain_epoch[ROLE];
        assign owner_seq_p[ROLE] = drain_seq[ROLE];
        assign ordinary_empty_p[ROLE] = board_attest[ROLE][4];
        assign ordinary_retired_p[ROLE] = board_attest[ROLE][0];
        assign instruction_retired_p[ROLE] = board_attest[ROLE][1];
        assign dma_retired_p[ROLE] = board_attest[ROLE][2];
        assign control_retired_p[ROLE] = board_attest[ROLE][3];
        assign control_if[ROLE].req_valid = dcr_valid[ROLE] && !reset;
        assign control_if[ROLE].req_data = '{rw:dcr_write[ROLE], addr:dcr_addr[ROLE], data:dcr_data[ROLE]};
        assign dcr_rsp_valid[ROLE] = control_if[ROLE].rsp_valid;
        assign dcr_rsp_data[ROLE] = 32'(control_if[ROLE].rsp_data);
        assign control_take[ROLE] = u_tile.g_lane[ROLE].control_take;
        assign boot_data[ROLE] = u_tile.g_lane[ROLE].kmu_dcr_data;
        assign core_launch_fire[ROLE] = core_admit_p[ROLE];
        assign kmu_busy[ROLE] = kmu_busy_p[ROLE];
        assign core_busy[ROLE] = core_busy_p[ROLE];
        assign lsu_busy[ROLE] = |lsu_busy_p[ROLE];
        assign owner_drain_eligible[ROLE] = owner_ready_p[ROLE];
        assign owner_drain_fire[ROLE] = owner_fire_p[ROLE];
        assign legacy_txbar_valid[ROLE] = legacy_tx_valid_p[ROLE];
        assign legacy_txbar_ready[ROLE] = legacy_tx_ready_p[ROLE];
        assign legacy_txbar_done[ROLE] = legacy_tx_done_p[ROLE];
        assign legacy_txbar_addr[ROLE] = legacy_addr_p[ROLE];
        assign dxa_req_valid[ROLE] = legacy_req_valid_p[ROLE];
        assign gbar_req_valid[ROLE] = global_req_p[ROLE];

        kmu_req_t kmu_packet;
        assign kmu_packet = kmu_req_t'(u_tile.kmu_source_if[ROLE].data);
        `UNUSED_VAR (kmu_packet)
        assign kmu_valid[ROLE] = u_tile.kmu_source_if[ROLE].valid;
        assign kmu_eop[ROLE] = u_tile.kmu_source_if[ROLE].eop;
        assign kmu_pc[ROLE] = 64'(to_fullPC(kmu_packet.PC));
        assign kmu_entry[ROLE] = 64'(to_fullPC(kmu_packet.entry));
        assign kmu_param[ROLE] = 64'(kmu_packet.param);
        assign kmu_lmem_size[ROLE] = 32'(kmu_packet.aligned_lmem_size);
        assign kmu_context[ROLE] = kmu_packet.ctx_id;
        assign kmu_single[ROLE] = u_tile.kmu_source_if[ROLE].kind == KMU_KIND_COMPUTE
            && kmu_packet.kind == KMU_KIND_COMPUTE && kmu_packet.args.compute.grid_dim == {3{32'd1}}
            && kmu_packet.args.compute.block_idx == '0 && kmu_packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
            && kmu_packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
            && kmu_packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
            && kmu_packet.args.compute.is_first_of_cluster;

        assign i_req_valid[ROLE] = i_bus[ROLE].req_valid;
        assign i_req_write[ROLE] = i_bus[ROLE].req_data.rw;
        assign i_req_addr[ROLE] = 64'(i_bus[ROLE].req_data.addr) << 2;
        assign i_req_tag[ROLE] = 64'(i_bus[ROLE].req_data.tag);
        assign i_req_strb[ROLE] = i_bus[ROLE].req_data.byteen;
        assign i_req_attr[ROLE] = 32'(i_bus[ROLE].req_data.attr);
        `UNUSED_VAR (i_bus[ROLE].req_data.data)
        assign i_bus[ROLE].req_ready = i_req_ready[ROLE];
        assign i_bus[ROLE].rsp_valid = i_rsp_valid[ROLE];
        assign i_bus[ROLE].rsp_data.tag = i_rsp_tag[ROLE];
        assign i_bus[ROLE].rsp_data.data = i_rsp_data[ROLE];
        assign i_rsp_ready[ROLE] = i_bus[ROLE].rsp_ready;
        assign i_req_fire[ROLE] = i_req_valid[ROLE] && i_req_ready[ROLE];
        assign i_rsp_fire[ROLE] = i_rsp_valid[ROLE] && i_rsp_ready[ROLE];
        logic i_debt_q;
        always_ff @(posedge clk) begin
            if (reset) i_debt_q <= 1'b0;
            else if (i_req_fire[ROLE] != i_rsp_fire[ROLE]) i_debt_q <= i_req_fire[ROLE];
        end
        assign i_debt[ROLE] = i_debt_q;

        wire [DCACHE_NUM_REQS-1:0] ordinary_offer, ordinary_take, ordinary_reply_ready, ordinary_write;
        wire [DCACHE_NUM_REQS-1:0][63:0] ordinary_addr, ordinary_tag;
        wire [DCACHE_NUM_REQS-1:0][31:0] ordinary_strobe, ordinary_attr;
        wire [DCACHE_NUM_REQS-1:0][255:0] ordinary_data;
        assign d_ports[ROLE] = 8'(DCACHE_NUM_REQS);
        assign d_word_bytes[ROLE] = 8'(DCACHE_WORD_SIZE);
        assign d_select_bits[ROLE] = 8'(D_SEL_BITS);
        for(genvar p=0;p<DCACHE_NUM_REQS;++p) begin : g_port
            localparam integer P = ROLE*DCACHE_NUM_REQS+p;
            // Passive stock input taps never drive the island or its aperture.
            assign d_core_req_valid[ROLE][p] = u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_valid;
            assign d_core_req_fire[ROLE][p] = d_core_req_valid[ROLE][p] && u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_ready;
            assign d_core_req_tag[ROLE][p] = 64'(u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_data.tag);
            assign d_core_rsp_fire[ROLE][p] = u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_valid
                                         && u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_ready;
            assign d_core_rsp_tag[ROLE][p] = 64'(u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_data.tag);
            assign ord_bus[P].req_ready = ord_bus[P].req_data.rw ? sink_ready[ROLE] : !board_d_reply_valid[ROLE];
            assign ord_bus[P].rsp_valid = board_d_reply_valid[ROLE] && board_d_reply_port[ROLE] == 1'(p);
            assign ord_bus[P].rsp_data.tag = board_d_reply_tag[ROLE];
            assign ord_bus[P].rsp_data.data = (DCACHE_WORD_SIZE*8)'(board_d_reply_data[ROLE]);
            assign ordinary_offer[p] = ord_bus[P].req_valid;
            assign ordinary_take[p] = ordinary_offer[p] && ord_bus[P].req_ready;
            assign ordinary_reply_ready[p] = ord_bus[P].rsp_ready;
            assign ordinary_write[p] = ord_bus[P].req_data.rw;
            assign ordinary_addr[p] = 64'(ord_bus[P].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
            assign ordinary_tag[p] = 64'(ord_bus[P].req_data.tag);
            assign ordinary_strobe[p] = 32'(ord_bus[P].req_data.byteen);
            assign ordinary_attr[p] = 32'(ord_bus[P].req_data.attr);
            assign ordinary_data[p] = 256'(ord_bus[P].req_data.data);
        end
        // Scalar passive trace only: these single-thread firmware programs
        // have at most one live D port per island at any observed edge.
        wire ordinary_port = ordinary_offer[1];
        assign d_is_mailbox[ROLE] = u_tile.mailbox_if[ROLE].req_valid;
        assign d_req_valid[ROLE] = d_is_mailbox[ROLE] || (|ordinary_offer);
        assign d_req_ready[ROLE] = d_is_mailbox[ROLE] ? u_tile.mailbox_if[ROLE].req_ready : (|ordinary_take);
        assign d_req_write[ROLE] = d_is_mailbox[ROLE] ? u_tile.mailbox_if[ROLE].req_data.rw : ordinary_write[ordinary_port];
        assign d_req_addr[ROLE] = d_is_mailbox[ROLE]
            ? (64'(u_tile.mailbox_if[ROLE].req_data.addr) << $clog2(DCACHE_WORD_SIZE)) : ordinary_addr[ordinary_port];
        assign d_req_tag[ROLE] = d_is_mailbox[ROLE] ? 64'(u_tile.mailbox_if[ROLE].req_data.tag) : ordinary_tag[ordinary_port];
        assign d_req_strb[ROLE] = d_is_mailbox[ROLE] ? 32'(u_tile.mailbox_if[ROLE].req_data.byteen) : ordinary_strobe[ordinary_port];
        assign d_req_attr[ROLE] = d_is_mailbox[ROLE] ? 32'(u_tile.mailbox_if[ROLE].req_data.attr) : ordinary_attr[ordinary_port];
        assign d_req_data[ROLE] = d_is_mailbox[ROLE] ? 256'(u_tile.mailbox_if[ROLE].req_data.data) : ordinary_data[ordinary_port];
        assign d_req_fire[ROLE] = d_req_valid[ROLE] && d_req_ready[ROLE];
        assign d_ord_fire[ROLE] = |ordinary_take;
        assign sink_fire[ROLE] = |(ordinary_take & ordinary_write);
        assign mailbox_receptive[ROLE] = u_tile.mailbox_if[ROLE].req_ready;
        assign d_rsp_is_mailbox[ROLE] = u_tile.mailbox_if[ROLE].rsp_valid;
        assign d_rsp_valid[ROLE] = d_rsp_is_mailbox[ROLE] || board_d_reply_valid[ROLE];
        assign d_rsp_ready[ROLE] = d_rsp_is_mailbox[ROLE]
            ? u_tile.mailbox_if[ROLE].rsp_ready : ordinary_reply_ready[board_d_reply_port[ROLE]];
        assign d_rsp_tag[ROLE] = d_rsp_is_mailbox[ROLE] ? 64'(u_tile.mailbox_if[ROLE].rsp_data.tag) : 64'(board_d_reply_tag[ROLE]);
        assign d_rsp_data[ROLE] = d_rsp_is_mailbox[ROLE] ? 256'(u_tile.mailbox_if[ROLE].rsp_data.data) : 256'(board_d_reply_data[ROLE]);
        assign d_rsp_fire[ROLE] = d_rsp_valid[ROLE] && d_rsp_ready[ROLE];
        assign d_route_conflict[ROLE] = (&ordinary_offer) || (d_is_mailbox[ROLE] && (|ordinary_offer))
                                    || (d_rsp_is_mailbox[ROLE] && board_d_reply_valid[ROLE]);
        logic d_debt_q;
        always_ff @(posedge clk) begin
            if (reset) d_debt_q <= 1'b0;
            else if (d_rsp_fire[ROLE] || (d_req_fire[ROLE] && !d_req_write[ROLE])) d_debt_q <= !d_rsp_fire[ROLE];
        end
        assign d_debt[ROLE] = d_debt_q;

'''


def sv(s):
    s = one(s, OLD + '_top', NEW + '_top')
    s = one(s, '// Two independent derived stock-core islands with the real paired service.',
               '// Actual opt-in tile; board ports supply memory and attestations, and internal wires below are passive traces.')
    for line in ('    output wire  core_probe_fire[2],\n', '    output wire [3:0]  core_probe_mask[2],\n',
                 '    input wire [2:0]  bank_allow,\n', '    input wire  d_return_allow[2],\n'):
        s = one(s,line,'')
    stock = between(s, '    assign bank_valid[2*ROLE]', '    wire quiet =')
    stock = span(stock, '    assign bank_valid[2*ROLE]', '    assign local_req_valid[ROLE]', '''    assign bank_valid[2*ROLE] = u_tile.owner_dma_if[ROLE].req_valid;
    assign bank_ready[2*ROLE] = u_tile.owner_dma_if[ROLE].req_ready;
    assign bank_fire[2*ROLE] = u_core.mem_unit.lmem_unit.dma_fire;
    assign bank_row[2*ROLE] = u_tile.owner_dma_if[ROLE].req_data.addr;
    assign bank_strobe[2*ROLE] = u_tile.owner_dma_if[ROLE].req_data.byteen;
    assign bank_data[2*ROLE] = u_tile.owner_dma_if[ROLE].req_data.data;
''')
    stock = one(stock, '        assign core_probe_mask[ROLE][b] = core_probe_fire[ROLE] && physical_dma_write;\n', '')
    stock = stock.replace('u_core.', 'u_tile.g_lane[ROLE].u_island.u_core.')
    stock = stock.replace('txbar_if[ROLE]', 'u_tile.txbar_if[ROLE]').replace('service_to_core[0]', 'u_tile.shared_if[ROLE]')
    s = span(s, '    for(genvar ROLE=0;ROLE<2;++ROLE) begin : g_island\n', '        assign member_lease[ROLE]', SV_BOARD + stock)
    s = span(s, '    input wire [2:0]  lsu_valid,\n', '    for(genvar ROLE=0;ROLE<2;++ROLE) begin : g_board\n', '''    input wire dcr_write[2],
    output wire [31:0] dcr_rsp_data[2],
    output wire control_take[2], boot_write, boot_start,
    output wire [VX_DCR_ADDR_WIDTH-1:0] boot_addr,
    output wire [31:0] boot_data[2],
    input wire [4:0] board_attest[2],
    input wire [31:0] drain_epoch[2], drain_seq[2],
    input wire board_d_reply_valid[2], board_d_reply_port[2],
    input wire [DCACHE_TAG_WIDTH-1:0] board_d_reply_tag[2],
    input wire [63:0] board_d_reply_data[2],
    output wire d_ord_fire[2], d_rsp_is_mailbox[2], d_route_conflict[2],
    output wire [1:0] tile_transport_drained, tile_sealed, tile_dpath_empty, tile_ipath_idle, tile_dma_idle,
    output wire tile_faults
);

    localparam integer D_SEL_BITS = $clog2(DCACHE_NUM_REQS);
    localparam logic [63:0] KERNEL_PC = 64'h20000;
    localparam logic [`VX_CFG_MEM_ADDR_WIDTH-1:0] MAILBOX = `VX_CFG_MEM_ADDR_WIDTH'(64'h9000);
    localparam logic [1:0][BAR_ADDR_W-1:0] SLOTS = {BAR_ADDR_W'(5),BAR_ADDR_W'(3)};
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && ICACHE_NUM_REQS == 1 && DCACHE_NUM_REQS == 2
                   && DCACHE_WORD_SIZE == 16 && DCACHE_TAG_WIDTH == 5 && DXA_LMEM_WORD_SIZE == 32,
                   ("native P66 fixture requires pinned stock I/D/LMEM dimensions"))
    VX_dcr_bus_if control_if[2]();
    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE),.TAG_WIDTH(ICACHE_TAG_WIDTH)) i_bus[2*ICACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE),.TAG_WIDTH(DCACHE_TAG_WIDTH)) ord_bus[2*DCACHE_NUM_REQS]();
    wire [1:0] ordinary_empty_p, ordinary_retired_p, instruction_retired_p, dma_retired_p, control_retired_p;
    wire [1:0] core_admit_p, core_busy_p, kmu_busy_p, owner_fire_p;
    wire [1:0][`VX_CFG_NUM_LSU_BLOCKS-1:0] lsu_busy_p;
    wire [1:0] legacy_req_valid_p, legacy_req_ready_p, legacy_tx_valid_p, legacy_tx_ready_p, legacy_tx_done_p;
    wire [1:0][BAR_ADDR_W-1:0] legacy_addr_p;
    wire [1:0] global_wctl_p, global_req_p, aperture_fault_p, island_fault_p, control_fault_p, drain_fault_p;
    wire tile_fault_p;
    assign tile_faults = tile_fault_p || (|aperture_fault_p) || (|island_fault_p) || (|control_fault_p)
                       || (|drain_fault_p) || (|global_wctl_p) || (|legacy_req_ready_p);
    wire [1:0] owner_valid_p, owner_ready_p, ack_allow_p, tx_allow_p;
    wire [1:0][31:0] seq_p, owner_epoch_p, owner_seq_p;
    wire [1:0] phase_p;
    wire [1:0] admitted_p, claimed_p, acked_p, drained_p, expect_p, arrive_p, wait_p;
    wire [1:0] tx_applied_p, quarantined_p, settled_p, endpoint_fault_p, mailbox_fault_p;
    wire [1:0][31:0] leased_seq_p, rsp_seq_p, rsp_bytes_p;
    wire [1:0][2:0] rsp_kind_p;
    wire [1:0][7:0] rsp_status_p;
    wire [2:0][`VX_CFG_LMEM_LOG_SIZE:0] raw_bytes_p;
    wire [31:0] source_base = 32'h534 + 32'(submit_case)*32'h80;
    wire [31:0] payload_base = 32'h500 + 32'(submit_case)*32'h80;
    assign host_bind_fire = submit_valid && submit_ready;
    assign boot_write = u_tile.kmu_dcr_write;
    assign boot_start = u_tile.kmu_start;
    assign boot_addr = u_tile.kmu_dcr_addr;
    assign bank_valid[1] = native_slot1_active;
    assign bank_ready[1] = 1'b0;
    assign bank_fire[1] = 1'b0;
    assign {bank_row[1],bank_strobe[1],bank_data[1],bank_mask[1]} = '0;
''')
    s = one(s, ' || bank_allow[1] || lsu_rsp_ready[1];', ';')
    s = s.replace('u_pair.', 'u_tile.u_pair.')
    s = one(s, '''    VX_dxa_v2_rv64_guarded_role_pair_service #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE), .BUS_TAG_BITS(D_JOIN_TAG_BITS),
''', '''    VX_dxa_v2_rv64_guarded_role_pair_tile #(
        .INSTANCE_ID("native-p66-pair-tile"),
''')
    s = one(s, '    ) u_pair (\n', '    ) u_tile (\n')
    s = one(s, '        .bind_valid(fixture_open && submit_valid),\n        .bind_ready(public_bind_ready),\n',
               '        .bind_valid(submit_valid),\n        .bind_ready(submit_ready),\n')
    s = span(s, '        .kmu_in_if(kmu_in_if),\n', '        .bind_shape(', '')
    s = one(s, '        .guard_req_op(p_req_op),\n', '''        .icache_bus_if(i_bus), .ordinary_bus_if(ord_bus), .dcr_bus_if(control_if),
        .ordinary_path_empty(ordinary_empty_p), .ordinary_owner_drained(ordinary_retired_p),
        .instruction_owner_drained(instruction_retired_p), .dma_owner_drained(dma_retired_p),
        .control_owner_drained(control_retired_p),
        .kmu_busy(kmu_busy_p), .kmu_admit_fire(core_admit_p), .core_busy(core_busy_p), .lsu_busy(lsu_busy_p),
        .dcache_path_empty(tile_dpath_empty), .instruction_path_idle(tile_ipath_idle), .dma_path_idle(tile_dma_idle),
        .island_transport_drained(tile_transport_drained), .lane_sealed(tile_sealed), .owner_drain_fire(owner_fire_p),
        .legacy_dxa_req_valid(legacy_req_valid_p), .legacy_dxa_req_ready(legacy_req_ready_p),
        .legacy_txbar_valid(legacy_tx_valid_p), .legacy_txbar_ready(legacy_tx_ready_p),
        .legacy_txbar_addr(legacy_addr_p), .legacy_txbar_done(legacy_tx_done_p),
        .global_wctl_offer(global_wctl_p), .global_fabric_req_valid(global_req_p),
        .aperture_protocol_fault(aperture_fault_p), .island_protocol_fault(island_fault_p),
        .control_protocol_fault(control_fault_p), .drain_protocol_fault(drain_fault_p), .tile_protocol_fault(tile_fault_p),
        .guard_req_op(p_req_op),
''')
    return s


def cpp(s):
    s = one(s,'V'+OLD+'_top.h','V'+NEW+'_top.h')
    s = one(s,'V'+OLD+'_top d;','V'+NEW+'_top d;')
    s = span(s,'// The real common P41','#include "V' + NEW + '_top.h"','''// Actual production two-island tile on public board interfaces only.
// Stock suppliers, paired engine, mailbox and SRAM commits are passive traces.
''')
    s = one(s,'constexpr Quad sink_addr=0x9100, stock_lmem_base','constexpr Quad ordinary_seed=0x9110, sink_addr=0x9100, stock_lmem_base')
    s = one(s,'constexpr std::array<unsigned,3> rows{{row_base(0),row_base(0)+1,127}};\n','')
    s = one(s,'''    0xcd002473u,                  //  5: csrr s0, vx_thread_id
    bne(8,0,4*(29-6)),           //  6: bnez s0, trap (one active lane)
''','''    0x11033403u,                  //  5: real ordinary board LD from 0x9110
    bne(8,5,4*(29-6)),           //  6: compare returned own board word to mscratch
''')
    s = span(s,'Row sentinel(unsigned c,unsigned row)','struct Native {','')
    s = one(s,'    unsigned owner_drains=0, mailbox_releases=0, member_done=0;\n','''    unsigned owner_drains=0, mailbox_releases=0, member_done=0;
    unsigned ordinary_loads=0, ordinary_returns=0, backing_writes=0;
    unsigned flush_i=0, flush_d=0, flush_i_return=0, flush_d_return=0, dcr_receipts=0, held_flush=0;
''')
    s = one(s,'    unsigned count(unsigned) const {return media_error()?(role==0?32:24):48;}','    unsigned count(unsigned) const {return media_error()?32:48;}')
    s = one(s,'    unsigned group_retires=0;','    unsigned group_retires=0, boot_words=0, boot_starts=0;')
    s = one(s,'    bool open_bank=false;\n','')
    s = one(s, '++j.independent; ++separate_relay_progress;', '++j.independent;')
    s = one(s,'    unsigned count(unsigned c) const {return c==1?0:media_error()?(c==0?32:24):48;}','    unsigned count(unsigned c) const {return c==1?0:media_error()?32:48;}')
    s = one(s,'    std::array<unsigned,3> guard_transfers{},guard_returns{},endpoint_audits{};','    std::array<unsigned,3> guard_transfers{},guard_returns{};')
    s = one(s,'    unsigned seeds=0,readbacks=0,separate_relay_progress=0,core_seed=0,core_readback=0,blocked_fresh=0;',
               '    unsigned blocked_fresh=0, retained_board_post=0, refused_old_certificate=0, paid_backing_stores=0;')
    s = one(s,'''    unsigned audited_jobs=0;
    struct IRead {Quad address, tag; unsigned due;};
    struct DRead {Quad tag, native_tag, value; unsigned port, kind;};
    enum : unsigned {VERSION, EMPTY, SEQUENCE, STATUS};''','''    std::array<bool,2> hold_wait_fetch{}, flush_live{}, flush_read_sent{}, allow_flush_d{};
    std::array<std::optional<Quad>,2> ordinary_posted;
    std::array<std::array<Quad,2>,3> recovered_output{};
    struct IRead {Quad address, tag; unsigned due; bool flush;};
    struct DRead {Quad tag, native_tag, value; unsigned port, kind, due;};
    enum : unsigned {VERSION, EMPTY, SEQUENCE, STATUS, ORDINARY, DFLUSH};''')
    s = one(s,'        d.clk=0; drive_phy(); drive_i(0); drive_i(1); d.eval();',
               '        d.clk=0; drive_phy(); drive_i(0); drive_i(1); drive_d(0); drive_d(1); d.eval();')
    s = span(s,'    Row expected_row(unsigned c,unsigned row)','    unsigned pc_index(Quad address)','')
    s = span(s,'    void drive_i(unsigned r) {','    unsigned d_port(unsigned vector,unsigned r) {','''    void drive_i(unsigned r) {
        d.i_req_ready[r]=!ip[r]&&(receptive[r]||cycles%5!=1);
        d.i_rsp_valid[r]=0;d.i_rsp_tag[r]=0;d.i_rsp_data[r]=0;
        if(!ip[r]||cycles<ip[r]->due)return;
        const auto& x=*ip[r];
        if(!x.flush&&((x.address==exit_pc&&(!active||!active->member[r].allow_exit))
           ||(x.address==wait_pc&&hold_wait_fetch[r])))return;
        d.i_rsp_valid[r]=1;d.i_rsp_tag[r]=x.tag;d.i_rsp_data[r]=x.flush?0:instruction(r,x.address);
    }
    void drive_d(unsigned r) {
        d.board_d_reply_valid[r]=0;d.board_d_reply_port[r]=0;d.board_d_reply_tag[r]=0;d.board_d_reply_data[r]=0;
        if(!dp[r]||cycles<dp[r]->due||(dp[r]->kind!=ORDINARY&&dp[r]->kind!=DFLUSH))return;
        if(dp[r]->kind==DFLUSH&&!allow_flush_d[r])return;
        d.board_d_reply_valid[r]=1;d.board_d_reply_port[r]=dp[r]->port;
        d.board_d_reply_tag[r]=dp[r]->native_tag;d.board_d_reply_data[r]=dp[r]->value;
    }
    void instructions(Member* j,unsigned r) {
        need(bool(d.i_debt[r])==bool(ip[r]),"public instruction debt diverged from independently owed board word");
        const bool flush=(d.i_req_attr[r]&1)!=0;
        if(d.i_req_valid[r]) {
            need(j&&j->admitted==1&&!d.i_req_write[r],"ownerless instruction/flush offer on public board I");
            if(flush){
                need(flush_live[r]&&j->ack_accepted==1&&j->exit_returns==1&&!j->flush_i
                     &&d.i_req_strb[r]==1&&d.i_req_attr[r]==1&&d.i_req_addr[r]==0&&d.i_req_tag[r]==1,
                     "board I did not see exact real stock L1-only DCR flush token");
            }else{
                need(d.i_req_strb[r]==15&&!d.i_req_attr[r]&&!(d.i_req_tag[r]&1),"malformed public stock instruction read");
                const unsigned i=pc_index(d.i_req_addr[r]);
                need(i<29,"firmware hit the unexpected typed result/version branch");
                if(i==wait_i)need(!j->media_error()&&j->status_read==1&&!j->wakes,"failed/pre-status actual program fetched WAIT");
                if(i==local_i)need(!j->media_error()&&j->wait_write==1&&j->wakes==1&&j->tx_write==1,
                                  "stock instruction following WAIT fetched before its own matched wake");
                if(i==fail_i)need(j->media_error()&&j->status_read==1&&!j->waiter,"nonfailure fetched the error-reporting branch");
            }
        }
        if(d.i_req_fire[r]){
            need(j&&!ip[r]&&d.i_req_valid[r]&&d.i_req_ready[r],"real I read was duplicated or missed exact acceptance");
            ip[r]=IRead{d.i_req_addr[r],d.i_req_tag[r],cycles+3,flush};++i_req;
            if(flush)++j->flush_i;
        }
        if(d.i_rsp_fire[r]){
            need(j&&ip[r]&&d.i_rsp_tag[r]==ip[r]->tag&&d.i_rsp_data[r]==(ip[r]->flush?0:instruction(r,ip[r]->address)),
                 "board return did not preserve full native I tag/data");
            if(ip[r]->flush)++j->flush_i_return;
            else {
                ++j->pc_hits[pc_index(ip[r]->address)];
                if(ip[r]->address==exit_pc){
                    need(j->ack_accepted==1&&j->allow_exit&&!j->exit_returns,"old real exit instruction escaped board hold");
                    ++j->exit_returns;
                }
            }
            ip[r].reset();++i_ret;
        }
    }
''')
    s = span(s,'    void data(Member* j,unsigned r) {','        if(d.claim_fire[r]) {','''    void data(Member* j,unsigned r) {
        need(!d.d_route_conflict[r]&&bool(d.d_debt[r])==bool(dp[r])
             &&bool(d.d_req_fire[r])==bool(d.d_core_req_fire[r])&&bool(d.d_rsp_fire[r])==bool(d.d_core_rsp_fire[r]),
             "actual stock D board/aperture ownership boundary or tagged debt changed");
        if(d.d_req_valid[r]){
            const auto a=d.d_req_addr[r];const auto attr=d.d_req_attr[r];
            if(attr&1){
                need(j&&flush_live[r]&&j->exit_returns==1&&!j->flush_d&&!d.d_is_mailbox[r]&&!d.d_req_write[r]
                     &&a==0&&attr==1&&d.d_req_strb[r]==1&&d.d_req_tag[r]==1,
                     "board D did not see exact real stock L1-only DCR flush token");
            }else{
                const bool mb=a==claim_addr||a==seq_addr||a==status_addr||a==ack_addr||a==version_addr;
                need(j&&d.d_req_strb[r]==0xff&&(attr&0xf)==2&&bool(d.d_is_mailbox[r])==mb
                     &&(mb||a==architectural_sink||a==ordinary_seed),
                     "ordinary/private whole native D word took the wrong physical route");
            }
        }
        if(d.d_rsp_valid[r]){
            need(j&&dp[r]&&d.d_rsp_tag[r]==dp[r]->tag
                 &&bool(d.d_rsp_is_mailbox[r])==(dp[r]->kind!=ORDINARY&&dp[r]->kind!=DFLUSH),
                 "unsolicited or misrouted tagged board/private response");
            const auto data=unpack<32>(d.d_rsp_data[r]);
            need(le(data,0,8)==dp[r]->value&&!le(data,8,8)&&!le(data,16,8)&&!le(data,24,8),
                 "D return did not preserve exact independent word");
            if(d.d_rsp_fire[r]){
                need(d_port(d.d_core_rsp_fire[r],r)==dp[r]->port&&d.d_core_rsp_tag[r][dp[r]->port]==dp[r]->native_tag,
                     "actual D return lost its original native physical port/tag");
                switch(dp[r]->kind){
                case VERSION:++j->version;break; case EMPTY:++j->empty_polls;break;
                case SEQUENCE:++j->seq_read;break;case STATUS:++j->status_read;break;
                case ORDINARY:++j->ordinary_returns;break;case DFLUSH:++j->flush_d_return;break;
                default:need(false,"unrecognized native D return");
                }
                dp[r].reset();++d_ret;
            }
        }
        if(d.d_req_fire[r]){
            need(j&&d.d_req_valid[r]&&d.d_req_ready[r],"real stock D transfer without current owner");
            const auto p=d_port(d.d_core_req_fire[r],r);const auto a=d.d_req_addr[r];const auto tag=d.d_core_req_tag[r][p];
            const bool mb=d.d_is_mailbox[r], flush=(d.d_req_attr[r]&1)!=0;
            need(bool(tag&1)==flush&&d.d_req_tag[r]==(mb?((tag<<d.d_select_bits[r])|p):tag)
                 &&bool(d.mailbox_bus_fire[r])==mb&&bool(d.d_ord_fire[r])!=mb
                 &&bool(d.sink_fire[r])==(!mb&&d.d_req_write[r]),
                 "D ingress lost native tag/route or was accepted in both destinations");
            if(!d.d_req_write[r]){
                need(!dp[r]&&!d.cpu_claim[r]&&!d.cpu_ack[r],"new LD overlapped old native read debt");
                unsigned k=VERSION;Quad x=1;
                if(flush){k=DFLUSH;x=0;++j->flush_d;}
                else if(a==ordinary_seed){
                    need(!mb&&j->version==1&&!j->ordinary_loads&&!j->claim_sd,"board LD did not precede owning P53 CLAIM");
                    k=ORDINARY;x=j->seq();++j->ordinary_loads;
                }else if(a==version_addr)need(!j->version&&!j->claim_sd,"ABI LD appeared after owner claim");
                else if(a==seq_addr){
                    need(j->claim_sd==1&&!j->status_read,"mailbox sequence poll out of order");
                    k=j->posted?SEQUENCE:EMPTY;x=j->posted?j->seq():0;
                }else{
                    need(a==status_addr&&j->posted&&j->seq_read==1&&!j->status_read,"firmware status LD outran owned sequence");
                    k=STATUS;x=j->typed();
                }
                dp[r]=DRead{d.d_req_tag[r],tag,x,p,k,cycles+4};++d_req;
            }else{
                const auto x=le(unpack<32>(d.d_req_data[r]),0,8);
                if(a==claim_addr){
                    need(d.cpu_claim[r]&&!d.cpu_ack[r]&&!j->claim_sd&&j->version==1&&j->ordinary_returns==1&&x==j->seq(),
                         "actual program CLAIM did not depend on correct independent board LD and owning startup sequence");
                    ++j->claim_sd;
                }else if(a==architectural_sink){
                    need(!j->firmware_out&&!ordinary_posted[r]&&!d.cpu_claim[r]&&!d.cpu_ack[r]&&j->status_read==1&&x==j->output()
                         &&(j->media_error()?(!j->local_reads&&!j->local_returns&&!j->waiter&&!j->wakes):
                                              (j->local_reads==1&&j->local_returns==1&&j->wakes==1)),
                         "ordinary posted board witness disagrees with own typed branch or architecturally loaded stock LMEM");
                    ordinary_posted[r]=x;++j->firmware_out;
                }else{
                    need(a==ack_addr&&j->firmware_out==1&&!j->ack_sd&&x==j->seq()&&d.cpu_ack[r]&&!d.cpu_claim[r]
                         &&d.result_seq_seen[r]&&d.result_status_seen[r],"actual ACK did not pay exact consumed typed LDs");
                    ++j->ack_sd;
                }
            }
        }
''')
    s = one(s,'''                need(j.media_error()&&j.decoded_bytes==32&&j.commits==6&&j.banks[0]==3&&j.banks[2]==3
                     &&(d.bank_valid&1)&&!(d.bank_ready&1)&&!d.bank_fire&&!j.open_bank,
                     "injected PHY error did not occur while exact true fourth physical slot0 write was held");''','''                need(j.media_error()&&j.decoded_bytes==32&&j.commits==8&&j.banks[0]==4&&j.banks[2]==4&&!d.bank_fire,
                     "real public PHY error preceded the exact physical 32-byte prefix in either owned SRAM");''')
    s = span(s,'        if(j.media_error()&&!j.open_bank&&j.n_banks==6','    void transfer(Job& j) {','    }\n')
    s = one(s,'        d.bank_allow=(active&&active->media_error()&&active->n_banks==6&&!active->open_bank)?4:5;\n','')
    s = one(s,'            need(!d.protocol_fault&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault\n',
               '            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault\n')
    s = one(s,'            if(d.core_launch_fire[r]) {\n','            if(d.core_launch_fire[r]) {\n                need(j&&j->boot_words==20&&j->boot_starts==1,"real stock admission bypassed twenty-word product bootstrap");\n')
    s = one(s,'&& !d.dcr_rsp_valid[r]','' ) if '&& !d.dcr_rsp_valid[r]' in s else one(s,'&&!d.dcr_rsp_valid[r]','')
    s = one(s,'            if(d.owner_drain_eligible[r])\n','''            if(d.dcr_rsp_valid[r]){
                need(m&&flush_live[r]&&flush_read_sent[r]&&m->flush_i==1&&m->flush_d==1
                     &&m->flush_i_return==1&&m->flush_d_return==1&&!ordinary_posted[r]
                     &&!m->dcr_receipts&&d.dcr_rsp_data[r]==0,
                     "real targeted DCR response preceded stock I/D or owned backing retirement");
                ++m->dcr_receipts;
            }
            if(d.owner_drain_eligible[r])
''')
    s = one(s,'                need(m&&d.owner_drain_eligible[r]&&d.owner_drain_allow[r]&&!m->owner_drains,"foreign or duplicate member drain");',
               '''                need(m&&d.owner_drain_eligible[r]&&d.owner_drain_allow[r]&&!m->owner_drains&&m->backing_writes==1
                     &&m->dcr_receipts==1&&d.drain_epoch[r]==j->epoch()&&d.drain_seq[r]==m->seq()
                     &&d.board_attest[r]==31&&bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r),
                     "full tagged board drain was foreign, early, duplicate, or unqualified");''')
    s = one(s,'        need(bool(d.member_lease[0])==bool(d.member_lease[1]),"split private ownership/refill was observed");\n','''        need(bool(d.member_lease[0])==bool(d.member_lease[1]),"split private ownership/refill was observed");
        if(d.boot_write){
            need(j&&j->host==1&&!j->boot_starts&&j->boot_words<20&&d.boot_addr==0x010u+j->boot_words
                 &&!d.boot_start&&!d.kmu_valid[0]&&!d.kmu_valid[1],"native product KMU bootstrap changed ordering or overlapped offer");
            const auto i=j->boot_words;
            for(unsigned r=0;r<2;++r){
                const Word want=(i==0||i==2)?Word(pc):i==4?j->member[r].seq():i==12?0x4000u:
                                (i>=6&&i<=11)||i==13||i>=17?1u:0u;
                need(d.boot_data[r]==want,"product stock KMU configuration was rewritten by later live bind pins");
            }
            ++j->boot_words;
        }
        if(d.boot_start){
            need(j&&j->boot_words==20&&!j->boot_starts&&!d.boot_write&&!d.kmu_busy[0]&&!d.kmu_busy[1],
                 "shared product start did not follow both actual boot records");++j->boot_starts;
        }
''')
    s = span(s,'    void dcr(unsigned a,Word x) {','    void own_success(Job& j,unsigned r) {','''    void dcr(unsigned r,bool wr,Word data) {
        d.dcr_valid[r]=1;d.dcr_write[r]=wr;d.dcr_addr[r]=0;d.dcr_data[r]=data;settle();
        need(d.control_take[r]&&!d.control_take[1-r],"public DCR was refused or crossed into peer island");
        tick();d.dcr_valid[r]=0;settle();
    }
    void prove_dcr_and_backing(Job& j,unsigned r) {
        auto& m=j.member[r];
        until([&]{return m.exit_returns==1&&!ip[r]&&!dp[r]&&!d.core_busy[r]&&!d.lsu_busy[r]
                       &&bit(d.tile_dpath_empty,r)&&bit(d.tile_ipath_idle,r)&&bit(d.tile_dma_idle,r);},
              "genuine old owner never reached separate local stock I/D/DMA idle");
        need(ordinary_posted[r]&&*ordinary_posted[r]==m.output()&&!d.owner_drain_eligible[r]&&!bit(d.tile_transport_drained,r),
             "local quiescence released unretired board posted storage");
        flush_live[r]=true;allow_flush_d[r]=false;
        dcr(r,true,0x10000);flush_read_sent[r]=true;dcr(r,false,0);
        until([&]{return m.flush_i_return==1&&m.flush_d==1&&dp[r]&&dp[r]->kind==DFLUSH;},
              "actual DCR did not send both native I and D flush tokens while ordinary owner cert was held");
        for(unsigned k=0;k<hold;++k){
            need(m.flush_i==1&&m.flush_d==1&&!m.flush_d_return&&!m.dcr_receipts&&!d.dcr_rsp_valid[r]
                 &&!d.owner_drain_eligible[r]&&!bit(d.tile_dpath_empty,r)&&!bit(d.tile_transport_drained,r)
                 &&ordinary_posted[r]&&!d.board_d_reply_valid[r],"unpaid actual D flush/posted write ceased to protect the real DCR receipt");
            ++m.held_flush;tick();
        }
        recovered_output[j.index][r]=*ordinary_posted[r];ordinary_posted[r].reset();
        ++paid_backing_stores;++m.backing_writes;allow_flush_d[r]=true;
        until([&]{return m.dcr_receipts==1;},"actual matching public I and D flush returned no native DCR result");
        flush_live[r]=false;flush_read_sent[r]=false;allow_flush_d[r]=false;
        d.board_attest[r]=30;
        for(unsigned k=0;k<hold;++k){
            tick();++retained_board_post;
            need(!d.owner_drain_eligible[r]&&!bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r),
                 "matched DCR/local quiescence minted an external retirement certificate");
        }
        d.board_attest[r]=31;
        until([&]{return bit(d.tile_transport_drained,r);},"all real board/island transport did not qualify");
        d.drain_seq[r]=m.seq()^0x10000u;settle();
        need(!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r],"tile prepared to credit stale complete startup sequence");
        ++refused_old_certificate;d.drain_seq[r]=m.seq();
        d.drain_epoch[r]=j.epoch()^0x10000u;settle();
        need(!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r],"tile prepared to credit stale complete group epoch");
        ++refused_old_certificate;d.drain_epoch[r]=j.epoch();settle();
        until([&]{return d.owner_drain_eligible[r];},"exact true owner drain did not become ready");
    }
''')
    s = one(s,'''        m.allow_exit=true;
        until([&]{return d.owner_drain_eligible[r];},"real drained local owner never became eligible");
        d.owner_drain_allow[r]=1;
        until([&]{return m.member_done==1;},"real local result/drain could not retire independently");
        d.owner_drain_allow[r]=0;''','''        m.allow_exit=true;
        prove_dcr_and_backing(j,r);
        d.owner_drain_allow[r]=1;
        until([&]{return m.owner_drains==1;},"matching board certificate was not accepted exactly once");
        d.owner_drain_allow[r]=0;settle();
        need(bit(d.tile_sealed,r)&&!d.owner_drain_eligible[r],"actual lane did not seal after its matched board retirement");
        until([&]{return m.member_done==1;},"real local result/drain could not retire independently");''')
    s = one(s,'''            d.d_return_allow[r]=1;d.sink_ready[r]=0;d.txbar_allow[r]=j.media_error();
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
        }
        set_sequences(j);''','''            d.sink_ready[r]=0;d.txbar_allow[r]=j.media_error();d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=j.epoch();d.drain_seq[r]=j.member[r].seq();
        }''')
    s = one(s,'''        d.submit_valid=0;
        until([&]{return j.launches==1;},"two genuinely admitted processors did not CLAIM and apply EXPECT");
        unsigned lead=j.index&1u, peer=1-lead;''','''        d.submit_valid=0;
        for(unsigned r=0;r<2;++r){
            d.board_attest[r]=16;d.submit_seq[r]^=0x01000000u;d.submit_phase[r]^=1;
        }
        d.submit_case=(j.index+1)%3;d.submit_epoch^=0x80000000u;
        const unsigned lead=j.index&1u, peer=1-lead;
        if(!j.media_error())hold_wait_fetch[peer]=true;
        until([&]{return j.launches==1;},"two genuinely admitted stock processors did not CLAIM and apply EXPECT");''')
    s = span(s,'''        if(j.media_error()) {
            until([&]{return flight&&flight->cas''','        until([&]{return d.raw_valid;}', '''        if(j.media_error()) {
            until([&]{return flight&&flight->cas&&flight->error&&flight->due==never&&j.n_banks==8&&j.commits==8
                      &&j.banks[0]==4&&j.banks[2]==4&&j.decoded_bytes==32;},
                  "true public failed tail token or exact established physical 32-byte prefixes did not arise");
            for(unsigned k=0;k<hold;++k){
                need(j.n_banks==8&&j.commits==8&&j.decoded_bytes==32&&!j.engine&&!d.feed_error&&!d.bank_fire,
                     "held true media response created unbacked decoded/bank progress");
                ++j.error_retained_at_bank;tick();
            }
            flight->due=cycles+1;
            until([&]{return d.feed_error&&j.returned==3;},"exact failed physical tail did not raise actual narrow-feed failure");
            finish_member(j,0);finish_member(j,1);
        } else {
            until([&]{return ip[peer]&&ip[peer]->address==wait_pc&&!ip[peer]->flush&&j.member[peer].status_read==1;},
                  "actual peer board I WAIT word did not arrive independently for controlled hold");
            own_success(j,lead);finish_member(j,lead);
            for(unsigned k=0;k<hold;++k){
                need(j.member[lead].member_done==1&&j.member[lead].wakes==1&&!j.member[peer].waiter
                     &&!j.member[peer].member_done&&ip[peer]&&ip[peer]->address==wait_pc&&!d.i_rsp_valid[peer]
                     &&!bit(d.tile_ipath_idle,peer)&&bit(d.tile_sealed,lead)&&!bit(d.tile_sealed,peer)
                     &&!d.raw_valid&&!d.submit_ready&&d.member_lease[0]&&d.member_lease[1],
                     "leader could not run independently while actual peer board I response remained owed");
                ++j.member[lead].peer_held;tick();
            }
            hold_wait_fetch[peer]=false;own_success(j,peer);finish_member(j,peer);
        }
''')
    s = one(s,'''                 &&m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
''','''                 &&m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
                 &&m.ordinary_loads==1&&m.ordinary_returns==1&&m.backing_writes==1&&m.flush_i==1&&m.flush_d==1
                 &&m.flush_i_return==1&&m.flush_d_return==1&&m.dcr_receipts==1&&m.held_flush==hold
                 &&recovered_output[j.index][r]==m.output()&&!ordinary_posted[r]
''')
    s = one(s,'''        active=nullptr; ++audited_jobs;
        for(unsigned c=0;c<3;c+=2)for(unsigned row:rows)probe(c,row,false);''','''        need(j.boot_words==20&&j.boot_starts==1&&j.error_retained_at_bank==(j.media_error()?hold:0),
             "product boot or public failed-tail hold evidence missing");
        active=nullptr;''')
    s = one(s,'''        d.lsu_valid=0;d.lsu_write=0;d.lsu_rsp_ready=0;d.lsu_row=0;d.lsu_tag=0;pack(d.lsu_wdata,Row{});
        for(unsigned r=0;r<2;++r){d.dcr_valid[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;d.submit_seq[r]=0;d.submit_phase[r]=0;
            d.txbar_allow[r]=0;d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;d.sink_ready[r]=0;d.d_return_allow[r]=1;}''','''        for(unsigned r=0;r<2;++r){d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.submit_seq[r]=0;d.submit_phase[r]=0;d.txbar_allow[r]=0;d.program_ack_allow[r]=0;
            d.owner_drain_allow[r]=0;d.drain_epoch[r]=0;d.drain_seq[r]=0;d.sink_ready[r]=0;d.board_attest[r]=31;}
''')
    s = one(s,'''        for(unsigned c=0;c<3;c+=2)for(unsigned row:rows)probe(c,row,true);
        program();for(auto& j:jobs)run_job(j);''','''        offer(0);d.submit_valid=0;settle();
        until([&]{return d.submit_ready;},"both empty native islands never offered first common host acceptance for a legal inactive tuple");
        need(!d.host_bind_fire,"legal inactive tuple must not spend the group bind");
        for(auto& j:jobs)run_job(j);''')
    s = one(s,'''        need(seeds==6&&readbacks==18&&endpoint_audits==std::array<unsigned,3>{9,0,9}
             &&guard_transfers''','''        need(paid_backing_stores==6&&retained_board_post==6*hold&&refused_old_certificate==12
             &&guard_transfers''')
    s = one(s,'''        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_service checks="''',
               '        std::cout<<"PASS '+NEW.removeprefix('tb_')+' checks="')
    s = one(s,'''            <<" bank_commits="<<jobs[0].commits+jobs[1].commits+jobs[2].commits<<" stock_readbacks="<<readbacks''','''            <<" bank_commits="<<jobs[0].commits+jobs[1].commits+jobs[2].commits
            <<" stock_kmu_words="<<2*(jobs[0].boot_words+jobs[1].boot_words+jobs[2].boot_words)
            <<" stock_group_starts="<<jobs[0].boot_starts+jobs[1].boot_starts+jobs[2].boot_starts
            <<" board_ordinary_loads="<<(jobs[0].member[0].ordinary_loads+jobs[0].member[1].ordinary_loads
                +jobs[1].member[0].ordinary_loads+jobs[1].member[1].ordinary_loads+jobs[2].member[0].ordinary_loads+jobs[2].member[1].ordinary_loads)
            <<" board_backing_stores="<<paid_backing_stores
            <<" board_dcr_returns="<<(jobs[0].member[0].dcr_receipts+jobs[0].member[1].dcr_receipts
                +jobs[1].member[0].dcr_receipts+jobs[1].member[1].dcr_receipts+jobs[2].member[0].dcr_receipts+jobs[2].member[1].dcr_receipts)
            <<" board_flush_hold="<<(jobs[0].member[0].held_flush+jobs[0].member[1].held_flush
                +jobs[1].member[0].held_flush+jobs[1].member[1].held_flush+jobs[2].member[0].held_flush+jobs[2].member[1].held_flush)
            <<" withheld_board_certificate="<<retained_board_post<<" refused_old_certificate="<<refused_old_certificate''')
    return one(s,'test_dxa_v2_rv64_guarded_role_pair_service:',NEW.removeprefix('tb_')+':')


def main():
    if len(sys.argv) != 3:
        raise SystemExit(f'usage: {sys.argv[0]} CHECKOUT NEW_DETACHED_OUTPUT')
    root, out = (Path(x).resolve() for x in sys.argv[1:])
    if out == root or root in out.parents:
        raise SystemExit('output must be detached from the checkout')
    results = {NEW + '_top.sv':sv(pinned(root,'_top.sv')), NEW + '.cpp':cpp(pinned(root,'.cpp'))}
    out.mkdir(parents=True,exist_ok=False)
    for name, rendered in results.items():
        data = rendered.encode('ascii')
        (out/name).write_bytes(data)
        print(sha256(data).hexdigest(),name)


if __name__=='__main__':
    main()
