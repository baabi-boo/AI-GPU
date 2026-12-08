#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the detached native guarded-role island test from exact P61 evidence."""
from hashlib import sha256
from pathlib import Path
import re
import sys

OLD = 'tb_dxa_v2_rv64_guarded_txbar_service'
NEW = 'tb_dxa_v2_rv64_guarded_role_island'
PARTS = {'_top.sv': '3ec7e7b7e7f58723a0c200c61a4297963bc64b54e105943196fe01884bedbc86',
         '.cpp': '771477cfd689977f567ae03f56dc2c07e96c3c6b9f0ff64088fad2c1fbce6e3b'}


def pinned_read(root, suffix):
    data = (root / 'hw/dv/hbm_de' / (OLD + suffix)).read_bytes()
    if sha256(data).hexdigest() != PARTS[suffix]:
        raise ValueError('P61 source changed: ' + suffix)
    return data.decode('ascii')


def one(s, old, new):
    if s.count(old) != 1:
        raise ValueError('expected one exact site: ' + repr(old[:120]))
    return s.replace(old, new)


def span(s, left, right, replacement):
    if s.count(left) != 1 or s.count(right) != 1:
        raise ValueError('ambiguous source block: ' + repr((left, right)))
    start = s.index(left)
    end = s.index(right, start + len(left))
    return s[:start] + replacement + s[end:]


