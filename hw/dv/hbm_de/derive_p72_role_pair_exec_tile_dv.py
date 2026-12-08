#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the P72 normally operating executable tile fixture from qualified P70."""

import argparse
import hashlib
import re
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_boot_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_exec_tile"
SV = "tb_" + OLD + "_top.sv"
CPP = "tb_" + OLD + ".cpp"
SV_SHA = "b2d632b8d187a6307d4d8a209ff31f77648b8317cdb5331ad040e5d64e1226f1"
CPP_SHA = "6a2c3c3d998150215a5fc2065d42a1e4fdcbff782e5f2c4ac4d70620baef948b"


def pinned(path, sha):
    data = path.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        raise ValueError(f"unqualified P70 fixture {path}: {got} != {sha}")
    return data.decode("utf-8")


def exact(text, given, replacement, count=1):
    got = text.count(given)
    if got != count:
        raise ValueError(f"anchor {given[:86]!r}: expected {count}, got {got}")
    return text.replace(given, replacement)


def span(text, first, after, new):
    if text.count(first) != 1 or text.count(after) != 1:
        raise ValueError(f"ambiguous span {first[:76]!r} to {after[:76]!r}")
    start, end = text.index(first), text.index(after)
    if start >= end:
        raise ValueError(f"reversed span {first[:76]!r} to {after[:76]!r}")
    return text[:start] + new + text[end:]


def systemverilog(s):
    s = exact(s, "// Real P70 boot tile: drive only real boot streams, board I/DCR, non-D attestations and PHY.",
              "// Real P72 exec tile: drive only lawful boot frames, control/DMA attestations, public DCR and modeled PHY.")
    s = exact(s, "module tb_" + OLD + "_top", "module tb_" + NEW + "_top")
    s = s.replace("u_boot_tile", "u_exec_tile")
    for port in ("    input wire  i_req_ready[2],", "    input wire  i_rsp_valid[2],",
                 "    input wire [ICACHE_TAG_WIDTH-1:0]  i_rsp_tag[2],", "    input wire [31:0]  i_rsp_data[2],"):
        s = exact(s, port, port.replace("input", "output", 1))
    s = exact(s, "    input wire [2:0] board_attest[2],", "    input wire [1:0] board_attest[2],")
    s = exact(s, "    input wire prepared_payload_alias,\n", """\
    output wire [1:0] instruction_ingress_empty, instruction_owner_drained,
    output wire [1:0] instruction_quarantined, instruction_protocol_fault, instruction_corrected_pulse,
    output wire [1:0] instruction_fault_valid,
    output wire [1:0][3:0] instruction_fault_status,
    output wire [1:0][ICACHE_TAG_WIDTH-1:0] instruction_fault_tag,
    output wire [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] instruction_fault_addr,
    output wire [1:0][1:0] instruction_fault_op,
    output wire [31:0] i_req_data[2],
""")
    start = s.index("    output wire [5:0]  guard_req_valid,")
    end = s.index("    output wire  native_req_valid,", start)
    s = s[:start]+s[start:end].replace("[5:0]  guard_", "[7:0]  guard_").replace("[6]", "[8]")+s[end:]
    s = exact(s, "    localparam logic [63:0] KERNEL_PC = 64'h20000;",
              "    localparam logic [1:0][63:0] KERNEL_PC = {64'h50140,64'h50000};")
    s = exact(s, "native P70 fixture requires pinned stock I/D/LMEM dimensions",
              "native P72 fixture requires pinned stock I/D/LMEM dimensions")
    s = exact(s, '    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE),.TAG_WIDTH(ICACHE_TAG_WIDTH)) i_bus[2*ICACHE_NUM_REQS]();\n', '')
    s = exact(s, "    wire [1:0] instruction_retired_p, dma_retired_p, control_retired_p;",
              "    wire [1:0] dma_retired_p, control_retired_p;")
    s = exact(s, "32'h500 + 32'(submit_case)*32'h80", "32'h50240 + 32'(submit_case)*32'h80")
    s = exact(s, "    wire [31:0] desc_base = prepared_payload_alias ? 32'h580 : 32'h180;",
              "    localparam logic [31:0] desc_base = 32'h180;")
    s = exact(s, """        assign instruction_retired_p[ROLE] = board_attest[ROLE][0];
        assign dma_retired_p[ROLE] = board_attest[ROLE][1];
        assign control_retired_p[ROLE] = board_attest[ROLE][2];""", """\
        assign dma_retired_p[ROLE] = board_attest[ROLE][0];
        assign control_retired_p[ROLE] = board_attest[ROLE][1];""")
    s = span(s, "        assign i_req_valid[ROLE] = i_bus", "        assign i_req_fire[ROLE]", """\
        // Passive stock I wires, directly between the real core and P71.
        assign i_req_valid[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].req_valid;
        assign i_req_ready[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].req_ready;
        assign i_req_write[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].req_data.rw;
        assign i_req_addr[ROLE] = 64'(u_exec_tile.u_fabric.role_i_if[ROLE].req_data.addr) << 2;
        assign i_req_tag[ROLE] = 64'(u_exec_tile.u_fabric.role_i_if[ROLE].req_data.tag);
        assign i_req_strb[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].req_data.byteen;
        assign i_req_attr[ROLE] = 32'(u_exec_tile.u_fabric.role_i_if[ROLE].req_data.attr);
        assign i_req_data[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].req_data.data;
        assign i_rsp_valid[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].rsp_valid;
        assign i_rsp_ready[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].rsp_ready;
        assign i_rsp_tag[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].rsp_data.tag;
        assign i_rsp_data[ROLE] = u_exec_tile.u_fabric.role_i_if[ROLE].rsp_data.data;
""")
    s = exact(s, "All six P70 clients'", "All eight P72 clients'")
    s = exact(s, "g<6;++g", "g<8;++g")
    s = exact(s, "    VX_" + OLD + " #(", "    VX_" + NEW + " #(")
    s = exact(s, '.INSTANCE_ID("native-p70-pair-boot-tile")', '.INSTANCE_ID("native-p72-pair-exec-tile")')
    s = exact(s, ".BOOT_PAYLOAD_WINDOW_BASE(32'h500), .BOOT_PAYLOAD_WINDOW_END(32'h600),", """\
.BOOT_PAYLOAD_WINDOW_BASE(32'h50000), .BOOT_PAYLOAD_WINDOW_END(32'h50400),
        .EXEC_WINDOW_BASE({32'h50140,32'h50000}), .EXEC_WINDOW_END({32'h50240,32'h50100}),""")
    s = exact(s, ".bind_pc({2{KERNEL_PC}}),", ".bind_pc(KERNEL_PC),")
    s = exact(s, ".bind_entry({2{KERNEL_PC}}),", ".bind_entry(KERNEL_PC),")
    s = exact(s, "        .icache_bus_if(i_bus), .dcr_bus_if(control_if),", "        .dcr_bus_if(control_if),")
    s = exact(s, "        .instruction_owner_drained(instruction_retired_p), .dma_owner_drained(dma_retired_p),", """\
        .instruction_ingress_empty, .instruction_owner_drained,
        .instruction_quarantined, .instruction_protocol_fault, .instruction_corrected_pulse,
        .instruction_fault_valid, .instruction_fault_ready('1), .instruction_fault_status,
        .instruction_fault_tag, .instruction_fault_addr, .instruction_fault_op,
        .dma_owner_drained(dma_retired_p),""")
    for obsolete in ("prepared_payload_alias", "instruction_retired_p", " i_bus", ".icache_bus_if("):
        if obsolete in s:
            raise ValueError(f"external or unused P70 path remained: {obsolete}")
    return s

