#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P68 DV from the exact qualified P66 real paired firmware fixture."""

import argparse
import hashlib
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_hbm_tile"
SV = "tb_" + OLD + "_top.sv"
CPP = "tb_" + OLD + ".cpp"
SV_SHA = "2ac88bbd805b01aaa70ad4016809df214b52ba6ffdd1c75b7c73af8366de08df"
CPP_SHA = "a118fe2989a4ea64c7cf3c8969c0b615d162fc44a70f5bf0e6243052845a720d"


def pinned(path, digest):
    data = path.read_bytes()
    observed = hashlib.sha256(data).hexdigest()
    if observed != digest:
        raise ValueError(f"unqualified P66 fixture {path}: {observed} != {digest}")
    return data.decode("utf-8")


def exact(text, old, new, count=1):
    observed = text.count(old)
    if observed != count:
        raise ValueError(f"anchor {old[:96]!r}: found {observed}, expected {count}")
    return text.replace(old, new)


def span(text, initial, after, body):
    if text.count(initial) != 1 or text.count(after) != 1:
        raise ValueError(f"ambiguous span {initial[:76]!r} to {after[:76]!r}")
    start, end = text.index(initial), text.index(after)
    if end <= start:
        raise ValueError(f"reversed span {initial[:76]!r} to {after[:76]!r}")
    return text[:start] + body + text[end:]


def systemverilog(s):
    s = exact(s, "// Actual opt-in tile; board ports supply memory and attestations, and internal wires below are passive traces.",
              "// Real P68 production tile: drive only board I/DCR, trusted non-D attestations and modeled PHY.\n"
              "// Ordinary D, HBM, DXA, local scheduler and bank taps are strictly passive.")
    s = exact(s, "module tb_" + OLD + "_top", "module tb_" + NEW + "_top")
    # All exact existing stock observations are still in the unchanged P66 instance.
    tap = "u_tile_hbm.u_tile."
    s = s.replace("u_tile.", tap)
    s = exact(s, "    input wire  sink_ready[2],\n", "")
    s = exact(s, "    input wire [4:0] board_attest[2],", "    input wire [2:0] board_attest[2],")
    s = span(s, "    input wire board_d_reply_valid[2]", "    output wire d_ord_fire[2]", """\
    input wire board_media_ready,
    input wire [1:0] overlap_request,
    output wire bind_ranges_ok, memory_quarantined,
    output wire [1:0] ordinary_owner_drained, ordinary_ingress_empty,
    output wire [1:0] ordinary_corrected_pulse, ordinary_write_commit_pulse,
    output wire [1:0] ordinary_quarantined, ordinary_protocol_fault,
    output wire [1:0] ordinary_fault_valid,
    input wire [1:0] ordinary_fault_ready,
    output wire [3:0] ordinary_fault_status[2],
    output wire ordinary_fault_port[2],
    output wire [DCACHE_TAG_WIDTH-1:0] ordinary_fault_tag[2],
    output wire [63:0] ordinary_fault_addr[2],
    output wire [1:0] ordinary_fault_op[2],
""")
    start = s.index("    output wire [2:0]  guard_req_valid,")
    stop = s.index("    output wire  native_req_valid,", start)
    guard_ports = s[start:stop].replace("[2:0]  guard_", "[4:0]  guard_").replace("[3]", "[5]")
    s = s[:start] + guard_ports + s[stop:]
    s = exact(s, "native P66 fixture requires pinned stock I/D/LMEM dimensions",
              "native P68 fixture requires pinned stock I/D/LMEM dimensions")
    s = exact(s, """    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE),.TAG_WIDTH(DCACHE_TAG_WIDTH)) ord_bus[2*DCACHE_NUM_REQS]();
    wire [1:0] ordinary_empty_p, ordinary_retired_p, instruction_retired_p, dma_retired_p, control_retired_p;
""", """    wire [1:0] instruction_retired_p, dma_retired_p, control_retired_p;
    wire [1:0][3:0] fault_status_p;
    wire [1:0][$clog2(DCACHE_NUM_REQS)-1:0] fault_port_p;
    wire [1:0][DCACHE_TAG_WIDTH-1:0] fault_tag_p;
    wire [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] fault_addr_p;
    wire [1:0][1:0] fault_op_p;
""")
    s = exact(s, """    wire [31:0] source_base = 32'h534 + 32'(submit_case)*32'h80;
    wire [31:0] payload_base = 32'h500 + 32'(submit_case)*32'h80;
""", """    wire [31:0] payload_base = overlap_request[0] ? 32'h30000 : 32'h500 + 32'(submit_case)*32'h80;
    wire [31:0] source_base = payload_base + 32'h34;
    wire [31:0] desc_base = overlap_request[1] ? 32'h31000 : 32'h180;
""")
    s = exact(s, """        assign ordinary_empty_p[ROLE] = board_attest[ROLE][4];
        assign ordinary_retired_p[ROLE] = board_attest[ROLE][0];
        assign instruction_retired_p[ROLE] = board_attest[ROLE][1];
        assign dma_retired_p[ROLE] = board_attest[ROLE][2];
        assign control_retired_p[ROLE] = board_attest[ROLE][3];
""", """        assign instruction_retired_p[ROLE] = board_attest[ROLE][0];
        assign dma_retired_p[ROLE] = board_attest[ROLE][1];
        assign control_retired_p[ROLE] = board_attest[ROLE][2];
        assign ordinary_fault_status[ROLE] = fault_status_p[ROLE];
        assign ordinary_fault_port[ROLE] = 1'(fault_port_p[ROLE]);
        assign ordinary_fault_tag[ROLE] = fault_tag_p[ROLE];
        assign ordinary_fault_addr[ROLE] = 64'(fault_addr_p[ROLE]);
        assign ordinary_fault_op[ROLE] = fault_op_p[ROLE];
""")
    s = exact(s, "        wire [DCACHE_NUM_REQS-1:0] ordinary_offer, ordinary_take, ordinary_reply_ready, ordinary_write;",
              "        wire [DCACHE_NUM_REQS-1:0] ordinary_offer, ordinary_take, ordinary_reply_offer, ordinary_reply_ready, ordinary_write;")
    s = exact(s, "        wire [DCACHE_NUM_REQS-1:0][63:0] ordinary_addr, ordinary_tag;",
              "        wire [DCACHE_NUM_REQS-1:0][63:0] ordinary_addr, ordinary_tag, ordinary_reply_tag;")
    s = exact(s, "        wire [DCACHE_NUM_REQS-1:0][255:0] ordinary_data;",
              "        wire [DCACHE_NUM_REQS-1:0][255:0] ordinary_data, ordinary_reply_data;")
    s = span(s, "            assign ord_bus[P].req_ready", "            assign ordinary_offer[p]", "")
    s = s.replace("ord_bus[P].", "u_tile_hbm.ordinary_if[P].")
    s = exact(s, """            assign ordinary_reply_ready[p] = u_tile_hbm.ordinary_if[P].rsp_ready;
""", """            assign ordinary_reply_offer[p] = u_tile_hbm.ordinary_if[P].rsp_valid;
            assign ordinary_reply_ready[p] = u_tile_hbm.ordinary_if[P].rsp_ready;
            assign ordinary_reply_tag[p] = 64'(u_tile_hbm.ordinary_if[P].rsp_data.tag);
            assign ordinary_reply_data[p] = 256'(u_tile_hbm.ordinary_if[P].rsp_data.data);
""")
    s = exact(s, "        wire ordinary_port = ordinary_offer[1];",
              "        wire ordinary_port = ordinary_offer[1];\n        wire ordinary_reply_port = ordinary_reply_offer[1];")
    s = s.replace("board_d_reply_valid[ROLE]", "(|ordinary_reply_offer)")
    s = s.replace("board_d_reply_port[ROLE]", "ordinary_reply_port")
    s = s.replace("64'(board_d_reply_tag[ROLE])", "ordinary_reply_tag[ordinary_reply_port]")
    s = s.replace("256'(board_d_reply_data[ROLE])", "ordinary_reply_data[ordinary_reply_port]")
    s = exact(s, "(&ordinary_offer) || (d_is_mailbox[ROLE] && (|ordinary_offer))",
              "(&ordinary_offer) || (&ordinary_reply_offer) || (d_is_mailbox[ROLE] && (|ordinary_offer))")
    s = span(s, "    VX_hbm3e_guarded_top #(", "    wire diag_projector_protocol_fault;", """\
    // These five P68 clients' wires and the native media contract are passive
    // witnesses. No second guard or proxy for a native request exists here.
    assign guard_req_valid = u_tile_hbm.guard_req_valid;
    assign guard_req_ready = u_tile_hbm.guard_req_ready;
    assign guard_rsp_valid = u_tile_hbm.guard_rsp_valid;
    assign guard_rsp_ready = u_tile_hbm.guard_rsp_ready;
    assign guard_rsp_corrected = u_tile_hbm.guard_rsp_corrected;
    assign guard_rsp_error = u_tile_hbm.guard_rsp_error;
    for(genvar g=0;g<5;++g) begin : g_media_audit
        assign guard_op[g] = u_tile_hbm.guard_req_op[g];
        assign guard_beat[g] = u_tile_hbm.guard_req_beat[g];
        assign guard_tag[g] = u_tile_hbm.guard_req_tag[g];
        assign guard_data[g] = u_tile_hbm.guard_req_data[g];
        assign guard_strobe[g] = u_tile_hbm.guard_req_strobe[g];
        assign guard_rsp_op[g] = u_tile_hbm.guard_rsp_op[g];
        assign guard_rsp_tag[g] = u_tile_hbm.guard_rsp_tag[g];
        assign guard_rsp_data[g] = u_tile_hbm.guard_rsp_data[g];
    end
    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_tile_hbm.u_hbm.native_req_valid,u_tile_hbm.u_hbm.native_req_ready,u_tile_hbm.u_hbm.native_req_write,
            u_tile_hbm.u_hbm.native_req_beat,u_tile_hbm.u_hbm.native_req_tag,u_tile_hbm.u_hbm.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_error,native_rsp_corrected,native_rsp_tag,native_rsp_data} =
           {u_tile_hbm.u_hbm.native_rsp_valid,u_tile_hbm.u_hbm.native_rsp_ready,u_tile_hbm.u_hbm.native_rsp_write,
            u_tile_hbm.u_hbm.native_rsp_error,u_tile_hbm.u_hbm.native_rsp_corrected,u_tile_hbm.u_hbm.native_rsp_tag,u_tile_hbm.u_hbm.native_rsp_data};

""")
    s = exact(s, "    VX_" + OLD + " #(", "    VX_" + NEW + " #(")
    s = exact(s, '.INSTANCE_ID("native-p66-pair-tile"),', """.INSTANCE_ID("native-p68-pair-hbm-tile"),
        .ORDINARY_WINDOW_BASE({32'h31000,32'h30000}), .ORDINARY_WINDOW_END({32'h31400,32'h30400}),""")
    s = exact(s, ") u_tile (", ") u_tile_hbm (")
    s = exact(s, """        .bind_desc_addr(32'h180),
        .bind_desc_window_base(32'h180),
        .bind_desc_window_end(32'h200),
""", """        .bind_desc_addr(desc_base),
        .bind_desc_window_base(desc_base),
        .bind_desc_window_end(desc_base + 32'd128),
""")
    s = exact(s, """        .icache_bus_if(i_bus), .ordinary_bus_if(ord_bus), .dcr_bus_if(control_if),
        .ordinary_path_empty(ordinary_empty_p), .ordinary_owner_drained(ordinary_retired_p),
""", """        .icache_bus_if(i_bus), .dcr_bus_if(control_if),
        .board_media_ready, .bind_ranges_ok, .memory_quarantined,
        .ordinary_owner_drained, .ordinary_ingress_empty, .ordinary_corrected_pulse, .ordinary_write_commit_pulse,
        .ordinary_quarantined, .ordinary_protocol_fault, .ordinary_fault_valid, .ordinary_fault_ready,
        .ordinary_fault_status(fault_status_p), .ordinary_fault_port(fault_port_p),
        .ordinary_fault_tag(fault_tag_p), .ordinary_fault_addr(fault_addr_p), .ordinary_fault_op(fault_op_p),
""")
    s = span(s, "        .guard_req_op(p_req_op),", "        .projector_protocol_fault", """\
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(guard_fault),
""")
    for obsolete in ("ord_bus", "board_d_reply", "sink_ready", "ordinary_retired_p", "VX_hbm3e_guarded_top"):
        if obsolete in s:
            raise ValueError(f"unremoved P66 D-side fixture {obsolete}")
    return s