def sv(s):
    s = one(s, OLD + '_top', NEW + '_top')
    s = one(s, '// Drive the reusable guarded TXBAR service through real RV64 firmware.\n// The fixture provides independent memory and qualified drain; the service\n// owns grant capture, KMU admission, mailbox, guard, barrier, and retention.\n',
               '// One opt-in production island with a real guarded service and stock firmware.\n// The fixture supplies modeled ordinary backing and separately qualified board\n// attestations; neither the core instantiation nor D routing lives in the bench.\n')
    s = one(s, '    output wire mailbox_receptive\n);', '''    output wire mailbox_receptive,
    input wire [4:0] board_attest,
    input wire [31:0] owner_drain_seq_proof,
    output wire typed_drain_ready,
    output wire island_transport_drained, island_dcache_empty, island_instruction_idle, island_dma_idle,
    output wire aperture_fault, island_fault, global_wctl_offer, legacy_req_ready, guarded_wctl_offer,
    output wire d_ord_fire, d_rsp_is_mailbox, d_route_conflict,
    input wire ordinary_return_valid, ordinary_return_port,
    input wire [DCACHE_TAG_WIDTH-1:0] ordinary_return_tag,
    input wire [63:0] ordinary_return_data,
    input wire [1:0] probe_mode,
    input wire probe_start
);''')
    s = one(s, '    `STATIC_ASSERT(DCACHE_WORD_SIZE == 8 || DCACHE_WORD_SIZE == 16 || DCACHE_WORD_SIZE == 32,\n                   ("unsupported D-cache word size in RV64 mailbox fixture"))',
               '    `STATIC_ASSERT(DCACHE_NUM_REQS == 2 && DCACHE_WORD_SIZE == 16 && DCACHE_TAG_WIDTH == 5,\n                   ("required pinned two-port stock D-cache geometry"))')
    s = one(s, '    VX_kmu_bus_if kmu_core();\n', '''    VX_kmu_bus_if kmu_core();
    VX_kmu_bus_if kmu_to_service();
    VX_kmu_bus_if kmu_island();
    wire negative_mode = probe_mode != 0;
    assign kmu_to_service.valid = !negative_mode && kmu_source.valid;
    assign kmu_to_service.kind = kmu_source.kind;
    assign kmu_to_service.eop = kmu_source.eop;
    assign kmu_to_service.dest = kmu_source.dest;
    assign kmu_to_service.data = kmu_source.data;
    assign kmu_source.ready = negative_mode ? kmu_island.ready : kmu_to_service.ready;
    assign kmu_core.ready = !negative_mode && kmu_island.ready;
    assign kmu_island.valid = negative_mode ? kmu_source.valid : kmu_core.valid;
    assign kmu_island.kind = negative_mode ? kmu_source.kind : kmu_core.kind;
    assign kmu_island.eop = negative_mode ? kmu_source.eop : kmu_core.eop;
    assign kmu_island.dest = negative_mode ? kmu_source.dest : kmu_core.dest;
    assign kmu_island.data = negative_mode ? kmu_source.data : kmu_core.data;
''')
    s = one(s, 'wire fixture_start_open = !reset && !pending_launch_q',
               'wire fixture_start_open = !reset && !negative_mode && !pending_launch_q')
    s = one(s, '    assign core_launch_fire = kmu_core.valid && kmu_core.ready;\n', '')
    s = one(s, '.start(kmu_start_fire), .busy(kmu_busy)',
               '.start(negative_mode ? (probe_mode != 2\'d3 && probe_start && !kmu_busy && !reset) : kmu_start_fire), .busy(kmu_busy)')
    s = one(s, '.kmu_in_if(kmu_source), .kmu_out_if(kmu_core)', '.kmu_in_if(kmu_to_service), .kmu_out_if(kmu_core)')
    s = span(s, '    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH))\n',
                '    VX_mem_bus_if #(\n        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),\n        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)\n    ) dma_if();', '''    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)) ordinary_if[DCACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) island_mailbox();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) mailbox_if();
    assign mailbox_if.req_valid = island_mailbox.req_valid;
    assign mailbox_if.req_data = island_mailbox.req_data;
    assign island_mailbox.req_ready = mailbox_if.req_ready;
    // Only a symmetric test-side delay on an actual P53 response bus.
    assign island_mailbox.rsp_valid = mailbox_if.rsp_valid && d_return_allow;
    assign island_mailbox.rsp_data = mailbox_if.rsp_data;
    assign mailbox_if.rsp_ready = island_mailbox.rsp_ready && d_return_allow;
    assign mailbox_receptive = mailbox_if.req_ready && d_return_allow;

    wire [DCACHE_NUM_REQS-1:0] ordinary_offer, ordinary_take, ordinary_return_ready;
    wire [DCACHE_NUM_REQS-1:0] ordinary_write;
    wire [DCACHE_NUM_REQS-1:0][63:0] ordinary_addr, ordinary_tag;
    wire [DCACHE_NUM_REQS-1:0][31:0] ordinary_strobe, ordinary_attr;
    wire [DCACHE_NUM_REQS-1:0][255:0] ordinary_data;
    assign d_ports = 8'(DCACHE_NUM_REQS);
    assign d_word_bytes = 8'(DCACHE_WORD_SIZE);
    assign d_select_bits = 8'(D_SEL_BITS);
    for (genvar p=0; p<DCACHE_NUM_REQS; ++p) begin : g_d_taps
        // Observations only; the production island alone owns the route.
        assign d_core_req_valid[p] = u_island.core_dcache_if[p].req_valid;
        assign d_core_req_fire[p] = d_core_req_valid[p] && u_island.core_dcache_if[p].req_ready;
        assign d_core_req_tag[p] = 64'(u_island.core_dcache_if[p].req_data.tag);
        assign d_core_rsp_fire[p] = u_island.core_dcache_if[p].rsp_valid && u_island.core_dcache_if[p].rsp_ready;
        assign d_core_rsp_tag[p] = 64'(u_island.core_dcache_if[p].rsp_data.tag);
        assign ordinary_if[p].req_ready = ordinary_if[p].req_data.rw ? sink_ready : !ordinary_return_valid;
        assign ordinary_if[p].rsp_valid = ordinary_return_valid && ordinary_return_port == 1'(p);
        assign ordinary_if[p].rsp_data.tag = ordinary_return_tag;
        assign ordinary_if[p].rsp_data.data = (DCACHE_WORD_SIZE*8)'(ordinary_return_data);
        assign ordinary_offer[p] = ordinary_if[p].req_valid;
        assign ordinary_take[p] = ordinary_offer[p] && ordinary_if[p].req_ready;
        assign ordinary_return_ready[p] = ordinary_if[p].rsp_ready;
        assign ordinary_write[p] = ordinary_if[p].req_data.rw;
        assign ordinary_addr[p] = 64'(ordinary_if[p].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
        assign ordinary_tag[p] = 64'(ordinary_if[p].req_data.tag);
        assign ordinary_strobe[p] = 32'(ordinary_if[p].req_data.byteen);
        assign ordinary_attr[p] = 32'(ordinary_if[p].req_data.attr);
        assign ordinary_data[p] = 256'(ordinary_if[p].req_data.data);
    end

    // The scalar scoreboard is for this serial one-thread program. Detect
    // simultaneous destinations explicitly; never merge or steer them here.
    wire ordinary_port = ordinary_offer[1];
    assign d_route_conflict = (&ordinary_offer) || (island_mailbox.req_valid && (|ordinary_offer))
                           || (mailbox_if.rsp_valid && ordinary_return_valid);
    assign d_is_mailbox = island_mailbox.req_valid;
    assign d_req_valid = d_is_mailbox || (|ordinary_offer);
    assign d_req_ready = d_is_mailbox ? island_mailbox.req_ready : (|ordinary_take);
    assign d_req_write = d_is_mailbox ? island_mailbox.req_data.rw : ordinary_write[ordinary_port];
    assign d_req_addr = d_is_mailbox ? (64'(island_mailbox.req_data.addr) << $clog2(DCACHE_WORD_SIZE)) : ordinary_addr[ordinary_port];
    assign d_req_tag = d_is_mailbox ? 64'(island_mailbox.req_data.tag) : ordinary_tag[ordinary_port];
    assign d_req_strb = d_is_mailbox ? 32'(island_mailbox.req_data.byteen) : ordinary_strobe[ordinary_port];
    assign d_req_attr = d_is_mailbox ? 32'(island_mailbox.req_data.attr) : ordinary_attr[ordinary_port];
    assign d_req_data = d_is_mailbox ? 256'(island_mailbox.req_data.data) : ordinary_data[ordinary_port];
    assign d_req_fire = d_req_valid && d_req_ready;
    assign d_ord_fire = |ordinary_take;
    assign sink_fire = |(ordinary_take & ordinary_write);

    assign d_rsp_is_mailbox = mailbox_if.rsp_valid;
    assign d_rsp_valid = d_rsp_is_mailbox || ordinary_return_valid;
    assign d_rsp_ready = d_rsp_is_mailbox ? mailbox_if.rsp_ready : ordinary_return_ready[ordinary_return_port];
    assign d_rsp_data = d_rsp_is_mailbox ? 256'(mailbox_if.rsp_data.data) : 256'(ordinary_return_data);
    assign d_rsp_tag = d_rsp_is_mailbox ? 64'(mailbox_if.rsp_data.tag) : 64'(ordinary_return_tag);
    assign d_rsp_fire = d_rsp_valid && d_rsp_ready;
    logic d_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            d_debt_q <= 1'b0;
        else if (d_rsp_fire || (d_req_fire && !d_req_write))
            d_debt_q <= !d_rsp_fire;
    end
    assign d_debt = d_debt_q;

''')
    s = one(s, "assign dma_if.req_data.attr = probe_offer ? '0 : service_dma_if[0].req_data.attr;",
               "assign dma_if.req_data.attr = probe_offer ? ((probe_mode == 2'd3) ? {1'b1, RESERVED_SLOT} : '0) : service_dma_if[0].req_data.attr;")
    s = span(s, '    VX_gbar_bus_if gbar_if();\n', '    // Passive taps from the actual DMA arbitration and LMEM/SRAM ports.\n', '''    wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] core_lsu_busy;
    assign lsu_busy = |core_lsu_busy;
    assign guarded_wctl_offer = core_to_service[0].req_valid;
    VX_dxa_v2_guarded_role_island #(.INSTANCE_ID("p65-stock-island"),
        .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MAILBOX_BASE))) u_island (
        .clk(clk), .reset(reset), .kmu_bus_if(kmu_island), .dcr_bus_if(dcr_if), .icache_bus_if(i_bus),
        .ordinary_bus_if(ordinary_if), .mailbox_bus_if(island_mailbox), .dxa_lmem_bus_if(dma_if),
        .guarded_wctl_if(core_to_service[0]), .guarded_shared_if(service_to_core[0]), .guarded_txbar_if(service_to_core_txbar),
        .ordinary_path_empty(board_attest[4]), .ordinary_owner_drained(board_attest[0]),
        .instruction_owner_drained(board_attest[1]), .dma_owner_drained(board_attest[2]), .control_owner_drained(board_attest[3]),
        .kmu_admit_fire(core_launch_fire), .core_busy, .lsu_busy(core_lsu_busy), .dcache_path_empty(island_dcache_empty),
        .instruction_path_idle(island_instruction_idle), .dma_path_idle(island_dma_idle), .transport_drained(island_transport_drained),
        .legacy_dxa_req_valid(dxa_req_valid), .legacy_dxa_req_ready(legacy_req_ready),
        .legacy_txbar_valid, .legacy_txbar_ready, .legacy_txbar_addr, .legacy_txbar_done,
        .global_wctl_offer, .global_fabric_req_valid(gbar_req_valid), .aperture_protocol_fault(aperture_fault),
        .island_protocol_fault(island_fault)
    );

''')
    s, taps = re.subn(r'(?<![A-Za-z0-9_])u_core[.]', 'u_island.u_core.', s)
    if taps != 33:
        raise ValueError(f'stock hierarchy taps changed: {taps}')
    s = span(s, '    wire drain_safe =', '    wire owner_drain_valid =', '''    assign owner_drain_eligible = !negative_mode && lease_admitted && saw_core_busy_q && scheduler_active == 0
                               && !kmu_busy && island_transport_drained && !probe_read_pending_q
                               && lease_program_acked && !owner_drain_certified;
''')
    s = one(s, '    wire owner_drain_ready;\n', '    wire owner_drain_ready;\n    assign typed_drain_ready = owner_drain_ready;\n')
    return one(s, '.owner_drain_seq(lease_seq)', '.owner_drain_seq(owner_drain_seq_proof)')