PROGRAM = r'''    Beat provisioned(unsigned beat) const {
        Beat bytes{};
        for(unsigned i=0;i<64;++i) bytes[i]=Byte((beat*71u)^(i*113u)^(i>>2)^0x95u);
        for(unsigned r=0;r<2;++r) if(beat==beat_of(seed_addr(r,0))) {
            for(unsigned j=0;j<jobs.size();++j) {
                for(unsigned i=0;i<8;++i)
                    bytes[unsigned(seed_addr(r,j)%64)+i]=Byte(Quad(seq_for(j,r))>>(8*i));
            }
        }
        for(unsigned i=0;i<64;++i) {
            const Quad a=Quad(64)*beat+i;
            for(unsigned r=0;r<2;++r) if(a>=pc(r)&&a<pc(r)+4*image.size()) {
                const unsigned off=unsigned(a-pc(r));
                bytes[i]=Byte(firmware_word(r,off/4)>>(8*(off%4)));
            }
            if(a>=addr(0)&&a<addr(0)+30) bytes[i]=frame(0,unsigned(a)-addr(0));
        }
        return bytes;
    }
'''

BOOT_GUARD = r'''    void boot_guard_offer() {
        const unsigned p=boot_client;
        need(boot_owner&&!boot_expected&&!flights[p]&&!d.runtime_ready&&!d.lease_active&&d.boot_guard_active,
             "boot guard escaped its exclusively accepted source frame");
        const unsigned index=*boot_owner, beat=boot_beats[index];
        const bool write=boot_issued_write;
        const auto wr=write?provisioned(beat):Beat{};
        const unsigned tag=2*index+unsigned(!write);
        need(d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==unsigned(write)
             &&d.guard_strobe[p]==(write?~Quad(0):0)&&unpack<64>(d.guard_data[p])==wr,
             "shared boot guard request changed exact ordered full address, tag, image or phase");
        if(!bit(d.guard_req_ready,p))return;
        flights[p]=Flight{beat,tag,write,false,backing.at(beat),wr,false,false,std::nullopt};
        ++guard_transfers[p];
    }
    void boot_guard_return(const Flight& f) {
        need(boot_owner&&!boot_expected&&f.beat==boot_beats[*boot_owner]&&f.write==boot_issued_write
             &&!d.runtime_ready&&!d.lease_active,"boot terminal lost its own protected lease or exposed early runtime");
        const auto i=*boot_owner;
        if(f.write) {
            need(boot_committed==i&&boot_verified==i&&backing.at(f.beat)==provisioned(f.beat),
                 "true guarded boot WRITE not backed by admitted image and complete older readback");
            ++boot_committed;
            boot_issued_write=false;
            return;
        }
        need(boot_committed==i+1&&boot_verified==i&&f.old==provisioned(f.beat),
             "actual full boot readback had no exact preceding physical mapped WRITE");
        boot_owner.reset();
        if(++boot_verified==boot_beats.size()) expect_boot_receipt(0,std::nullopt);
    }
'''