MEDIA = r'''    void initialize_media() {
        backing.clear();
        for(unsigned beat=0;beat<26;++beat) backing.emplace(beat,memory(beat));
        for(unsigned r=0;r<2;++r) {
            const unsigned a=beat_of(seed_addr(r,0)), b=beat_of(sink_addr(r));
            for(unsigned key : {a,b}) {
                Beat bytes{};
                for(unsigned i=0;i<64;++i) bytes[i]=Byte((key*71u)^(i*113u)^(i>>2)^0x95u);
                backing.emplace(key,bytes);
            }
            for(unsigned j=0;j<jobs.size();++j) {
                auto& bytes=backing.at(a);
                for(unsigned i=0;i<8;++i)
                    bytes[unsigned(seed_addr(r,j)%64)+i]=Byte(Quad(seq_for(j,r))>>(8*i));
            }
        }
    }
    bool held_physical(unsigned p) const {
        const auto& f=flights[p];
        return f&&f->lower&&f->lower->cas&&!f->lower->phy_paid&&f->lower->due==never;
    }
    void drive_phy() {
        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            if(!cpl_owner[lane]) {
                for(unsigned p=0;p<physical_clients;++p) {
                    const auto& f=flights[p];
                    if(f&&f->lower&&f->lower->cas&&!f->lower->phy_paid
                       &&f->lower->due<=cycles&&(f->beat&1)==lane) {
                        cpl_owner[lane]=p;
                        break;
                    }
                }
            }
            Code v{};
            if(cpl_owner[lane]) {
                const auto& f=*flights[*cpl_owner[lane]];
                const auto& n=*f.lower;
                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_error|=unsigned(n.error)<<lane;
                d.phy_cpl_token[lane]=n.token;
                if(!n.write) v=encode(f.old);
            }
            pack(d.phy_cpl_rcode[lane],v);
        }
    }
    void record_guard_offer(Job& j,unsigned p) {
        const bool accepting=bit(d.guard_req_ready,p);
        unsigned beat=0, tag=d.guard_tag[p];
        bool wr=false, error=false, masked=false;
        Quad strobe=0;
        Beat request{}, replacement{};
        if(p<3) {
            const auto i=j.guard;
            need(j.launches==1&&i<j.n_guard(),"DXA guard offer was not backed by an actual common publication");
            const unsigned client=i<2?0:i<4?1:2;
            beat=i<4?6+i%2:beat_of(addr(j.index)+reads.at(i-4).off);
            tag=i<4?2*j.index+i%2:0xd0u;
            wr=i<2; error=j.media_error()&&i==6;
            need(p==client&&(p!=2||j.child==1),"unexpected or misrouted canonical P41 guard client");
            need(!flights[0]&&!flights[1]&&!flights[2],"new DXA offer overtook its previous real memory terminal");
            if(wr){request=descriptor(j.index,i);replacement=request;strobe=~Quad(0);}
            if(p==1) need(backing.at(beat)==descriptor(j.index,beat-6),
                          "real P41 metadata fetch failed to follow both actual prior publication writes");
        } else {
            const unsigned r=p-3;
            const auto& m=j.member[r];
            wr=bool(ordinary_posted[r]);
            masked=wr;
            need(!flights[p]&&m.admitted==1&&!m.backing_writes,
                 "ordinary guard client had no unique still-owned stock operation");
            if(wr) {
                const auto& store=*ordinary_posted[r];
                beat=beat_of(store.address);
                replacement=backing.at(beat);
                const unsigned off=unsigned(store.address%64);
                for(unsigned i=0;i<16;++i) request[off+i]=store.word[i];
                for(unsigned i=0;i<8;++i) replacement[off+i]=Byte(store.value>>(8*i));
                strobe=Quad(0xff)<<off;
                error=cut==Cut::final_write&&r==0;
                need(m.firmware_out==1&&m.ordinary_returns==1&&store.address==sink_addr(r),
                     "shared ordinary WRITE has no exact stock architectural witness");
            } else {
                beat=beat_of(seed_addr(r,j.index));
                error=cut==Cut::seed_read&&r==0;
                need(dp[r]&&dp[r]->kind==ORDINARY&&m.ordinary_loads==1&&!m.ordinary_returns
                     &&!m.claim_sd&&!read_paid[r],"shared ordinary READ has no exact pre-CLAIM stock seed debt");
            }
            need(beat*64>=ordinary_base(r)&&(beat+1)*64<=ordinary_base(r)+0x400,
                 "ordinary guard client crossed its whole-beat aperture");
        }
        need(d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==unsigned(wr)
             &&d.guard_strobe[p]==strobe&&unpack<64>(d.guard_data[p])==request,
             "actual one-of-five guard offer changed its full address, client, operation, strobe or data");
        if(!accepting)return;
        const auto old=backing.at(beat);
        flights[p]=Flight{beat,tag,wr,error,masked,old,replacement,false,false,std::nullopt};
        ++guard_transfers[p];
        if(p<3) ++j.guard;
        else if(wr) ++ordinary_guard_write[p-3];
        else ++ordinary_guard_read[p-3];
    }
    void media(Job& j) {
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            need(cpl_owner[lane]&&flights[*cpl_owner[lane]]&&flights[*cpl_owner[lane]]->lower,
                 "physical reply lacked actual owned lower debt");
            const unsigned p=*cpl_owner[lane];
            auto& f=*flights[p];
            auto& n=*f.lower;
            need(n.cas&&!n.phy_paid&&n.token==d.phy_cpl_token[lane]&&(f.beat&1)==lane
                 &&n.error==bit(d.phy_cpl_error,lane),
                 "physical completion did not match exact current token, lane or expected modeled status");
            if(n.write&&!n.error) backing.at(f.beat)=f.replacement;
            if(n.error) {
                if(p==2) {
                    need(j.media_error()&&j.decoded_bytes==32&&j.commits==8&&j.banks[0]==4&&j.banks[2]==4&&!d.bank_fire,
                         "real DXA late PHY error preceded exact physical 32/32 stock SRAM prefixes");
                    ++dxa_tail_faults;
                } else if(n.write) {
                    need(p==3&&cut==Cut::final_write&&f.prepared&&j.member[0].ack_accepted==1
                         &&j.member[0].exit_returns==1&&backing.at(f.beat)==f.old,
                         "ordinary final-write error was not after true read/merge and firmware ACK/exit");
                    ++final_write_faults;
                } else {
                    need(p==3&&cut==Cut::seed_read&&!j.member[0].claim_sd&&!j.launches,
                         "ordinary seed read error did not originate before real CLAIM/publication");
                    ++seed_faults;
                }
                ++phy_errors;
            }
            n.phy_paid=true;
            cpl_owner[lane].reset();
        }
        if(d.native_rsp_valid) {
            Flight* f=nullptr;
            for(auto& item : flights) if(item&&item->lower&&item->lower->native_tag==d.native_rsp_tag) {
                need(!f,"native response tag was shared by two complete live cells");
                f=&*item;
            }
            need(f&&f->lower->phy_paid,"native controller response preceded the currently owed physical echo");
            const auto n=*f->lower;
            need(bool(d.native_rsp_write)==n.write&&bool(d.native_rsp_error)==n.error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==(n.write||n.error?Beat{}:f->old),
                 "native response lost actual lower operation, tag, complete data, or media error");
            if(d.native_rsp_ready){
                if(f->masked&&!n.write&&!n.error) f->prepared=true;
                else f->finished=true;
                f->lower.reset();
                ++native_retire;
            }
        }
        unsigned commits_now=0;
        for(unsigned p=0;p<physical_clients;++p) if(bit(d.guard_rsp_valid,p)) {
            auto& f=flights[p];
            need(f&&f->finished&&!f->lower&&d.guard_rsp_tag[p]==f->tag&&d.guard_rsp_op[p]==unsigned(f->write)
                 &&bit(d.guard_rsp_error,p)==f->error&&!bit(d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==(f->write||f->error?Beat{}:f->old),
                 "one of five original guard clients received an unearned or changed typed lower terminal");
            if(!bit(d.guard_rsp_ready,p)) continue;
            if(p<3) ++j.guard_done;
            else {
                const unsigned r=p-3;
                auto& m=j.member[r];
                if(f->write) {
                    need(f->prepared&&ordinary_posted[r]&&m.firmware_out==1&&!m.backing_writes,
                         "partial ordinary write lost its initially retained stock writer or true prep read");
                    const auto& w=*ordinary_posted[r];
                    if(f->error) {
                        need(!expected_fault&&backing.at(f->beat)==f->old,
                             "failed true final writer altered backing media or duplicated fault");
                        expected_fault=Receipt{r,1,w.port,w.tag,w.address};
                    } else {
                        need(backing.at(f->beat)==f->replacement&&w.value==m.output(),
                             "ordinary write retired before exact full guarded physical bytes committed");
                        recovered_output[j.index][r]=w.value;
                        ordinary_posted[r].reset();
                        ++paid_backing_stores; ++m.backing_writes; commits_now|=1u<<r;
                    }
                } else {
                    need(dp[r]&&dp[r]->kind==ORDINARY&&!m.ordinary_returns&&!read_paid[r],
                         "ordinary guard read terminal did not match live original tagged request");
                    const Quad a=seed_addr(r,j.index);
                    if(f->error) {
                        need(!expected_fault,"duplicate local media diagnosis");
                        expected_fault=Receipt{r,0,dp[r]->port,dp[r]->native_tag,a};
                    } else {
                        need(le(f->old,unsigned(a%64),8)==m.seq(),
                             "true guarded read failed to carry independently seeded full startup word");
                        read_paid[r]=true;
                    }
                }
            }
            f.reset();
            ++guard_returns[p];
        }
        need(d.ordinary_write_commit_pulse==commits_now,
             "ordinary write commit pulse was not exclusively earned by an exact clean final guard terminal");
        for(unsigned p=0;p<physical_clients;++p) if(bit(d.guard_req_valid,p)) record_guard_offer(j,p);
        if(d.native_req_valid) {
            Flight* f=nullptr;
            unsigned client=physical_clients;
            for(unsigned p=0;p<physical_clients;++p) if(flights[p]&&flights[p]->beat==d.native_req_beat
                &&!flights[p]->lower&&!flights[p]->finished) {
                need(!f,"native physical beat was ambiguous between accepted guards in exclusive fixture");
                f=&*flights[p];client=p;
            }
            need(f,"lower native request had no matching accepted five-client address debt");
            const bool write=f->write&&(!f->masked||f->prepared);
            need(bool(d.native_req_write)==write&&unpack<64>(d.native_req_data)==(write?f->replacement:Beat{}),
                 "real RMW native request was not the qualified full read or merged full write");
            if(d.native_req_ready) {
                if(f->masked&&!write) ++masked_reads[client-3];
                for(const auto& item:flights)
                    need(!item||!item->lower||item->lower->native_tag!=d.native_req_tag,"two live native tags were aliased");
                Stage n{};
                n.native_tag=d.native_req_tag;n.write=write;n.error=f->error&&(!f->write||write);
                f->lower=n;
            }
        }
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3) continue;
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            Flight* f=nullptr;
            unsigned client=physical_clients;
            for(unsigned p=0;p<physical_clients;++p) if(flights[p]&&flights[p]->beat==beat&&flights[p]->lower
                &&!flights[p]->lower->cas&&flights[p]->lower->write==(op==3)) {
                need(!f,"physical CAS matched two lower debts");
                f=&*flights[p];client=p;
            }
            need(f,"physical CAS left exact admitted address/direction/native debt");
            auto& n=*f->lower;
            n.cas=true;n.token=d.phy_cmd_token[lane];
            n.due=((client==2&&n.error)||(client>=3&&(!f->write||n.write)))?never:cycles+3;
            if(n.write) {
                need(unpack<72>(d.phy_cmd_wcode[lane])==encode(f->replacement),
                     "physical write SECDED disagreed with independently merged 64-byte beat including every sentinel");
                ++phy_writes;
            } else ++phy_reads;
        }
    }
    void release_seed_reads(Job& j) {
        until([&]{return held_physical(3)&&held_physical(4);},
              "two separate actual cross-channel ordinary seed reads did not concurrently owe PHY responses");
        for(unsigned k=0;k<hold;++k) {
            need(held_physical(3)&&held_physical(4)&&!j.launches&&!j.member[0].claim_sd&&!j.member[1].claim_sd
                 &&!j.member[0].ordinary_returns&&!j.member[1].ordinary_returns,
                 "software CLAIM or common publish escaped real unreturned ordinary seed data");
            ++guard_overlap;tick();
        }
        for(unsigned p=3;p<5;++p) flights[p]->lower->due=cycles+1;
    }
    void check_media_status() {
        need(!d.ordinary_protocol_fault&&!d.ordinary_corrected_pulse,
             "unexpected ordinary protocol/ECC diagnosis on clean echo or real explicitly failed PHY operation");
        if(cut==Cut::normal) {
            need(!d.ordinary_fault_valid&&!d.ordinary_quarantined&&!d.memory_quarantined,
                 "clean ordinary ownership or typed P41 failure was classified as whole-board memory loss");
        } else if(d.ordinary_fault_valid) {
            need(expected_fault&&d.ordinary_fault_valid==(1u<<expected_fault->role)&&d.memory_quarantined,
                 "public memory fault did not follow real matching P67/shared-media lower debt");
            const auto f=*expected_fault;
            need(d.ordinary_fault_status[f.role]==3&&d.ordinary_fault_op[f.role]==f.op
                 &&d.ordinary_fault_port[f.role]==f.port&&d.ordinary_fault_tag[f.role]==f.tag
                 &&d.ordinary_fault_addr[f.role]==f.byte_addr&&bit(d.ordinary_quarantined,f.role)
                 &&!bit(d.ordinary_owner_drained,f.role),
                 "held ordinary media diagnosis lost original native port/full tag/address/op");
            if(bit(d.ordinary_fault_ready,f.role)) ++fault_receipts;
        }
    }
'''