def cpp(s):
    s = one(s, 'V' + OLD + '_top.h', 'V' + NEW + '_top.h')
    s = one(s, 'V' + OLD + '_top d;', 'V' + NEW + '_top d;')
    s = one(s, '// Verify the reusable guarded TXBAR service through actual RV64 firmware.\n// The independent canonical metadata, media, tagged I/D, barrier and SRAM\n// oracles preserve the preceding private-core fixture\'s real leaf evidence.\n// Only the candidate service owns claim, publication, drain and retention.\n',
               '// Native private-role island: the opt-in product owns stock execution and D routing.\n// Exact P61 descriptor/media/local-barrier checks are retained; ordinary memory is\n// independently modeled, and forbidden stock routes use coordinated probe resets.\n')
    s = one(s, 'constexpr Quad sink_addr=0x9100, stock_lmem_base',
               'constexpr Quad ordinary_seed=0x9110, sink_addr=0x9100, stock_lmem_base')
    s = one(s, '''    0xcd002473u,                  //  5: csrr s0, vx_thread_id
    bne(8,0,4*(29-6)),           //  6: bnez s0, trap (one active lane)
''', '''    0x11033403u,                  //  5: ld   s0, 0x110(t1) at real ordinary I/O address
    bne(8,5,4*(29-6)),           //  6: bne  s0, t0, trap (ordinary return gates CLAIM)
''')
    s = one(s, 'enum Kind { Version, EmptySeq, PostedSeq, PostedStatus };',
               'enum Kind { Version, EmptySeq, PostedSeq, PostedStatus, OrdinarySeed };')
    s = one(s, '    std::optional<DRead> d_pending;\n', '''    std::optional<DRead> d_pending;
    std::optional<Quad> issued_ordinary_store;
    std::array<Quad,2> backing_output{};
    std::array<unsigned,2> ordinary_loads{}, ordinary_returns{};
    unsigned ordinary_due=0, board_hold_clocks=0, wrong_tag_refusals=0, physically_retired_outputs=0;
    unsigned probe_admissions=0, probe_fetches=0, probe_returns=0, probe_banks=0;
    unsigned refused_global=0, refused_legacy_req=0, refused_legacy_txbar=0;
''')
    s = one(s, '    void data_bus(Job* j) {\n', '''    void drive_ordinary_return() {
        d.ordinary_return_valid=0;
        d.ordinary_return_port=0; d.ordinary_return_tag=0; d.ordinary_return_data=0;
        if(!d_pending||d_pending->kind!=OrdinarySeed||cycles<ordinary_due)return;
        d.ordinary_return_valid=1;
        d.ordinary_return_port=d_pending->lane;
        d.ordinary_return_tag=d_pending->source_tag;
        d.ordinary_return_data=d_pending->value;
    }
    void data_bus(Job* j) {
        need(!d.d_route_conflict,"serial native firmware unexpectedly presented overlapping physical D destinations");
''')
    s = one(s, '''                &&((d.d_req_addr==sink_addr&&d.d_req_write&&!d.d_is_mailbox)
                  || (d.d_is_mailbox''', '''                &&((d.d_req_addr==sink_addr&&d.d_req_write&&!d.d_is_mailbox)
                  || (d.d_req_addr==ordinary_seed&&!d.d_req_write&&!d.d_is_mailbox)
                  || (d.d_is_mailbox''')
    s = one(s, 'true stock D offer outside the private uncached LD/SD cells and explicit passive sink',
               'true stock D offer escaped the distinct physical ordinary and typed-private routes')
    s = one(s, '                &&unpack(d.d_rsp_data)==Row{d_pending->value,0,0,0},\n',
               '                &&unpack(d.d_rsp_data)==Row{d_pending->value,0,0,0}\n                &&bool(d.d_rsp_is_mailbox)==(d_pending->kind!=OrdinarySeed),\n')
    s = one(s, '            if (!d.d_return_allow) {\n', '            if (!d.d_return_allow && d.d_rsp_is_mailbox) {\n')
    s = one(s, '            if (x.kind==Version) ++j->version;\n',
               '            if (x.kind==OrdinarySeed) ++ordinary_returns[unsigned(owner)];\n            else if (x.kind==Version) ++j->version;\n')
    s = one(s, '            need(!d.mailbox_bus_fire&&!d.sink_fire&&!d.cpu_claim&&!d.cpu_ack,\n',
               '            need(!d.mailbox_bus_fire&&!d.d_ord_fire&&!d.sink_fire&&!d.cpu_claim&&!d.cpu_ack,\n')
    s = one(s, '''        need(d.d_req_tag==((tag<<d.d_select_bits)|lane)&&(tag&1)==0,
            "actual D request lost its original tag, route or normal non-flush identity");
        need(bool(d.mailbox_bus_fire)==bool(d.d_is_mailbox)&&bool(d.sink_fire)!=bool(d.d_is_mailbox),
            "accepted actual D request not exclusively routed to mailbox or passive sink");''', '''        const Quad routed_tag=d.d_is_mailbox?((tag<<d.d_select_bits)|lane):tag;
        need(d.d_req_tag==routed_tag&&(tag&1)==0,
            "production aperture did not preserve the exact ordinary tag or private physical suffix");
        need(bool(d.mailbox_bus_fire)==bool(d.d_is_mailbox)&&bool(d.d_ord_fire)!=bool(d.d_is_mailbox)
             &&bool(d.sink_fire)==bool(d.d_ord_fire&&d.d_req_write),
            "accepted stock D request did not exclusively reach its native ordinary or P53 endpoint");''')
    s = one(s, '''        if (!d.d_req_write) {
            need(d.d_is_mailbox&&!d_pending&&!d.cpu_claim&&!d.cpu_ack,
                "non-mailbox read, additional D read debt or false CPU action");''', '''        if (!d.d_req_write) {
            need(!d_pending&&!d.cpu_claim&&!d.cpu_ack,"additional D read debt or false posted action");
            if(!d.d_is_mailbox) {
                const auto who=unsigned(owner);
                need(a==ordinary_seed&&j->version==1&&!j->claim_write&&!ordinary_loads[who],
                     "ordinary firmware LD did not precede CLAIM on the separate physical port");
                ++ordinary_loads[who];
                ordinary_due=cycles+4;
                d_pending=DRead{who,lane,tag,tag,j->seq,OrdinarySeed};++d_reads;
                return;
            }''')
    s = one(s, '            need(j->version==1&&!j->claim_write&&value==j->seq&&d.cpu_claim&&!d.cpu_ack,\n',
               '            need(j->version==1&&ordinary_returns[unsigned(owner)]==1&&!j->claim_write&&value==j->seq&&d.cpu_claim&&!d.cpu_ack,\n')
    s = one(s, '            ++j->output; ++external_stores;\n', '''            need(!issued_ordinary_store,"new ordinary posted output overlapped old physical backing debt");
            issued_ordinary_store=value;
            ++j->output; ++external_stores;
''')
    s = one(s, '        drive_i(); drive_phy();\n', '        drive_i(); drive_phy(); drive_ordinary_return();\n')
    s = one(s, '            need(!d.dcr_rsp_valid&&!d.dxa_req_valid&&!d.gbar_req_valid,\n',
               '            need(!d.dcr_rsp_valid&&!d.dxa_req_valid&&!d.gbar_req_valid&&!d.global_wctl_offer&&!d.legacy_req_ready\n                 &&!d.aperture_fault&&!d.island_fault,\n')
    s = one(s, '    void run_job(unsigned id) {\n', '    void run_job(unsigned id) {\n        d.board_attest=16; d.owner_drain_seq_proof=0;\n')
    s = one(s, '''        j.allow_exit=true;
        until([&] {return d.owner_drain_eligible;},"real program exit and debited CPU/LSU/I/D never reached true idle");''', '''        j.allow_exit=true;
        until([&] {return j.exit_returns==1&&!d.core_busy&&!d.lsu_busy&&!i_pending&&!d_pending
                       &&d.island_dcache_empty&&d.island_instruction_idle&&d.island_dma_idle;},
              "actual island never reached separate local I/D/DMA quiescence");
        need(issued_ordinary_store&&*issued_ordinary_store==j.expected_output&&!d.owner_drain_eligible,
             "genuine accepted ordinary output was not awaiting independent backing retirement");
        d.board_attest=30; // other sources qualify; the queued posted write still does not
        for(unsigned n=0;n<hold;++n){
            tick();++board_hold_clocks;
            need(d.island_dcache_empty&&d.island_instruction_idle&&d.island_dma_idle&&!d.island_transport_drained
                 &&!d.owner_drain_eligible&&!d.owner_drain_fire&&!d.release_fire&&!d.rsp_valid&&d.lease_active,
                 "locally quiet firmware inferred downstream posted retirement");
        }
        backing_output[id]=*issued_ordinary_store;issued_ordinary_store.reset();++physically_retired_outputs;
        for(unsigned bit=1;bit<=4;++bit){
            d.board_attest=31u^(1u<<bit);
            for(unsigned n=0;n<hold;++n){
                tick();++board_hold_clocks;
                need(!d.island_transport_drained&&!d.owner_drain_eligible&&!d.owner_drain_fire&&!d.release_fire,
                     "one missing native board qualification failed to interlock typed owner drain");
                need(bool(d.island_dcache_empty)==(bit!=4),"ordinary link empty incorrectly aliases other owner retirement attestations");
            }
        }
        d.board_attest=31;d.owner_drain_seq_proof=j.seq^0x10000u;
        until([&] {return d.owner_drain_eligible;},"fully qualified real island never opened typed owner drain");
        need(d.island_transport_drained&&!d.typed_drain_ready&&!d.owner_drain_fire,
             "P61 matching-tag drain accepted a stale full sequence or bypassed island proof");
        ++wrong_tag_refusals;
        d.owner_drain_seq_proof=j.seq;tick();
        need(d.typed_drain_ready&&d.owner_drain_eligible&&!d.owner_drain_fire,
             "true complete sequence did not make the real product drain receivable");''')
    s = one(s, '        d.d_return_allow=1; d.sink_ready=0; d.dma_valid=0; d.dma_write=0; d.dma_rsp_ready=0;\n', '''        d.d_return_allow=1; d.sink_ready=0; d.dma_valid=0; d.dma_write=0; d.dma_rsp_ready=0;
        d.probe_mode=0;d.probe_start=0;d.board_attest=16;d.owner_drain_seq_proof=0;
        d.ordinary_return_valid=0;d.ordinary_return_port=0;d.ordinary_return_tag=0;d.ordinary_return_data=0;
''')
    s = one(s, '''        until([&] {return bool(d.dma_rsp_valid);},"true stock DMA verification readback never appeared");
        for (unsigned n=0;n<hold;++n) tick();''', '''        until([&] {return bool(d.dma_rsp_valid);},"true stock DMA verification readback never appeared");
        for (unsigned n=0;n<hold;++n){
            need(!d.island_dma_idle&&!d.island_transport_drained,"real held stock DMA return was falsely drained");tick();
        }''')
    s = one(s, '            &&d_reads==6+jobs[0].empty_polls+jobs[1].empty_polls&&d_writes==6\n', '''            &&d_reads==8+jobs[0].empty_polls+jobs[1].empty_polls&&d_writes==6
            &&ordinary_loads==std::array<unsigned,2>{1,1}&&ordinary_returns==ordinary_loads
            &&backing_output==std::array<Quad,2>{good,error_word}&&!issued_ordinary_store
            &&board_hold_clocks==10*hold&&wrong_tag_refusals==2&&physically_retired_outputs==2
''')
    s = one(s, 'public:\n    void run() {\n', '''    // These are separate executions after coordinated reset, never overrides
    // of an active managed owner. KMU and both forbidden producers are real.
    void probe_tick(unsigned mode,std::optional<IRead>& owed){
        d.clk=0;d.i_req_ready=!owed;d.i_rsp_valid=0;d.i_rsp_tag=0;d.i_rsp_data=0;
        if(owed&&cycles>=owed->due){d.i_rsp_valid=1;d.i_rsp_tag=owed->tag;d.i_rsp_data=owed->data;}
        d.eval();
        const bool dma_take=!d.reset&&d.dma_valid&&d.dma_ready;
        if(!d.reset){
            need(!d.launch_start_fire&&!d.bind_fire&&!d.lease_active&&!d.owner_drain_fire&&!d.rsp_valid
                 &&!d.guard_req_valid&&!d.native_req_valid&&!d.d_req_valid&&!d.d_rsp_valid
                 &&!d.mailbox_bus_fire&&!d.d_ord_fire,
                 "unsupported stock probe leaked into production managed owner or ordinary/P53 traffic");
            need(!d.legacy_req_ready&&!d.legacy_txbar_ready&&!d.gbar_req_valid&&!d.guarded_wctl_offer
                 &&!d.stock_bar_fire&&!d.txbar_offer&&!d.stock_unlock&&!d.aperture_fault,
                 "forbidden stock source reached a service, global fabric, local barrier or wake");
            if(d.core_launch_fire){
                need(mode!=3&&d.kmu_valid&&d.kmu_eop&&d.kmu_single&&d.kmu_pc==pc&&d.kmu_entry==pc,
                     "forbidden firmware not admitted through the actual stock DCR/KMU record");
                ++probe_admissions;
            }
            if(d.i_req_fire){
                need(mode!=3&&!owed&&!d.i_req_write&&d.i_req_strb==15&&d.i_req_attr==0&&(d.i_req_tag&1)==0
                     &&d.i_req_addr>=pc&&d.i_req_addr<pc+32&&((d.i_req_addr-pc)&3)==0,
                     "unsupported stock probe issued unexpected instruction traffic");
                constexpr std::array<Word,4> global_words{0x800006b7u,0x30068693u,0x00100413u,bar(16,13,8)};
                constexpr Word legacy_issue=0x0600000bu; // stock custom0, funct7=3, x0 sources
                const auto idx=unsigned((d.i_req_addr-pc)/4);
                const Word word=mode==1?(idx<global_words.size()?global_words[idx]:0x0000006fu)
                                       :(idx==0?legacy_issue:0x0000006fu);
                owed=IRead{0,cycles+2,d.i_req_addr,d.i_req_tag,word};++probe_fetches;
            }
            if(d.i_rsp_fire){
                need(owed&&d.i_rsp_tag==owed->tag&&d.i_rsp_data==owed->data,"forbidden program lost actual matched I return");
                owed.reset();++probe_returns;
            }
            if(d.bank_fire){
                need(mode==3&&d.bank_write&&d.bank_row==5&&d.bank_wmask==1&&d.bank_strb==1
                     &&(unpack(d.bank_data)[0]&0xff)==0x5d,
                     "legacy TXBAR source did not come from the real masked stock LMEM write");
                ++probe_banks;
            }
        }
        d.clk=1;d.eval();++cycles;
        if(dma_take)d.dma_valid=0;
    }

    void probe_unsupported(unsigned mode){
        std::optional<IRead> owed;
        d.reset=1;d.probe_mode=mode;d.probe_start=0;d.dcr_valid=0;d.launch_valid=0;
        d.kmu_start_allow=0;d.owner_drain_allow=0;d.program_ack_allow=0;d.txbar_allow=0;d.rsp_ready=0;
        d.board_attest=31;d.ordinary_return_valid=0;d.d_return_allow=1;d.sink_ready=0;
        d.dma_valid=0;d.dma_rsp_ready=0;d.phy_cmd_ready=0;d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned n=0;n<4;++n)probe_tick(mode,owed);
        d.reset=0;
        for(unsigned n=0;n<4;++n)probe_tick(mode,owed);
        need(d.island_transport_drained&&!d.island_fault&&!d.global_wctl_offer&&!d.dxa_req_valid&&!d.legacy_txbar_valid,
             "coordinated isolated probe reset did not actually clear parked stock sources");
        if(mode!=3){
            auto poke=[&](unsigned a,Word v){d.dcr_addr=a;d.dcr_data=v;d.dcr_valid=1;probe_tick(mode,owed);d.dcr_valid=0;};
            poke(0x010,Word(pc));poke(0x011,0);poke(0x012,Word(pc));poke(0x013,0);poke(0x014,0x6121);poke(0x015,0);
            for(unsigned a=0x016;a<=0x01b;++a)poke(a,1);
            poke(0x01c,0x4000);poke(0x01d,1);poke(0x01e,4);poke(0x01f,0);poke(0x020,0);
            for(unsigned a=0x021;a<=0x023;++a)poke(a,1);
            probe_tick(mode,owed);probe_tick(mode,owed);
            d.probe_start=1;probe_tick(mode,owed);d.probe_start=0;
        }else{
            d.dma_write=1;d.dma_row=5;d.dma_tag=1;d.dma_strb=1;pack(d.dma_data,Row{0x5d,0,0,0});d.dma_valid=1;
        }
        const auto offered=[&]{return mode==1?bool(d.global_wctl_offer):mode==2?bool(d.dxa_req_valid):bool(d.legacy_txbar_valid);};
        for(unsigned n=0;n<180&&!offered();++n)probe_tick(mode,owed);
        need(offered(),"genuine forbidden stock offer never became externally visible");
        for(unsigned n=0;n<hold;++n){
            probe_tick(mode,owed);
            need(offered()&&d.island_fault&&!d.island_transport_drained,"forbidden offer was consumed, hidden or credited as drained");
            need(bool(d.global_wctl_offer)==(mode==1)&&bool(d.dxa_req_valid)==(mode==2)&&bool(d.legacy_txbar_valid)==(mode==3),
                 "independent forbidden probe activated an unrelated source");
            if(mode==3)need(d.legacy_txbar_done&&d.legacy_txbar_addr==slot&&probe_banks==1,
                           "real parked legacy completion changed its exact stock address or bank cause");
        }
        if(mode==1)++refused_global;
        else if(mode==2)++refused_legacy_req;
        else ++refused_legacy_txbar;
    }

public:
    void run() {
''')
    s = one(s, '''        d.final();
        std::cout<<"PASS dxa_v2_rv64_guarded_txbar_service checks="''', '''        probe_unsupported(1);probe_unsupported(2);probe_unsupported(3);
        need(probe_admissions==2&&probe_fetches>=5&&probe_returns>=5&&probe_banks==1
             &&refused_global==1&&refused_legacy_req==1&&refused_legacy_txbar==1,
             "native stock unsupported evidence absent or mixed into managed ownership");
        d.final();
        std::cout<<"PASS ''' + NEW.removeprefix('tb_') + ''' checks="''')
    s = one(s, '''            <<" quiet="<<post_release_quiet<<'\\n';''', '''            <<" quiet="<<post_release_quiet<<" island_board_hold="<<board_hold_clocks
            <<" ordinary_firmware_loads="<<ordinary_loads[0]+ordinary_loads[1]
            <<" ordinary_firmware_returns="<<ordinary_returns[0]+ordinary_returns[1]
            <<" ordinary_backing_writes="<<physically_retired_outputs<<" stale_drain_ready_refused="<<wrong_tag_refusals
            <<" probe_admissions="<<probe_admissions<<" probe_fetches="<<probe_fetches<<" probe_returns="<<probe_returns
            <<" unsupported_global="<<refused_global<<" unsupported_legacy_req="<<refused_legacy_req
            <<" unsupported_legacy_txbar="<<refused_legacy_txbar<<" legacy_bank_writes="<<probe_banks<<'\\n';''')
    return one(s, 'test_dxa_v2_rv64_guarded_txbar_service:', NEW.removeprefix('tb_') + ':')


def main():
    if len(sys.argv) != 3:
        raise SystemExit(f'usage: {sys.argv[0]} CHECKOUT NEW_DETACHED_OUTPUT')
    root, out = (Path(x).resolve() for x in sys.argv[1:])
    if out == root or root in out.parents:
        raise SystemExit('output must be detached from the checkout')
    results = {NEW + '_top.sv': sv(pinned_read(root, '_top.sv')), NEW + '.cpp': cpp(pinned_read(root, '.cpp'))}
    out.mkdir(parents=True, exist_ok=False)
    for name, rendered in results.items():
        data = rendered.encode('ascii')
        (out / name).write_bytes(data)
        print(sha256(data).hexdigest(), name)


if __name__ == '__main__':
    main()