INSTRUCTION = r'''    unsigned pc_index(unsigned r,Quad address) {
        need(address>=pc(r)&&address<pc(r)+4*image.size()&&(address&3)==0,
             "actual private I request left the verified same-role firmware image");
        return unsigned((address-pc(r))/4);
    }
    void instruction_guard_offer(const Member& m,unsigned r) {
        const unsigned p=first_i_client+r;
        need(m.admitted==1&&ip[r]&&!ip[r]->flush&&!flights[p]&&!ip[r]->media_paid
             &&d.runtime_ready&&d.lease_active,
             "guarded I offer was not backed by exact genuinely accepted role fetch");
        const unsigned beat=beat_of(ip[r]->address);
        const unsigned tag=i_token[r]&255u;
        need(d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==0
             &&d.guard_strobe[p]==0&&unpack<64>(d.guard_data[p])==Beat{}
             &&backing.at(beat)==provisioned(beat),
             "physical I request changed booted code, beat, role, complete lower tag or read-only shape");
        if(!bit(d.guard_req_ready,p))return;
        flights[p]=Flight{beat,tag,false,false,backing.at(beat),Beat{},false,false,std::nullopt};
        ++guard_transfers[p];++i_token[r];
    }
    void instruction_guard_return(const Member& m,unsigned r,const Flight& f) {
        need(m.admitted==1&&ip[r]&&!ip[r]->flush&&!ip[r]->media_paid&&f.beat==beat_of(ip[r]->address)&&!f.write,
             "matching I completion lacked original exact stock request debt");
        const unsigned off=unsigned(ip[r]->address%64);
        need(le(f.old,off,4)==firmware_word(r,pc_index(r,ip[r]->address)),
             "actual booted physical I beat did not contain expected selected encoded RV64 word");
        ip[r]->media_paid=true;
        ++i_guard_paid[r];
    }
    void instructions(Member* j,unsigned r) {
        need(bool(d.i_debt[r])==bool(ip[r]),"actual island native-I debt diverged from independently owed stock word");
        const bool flush=(d.i_req_attr[r]&1)!=0;
        if(d.i_req_valid[r]) {
            need(j&&j->admitted==1&&!d.i_req_write[r]&&!d.i_req_data[r],
                 "ownerless or non-native I fetch/fence on true stock path");
            if(flush) {
                need(flush_live[r]&&j->ack_accepted==1&&j->exit_returns==1&&!j->flush_i&&!flights[first_i_client+r]
                     &&d.i_req_strb[r]==1&&d.i_req_attr[r]==1&&d.i_req_addr[r]==0&&d.i_req_tag[r]==1,
                     "stock I port did not emit exact supported physical-owner L1-only local fence token");
            } else {
                need(d.i_req_strb[r]==15&&!d.i_req_attr[r]&&!(d.i_req_tag[r]&1),"malformed real stock instruction read");
                const auto i=pc_index(r,d.i_req_addr[r]);
                need(i<=exit_i&&i!=fail_i,"healthy actual firmware reached unexpected branch");
                if(i==wait_i)need(j->status_read==1&&!j->wakes,"real program fetched WAIT before located typed role");
                if(i==local_i)need(j->wait_write==1&&j->wakes==1&&j->tx_write==1,
                                  "genuine following LMEM instruction fetched before its own matched local wake");
            }
        }
        if(d.i_req_fire[r]){
            need(j&&!ip[r]&&d.i_req_valid[r]&&d.i_req_ready[r],"real P71 I admission duplicated or missed true stock edge");
            ip[r]=IRead{d.i_req_addr[r],d.i_req_tag[r],flush,false};++i_req;
            if(flush) ++j->flush_i;
        }
        if(d.i_rsp_valid[r]) {
            need(j&&ip[r]&&d.i_rsp_tag[r]==ip[r]->tag,
                 "actual P71 response does not preserve full original stock I tag");
            if(ip[r]->flush)
                need(!d.i_rsp_data[r]&&!ip[r]->media_paid&&!flights[first_i_client+r]&&flush_live[r],
                     "true local I fence incorrectly used guarded PHY opcode fetch");
            else
                need(ip[r]->media_paid&&d.i_rsp_data[r]==firmware_word(r,pc_index(r,ip[r]->address)),
                     "stock executed instruction not physically paid from same exact booted code beat");
        }
        if(d.i_rsp_fire[r]){
            if(ip[r]->flush) ++j->flush_i_return;
            else {
                const auto i=pc_index(r,ip[r]->address);
                ++j->pc_hits[i];
                if(ip[r]->address==exit_pc(r)) {
                    need(j->ack_accepted==1&&j->allow_exit&&!j->exit_returns,
                         "real resident exit word escaped retained held PHY completion");
                    ++j->exit_returns;
                }
            }
            ip[r].reset();++i_ret;
        }
    }
'''

MEDIA = r'''    void media(Job* job) {
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            need(cpl_owner[lane]&&flights[*cpl_owner[lane]]&&flights[*cpl_owner[lane]]->lower,
                 "physical reply did not belong to real accepted guard debt");
            auto& f=*flights[*cpl_owner[lane]];
            auto& n=*f.lower;
            need(n.cas&&!n.phy_paid&&n.token==d.phy_cpl_token[lane]&&(f.beat&1)==lane
                 &&!bit(d.phy_cpl_error,lane),"normal modeled PHY completion changed accepted token or channel");
            if(n.write) backing.at(f.beat)=f.replacement;
            n.phy_paid=true;
            cpl_owner[lane].reset();
        }
        if(d.native_rsp_valid) {
            Flight* f=nullptr;
            for(auto& item:flights) if(item&&item->lower&&item->lower->native_tag==d.native_rsp_tag) {
                need(!f,"native response tag was shared by two complete live cells");
                f=&*item;
            }
            need(f&&f->lower->phy_paid,"real controller response preceded currently owed physical reply");
            const auto n=*f->lower;
            need(bool(d.native_rsp_write)==n.write&&!d.native_rsp_error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==(n.write?Beat{}:f->old),
                 "controller response lost actual operation, tag or complete original code/image bytes");
            if(d.native_rsp_ready) {
                if(f->masked&&!n.write) f->prepared=true;
                else f->finished=true;
                f->lower.reset();
                ++native_retire;
            }
        }
        unsigned commits_now=0;
        for(unsigned p=0;p<physical_clients;++p) if(bit(d.guard_rsp_valid,p)) {
            auto& f=flights[p];
            need(f&&f->finished&&!f->lower&&d.guard_rsp_tag[p]==f->tag&&d.guard_rsp_op[p]==unsigned(f->write)
                 &&!bit(d.guard_rsp_error|d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==(f->write?Beat{}:f->old),
                 "one of eight clients received a changed or unearned original guard terminal");
            if(!bit(d.guard_rsp_ready,p)) continue;
            if(p==boot_client) {
                need(!job,"boot client still generated debt during mounted execution");
                boot_guard_return(*f);
            } else {
                need(job&&(boot_receipt==1&&boot_mounts==1),"runtime guard return had no actual mounted stock owner");
                auto& j=*job;
                if(p>=first_i_client) {
                    const unsigned r=p-first_i_client;
                    instruction_guard_return(j.member[r],r,*f);
                } else if(p<3) ++j.guard_done;
                else {
                    const unsigned r=p-3;
                    auto& m=j.member[r];
                    if(f->write) {
                        need(f->prepared&&ordinary_posted[r]&&m.firmware_out==1&&!m.backing_writes,
                             "partial D store lost its genuine old prep or retained stock source");
                        const auto& w=*ordinary_posted[r];
                        need(backing.at(f->beat)==f->replacement&&w.value==m.output(),
                             "ordinary store retired before exact clean physically merged full bytes");
                        recovered_output[j.index][r]=w.value;
                        ordinary_posted[r].reset();
                        ++paid_backing_stores; ++m.backing_writes; commits_now|=1u<<r;
                    } else {
                        need(dp[r]&&dp[r]->kind==ORDINARY&&!m.ordinary_returns&&!read_paid[r],
                             "D guarded READ did not match original complete stock tag and source lane");
                        const Quad a=seed_addr(r,j.index);
                        need(le(f->old,unsigned(a%64),8)==m.seq(),
                             "shared physically booted ordinary seed differed from full actual startup value");
                        read_paid[r]=true;
                    }
                }
            }
            f.reset();
            ++guard_returns[p];
        }
        need(d.ordinary_write_commit_pulse==commits_now,
             "D write signal not exclusively earned by a matched final clean real guard terminal");
        for(unsigned p=0;p<physical_clients;++p) if(bit(d.guard_req_valid,p)) record_guard_offer(job,p);
        if(d.native_req_valid) {
            Flight* f=nullptr;
            unsigned client=physical_clients;
            for(unsigned p=0;p<physical_clients;++p) if(flights[p]&&flights[p]->beat==d.native_req_beat
                &&!flights[p]->lower&&!flights[p]->finished) {
                need(!f,"native physical request had two accepted guard owners in disjoint fixture");
                f=&*flights[p];client=p;
            }
            need(f,"native request had no accepted eight-client beat debt");
            const bool write=f->write&&(!f->masked||f->prepared);
            need(bool(d.native_req_write)==write&&unpack<64>(d.native_req_data)==(write?f->replacement:Beat{}),
                 "actual native guarded request changed full qualified read/store data");
            if(d.native_req_ready) {
                if(f->masked&&!write) {
                    need(client==3||client==4,"nonordinary guard client attempted a masked read/merge");
                    ++masked_reads[client-3];
                }
                for(const auto& item:flights)
                    need(!item||!item->lower||item->lower->native_tag!=d.native_req_tag,"two live native tags were aliased");
                Stage n{};
                n.native_tag=d.native_req_tag;n.write=write;
                f->lower=n;
            }
        }
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3)continue;
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            Flight* f=nullptr;
            unsigned client=physical_clients;
            for(unsigned p=0;p<physical_clients;++p) if(flights[p]&&flights[p]->beat==beat&&flights[p]->lower
                &&!flights[p]->lower->cas&&flights[p]->lower->write==(op==3)) {
                need(!f,"physical CAS matched two lower debts");
                f=&*flights[p];client=p;
            }
            need(f,"physical CAS left true admitted address/direction/native debt");
            auto& n=*f->lower;
            n.cas=true;n.token=d.phy_cmd_token[lane];
            bool postpone=(client==3||client==4)&&n.write;
            if(client>=first_i_client) {
                const unsigned r=client-first_i_client;
                need(job&&ip[r]&&!ip[r]->flush&&!n.write,"actual I physical command lacks owning code read");
                const Quad a=ip[r]->address;
                postpone=(r==0&&hold_first_fetch&&a==pc(0))
                      ||(hold_wait_fetch[r]&&a==wait_pc(r))
                      ||(!job->member[r].allow_exit&&a==exit_pc(r));
            }
            n.due=postpone?never:cycles+3;
            if(n.write) {
                need(unpack<72>(d.phy_cmd_wcode[lane])==encode(f->replacement),
                     "full physical write SECDED disagreed with cold image or independently merged runtime beat");
                ++phy_writes;
            } else ++phy_reads;
        }
    }
'''