FLUSH = r'''    void start_dcr_with_store_owed(Job& j,unsigned r) {
        auto& m=j.member[r];
        until([&]{return m.exit_returns==1&&!ip[r]&&!dp[r]&&!d.core_busy[r]&&!d.lsu_busy[r]
                       &&bit(d.tile_dpath_empty,r)&&bit(d.tile_ipath_idle,r)&&bit(d.tile_dma_idle,r)
                       &&held_physical(r+3)&&flights[r+3]->lower->write;},
              "actual core exited but matching ordinary final physical WR was not retained");
        const auto& f=*flights[r+3];
        need(f.prepared&&ordinary_posted[r]&&ordinary_posted[r]->value==m.output()
             &&backing.at(f.beat)==f.old&&!m.backing_writes&&bit(d.ordinary_ingress_empty,r)
             &&!bit(d.ordinary_owner_drained,r),
             "idle stock core/empty ordinary ingress or prep READ paid its true posted storage");
        // All three *nonordinary* trusted facts can already be true. There
        // is no board D-ready or board D-retired pin in this fixture.
        d.board_attest[r]=7; d.owner_drain_allow[r]=1; settle();
        for(unsigned k=0;k<hold;++k) {
            need(held_physical(r+3)&&!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r]
                 &&!bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r)&&!bit(d.ordinary_owner_drained,r),
                 "exact certificate spent guarded writer debt after real ACK and exit with no other board transport");
            ++unpaid_write_drain_hold;
            tick();
        }
        d.owner_drain_allow[r]=0;
        d.board_attest[r]=2;  // DMA is empty; new I/control operations became owed.
        flush_live[r]=true;
        dcr(r,true,0x10000);flush_read_sent[r]=true;dcr(r,false,0);
        until([&]{return m.flush_i_return==1&&d.d_req_valid[r]&&(d.d_req_attr[r]&1)&&!d.d_is_mailbox[r];},
              "real DCR failed to return its board I flush while actual local D flush waited behind WR");
        d.board_attest[r]=3;settle();
        for(unsigned k=0;k<hold;++k) {
            need(held_physical(r+3)&&m.flush_i==1&&m.flush_i_return==1&&!m.flush_d&&!m.flush_d_return
                 &&!m.dcr_receipts&&!d.dcr_rsp_valid[r]&&!d.d_req_ready[r]&&!d.owner_drain_eligible[r]
                 &&!bit(d.tile_dpath_empty,r)&&!bit(d.tile_transport_drained,r)&&!bit(d.ordinary_ingress_empty,r)
                 &&ordinary_posted[r]&&backing.at(f.beat)==f.old,
                 "real board I flush or physically held final ordinary WR prematurely paid local D/DCR/owner debt");
            ++m.held_flush;tick();
        }
    }
    void pay_store_and_dcr(Job& j,unsigned r) {
        auto& m=j.member[r];
        need(held_physical(r+3)&&flights[r+3]->lower->write&&!flights[r+3]->lower->error,
             "clean flow lost its qualified final physical WR token");
        flights[r+3]->lower->due=cycles+1;
        until([&]{return m.dcr_receipts==1;},"actual lower clean WR, local D fence and targeted board I flush did not produce DCR receipt");
        need(m.backing_writes==1&&m.flush_d==1&&m.flush_d_return==1&&!ordinary_posted[r]
             &&recovered_output[j.index][r]==m.output(),"DCR result did not preserve ordinary physical write and real D fence");
        flush_live[r]=false;flush_read_sent[r]=false;
        for(unsigned k=0;k<hold;++k){
            tick();++retained_board_post;
            need(!d.owner_drain_eligible[r]&&!bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r),
                 "physically paid posted storage and actual DCR returned fabricated a separate external control certificate");
        }
        d.board_attest[r]=7;
        until([&]{return bit(d.tile_transport_drained,r);},"all real physical and nonordinary board transports did not qualify");
        d.drain_seq[r]=m.seq()^0x10000u;settle();
        need(!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r],"tile prepared to credit stale complete startup sequence");
        ++refused_old_certificate;d.drain_seq[r]=m.seq();
        d.drain_epoch[r]=j.epoch()^0x10000u;settle();
        need(!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r],"tile prepared to credit stale complete group epoch");
        ++refused_old_certificate;d.drain_epoch[r]=j.epoch();settle();
        until([&]{return d.owner_drain_eligible[r];},"exact independent guarded owner drain did not become ready");
    }
'''

