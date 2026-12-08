#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive only the paired runtime I-media DV from the byte-exact P72 fixture.

Run: derive_p73_role_pair_exec_media_dv.py P72_FIXTURE_DIR FRESH_OUTPUT_DIR
With --check, verify and report in memory without creating any files.
The stock design, original P72 fixture, and original build inputs are untouched.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P72_SOURCE = "c67139bd0bbc7ac3ec91540aa353faeb842b625d"
P72_TREE = "658cabfd6c32d02e0392b480886e097da6c3fe0c"
TOP = "tb_dxa_v2_rv64_guarded_role_pair_exec_tile"
INPUTS = {
    f"{TOP}_top.sv": "fc9a044eabfd0bad283e347a0ddadd937e2204bbbac29280ed5dc8553f999dd4",
    f"{TOP}.cpp": "c103e43fe9250e9e15ae565b2dbe66d2bc019fbd6ba29eef2e2a5487a746501f",
}


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"fixture anchor is not unique: {old.splitlines()[0]!r}")
    return text.replace(old, new, 1)


def derive_sv(sv: str) -> str:
    # Only new driven pin is the real product's existing diagnostic credit.
    sv = replace_once(
        sv,
        "    output wire [1:0] instruction_fault_valid,\n",
        "    output wire [1:0] instruction_fault_valid,\n"
        "    input wire [1:0] instruction_fault_ready,\n",
    )
    return replace_once(
        sv, ".instruction_fault_ready('1)", ".instruction_fault_ready",
    )