TICK = r'''    void tick() {
        need(cycles<24000,"bounded eight-client guarded boot and executing-pair fixture exceeded cycle budget");
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.boot_protocol_fault&&!d.phy_witness_fault
                 &&!d.memory_quarantined&&!d.boot_quarantined&&!d.instruction_quarantined&&!d.instruction_protocol_fault
                 &&!d.instruction_corrected_pulse&&!d.instruction_fault_valid&&!d.ordinary_protocol_fault
                 &&!d.ordinary_quarantined&&!d.ordinary_fault_valid&&!d.ordinary_corrected_pulse,
                 "unexpected product/runtime status in normal operation");
            for(unsigned r=0;r<2;++r) {
                need(bit(d.instruction_ingress_empty,r)==!d.i_req_valid[r],"real I empty ignored actual currently offered stock word");
                if(bit(d.instruction_owner_drained,r))
                    need(!d.i_req_valid[r]&&!d.i_rsp_valid[r]&&!ip[r]&&!flights[first_i_client+r],
                         "true I lease drain omitted an originally owed stock or physical response");
            }
            need(bool(d.boot_guard_active)==(bit(d.guard_req_valid,boot_client)||bool(flights[boot_client])),
                 "boot transport activity lost its true leased sixth-client offer or debt");
            if(d.runtime_ready)
                need(boot_mounts==1&&boot_receipt==1&&boot_verified==boot_beats.size()
                     &&cycles>boot_accept_cycle+1&&d.boot_mounted&&d.phy_platform_ready,
                     "runtime appeared before real host-qualified mount and its later quiet edge");
            if(!boot_mounts) {
                need(!d.submit_ready&&!d.host_bind_fire&&!d.lease_active&&!d.boot_write&&!d.boot_start
                     &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!(d.guard_req_valid&0xdf)
                     &&!d.publish_fire&&!d.raw_valid,
                     "real exec, ordinary or DXA path moved before boot image permission");
            }
            auto* j=active;
            boot_ingress();media(j);observe_boot();
            for(unsigned r=0;r<2;++r) {
                barrier(j?&j->member[r]:nullptr,r);
                instructions(j?&j->member[r]:nullptr,r);
            }
            if(j) {
                if(j->launches&&!j->terminal)
                    need(d.source_lease_valid&&d.source_lease_tag==j->epoch()&&bool(d.source_child_admitted)==bool(j->child),
                         "source identity changed while actual guarded child was active");
                if(d.publish_fire) {
                    need(boot_receipt==1&&boot_mounts==1&&!j->launches&&j->host==1
                         &&j->member[0].claimed==1&&j->member[1].claimed==1
                         &&j->member[0].expect_write==1&&j->member[1].expect_write==1,
                         "actual grouped P41 published before both executing cores applied genuine CLAIM and EXPECT");
                    ++j->launches;
                }
                banks(*j); transfer(*j); projection(*j);
            } else need(!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,
                        "stock/child physical work escaped actual accepted ownership");
            for(unsigned r=0;r<2;++r) data(j?&j->member[r]:nullptr,r);
            observe_owners(j);
        }
        d.clk=1; d.eval(); ++cycles; settle();
    }
'''