RUN = r'''    void reset_media(Cut next) {
        active=nullptr;
        d.clk=0;d.reset=1;d.board_media_ready=0;d.overlap_request=0;
        d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;d.ordinary_fault_ready=0;
        cut=next;
        ip={};dp={};local_tag={};hold_wait_fetch={};flush_live={};flush_read_sent={};
        receptive={};read_paid={};ordinary_posted={};flights={};cpl_owner={};expected_fault.reset();
        for(unsigned r=0;r<2;++r) {
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.submit_seq[r]=0;d.submit_phase[r]=0;d.txbar_allow[r]=0;d.program_ack_allow[r]=0;
            d.owner_drain_allow[r]=0;d.drain_epoch[r]=0;d.drain_seq[r]=0;d.board_attest[r]=7;
        }
        initialize_media();
        step(6);d.reset=0;tick();
    }
    void expect_available_after_certificates(bool probe) {
        offer(0);
        if(probe) {
            for(unsigned i=0;i<hold;++i) {
                tick();
                need(d.bind_ranges_ok&&!d.submit_ready&&!d.host_bind_fire&&!d.lease_active
                     &&!d.boot_write&&!d.boot_start&&!d.guard_req_valid,
                     "uncertified board media started real P66 ownership");
                ++cold_refused;
            }
        }
        d.board_media_ready=1;d.submit_valid=0;settle();
        until([&]{return d.bind_ranges_ok&&d.submit_ready;},
              "qualified empty board and both stock islands did not offer an inactive legal tuple");
        need(!d.host_bind_fire&&!d.lease_active,"inactive legal tuple spent host bind");
        if(!probe)return;
        for(unsigned selection : {1u,2u}) {
            d.overlap_request=selection;d.submit_valid=1;settle();
            for(unsigned i=0;i<hold;++i) {
                tick();
                need(!d.bind_ranges_ok&&!d.submit_ready&&!d.host_bind_fire&&!d.lease_active
                     &&!d.boot_write&&!d.boot_start&&!d.guard_req_valid&&!d.memory_quarantined,
                     "candidate metadata/payload aliasing one statically owned ordinary aperture came alive");
                ++refused_ranges;
            }
        }
        d.overlap_request=0;d.submit_valid=0;settle();
        until([&]{return d.bind_ranges_ok&&d.submit_ready;},
              "changing only rejected overlapping ownership grant did not restore real bind");
    }
    void prove_preserved_local_fault(Job& j,unsigned op) {
        until([&]{return expected_fault&&d.ordinary_fault_valid==1&&d.memory_quarantined;},
              "real local media failure did not report independent typed P67 diagnosis and whole boot quarantine");
        need(expected_fault->op==op&&!flights[3]&&d.lease_active
             &&d.member_lease[0]&&d.member_lease[1]&&d.lease_epoch==j.epoch(),
             "local fault forged a DXA/UI result or lost its actual open paired lease");
        offer(1);d.raw_ready=1;d.owner_drain_allow[0]=1;d.owner_drain_allow[1]=1;
        for(unsigned k=0;k<hold;++k) {
            tick();++fault_samples;
            need(d.ordinary_fault_valid==1&&d.memory_quarantined&&d.ordinary_quarantined==1
                 &&!d.raw_valid&&!d.submit_ready&&!d.host_bind_fire&&!d.group_retire_fire
                 &&!d.owner_drain_eligible[0]&&!d.owner_drain_eligible[1]
                 &&!d.owner_drain_fire[0]&&!d.owner_drain_fire[1]&&!d.mailbox_release[0]&&!d.mailbox_release[1]
                 &&!d.member_done_valid[0]&&!d.member_done_valid[1],
                 "independent local fault was misprojected as a group result or replenished a live board");
            if(op==0)
                need(!j.launches&&!j.member[0].ordinary_returns&&!j.member[0].claim_sd
                     &&d.d_debt[0]&&dp[0]&&dp[0]->kind==ORDINARY&&d.core_busy[0],
                     "genuine failing seed LD was represented as completed core progress");
            else
                need(j.member[0].posted==1&&j.member[1].posted==1&&j.member[0].ack_accepted==1
                     &&j.member[1].ack_accepted==1&&j.member[0].exit_returns==1&&j.member[0].flush_i_return==1
                     &&!j.member[0].flush_d&&!j.member[0].dcr_receipts&&!d.dcr_rsp_valid[0]
                     &&ordinary_posted[0]&&j.member[0].backing_writes==0,
                     "failed independent final WR hid an actual post-ACK DCR/ordinary debt");
        }
        const auto receipts=fault_receipts;
        d.ordinary_fault_ready=1;tick();d.ordinary_fault_ready=0;settle();
        need(fault_receipts==receipts+1&&!d.ordinary_fault_valid&&d.memory_quarantined
             &&!d.submit_ready&&!d.raw_valid,"accepting local diagnosis incorrectly authorized a new board context");
        d.submit_valid=0;d.raw_ready=0;d.owner_drain_allow[0]=0;d.owner_drain_allow[1]=0;
    }
    void run_seed_fault() {
        reset_media(Cut::seed_read);expect_available_after_certificates(false);
        Job j{0};begin_job(j);release_seed_reads(j);
        until([&]{return j.member[1].ordinary_returns==1&&!flights[4];},
              "the other true admitted stock lane did not get its separately matched independent seed");
        prove_preserved_local_fault(j,0);
        need(seed_faults==1&&!j.launches&&!j.terminal&&j.guard==0&&!j.n_banks&&!j.member[0].claimed,
             "cold ordinary media error cannot be substituted for typed DXA publication/child");
        active=nullptr;
    }
    void run_final_write_fault() {
        reset_media(Cut::final_write);expect_available_after_certificates(false);
        Job j{0};begin_job(j);hold_wait_fetch[0]=true;release_seed_reads(j);
        until([&]{return ip[0]&&ip[0]->address==wait_pc&&j.member[0].status_read==1;},
              "real live peer WAIT response never became independently owned");
        own_success(j,1);run_firmware_to_posted_exit(j,1);pay_store_and_dcr(j,1);
        need(j.member[1].backing_writes==1&&d.owner_drain_eligible[1]&&!d.owner_drain_fire[1],
             "healthy peer did not independently pay its own normal memory before the other error");
        hold_wait_fetch[0]=false;own_success(j,0);run_firmware_to_posted_exit(j,0);
        auto& f=*flights[3];const auto beat=f.beat;const auto old=f.old;
        need(f.error&&f.lower->error&&f.lower->write,"final write scenario did not owe an actual failing WR");
        f.lower->due=cycles+1;
        prove_preserved_local_fault(j,1);
        need(final_write_faults==1&&j.launches==1&&j.engine==1&&j.outcome()==0&&j.results==3&&j.relays==3
             &&j.n_banks==12&&j.commits==12&&j.member[0].wakes==1&&j.member[1].wakes==1
             &&backing.at(beat)==old&&j.member[1].dcr_receipts==1,
             "real late ordinary final WR failure corrupted successful guarded transfer or physical backing");
        active=nullptr;
    }
public:
    void run() {
        reset_media(Cut::normal);expect_available_after_certificates(true);
        for(auto& j:jobs)run_job(j);
        d.submit_valid=1;d.submit_epoch=0x0104005a;
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(3,r);d.submit_phase[r]=0;}
        for(unsigned k=0;k<hold;++k) {
            tick();
            need(!d.submit_ready&&!d.host_bind_fire&&d.group_quarantined&&!d.memory_quarantined
                 &&d.member_lease[0]&&d.member_lease[1]&&!d.group_retire_fire,
                 "typed P41 failed group escaped its specific quarantine or poisoned unrelated memory");
            ++blocked_fresh;
        }
        d.submit_valid=0;
        need(paid_backing_stores==6&&retained_board_post==6*hold&&refused_old_certificate==12
             &&guard_transfers==std::array<unsigned,physical_clients>{6,6,13,6,6}&&guard_returns==guard_transfers
             &&masked_reads==std::array<unsigned,2>{3,3}&&phy_reads==31&&phy_writes==12
             &&phy_errors==1&&native_retire==43&&i_req==i_ret&&d_req==d_ret,
             "complete pre-reset five-client stock/physical original ledger did not close");
        run_seed_fault();
        run_final_write_fault();
        reset_media(Cut::normal);expect_available_after_certificates(false);
        need(!d.memory_quarantined&&!d.lease_active&&!d.ordinary_fault_valid&&!d.ordinary_quarantined
             &&guard_transfers==std::array<unsigned,physical_clients>{8,8,18,9,9}
             &&guard_returns==guard_transfers&&ordinary_guard_read==std::array<unsigned,2>{5,5}
             &&ordinary_guard_write==std::array<unsigned,2>{4,4}&&masked_reads==ordinary_guard_write
             &&native_retire==60&&paid_backing_stores==7&&unpaid_write_drain_hold==8*hold&&phy_errors==3&&dxa_tail_faults==1
             &&seed_faults==1&&final_write_faults==1&&fault_receipts==2,
             "guarded success/error accounting or explicit coordinated recovery did not reconcile");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_hbm_tile checks="<<checks<<" cycles="<<cycles
            <<" qualified_groups=3 core_roles=2 stock_waits=4 stock_txbar=4 stock_wakes=4 core_lmem_loads=4"
            <<" dxa_failed_waits=0 dxa_failed_wakes=0 dxa_failed_loads=0 dxa_slot0_fail=32 dxa_slot2_fail=32"
            <<" guard_c0="<<guard_transfers[0]<<" guard_c1="<<guard_transfers[1]<<" guard_c2="<<guard_transfers[2]
            <<" guard_c3="<<guard_transfers[3]<<" guard_c4="<<guard_transfers[4]
            <<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes<<" phy_errors="<<phy_errors
            <<" normal_sram_commits="<<jobs[0].commits+jobs[1].commits+jobs[2].commits
            <<" ordinary_guarded_reads="<<ordinary_guard_read[0]+ordinary_guard_read[1]
            <<" ordinary_rmw_reads="<<masked_reads[0]+masked_reads[1]
            <<" clean_ordinary_writes="<<paid_backing_stores
            <<" ordinary_seed_errors="<<seed_faults<<" ordinary_final_write_errors="<<final_write_faults
            <<" local_fault_receipts="<<fault_receipts<<" local_fault_hold="<<fault_samples
            <<" simultaneous_seed_hold="<<guard_overlap<<" rejected_windows="<<refused_ranges<<" cold_board_hold="<<cold_refused
            <<" normal_dcr_returns="<<(jobs[0].member[0].dcr_receipts+jobs[0].member[1].dcr_receipts
                +jobs[1].member[0].dcr_receipts+jobs[1].member[1].dcr_receipts+jobs[2].member[0].dcr_receipts+jobs[2].member[1].dcr_receipts)
            <<" matching_drain_over_held_write="<<unpaid_write_drain_hold
            <<" normal_real_write_dcr_holds="<<(jobs[0].member[0].held_flush+jobs[0].member[1].held_flush
                +jobs[1].member[0].held_flush+jobs[1].member[1].held_flush+jobs[2].member[0].held_flush+jobs[2].member[1].held_flush)
            <<" withheld_board_control="<<retained_board_post<<" refused_old_certificate="<<refused_old_certificate
            <<" held_core0_first="<<jobs[0].member[0].peer_held<<" held_core2_first="<<jobs[1].member[1].peer_held
            <<" group_retires="<<jobs[0].group_retires+jobs[1].group_retires<<" refused_refill="<<blocked_fresh<<"\n";
        d.final();
    }
'''