def derive_cpp(cpp: str) -> str:
    def edit(old: str, new: str) -> None:
        nonlocal cpp
        cpp = replace_once(cpp, old, new)

    edit(
        "// Stock suppliers, paired engine, mailbox and SRAM commits are passive traces.",
        "// P73 reuses the same healthy prefix, then one real held instruction READ fails.\n"
        "// Stock suppliers, paired engine, mailbox and SRAM commits are passive traces.",
    )
    edit(
        "constexpr unsigned physical_clients=8, boot_client=5, first_i_client=6;",
        "constexpr unsigned physical_clients=8, boot_client=5, first_i_client=6;\n"
        "constexpr unsigned survivor=0, victim=1;\n"
        "constexpr unsigned good_i=first_i_client+survivor, bad_i=first_i_client+victim;\n"
        "constexpr unsigned victim_mask=1u<<victim;\n"
        "static_assert(exit_pc(survivor)==0x50080 && wait_pc(victim)==0x501a8);",
    )
    edit(
        "    std::array<std::optional<IRead>,2> ip;",
        """    std::array<std::optional<IRead>,2> ip;
    struct AcceptedCode {
        Quad address=0,stock_tag=0;
        unsigned guard_tag=0,native_tag=0,phy_token=0;
        unsigned phy=0,native=0,guard=0,stock=0;
    };
    std::array<AcceptedCode,2> cut_code{};
    bool cut_armed=false;
    unsigned fault_held=0,fault_taken=0,closed_tail=0;
    AcceptedCode* designated_code(unsigned client) {
        return cut_armed&&client>=first_i_client&&client<physical_clients
            ? &cut_code[client-first_i_client] : nullptr;
    }""",
    )
    edit(
        """                d.phy_cpl_token[lane]=n.token;
                if(!n.write) v=encode(f.old);""",
        """                d.phy_cpl_token[lane]=n.token;
                if(!n.write) v=encode(f.old);
                // Use the existing recorded CAS token and real prepared codeword.
                // Only its ordinary media-error bit changes for the selected READ.
                if(cut_armed&&*cpl_owner[lane]==bad_i) d.phy_cpl_error|=1u<<lane;""",
    )
    edit(
        """            auto& f=*flights[*cpl_owner[lane]];
            auto& n=*f.lower;
            need(n.cas&&!n.phy_paid&&n.token==d.phy_cpl_token[lane]&&(f.beat&1)==lane
                 &&!bit(d.phy_cpl_error,lane),"normal modeled PHY completion changed accepted token or channel");
            if(n.write) backing.at(f.beat)=f.replacement;""",
        """            const unsigned client=*cpl_owner[lane];
            auto& f=*flights[client];
            auto& n=*f.lower;
            const bool failed=cut_armed&&client==bad_i;
            need(n.cas&&!n.phy_paid&&n.token==d.phy_cpl_token[lane]&&(f.beat&1)==lane
                 &&bit(d.phy_cpl_error,lane)==failed,
                 "modeled PHY completion changed accepted full token, channel or selected media status");
            if(auto* q=designated_code(client)) {
                const auto& stock=ip[client-first_i_client];
                need(!n.write&&!q->phy&&lane==0&&f.beat==beat_of(q->address)&&f.tag==q->guard_tag
                     &&n.native_tag==q->native_tag&&n.token==q->phy_token
                     &&stock&&stock->address==q->address&&stock->tag==q->stock_tag
                     &&!stock->flush&&!stock->media_paid&&f.old==provisioned(f.beat)
                     &&unpack<72>(d.phy_cpl_rcode[lane])==encode(f.old),
                     "paired cut PHY READ was not the originally accepted physical request with exact boot bytes");
                need(failed ? (d.runtime_ready&&!d.memory_quarantined)
                            : (!d.runtime_ready&&d.memory_quarantined&&cut_code[victim].guard==1),
                     "peer old READ did not settle strictly after the failed guard cut closed runtime");
                ++q->phy;
            }
            if(n.write) backing.at(f.beat)=f.replacement;""",
    )
    edit(
        """            Flight* f=nullptr;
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
                if(f->masked&&!n.write) f->prepared=true;""",
        """            Flight* f=nullptr;
            unsigned client=physical_clients;
            for(unsigned p=0;p<physical_clients;++p) {
                auto& item=flights[p];
                if(item&&item->lower&&item->lower->native_tag==d.native_rsp_tag) {
                    need(!f,"native response tag was shared by two complete live cells");
                    f=&*item;client=p;
                }
            }
            need(f&&f->lower->phy_paid,"real controller response preceded currently owed physical reply");
            const auto n=*f->lower;
            const bool failed=cut_armed&&client==bad_i;
            need(bool(d.native_rsp_write)==n.write&&bool(d.native_rsp_error)==failed&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==((n.write||failed)?Beat{}:f->old),
                 "controller response lost real operation, tag, media error or complete original code/image bytes");
            auto* q=designated_code(client);
            if(q)
                need(q->phy==1&&!q->native&&n.native_tag==q->native_tag
                     &&n.token==q->phy_token&&f->beat==beat_of(q->address),
                     "paired cut native terminal was not the once-paid full PHY token");
            if(d.native_rsp_ready) {
                if(q) ++q->native;
                if(f->masked&&!n.write) f->prepared=true;""",
    )
    edit(
        """            auto& f=flights[p];
            need(f&&f->finished&&!f->lower&&d.guard_rsp_tag[p]==f->tag&&d.guard_rsp_op[p]==unsigned(f->write)
                 &&!bit(d.guard_rsp_error|d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==(f->write?Beat{}:f->old),
                 "one of eight clients received a changed or unearned original guard terminal");""",
        """            auto& f=flights[p];
            const bool failed=cut_armed&&p==bad_i;
            need(f&&f->finished&&!f->lower&&d.guard_rsp_tag[p]==f->tag&&d.guard_rsp_op[p]==unsigned(f->write)
                 &&bit(d.guard_rsp_error,p)==failed&&!bit(d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==((f->write||failed)?Beat{}:f->old),
                 "one of eight clients received a changed or unearned original guard terminal");""",
    )
    edit(
        """                    const unsigned r=p-first_i_client;
                    instruction_guard_return(j.member[r],r,*f);""",
        """                    const unsigned r=p-first_i_client;
                    if(auto* q=designated_code(p)) {
                        need(q->native==1&&!q->guard&&f->tag==q->guard_tag
                             &&f->beat==beat_of(q->address)&&ip[r]
                             &&ip[r]->address==q->address&&ip[r]->tag==q->stock_tag&&!ip[r]->media_paid,
                             "paired cut guard terminal lost full tag, original code address or native payment");
                        ++q->guard;
                    }
                    if(!failed) instruction_guard_return(j.member[r],r,*f);
                    else need(r==victim&&!d.i_rsp_valid[r]&&!d.i_rsp_fire[r],
                              "the actual matched failed READ fabricated a stock instruction response");""",
    )
    edit(
        """        need(bool(d.i_debt[r])==bool(ip[r]),"actual island native-I debt diverged from independently owed stock word");
        const bool flush=(d.i_req_attr[r]&1)!=0;""",
        """        need(bool(d.i_debt[r])==bool(ip[r]),"actual island native-I debt diverged from independently owed stock word");
        auto* q=designated_code(first_i_client+r);
        if(q) {
            need(!d.i_req_fire[r],"cut unexpectedly accepted another stock I request");
            if(r==victim)
                need(!d.i_rsp_valid[r]&&!d.i_rsp_fire[r],"the failed stock word or a surrogate fence was offered upstream");
        }
        const bool flush=(d.i_req_attr[r]&1)!=0;""",
    )
    edit(
        """        if(d.i_rsp_fire[r]){
            if(ip[r]->flush) ++j->flush_i_return;""",
        """        if(d.i_rsp_fire[r]){
            if(q) {
                need(r==survivor&&!q->stock&&q->guard==1&&d.memory_quarantined&&!d.runtime_ready
                     &&ip[r]&&ip[r]->address==q->address&&ip[r]->tag==q->stock_tag&&!ip[r]->flush,
                     "stock accepted something other than the exact old peer EXIT after quarantine");
                ++q->stock;
            }
            if(ip[r]->flush) ++j->flush_i_return;""",
    )
    edit(
        """                 &&!d.memory_quarantined&&!d.boot_quarantined&&!d.instruction_quarantined&&!d.instruction_protocol_fault
                 &&!d.instruction_corrected_pulse&&!d.instruction_fault_valid&&!d.ordinary_protocol_fault""",
        """                 &&!d.boot_quarantined&&!d.instruction_protocol_fault
                 &&!d.instruction_corrected_pulse&&!d.ordinary_protocol_fault""",
    )
    edit(
        """            boot_ingress();media(j);observe_boot();""",
        """            observe_instruction_cut(); // Before this edge's media() updates the independent debt ledger.
            boot_ingress();media(j);observe_boot();""",
    )
    edit(
        "    void run_firmware_to_posted_exit(Job& j,unsigned r) {",
        "    void hold_firmware_at_posted_exit(Job& j,unsigned r) {",
    )
    edit(
        """        m.allow_exit=true;
        flights[first_i_client+r]->lower->due=cycles+1;
        start_dcr_with_store_owed(j,r);""",
        """    }
    void run_firmware_to_posted_exit(Job& j,unsigned r) {
        hold_firmware_at_posted_exit(j,r);
        j.member[r].allow_exit=true;
        flights[first_i_client+r]->lower->due=cycles+1;
        start_dcr_with_store_owed(j,r);""",
    )
    edit(
        "    void run_job(Job& j) {\n        begin_job(j);",
        "    void run_to_held_peer_wait(Job& j) {\n        begin_job(j);",
    )
    edit(
        "        own_success(j,lead);finish_member(j,lead);",
        """    }
    void run_job(Job& j) {
        run_to_held_peer_wait(j);
        constexpr unsigned lead=0,peer=1;
        own_success(j,lead);finish_member(j,lead);""",
    )
    edit(
        """        d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;d.ordinary_fault_ready=0;""",
        """        d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;d.ordinary_fault_ready=0;
        d.instruction_fault_ready=0;""",
    )

    start = "public:\n    void run() {\n"
    stop = "    }\n};\n}\nint main(int argc,char** argv) {"
    if cpp.count(start) != 1 or cpp.count(stop) != 1:
        raise ValueError("sole public run entry point moved")
    a, b = cpp.index(start), cpp.index(stop)
    if a >= b:
        raise ValueError("invalid public run scope")
    cpp = cpp[:a] + CUT_CASE + cpp[b:]
    edit(
        'std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_tile: "',
        'std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_media: "',
    )
    return cpp