RUN = r'''    void run_job(Job& j) {
        begin_job(j);
        constexpr unsigned lead=0,peer=1;
        hold_wait_fetch[peer]=true;
        until([&]{return held_physical(first_i_client)&&j.member[peer].claimed==1;},
              "genuine code READ for role0 did not stay owed while role1 executed version/seed and CLAIM");
        for(unsigned k=0;k<hold;++k) {
            need(held_physical(first_i_client)&&ip[lead]&&ip[lead]->address==pc(lead)&&!d.i_rsp_valid[lead]
                 &&!bit(d.instruction_owner_drained,lead)&&!j.member[lead].pc_hits[0]
                 &&!j.member[lead].claim_sd&&j.member[peer].version==1&&j.member[peer].ordinary_returns==1
                 &&j.member[peer].claimed==1&&!j.launches&&!d.publish_fire,
                 "peer code/ordinary progress improperly completed still owed role0 code or group publication");
            ++first_fetch_hold;tick();
        }
        hold_first_fetch=false;
        flights[first_i_client]->lower->due=cycles+1;
        until([&]{return j.launches==1;},"both genuinely executing stock role images did not CLAIM/EXPECT");
        until([&]{return held_physical(first_i_client+peer)&&ip[peer]&&ip[peer]->address==wait_pc(peer)
                        &&!ip[peer]->flush&&j.member[peer].status_read==1;},
              "true peer WAIT opcode did not reach separately retained shared-PHY lower response");
        own_success(j,lead);finish_member(j,lead);
        for(unsigned k=0;k<hold;++k){
            need(j.member[lead].member_done==1&&j.member[lead].wakes==1&&!j.member[peer].waiter
                 &&!j.member[peer].member_done&&held_physical(first_i_client+peer)&&ip[peer]
                 &&ip[peer]->address==wait_pc(peer)&&!d.i_rsp_valid[peer]&&!bit(d.instruction_owner_drained,peer)
                 &&!bit(d.tile_ipath_idle,peer)&&bit(d.tile_sealed,lead)&&!bit(d.tile_sealed,peer)
                 &&!d.raw_valid&&!d.submit_ready&&d.member_lease[0]&&d.member_lease[1],
                 "one actual role did not complete independently of the other retained genuine code response");
            ++j.member[lead].peer_held;tick();
        }
        hold_wait_fetch[peer]=false;
        flights[first_i_client+peer]->lower->due=cycles+1;
        own_success(j,peer);finish_member(j,peer);
        until([&]{return d.raw_valid;},"true both-member host receipt not available");
        for(unsigned k=0;k<hold;++k) {
            need(d.raw_valid&&!d.submit_ready&&!d.group_retire_fire&&d.member_lease[0]&&d.member_lease[1],
                 "one-sided success reclaim before actual host receipt acceptance");
            tick();
        }
        d.raw_ready=1; until([&]{return j.raw==1;},"held original and both typed runtime records not accepted");d.raw_ready=0;
        until([&]{return j.group_retires==1&&!d.lease_active&&!d.member_lease[0]&&!d.member_lease[1];},
              "actual host-accepted success did not atomically reclaim both code/DXA owners");
        for(unsigned r=0;r<2;++r) {
            const auto& m=j.member[r];
            need(m.admitted==1&&m.claimed==1&&m.posted==1&&m.expect_write==1&&m.arrival_write==1
                 &&m.version==1&&m.empty_polls>0&&m.seq_read==1&&m.status_read==1&&m.firmware_out==1
                 &&m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
                 &&m.ordinary_loads==1&&m.ordinary_returns==1&&m.backing_writes==1&&m.flush_i==1&&m.flush_d==1
                 &&m.flush_i_return==1&&m.flush_d_return==1&&m.dcr_receipts==1&&m.held_flush==hold
                 &&recovered_output[j.index][r]==m.output()&&!ordinary_posted[r]
                 &&!ip[r]&&!dp[r]&&!local_tag[r]&&m.wait_write==1&&m.tx_write==1&&m.wakes==1
                 &&m.local_returns==1&&m.stalled==hold&&m.pc_hits[0]==1&&m.pc_hits[5]==1&&m.pc_hits[13]==1
                 &&m.pc_hits[wait_i]==1&&m.pc_hits[local_i]==1&&m.pc_hits[exit_i]==1
                 &&bit(d.instruction_owner_drained,r),
                 "exact role-specific firmware, local wake, DCR and physical readback did not reconcile");
        }
        need(j.host==1&&j.launches==1&&j.raw==1&&j.physical_events==5&&j.results==3&&j.relays==3
             &&j.n_banks==12&&j.commits==j.n_banks&&j.guard==9&&j.guard_done==9
             &&j.group_retires==1&&j.member[lead].peer_held==hold&&j.boot_words==20&&j.boot_starts==1
             &&!j.error_retained_at_bank,"genuine common stock/DXA ledgers did not close");
        active=nullptr;
    }
    void cold_boot() {
        boot_identity=0x72a1008bu;
        d.clk=0;d.reset=1;d.phy_platform_ready=0;
        d.boot_start_valid=0;d.boot_start_id=boot_identity;d.boot_data_valid=0;
        d.boot_data_id=boot_identity;d.boot_data_addr=0;pack(d.boot_stream_data,Beat{});
        d.boot_rsp_ready=0;
        d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;d.ordinary_fault_ready=0;
        for(unsigned r=0;r<2;++r) {
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.submit_seq[r]=0;d.submit_phase[r]=0;d.txbar_allow[r]=0;d.program_ack_allow[r]=0;
            d.owner_drain_allow[r]=0;d.drain_epoch[r]=0;d.drain_seq[r]=0;d.board_attest[r]=3;
        }
        initialize_media(); // explicit cold sentinels only, not the actual instruction or input words.
        step(6);d.reset=0;tick();
        need(!d.runtime_ready&&!d.boot_mounted&&!d.boot_rsp_valid,"cold stock pair was already mounted");
        offer(0);
        d.boot_start_valid=1;settle();
        for(unsigned k=0;k<hold;++k) {
            need(!d.boot_start_ready&&!d.boot_data_ready&&!d.submit_ready&&!d.runtime_ready&&!d.lease_active
                 &&!d.guard_req_valid&&!d.boot_mount_fire,"cold platform had not yet qualified ordinary startup");
            ++cold_refused;tick();
        }
        d.phy_platform_ready=1;settle();
        until([&]{return boot_started;},"real qualified legal boot did not start");
        d.boot_start_valid=0;
        for(unsigned i=0;i<boot_beats.size();++i) {
            d.boot_data_valid=1;d.boot_data_id=boot_identity;d.boot_data_addr=64*boot_beats[i];
            pack(d.boot_stream_data,provisioned(boot_beats[i]));settle();
            until([&]{return boot_used==i+1;},"real normal boot stream could not transfer exact next owner frame");
        }
        d.boot_data_valid=0;settle();
        until([&]{return bool(d.boot_rsp_valid);},"complete real image did not produce a boot receipt");
        const BootRecord want{boot_identity,0,0,unsigned(boot_beats.size()),unsigned(boot_beats.size()),false};
        for(unsigned k=0;k<hold;++k) {
            need(d.boot_rsp_valid&&boot_outputs()==want&&!d.boot_mounted&&!d.boot_mount_fire&&!d.runtime_ready
                 &&!d.submit_ready&&!d.host_bind_fire&&!d.guard_req_valid&&!d.lease_active,
                 "held true readback receipt began executing the stock pair before actual acceptance");
            tick();
        }
        for(unsigned beat:boot_beats)
            need(backing.at(beat)==provisioned(beat),"code, ordinary seed or LZ4 frame escaped true physical boot provisioning");
        need(backing.at(6)==cold_backing(6)&&backing.at(7)==cold_backing(7)
             &&guard_transfers[boot_client]==2*boot_beats.size()&&guard_returns[boot_client]==2*boot_beats.size(),
             "complete stock runtime saw unowned metadata initialization or unpaid real boot medium");
        d.boot_rsp_ready=1;settle();
        need(d.boot_mount_fire&&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire,
             "real still-qualified boot receipt did not precede runtime on a separate edge");
        tick();
        d.boot_rsp_ready=0;d.submit_valid=0;settle();
        need(boot_receipt==1&&boot_mounts==1&&d.boot_mounted&&!d.runtime_ready&&!d.lease_active,
             "boot transfer did not preserve the independently registered following runtime handoff");
        until([&]{return d.runtime_ready&&d.submit_ready&&d.bind_ranges_ok;},"mounted healthy stock pair never opened qualified runtime");
        need(cycles>boot_accept_cycle+1,"runtime readiness reused the real mount edge");
        ++live_handoffs;
    }
public:
    void run() {
        cold_boot();
        // The same actual client-5 storage remains; no reset or code/data reseed.
        run_job(jobs[0]);
        const auto& j=jobs[0];
        const unsigned fetches=i_guard_paid[0]+i_guard_paid[1];
        need(boot_starts_total==1&&boot_frames_total==boot_beats.size()&&boot_receipts_total==1&&mounts_total==1
             &&live_handoffs==1&&guard_transfers==guard_returns&&guard_transfers[5]==2*boot_beats.size()
             &&guard_transfers[0]==2&&guard_transfers[1]==2&&guard_transfers[2]==5
             &&guard_transfers[3]==2&&guard_transfers[4]==2
             &&guard_transfers[first_i_client]==i_guard_paid[0]&&guard_transfers[first_i_client+1]==i_guard_paid[1]
             &&i_guard_paid[0]>=29&&i_guard_paid[1]>=29&&i_req==i_ret&&i_ret==fetches+2
             &&d_req==d_ret&&phy_reads==fetches+35&&phy_writes==28&&native_retire==fetches+63
             &&paid_backing_stores==2&&masked_reads==std::array<unsigned,2>{1,1}
             &&cold_refused==hold&&boot_waits>hold&&receipt_waits>=hold&&first_fetch_hold==hold&&exit_hold==2*hold
             &&j.commits==12&&j.group_retires==1&&d.runtime_ready&&d.boot_mounted,
             "normal physical boot/stock fetch/ordinary/DXA/retirement accounts did not close");
        for(unsigned beat:boot_beats) if(beat>=0x1400)
            need(backing.at(beat)==provisioned(beat),"normally executing code or immutable data was modified");
        need(backing.at(6)==descriptor(0,0)&&backing.at(7)==descriptor(0,1),
             "production metadata writer did not use its real separate valid descriptor grant");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_exec_tile checks="<<checks<<" cycles="<<cycles
            <<" boots="<<boot_starts_total<<" boot_frames="<<boot_frames_total<<" boot_receipts="<<boot_receipts_total
            <<" mounts="<<mounts_total<<" registered_handoffs="<<live_handoffs<<" boot_guard="<<guard_transfers[5]
            <<" i_guard0="<<i_guard_paid[0]<<" i_guard1="<<i_guard_paid[1]<<" real_stock_i_reads="<<fetches
            <<" first_code_hold="<<first_fetch_hold<<" peer_wait_code_hold="<<j.member[0].peer_held<<" exit_code_hold="<<exit_hold
            <<" own_ordinary_reads="<<ordinary_guard_read[0]+ordinary_guard_read[1]<<" own_ordinary_stores="<<paid_backing_stores
            <<" validated_local_i_flushes="<<j.member[0].flush_i_return+j.member[1].flush_i_return
            <<" validated_local_d_flushes="<<j.member[0].flush_d_return+j.member[1].flush_d_return
            <<" dcr_receipts="<<j.member[0].dcr_receipts+j.member[1].dcr_receipts
            <<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
            <<" stock_wakes="<<j.member[0].wakes+j.member[1].wakes
            <<" stock_lmem_loads="<<j.member[0].local_returns+j.member[1].local_returns
            <<" stock_sram_commits="<<j.commits<<" group_retires="<<j.group_retires
            <<" held_boot_receipts="<<receipt_waits<<" held_boot_input="<<boot_waits
            <<" held_d_store_certificates="<<unpaid_write_drain_hold<<" withheld_control_certificates="<<retained_board_post<<"\n";
        d.final();
    }
'''