def cplusplus(c):
    c = exact(c, "// Actual production two-island tile on public board interfaces only.",
              "// Actual P68 production tile, with five real shared HBM clients and no external D responder.")
    c = exact(c, "#include <limits>\n", "#include <limits>\n#include <map>\n")
    c = c.replace(OLD, NEW)
    c = exact(c, "constexpr unsigned expect_i=12, arrive_i=14, wait_i=22, local_i=23, fail_i=26, ack_i=27, exit_i=28;",
              "constexpr unsigned expect_i=16, arrive_i=18, wait_i=26, local_i=27, fail_i=30, ack_i=31, exit_i=32;")
    c = exact(c, "constexpr Quad ordinary_seed=0x9110, sink_addr=0x9100, stock_lmem_base=0x1fffc0000ULL;",
              "constexpr Quad stock_lmem_base=0x1fffc0000ULL;")
    c = exact(c, "constexpr Quad architectural_sink=0x9100;", """\
constexpr unsigned physical_clients=5;
constexpr Quad ordinary_base(unsigned r){return r ? 0x31000 : 0x30000;}
constexpr unsigned seed_imm(unsigned r){return r ? 0x40 : 0;}
constexpr unsigned sink_imm(unsigned r){return r ? 0xc0 : 0x80;}
constexpr Quad seed_addr(unsigned r,unsigned j){return ordinary_base(r)+seed_imm(r)+16*(j+1);}
constexpr Quad sink_addr(unsigned r){return ordinary_base(r)+sink_imm(r);}
constexpr unsigned beat_of(Quad a){return unsigned(a/64);}
static_assert((beat_of(seed_addr(0,0))&1)==0&&(beat_of(seed_addr(1,0))&1)==1);
static_assert((beat_of(sink_addr(0))&1)==0&&(beat_of(sink_addr(1))&1)==1);
""".rstrip())
    c = span(c, "constexpr std::array<Word,32> image", "struct Slice", r'''constexpr Word ld(unsigned rd,unsigned rs1,unsigned imm){
    return (imm<<20)|(rs1<<15)|(3u<<12)|(rd<<7)|3u;
}
constexpr Word sd(unsigned rs2,unsigned rs1,unsigned imm){
    return ((imm>>5)<<25)|(rs2<<20)|(rs1<<15)|(3u<<12)|((imm&31)<<7)|0x23u;
}
constexpr std::array<Word,36> image{{
    0x340022f3u,              //  0 csrr t0, mscratch (full admitted sequence)
    0x00009337u,              //  1 lui t1,0x9 (real I/O mailbox)
    ld(7,6,0x80),             //  2 LD actual ABI version
    0x00100413u,              //  3 li s0,1
    bne(7,8,4*(33-4)),        //  4 version mismatch to trap
    0x00030e37u,              //  5 lui t3,0x30 (role1 has distinct immutable ROM word 0x31)
    0x0102de93u,              //  6 srli t4,t0,16 (index from genuine startup sequence)
    0x004e9e93u,              //  7 slli t4,t4,4
    0x01de0eb3u,              //  8 add t4,t3,t4
    ld(8,29,seed_imm(0)),     //  9 cacheable LD in the assigned guarded ordinary window
    bne(8,5,4*(33-10)),       // 10 require the complete pre-initialized owning seed before CLAIM
    0xcdf024f3u,              // 11 csrr s1, vx_local_mem_base
    sd(5,6,0),               // 12 genuine mailbox CLAIM
    0x30000693u,              // 13 li a3,0x300 (role1 has slot 5)
    0x80000737u,              // 14 lui a4,0x80000
    0x00170713u,              // 15 addi a4,a4,1
    bar(15,13,14),            // 16 EXPECT(1)
    0x00100413u,              // 17 li s0,1
    bar(16,13,8),             // 18 ARRIVE(1), keep returned old phase
    ld(7,6,0x20),             // 19 typed result sequence
    bne(7,5,-4),              // 20 poll until exact owner
    ld(10,6,0x40),            // 21 typed status and bytes
    0x02055593u,              // 22 srli a1,a0,32
    bne(11,0,4*(30-23)),      // 23 true DXA failure skips WAIT and LMEM
    0x03000393u,              // 24 li t2,48
    bne(10,7,4*(33-25)),      // 25 incorrect successful count to trap
    bar(0,13,16),             // 26 WAIT same lane/local slot/actual phase
    0x1604b603u,              // 27 actually load stock LMEM
    sd(12,28,sink_imm(0)),    // 28 posted ordinary success witness, not a mailbox value
    0x0080006fu,              // 29 j ack
    sd(10,28,sink_imm(0)),    // 30 posted ordinary typed failure witness
    sd(5,6,0x60),             // 31 exact P53 ACK follows the posted SD
    0x0000000bu,              // 32 real exit
    0xfff00613u,              // 33 trap sentinel
    sd(12,28,sink_imm(0)),    // 34 trap witness (must never execute)
    0x0000000bu,              // 35 exit trap
}};
static_assert(image[expect_i]==0x00e6e78b&&image[arrive_i]==0x0086e80b
              &&image[wait_i]==0x0106e00b&&image[exit_i]==11u);
''')
    c = span(c, "struct Flight {", "struct Member {", r'''enum class Cut {normal, seed_read, final_write};
struct Stage {
    unsigned native_tag=0, token=0, due=never;
    bool write=false, error=false, cas=false, phy_paid=false;
};
struct Flight {
    unsigned beat, tag;
    bool write, error, masked;
    Beat old, replacement;
    bool prepared=false, finished=false;
    std::optional<Stage> lower;
};
struct StockStore {Quad address, tag, value; unsigned port; std::array<Byte,16> word;};
struct Receipt {unsigned role, op, port; Quad tag, byte_addr;};
''')
    c = exact(c, "std::array<unsigned,32> pc_hits{};", "std::array<unsigned,image.size()> pc_hits{};")
    c = exact(c, """    std::optional<Flight> flight;
    std::array<Code,26> backing{};
    std::array<unsigned,3> guard_transfers{},guard_returns{};
""", """    Cut cut=Cut::normal;
    std::array<std::optional<Flight>,physical_clients> flights;
    std::array<std::optional<unsigned>,2> cpl_owner;
    std::map<unsigned,Beat> backing;
    std::array<unsigned,physical_clients> guard_transfers{},guard_returns{};
    std::array<unsigned,2> ordinary_guard_read{},ordinary_guard_write{},masked_reads{};
    std::array<bool,2> read_paid{};
    std::optional<Receipt> expected_fault;
    unsigned guard_overlap=0, refused_ranges=0, cold_refused=0, fault_samples=0, unpaid_write_drain_hold=0;
    unsigned seed_faults=0, final_write_faults=0, dxa_tail_faults=0, fault_receipts=0;
""")
    c = exact(c, "    std::array<bool,2> hold_wait_fetch{}, flush_live{}, flush_read_sent{}, allow_flush_d{};",
              "    std::array<bool,2> hold_wait_fetch{}, flush_live{}, flush_read_sent{};")
    c = exact(c, "    std::array<std::optional<Quad>,2> ordinary_posted;",
              "    std::array<std::optional<StockStore>,2> ordinary_posted;")
    c = exact(c, "    struct DRead {Quad tag, native_tag, value; unsigned port, kind, due;};",
              "    struct DRead {Quad tag, native_tag, value; unsigned port, kind;};")
    c = exact(c, "d.clk=0; drive_phy(); drive_i(0); drive_i(1); drive_d(0); drive_d(1); d.eval();",
              "d.clk=0; drive_phy(); drive_i(0); drive_i(1); d.eval();")
    c = span(c, "    void drive_phy() {", "    void banks(Job& j)", MEDIA)
    c = exact(c, "        const auto i=pc_index(a); return r&&i==9 ? 0x50000693u : image[i];", """\
        const auto i=pc_index(a);
        if(i==5) return (Word(ordinary_base(r)) & 0xfffff000u) | 0xe37u;
        if(i==9) return ld(8,29,seed_imm(r));
        if(i==13 && r) return 0x50000693u;
        if(i==28) return sd(12,28,sink_imm(r));
        if(i==30) return sd(10,28,sink_imm(r));
        if(i==34) return sd(12,28,sink_imm(r));
        return image[i];""")
    c = span(c, "    void drive_d(unsigned r)", "    void instructions(Member*", "")
    c = exact(c, 'need(i<29,"firmware hit the unexpected typed result/version branch");',
              'need(i<=exit_i,"firmware hit the unexpected typed result/version/seed branch");')
    c = exact(c, '(attr&0xf)==2&&bool(d.d_is_mailbox[r])==mb',
              '(attr&0xf)==(mb?2u:0u)&&bool(d.d_is_mailbox[r])==mb')
    c = exact(c, "(mb||a==architectural_sink||a==ordinary_seed)",
              "(mb||a==sink_addr(r)||a==seed_addr(r,j->group))")
    c = exact(c, """            const auto data=unpack<32>(d.d_rsp_data[r]);
            need(le(data,0,8)==dp[r]->value&&!le(data,8,8)&&!le(data,16,8)&&!le(data,24,8),
                 "D return did not preserve exact independent word");
""", """            const auto data=unpack<32>(d.d_rsp_data[r]);
            Quad other=0;
            if(dp[r]->kind==ORDINARY) {
                const Quad a=seed_addr(r,j->group);
                need(read_paid[r],"stock LD was answered without a true matching guard read");
                other=le(backing.at(beat_of(a)),unsigned(a%64)+8,8);
            }
            if(dp[r]->kind==DFLUSH)
                need(j->backing_writes==1&&!ordinary_posted[r],"local D flush returned ahead of clean final physical store");
            need(le(data,0,8)==dp[r]->value&&le(data,8,8)==other&&!le(data,16,8)&&!le(data,24,8),
                 "actual stock D return did not preserve the complete selected native word");
""")
    c = exact(c, "case ORDINARY:++j->ordinary_returns;break;",
              "case ORDINARY:read_paid[r]=false;++j->ordinary_returns;break;")
    c = exact(c, """                if(flush){k=DFLUSH;x=0;++j->flush_d;}
                else if(a==ordinary_seed){
""", """                if(flush){
                    need(j->backing_writes==1&&!ordinary_posted[r],"true local D flush admitted over an unpaid ordinary store");
                    k=DFLUSH;x=0;++j->flush_d;
                } else if(a==seed_addr(r,j->group)){
""")
    c = exact(c, "dp[r]=DRead{d.d_req_tag[r],tag,x,p,k,cycles+4};", "dp[r]=DRead{d.d_req_tag[r],tag,x,p,k};")
    c = exact(c, "}else if(a==architectural_sink){", "}else if(a==sink_addr(r)){")
    c = exact(c, "                    ordinary_posted[r]=x;++j->firmware_out;", """\
                    const auto raw=unpack<32>(d.d_req_data[r]);
                    StockStore w{a,tag,x,p,{}};
                    for(unsigned n=0;n<16;++n) w.word[n]=raw[n];
                    ordinary_posted[r]=w;
                    ++j->firmware_out;""")
    c = exact(c, "&&d.board_attest[r]==31&&bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r),",
              "&&d.board_attest[r]==7&&bit(d.ordinary_owner_drained,r)&&bit(d.tile_transport_drained,r)&&!bit(d.tile_sealed,r),")
    c = exact(c, "if(d.owner_drain_eligible[r])\n                need(m",
              "if(d.owner_drain_eligible[r])\n                need(!d.memory_quarantined&&bit(d.ordinary_owner_drained,r)&&m")
    c = exact(c, "            auto* j=active;\n", """\
            auto* j=active;
            check_media_status();
""")
    c = exact(c, 'else need(!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,',
              'else need(!d.guard_req_valid&&!d.guard_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid\n'
              '                        &&!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,')
    c = span(c, "    void prove_dcr_and_backing(Job&", "    void own_success(Job&", FLUSH)
    c = exact(c, "        receptive[r]=true; d.sink_ready[r]=1;", "        receptive[r]=true;")
    c = exact(c, "        receptive[r]=false;d.sink_ready[r]=0;d.txbar_allow[r]=1;",
              "        receptive[r]=false;d.txbar_allow[r]=1;")
    c = exact(c, "    void finish_member(Job& j,unsigned r) {",
              "    void run_firmware_to_posted_exit(Job& j,unsigned r) {")
    c = exact(c, """        until([&]{return d.d_req_valid[r]&&d.d_req_addr[r]==architectural_sink;},"real firmware branch output missing");
        d.sink_ready[r]=1;
""", """        until([&]{return m.firmware_out==1;},"real firmware posted SD was not accepted by its actual local D leaf");
""")
    c = exact(c, """        m.allow_exit=true;
        prove_dcr_and_backing(j,r);
        d.owner_drain_allow[r]=1;
""", """        m.allow_exit=true;
        start_dcr_with_store_owed(j,r);
    }
    void finish_member(Job& j,unsigned r) {
        run_firmware_to_posted_exit(j,r);
        pay_store_and_dcr(j,r);
        seal_member(j,r);
    }
    void seal_member(Job& j,unsigned r) {
        auto& m=j.member[r];
        d.owner_drain_allow[r]=1;
""")
    c = exact(c, "    void run_job(Job& j) {", "    void begin_job(Job& j) {")
    c = exact(c, "d.sink_ready[r]=0;d.txbar_allow[r]=j.media_error();d.board_attest[r]=31;",
              "d.txbar_allow[r]=j.media_error();d.board_attest[r]=7;")
    c = exact(c, "d.board_attest[r]=16;d.submit_seq[r]", "d.board_attest[r]=0;d.submit_seq[r]")
    c = exact(c, """        const unsigned lead=j.index&1u, peer=1-lead;
        if(!j.media_error())hold_wait_fetch[peer]=true;
""", """    }
    void run_job(Job& j) {
        begin_job(j);
        const unsigned lead=j.index&1u, peer=1-lead;
        if(!j.media_error())hold_wait_fetch[peer]=true;
        release_seed_reads(j);
""")
    c = exact(c, "return flight&&flight->cas&&flight->error&&flight->due==never&&j.n_banks==8&&j.commits==8",
              "return held_physical(2)&&flights[2]->error&&j.n_banks==8&&j.commits==8")
    c = exact(c, "            flight->due=cycles+1;", "            flights[2]->lower->due=cycles+1;")
    c = exact(c, "&&j.physical_events==(j.armed()?5:0)&&!flight",
              "&&j.physical_events==(j.armed()?5:0)&&!flights[0]&&!flights[1]&&!flights[2]")
    c = span(c, "public:\n    void run() {", "};\n}\nint main", RUN)
    for obsolete in ("d.sink_ready", "d.board_d_reply_", "drive_d(", "allow_flush_d", "architectural_sink", "==ordinary_seed"):
        if obsolete in c:
            raise ValueError(f"unremoved P66 board D model {obsolete}")
    return c

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("p66_generated", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--sv-only", action="store_true")
    args = cli.parse_args()
    s = systemverilog(pinned(args.p66_generated / SV, SV_SHA))
    c = None if args.sv_only else cplusplus(pinned(args.p66_generated / CPP, CPP_SHA))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / ("tb_" + NEW + "_top.sv")).write_text(s, encoding="utf-8", newline="\n")
    if c is not None:
        (args.output / ("tb_" + NEW + ".cpp")).write_text(c, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