CUT_CASE = r"""    // In this pinned profile the product exposes two packed 48-bit addresses.
    // Decode one complete rail, not a truncated 32-bit PC or an address inferred from a guard beat.
    Quad reported_code_address(unsigned r) const {
        constexpr unsigned bits_per_role=48;
        const unsigned base=bits_per_role*r,word=base/32,shift=base%32;
        return (((Quad(d.instruction_fault_addr[word+1])<<32)|d.instruction_fault_addr[word])>>shift)
               &((Quad(1)<<bits_per_role)-1);
    }
    void observe_instruction_cut() {
        const auto& target=cut_code[victim];
        const auto& pending=flights[bad_i];
        const bool accepting_media=cut_armed&&pending&&pending->finished&&!pending->lower
            &&target.native==1&&bit(d.guard_rsp_valid&d.guard_rsp_ready,bad_i);
        const bool closed=cut_armed&&(accepting_media||target.guard==1);
        need(bool(d.memory_quarantined)==closed&&d.instruction_quarantined==(closed?victim_mask:0u),
             "memory/role quarantine was not tied to the exact failed guard edge and its sticky record");
        const bool due=cut_armed&&target.guard==1&&!fault_taken;
        need(d.instruction_fault_valid==(due?victim_mask:0u),
             "typed I receipt was early, missing, duplicated, or assigned to the good peer");
        if(due) {
            constexpr unsigned status_bits=4,tag_bits=4,op_bits=2;
            const auto status=(d.instruction_fault_status>>(status_bits*victim))&15u;
            const auto tag=(d.instruction_fault_tag>>(tag_bits*victim))&15u;
            const auto operation=(d.instruction_fault_op>>(op_bits*victim))&3u;
            need(status==3&&tag==target.stock_tag&&reported_code_address(victim)==target.address&&operation==0,
                 "typed instruction media receipt did not retain full original stock address, tag, MEDIA=3, FETCH=0");
            if(bit(d.instruction_fault_ready,victim)) ++fault_taken;
            else ++fault_held;
        }
        if(!closed) return;
        need(active&&d.boot_mounted&&d.phy_platform_ready&&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire
             &&d.lease_active&&d.lease_epoch==active->epoch()&&d.member_lease[0]&&d.member_lease[1]
             &&!d.guard_req_valid&&!d.group_retire_fire&&!d.raw_valid&&!d.group_quarantined
             &&!d.tile_transport_drained&&!d.tile_sealed,
             "failed I runtime left an admission/retire permit, invented a new guard offer, or lost the accepted group");
        for(unsigned r=0;r<2;++r)
            need(!d.owner_drain_eligible[r]&&!d.owner_drain_fire[r]&&!d.mailbox_release[r]
                 &&!d.member_done_valid[r]&&!d.member_quarantine[r]&&!d.dcr_rsp_valid[r],
                 "I media cut fabricated an owner certificate, local member result or control response");
        need(ip[victim]&&ip[victim]->address==target.address&&ip[victim]->tag==target.stock_tag
             &&!ip[victim]->flush&&!ip[victim]->media_paid&&d.i_debt[victim]&&!d.i_req_ready[victim]
             &&!d.i_rsp_valid[victim]&&!d.i_rsp_fire[victim]&&!bit(d.instruction_owner_drained,victim)
             &&!d.stock_bar_fire[victim]&&!d.stock_store_valid[victim]&&!d.wait_applied[victim]
             &&!d.txbar_applied[victim]&&!d.txbar_offer[victim]&&!d.txbar_fire[victim]&&!d.stock_unlock[victim]
             &&!d.local_req_valid[victim]&&!d.local_rsp_valid[victim]&&!d.program_ack_fire[victim],
             "failed stock WAIT fetch became a word, local WAIT/wake/load/ACK or fictitious transport credit");
    }
    AcceptedCode snapshot_code(unsigned r,Quad expected) {
        const unsigned client=first_i_client+r;
        need(held_physical(client)&&ip[r]&&ip[r]->address==expected&&!ip[r]->flush&&!ip[r]->media_paid
             &&d.i_debt[r]&&!d.i_rsp_valid[r]&&!bit(d.instruction_owner_drained,r),
             "paired cut did not reach an actual admitted, outstanding stock I READ");
        const auto& f=*flights[client];
        const auto& n=*f.lower;
        need(!f.write&&!f.masked&&!n.write&&!f.finished&&f.beat==beat_of(expected)&&(f.beat&1)==0
             &&f.old==provisioned(f.beat)&&backing.at(f.beat)==f.old,
             "stock fetch cut did not preserve the exact resident channel-zero code beat");
        return {ip[r]->address,ip[r]->tag,f.tag,n.native_tag,n.token};
    }
    void run_media_cut(Job& j) {
        run_to_held_peer_wait(j);
        own_success(j,survivor);
        hold_firmware_at_posted_exit(j,survivor);
        auto& lead=j.member[survivor];
        const auto& failed=j.member[victim];
        constexpr unsigned lead_d=3+survivor;
        // Do not assume or fake the state of the older posted D store. Wait for it to
        // be genuinely at its separately held final CAS, then leave it owed.
        until([&]{return held_physical(lead_d)&&flights[lead_d]->lower->write;},
              "leader's genuine final posted write did not reach the independent physical hold");
        const auto and_keep_owed=*flights[lead_d];
        need(and_keep_owed.prepared&&ordinary_posted[survivor]
             &&ordinary_posted[survivor]->value==lead.output()
             &&backing.at(and_keep_owed.beat)==and_keep_owed.old
             &&!bit(d.ordinary_owner_drained,survivor)&&!paid_backing_stores,
             "the preexisting lead store did not retain its real old media debt");
        cut_code[survivor]=snapshot_code(survivor,exit_pc(survivor));
        cut_code[victim]=snapshot_code(victim,wait_pc(victim));
        const auto& good=cut_code[survivor];
        const auto& bad=cut_code[victim];
        need(d.runtime_ready&&!d.memory_quarantined&&d.boot_mounted&&!cpl_owner[0]
             &&good.phy_token!=bad.phy_token&&good.native_tag!=bad.native_tag
             &&beat_of(good.address)!=beat_of(bad.address)&&lead.ack_accepted==1&&lead.wakes==1
             &&lead.local_returns==1&&!lead.exit_returns&&failed.status_read==1&&!failed.pc_hits[wait_i]
             &&!failed.waiter&&!failed.wakes&&!failed.ack_sd,
             "did not preserve two different old channel-zero tokens after real paired firmware progress");
        cut_armed=true;
        flights[bad_i]->lower->due=cycles+1;
        until([&]{return bit(d.instruction_fault_valid,victim);},
              "actual selected matched PHY READ error did not become the role-1 typed diagnostic");
        need(bad.phy==1&&bad.native==1&&bad.guard==1&&!bad.stock&&!flights[bad_i]
             &&held_physical(good_i)&&!good.phy&&d.memory_quarantined&&!d.runtime_ready,
             "failed lower READ did not settle exactly once before typed fault or stole its unrelated old token");
        for(unsigned k=0;k<hold;++k) {
            need(d.instruction_fault_valid==victim_mask&&!d.instruction_fault_ready
                 &&held_physical(good_i)&&flights[good_i]->lower->token==good.phy_token
                 &&!lead.exit_returns&&!good.phy&&!d.i_rsp_valid[survivor],
                 "held fault receipt or unrelated genuinely owed EXIT was lost under diagnostic backpressure");
            tick();
        }
        d.instruction_fault_ready=victim_mask;tick();d.instruction_fault_ready=0;settle();
        need(fault_taken==1&&fault_held==hold&&!d.instruction_fault_valid&&d.memory_quarantined
             &&!d.runtime_ready&&held_physical(good_i),
             "accepting the typed diagnostic remounted runtime or cleared the healthy old code debt");
        lead.allow_exit=true;
        flights[good_i]->lower->due=cycles+1;
        until([&]{return lead.exit_returns==1;},"healthy peer's old exact EXIT did not complete after quarantine");
        until([&]{return !d.core_busy[survivor]&&!d.scheduler_active[survivor];},
              "healthy resident core did not execute its already admitted old EXIT");
        for(unsigned k=0;k<hold;++k) {
            need(good.phy==1&&good.native==1&&good.guard==1&&good.stock==1
                 &&!flights[good_i]&&!ip[survivor]&&!d.i_debt[survivor]&&!d.i_rsp_valid[survivor]
                 &&bit(d.instruction_owner_drained,survivor)&&d.core_busy[victim]
                 &&d.scheduler_active[victim]==warp_bit&&!d.instruction_fault_valid
                 &&held_physical(lead_d)&&flights[lead_d]->lower->token==and_keep_owed.lower->token
                 &&backing.at(and_keep_owed.beat)==and_keep_owed.old&&!paid_backing_stores,
                 "healthy old EXIT was not exact-once or its independent original physical writer was silently paid");
            ++closed_tail;tick();
        }
        need(j.host==1&&j.launches==1&&j.guard==9&&j.guard_done==9&&j.n_banks==12&&j.commits==12
             &&j.physical_events==5&&j.relays==3&&j.results==3&&j.terminal&&!j.raw&&!j.group_retires
             &&lead.pc_hits[exit_i]==1&&lead.exit_returns==1&&lead.ack_accepted==1&&!lead.backing_writes
             &&failed.posted==1&&failed.status_read==1&&!failed.pc_hits[wait_i]&&!failed.waiter&&!failed.wait_write
             &&!failed.wakes&&!failed.local_returns&&!failed.firmware_out&&!failed.ack_accepted
             &&!lead.flush_i_return&&!failed.flush_i_return&&!lead.flush_d_return&&!failed.flush_d_return
             &&!lead.dcr_receipts&&!failed.dcr_receipts&&!lead.owner_drains&&!failed.owner_drains
             &&!lead.mailbox_releases&&!failed.mailbox_releases&&!lead.member_done&&!failed.member_done,
             "post-cut ledgers fabricated retirement or lost the already real healthy execution prefix");
    }
public:
    void run() {
        cold_boot();
        run_media_cut(jobs[0]);
        const auto& j=jobs[0];
        const auto& good=cut_code[survivor];
        const auto& bad=cut_code[victim];
        need(boot_starts_total==1&&boot_frames_total==boot_beats.size()&&boot_receipts_total==1&&mounts_total==1
             &&live_handoffs==1&&guard_transfers[boot_client]==2*boot_beats.size()
             &&guard_transfers[boot_client]==guard_returns[boot_client]
             &&guard_transfers[good_i]==guard_returns[good_i]&&guard_transfers[bad_i]==guard_returns[bad_i]
             &&i_guard_paid[survivor]==guard_returns[good_i]&&i_guard_paid[victim]+1==guard_returns[bad_i]
             &&i_req==i_ret+1&&i_ret==i_guard_paid[survivor]+i_guard_paid[victim]
             &&fault_taken==1&&fault_held==hold&&closed_tail==hold&&exit_hold==hold
             &&d.boot_mounted&&d.memory_quarantined&&!d.runtime_ready&&d.instruction_quarantined==victim_mask,
             "single boot, exact matching failed READ and incomplete stock-retirement ledger did not reconcile");
        for(unsigned beat:boot_beats) if(beat>=0x1400)
            need(backing.at(beat)==provisioned(beat),"modeled I media status changed immutable code or payload bytes");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_exec_media checks="<<checks<<" cycles="<<cycles
            <<" boots="<<boot_starts_total<<" boot_frames="<<boot_frames_total<<" paired_launches="<<j.launches
            <<" failed_role="<<victim<<" failed_addr="<<bad.address<<" failed_tag="<<bad.stock_tag
            <<" failed_phy_token="<<bad.phy_token<<" failed_phy_reads="<<bad.phy
            <<" failed_native_reads="<<bad.native<<" failed_guard_reads="<<bad.guard<<" failed_stock_words="<<bad.stock
            <<" healthy_exit_addr="<<good.address<<" healthy_exit_tag="<<good.stock_tag<<" healthy_exit_phy_token="<<good.phy_token
            <<" healthy_exit_phy_reads="<<good.phy<<" healthy_exit_native_reads="<<good.native
            <<" healthy_exit_guard_reads="<<good.guard<<" healthy_exit_stock_words="<<good.stock
            <<" typed_faults="<<fault_taken<<" held_fault_cycles="<<fault_held<<" closed_tail_cycles="<<closed_tail
            <<" live_failed_stock_debt="<<unsigned(bool(ip[victim]))<<" held_live_peer_store="<<unsigned(held_physical(3+survivor))
            <<" real_stock_i_reads="<<i_ret<<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
            <<" stock_wakes="<<j.member[survivor].wakes+j.member[victim].wakes
            <<" stock_lmem_loads="<<j.member[survivor].local_returns+j.member[victim].local_returns
            <<" stock_sram_commits="<<j.commits<<" group_retires="<<j.group_retires<<"\n";
        d.final();
"""


def sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def derive(input_dir: Path) -> dict[str, bytes]:
    snapshots = {}
    for name, expected in INPUTS.items():
        data = (input_dir / name).read_bytes()
        actual = sha256(data)
        if actual != expected:
            raise ValueError(f"{name}: expected {expected}, got {actual}")
        snapshots[name] = data.decode("utf-8")
    return {name: (derive_sv(text) if name.endswith(".sv") else derive_cpp(text)).encode("utf-8")
            for name, text in snapshots.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="exact generated P72 fixture directory")
    parser.add_argument("output", type=Path, nargs="?", help="fresh P73 output directory")
    parser.add_argument("--check", action="store_true", help="verify, derive and hash without writing")
    args = parser.parse_args()
    if args.check == (args.output is not None):
        parser.error("provide exactly one of --check and a fresh output directory")
    try:
        outputs = derive(args.baseline)
        if args.output is not None:
            args.output.mkdir()
            for name, data in outputs.items():
                with (args.output / name).open("xb") as out:
                    out.write(data)
        for name, data in outputs.items():
            print(f"{sha256(data)} {len(data)} {name}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"derive P73 fixture: {exc}\n")


if __name__ == "__main__":
    main()