def cplusplus(c):
    c = c.replace(OLD, NEW)
    c = exact(c, "// Actual P70 production tile. Cold firmware seeds and raw payload arrive through shared boot client 5.",
              "// Actual P72 exec tile. Two immutable firmware images, ordinary seeds and payload arrive through boot client 5.")
    c = exact(c, "constexpr Quad pc=0x20000;", "constexpr Quad pc(unsigned r){return r?0x50140:0x50000;}")
    c = exact(c, "constexpr Quad wait_pc=pc+4*wait_i, local_pc=pc+4*local_i, exit_pc=pc+4*exit_i;", """\
constexpr Quad wait_pc(unsigned r){return pc(r)+4*wait_i;}
constexpr Quad local_pc(unsigned r){return pc(r)+4*local_i;}
constexpr Quad exit_pc(unsigned r){return pc(r)+4*exit_i;}""")
    c = exact(c, "constexpr unsigned physical_clients=6, boot_client=5;",
              "constexpr unsigned physical_clients=8, boot_client=5, first_i_client=6;")
    c = exact(c, """constexpr std::array<unsigned,12> boot_beats{{
    0xc00,0xc01,0xc02,0xc03, 0xc40,0xc41,0xc42,0xc43, 0x14,0x15,0x16,0x17
}};""", """\
constexpr std::array<unsigned,24> boot_beats{{
    0xc00,0xc01,0xc02,0xc03, 0xc40,0xc41,0xc42,0xc43,
    0x1400,0x1401,0x1402,0x1403,0x1404,0x1405,0x1406,0x1407,
    0x1408,0x1409,0x140a,0x140b,0x140c,0x140d,0x140e,0x140f
}};
static_assert((beat_of(pc(0))&1)==0&&(beat_of(pc(1))&1)==1);""")
    c = exact(c, "constexpr unsigned addr(unsigned j){return 0x534+j*0x80;}",
              "constexpr unsigned addr(unsigned j){return 0x50274+j*0x80;}")
    c = exact(c, "addr(0)+reads[2].off==0x540&&addr(1)+reads[2].off==0x5c0",
              "addr(0)+reads[2].off==0x50280&&addr(1)+reads[2].off==0x50300")
    c = exact(c, "struct Slice {unsigned off, size;};", """\
constexpr Word firmware_word(unsigned r,unsigned i) {
    if(i==5) return (Word(ordinary_base(r)) & 0xfffff000u)|0xe37u;
    if(i==9) return ld(8,29,seed_imm(r));
    if(i==13 && r) return 0x50000693u;
    if(i==28) return sd(12,28,sink_imm(r));
    if(i==30) return sd(10,28,sink_imm(r));
    if(i==34) return sd(12,28,sink_imm(r));
    return image[i];
}
static_assert(image.size()*4<=256&&firmware_word(0,5)!=firmware_word(1,5)
              &&firmware_word(0,13)!=firmware_word(1,13));
struct Slice {unsigned off, size;};""")
    c = exact(c, "    d[8]=Byte(addr(j)); d[9]=Byte(addr(j)>>8);",
              "    for(unsigned i=0;i<8;++i) d[8+i]=Byte(Quad(addr(j))>>(8*i));")
    c = span(c, "Beat memory(unsigned beat)", "Code encode(", "")
    c = exact(c, "enum class Cut {normal, seed_read, final_write};\n"
                 "enum class BootCut {normal, final_write, compare, unsolicited_phy, platform_lost};\n", "")
    c = exact(c, "    unsigned beat, tag;\n    bool write, error, masked;\n",
              "    unsigned beat, tag;\n    bool write, masked;\n")
    c = exact(c, "    bool invert_readback=false;\n", "")
    c = exact(c, "    bool write=false, error=false, cas=false, phy_paid=false;",
              "    bool write=false, cas=false, phy_paid=false;")
    c = exact(c, "struct Receipt {unsigned role, op, port; Quad tag, byte_addr;};\n", "")
    c = exact(c, "    Cut cut=Cut::normal;\n    BootCut boot_cut=BootCut::normal;\n", "")
    c = exact(c, "    unsigned unsolicited_phy_total=0,boot_write_errors=0,boot_compare_errors=0,live_handoffs=0,boot_refills=0;",
              "    unsigned live_handoffs=0,first_fetch_hold=0,exit_hold=0;")
    c = exact(c, "    bool boot_started=false,boot_issued_write=true,inject_unowned_phy=false,scope_unowned_seen=false;",
              "    bool boot_started=false,boot_issued_write=true,hold_first_fetch=true;")
    c = exact(c, "    std::optional<Receipt> expected_fault;\n", "")
    c = exact(c, "    unsigned guard_overlap=0, refused_ranges=0, cold_refused=0, fault_samples=0, unpaid_write_drain_hold=0;\n"
                 "    unsigned seed_faults=0, final_write_faults=0, dxa_tail_faults=0, fault_receipts=0;",
              "    unsigned cold_refused=0,unpaid_write_drain_hold=0;\n"
              "    std::array<unsigned,2> i_token{},i_guard_paid{};")
    c = exact(c, "    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,phy_errors=0,native_retire=0;",
              "    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,native_retire=0;")
    c = exact(c, "    unsigned blocked_fresh=0, retained_board_post=0, refused_old_certificate=0, paid_backing_stores=0;",
              "    unsigned retained_board_post=0,paid_backing_stores=0;")
    c = exact(c, "    std::array<bool,2> receptive{};\n", "")
    c = exact(c, "    struct IRead {Quad address, tag; unsigned due; bool flush;};",
              "    struct IRead {Quad address,tag; bool flush,media_paid;};")
    c = exact(c, '" boot="+std::to_string(unsigned(boot_cut))+\n            "/"+std::to_string(boot_used)',
              '" boot="+std::to_string(boot_used)')
    c = exact(c, "d.clk=0; drive_phy(); drive_i(0); drive_i(1); d.eval();", "d.clk=0; drive_phy(); d.eval();")
    c = span(c, "    Beat provisioned(unsigned beat)", "    Beat cold_backing(", PROGRAM)
    c = span(c, "    Beat delivered_read(", "    void expect_boot_receipt(", "")
    c = span(c, "    void boot_guard_offer()", "    BootRecord boot_outputs()", BOOT_GUARD)
    c = exact(c, """        const bool allowed=taking&&boot_expected&&boot_expected->status==0&&d.phy_platform_ready
                         &&!(d.phy_witness_fault)&&!scope_unowned_seen&&!inject_unowned_phy;""", """\
        const bool allowed=taking&&boot_expected&&boot_expected->status==0&&d.phy_platform_ready
                         &&!d.phy_witness_fault;""")
    c = exact(c, ' d.phy_cpl_error|=unsigned(n.error)<<lane;', '', 1)
    c = exact(c, '                if(!n.write) v=encode(delivered_read(f));', '                if(!n.write) v=encode(f.old);')
    c = span(c, "            if(inject_unowned_phy&&lane==0) {\n                need(!cpl_owner[lane],\"fixture injection attempted to replace a genuine PHY reply\");", "            pack(d.phy_cpl_rcode[lane],v);", "")
    c = exact(c, """        need(job&&d.runtime_ready&&boot_receipt==1&&boot_mounts==1,
             "runtime client entered shared guard before actual counted physical boot handoff");
        auto& j=*job;""", """\
        need(job&&d.runtime_ready&&boot_receipt==1&&boot_mounts==1,
             "runtime client entered shared guard before actual counted physical boot handoff");
        if(p>=first_i_client) {
            instruction_guard_offer(job->member[p-first_i_client],p-first_i_client);
            return;
        }
        auto& j=*job;""")
    c = exact(c, "bool wr=false, error=false, masked=false;", "bool wr=false, masked=false;")
    c = exact(c, "wr=i<2; error=j.media_error()&&i==6;", "wr=i<2;")
    c = exact(c, "                error=cut==Cut::final_write&&r==0;\n", "")
    c = exact(c, "                error=cut==Cut::seed_read&&r==0;\n", "")
    c = exact(c, "flights[p]=Flight{beat,tag,wr,error,masked,old,replacement,false,false,std::nullopt};",
              "flights[p]=Flight{beat,tag,wr,masked,old,replacement,false,false,std::nullopt};")
    c = span(c, "    void media(Job* job)", "    void banks(Job& j)", MEDIA)
    c = span(c, "    unsigned pc_index(Quad address)", "    unsigned d_port(", INSTRUCTION)
    c = exact(c, "ip[r]->address==exit_pc,", "ip[r]->address==exit_pc(r),")
    c = exact(c, "ip[r]->address==exit_pc;},", "ip[r]->address==exit_pc(r)&&held_physical(first_i_client+r);},")
    c = exact(c, "ip[r]->address==exit_pc\n                 &&d.core_busy[r]", """\
ip[r]->address==exit_pc(r)
                 &&held_physical(first_i_client+r)&&!bit(d.instruction_owner_drained,r)&&d.core_busy[r]""".rstrip())
    c = exact(c, """        m.allow_exit=true;
        start_dcr_with_store_owed(j,r);""", """\
        m.allow_exit=true;
        flights[first_i_client+r]->lower->due=cycles+1;
        start_dcr_with_store_owed(j,r);""")
    c = exact(c, "&&d.core_busy[r],\"ACK alone released still-resident actual exit transport\");tick();",
              "&&d.core_busy[r],\"ACK alone released still-resident actual exit transport\");++exit_hold;tick();")
    c = exact(c, "?Word(pc):i==4?", "?Word(pc(r)):i==4?")
    c = exact(c, "d.kmu_pc[r]==pc&&d.kmu_entry[r]==pc", "d.kmu_pc[r]==pc(r)&&d.kmu_entry[r]==pc(r)")
    c = exact(c, "&&d.board_attest[r]==7&&bit(d.ordinary_owner_drained,r)",
              "&&d.board_attest[r]==3&&bit(d.instruction_owner_drained,r)&&bit(d.ordinary_owner_drained,r)")
    c = exact(c, "need(!d.memory_quarantined&&bit(d.ordinary_owner_drained,r)&&m",
              "need(!d.memory_quarantined&&bit(d.instruction_owner_drained,r)&&bit(d.ordinary_owner_drained,r)&&m")
    c = span(c, "    void tick()", "    void dcr(", TICK)
    c = exact(c, "!flights[r+3]->lower->error", "flights[r+3]->lower->write")
    c = exact(c, "flights[r+3]->lower->write&&flights[r+3]->lower->write", "flights[r+3]->lower->write")
    c = exact(c, "        d.board_attest[r]=2;  // DMA is empty; new I/control operations became owed.",
              "        d.board_attest[r]=1;  // DMA is empty; control operation became owed.")
    c = exact(c, "        d.board_attest[r]=3;settle();", "        d.board_attest[r]=1;settle();")
    c = exact(c, "d.board_attest[r]=7", "d.board_attest[r]=3", 4)
    c = exact(c, "All three *nonordinary* trusted facts", "Both *external* trusted facts")
    c = exact(c, "There\n        // is no board D-ready or board D-retired pin in this fixture.",
              "The\n        // I and D paths owe only their own actual shared-guard transports.")
    c = span(c, "        d.drain_seq[r]=m.seq()^0x10000u;", "        until([&]{return d.owner_drain_eligible[r];}", "")
    c = exact(c, "        receptive[r]=true;\n", "")
    c = exact(c, "        receptive[r]=false;d.txbar_allow[r]=1;", "        d.txbar_allow[r]=1;")
    c = exact(c, "&&d.i_req_ready[r]&&d.mailbox_receptive[r]", "&&d.i_req_ready[r]&&bit(d.instruction_owner_drained,r)&&d.mailbox_receptive[r]")
    c = exact(c, """        for(unsigned r=0;r<2;++r){
            d.board_attest[r]=0;d.submit_seq[r]^=0x01000000u;d.submit_phase[r]^=1;
        }
        d.submit_case=(j.index+1)%3;d.submit_epoch^=0x80000000u;""", """\
        for(unsigned r=0;r<2;++r) d.board_attest[r]=0;""")
    c = span(c, "    void run_job(Job& j)", "};\n}\nint main", RUN)
    c = c.replace("board I flush", "stock I flush").replace("board I/D/DMA idle", "stock I/D/DMA idle")
    for stale in ("BootCut", "expected_fault", "inject_unowned_phy", "prepared_payload_alias", "drive_i(", "check_runtime_ranges",
                  "run_seed_fault", "d.i_rsp_data[r]=x."):
        if stale in c:
            raise ValueError(f"stale P70-only instruction test path: {stale}")
    if re.search(r"\bd\.i_(?:req_ready|rsp_valid|rsp_tag|rsp_data)\[[^\]]+\]\s*=(?!=)", c):
        raise ValueError("C++ fixture still directly drives a passive stock I field")
    return c

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("p70_generated", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--sv-only", action="store_true")
    args = cli.parse_args()
    sv = systemverilog(pinned(args.p70_generated / SV, SV_SHA))
    cpp = None if args.sv_only else cplusplus(pinned(args.p70_generated / CPP, CPP_SHA))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / ("tb_" + NEW + "_top.sv")).write_text(sv, encoding="utf-8", newline="\n")
    if cpp is not None:
        (args.output / ("tb_" + NEW + ".cpp")).write_text(cpp, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
