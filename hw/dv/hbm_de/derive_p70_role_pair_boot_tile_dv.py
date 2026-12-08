#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P70 native DV from the exact qualified P68 paired hardware fixture."""

import argparse
import hashlib
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_hbm_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_boot_tile"
SV = "tb_" + OLD + "_top.sv"
CPP = "tb_" + OLD + ".cpp"
SV_SHA = "1de8026957bccd130a6d29fd72ecc28a943ad3cdcdb085921504f35c48cad415"
CPP_SHA = "446c87f94f86f0b30f77a67fe44a30cf8ed8f1ecd2b6a22c5abc6ed1f4969dbc"


def pinned(path, digest):
    blob = path.read_bytes()
    got = hashlib.sha256(blob).hexdigest()
    if got != digest:
        raise ValueError(f"unqualified P68 input {path}: {got} != {digest}")
    return blob.decode("utf-8")


def exact(text, old, new, count=1):
    got = text.count(old)
    if got != count:
        raise ValueError(f"anchor {old[:96]!r}: expected {count}, got {got}")
    return text.replace(old, new)


def span(text, first, after, body):
    if text.count(first) != 1 or text.count(after) != 1:
        raise ValueError(f"ambiguous span {first[:72]!r} to {after[:72]!r}")
    start, end = text.index(first), text.index(after)
    if end <= start:
        raise ValueError(f"reversed span {first[:72]!r} to {after[:72]!r}")
    return text[:start] + body + text[end:]


def systemverilog(s):
    s = exact(s, "// Real P68 production tile: drive only board I/DCR, trusted non-D attestations and modeled PHY.",
              "// Real P70 boot tile: drive only real boot streams, board I/DCR, non-D attestations and PHY.")
    s = exact(s, "module tb_" + OLD + "_top", "module tb_" + NEW + "_top")
    s = s.replace("u_tile_hbm.", "u_boot_tile.u_fabric.")
    s = exact(s, "    input wire board_media_ready,\n    input wire [1:0] overlap_request,\n", """\
    input wire phy_platform_ready,
    output wire runtime_ready,
    output wire [1:0] phy_witness_fault,
    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,
    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id, boot_data_addr,
    input wire [511:0] boot_stream_data,
    output wire [31:0] boot_next_addr,
    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,
    output wire boot_mount_fire, boot_mounted, boot_quarantined, boot_protocol_fault, boot_guard_active,
    input wire prepared_payload_alias,
""")
    start = s.index("    output wire [4:0]  guard_req_valid,")
    stop = s.index("    output wire  native_req_valid,", start)
    ports = s[start:stop].replace("[4:0]  guard_", "[5:0]  guard_").replace("[5]", "[6]")
    s = s[:start] + ports + s[stop:]
    s = exact(s, "native P68 fixture requires pinned stock I/D/LMEM dimensions",
              "native P70 fixture requires pinned stock I/D/LMEM dimensions")
    s = exact(s, "    wire [31:0] payload_base = overlap_request[0] ? 32'h30000 : 32'h500 + 32'(submit_case)*32'h80;",
              "    wire [31:0] payload_base = 32'h500 + 32'(submit_case)*32'h80;")
    s = exact(s, "    wire [31:0] desc_base = overlap_request[1] ? 32'h31000 : 32'h180;",
              "    wire [31:0] desc_base = prepared_payload_alias ? 32'h580 : 32'h180;")
    s = exact(s, "    // These five P68 clients' wires and the native media contract are passive",
              "    // All six P70 clients' wires and the native media contract are passive")
    s = exact(s, "g<5;++g", "g<6;++g")
    s = exact(s, "    VX_" + OLD + " #(", "    VX_" + NEW + " #(")
    s = exact(s, """        .INSTANCE_ID("native-p68-pair-hbm-tile"),
        .ORDINARY_WINDOW_BASE({32'h31000,32'h30000}), .ORDINARY_WINDOW_END({32'h31400,32'h30400}),
""", """        .INSTANCE_ID("native-p70-pair-boot-tile"),
        .ORDINARY_WINDOW_BASE({32'h31000,32'h30000}), .ORDINARY_WINDOW_END({32'h31100,32'h30100}),
        .BOOT_PAYLOAD_WINDOW_BASE(32'h500), .BOOT_PAYLOAD_WINDOW_END(32'h600),
""")
    s = exact(s, "    ) u_tile_hbm (", "    ) u_boot_tile (")
    s = exact(s, "        .board_media_ready, .bind_ranges_ok, .memory_quarantined,\n", """\
        .phy_platform_ready, .runtime_ready, .phy_witness_fault,
        .boot_start_valid, .boot_start_ready, .boot_start_id,
        .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data(boot_stream_data), .boot_next_addr,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status, .boot_rsp_committed_beats, .boot_rsp_verified_beats,
        .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
        .boot_mount_fire, .boot_mounted, .boot_quarantined, .boot_protocol_fault, .boot_guard_active,
        .bind_ranges_ok, .memory_quarantined,
""")
    return s

BOOT_MEDIA = r'''    Beat provisioned(unsigned beat) const {
        if(beat<0xc00) return memory(beat);
        Beat bytes{};
        for(unsigned i=0;i<64;++i) bytes[i]=Byte((beat*71u)^(i*113u)^(i>>2)^0x95u);
        for(unsigned r=0;r<2;++r) if(beat==beat_of(seed_addr(r,0))) {
            for(unsigned j=0;j<jobs.size();++j) {
                for(unsigned i=0;i<8;++i)
                    bytes[unsigned(seed_addr(r,j)%64)+i]=Byte(Quad(seq_for(j,r))>>(8*i));
            }
        }
        return bytes;
    }
    Beat cold_backing(unsigned beat) const {
        auto bytes=provisioned(beat);
        for(auto& b:bytes) b=Byte(b^0xa5u);
        return bytes;
    }
    void initialize_media() {
        backing.clear();
        for(unsigned beat:{6u,7u}) backing.emplace(beat,cold_backing(beat));
        for(unsigned beat:boot_beats) backing.emplace(beat,cold_backing(beat));
        for(unsigned beat:boot_beats)
            need(backing.at(beat)!=provisioned(beat),"fixture pre-initialized required bootstrap data outside client 5");
    }
    Beat delivered_read(const Flight& f) const {
        auto bytes=f.old;
        if(f.invert_readback) bytes.back()^=0x80;
        return bytes;
    }
    void expect_boot_receipt(unsigned status,std::optional<Word> address) {
        need(!boot_expected,"duplicate bootstrap source terminal");
        boot_expected=BootRecord{boot_identity,address.value_or(0),status,boot_committed,boot_verified,bool(address)};
    }
    void boot_ingress() {
        if(d.boot_data_valid&&!d.boot_data_ready) ++boot_waits;
        if(d.boot_start_valid&&d.boot_start_ready) {
            need(d.phy_platform_ready&&!boot_started&&!boot_owner&&!flights[boot_client]&&!d.runtime_ready
                 &&d.boot_start_id==boot_identity&&boot_identity,"new real boot was cold-unqualified, foreign or repeated");
            boot_started=true;
            ++boot_starts_total;
        }
        if(d.boot_data_ready) {
            need(boot_started&&!boot_owner&&!boot_expected&&boot_used<boot_beats.size()&&boot_used==boot_verified
                 &&boot_committed==boot_verified&&d.boot_next_addr==64*boot_beats[boot_used]&&!d.runtime_ready,
                 "boot DATA credited a wrong noncontiguous range or before true matched full prior readback");
        } else need(!d.boot_next_addr,"closed boot stream disclosed a supposed next owned beat");
        if(d.boot_data_valid&&d.boot_data_ready) {
            const auto idx=boot_used++;
            need(d.boot_data_id==boot_identity&&d.boot_data_addr==64*boot_beats[idx]
                 &&unpack<64>(d.boot_stream_data)==provisioned(boot_beats[idx]),"boot accepted incorrect full image ID, address or source word");
            boot_owner=idx;
            boot_issued_write=true;
            ++boot_frames_total;
        }
    }
    void boot_guard_offer() {
        const unsigned p=boot_client;
        need(boot_owner&&!boot_expected&&!flights[p]&&!d.runtime_ready&&!d.lease_active&&d.boot_guard_active,
             "sixth guard client escaped an exclusively accepted boot frame");
        const unsigned index=*boot_owner, beat=boot_beats[index];
        const bool write=boot_issued_write;
        const auto wr=write?provisioned(beat):Beat{};
        const unsigned tag=2*index+unsigned(!write);
        need(d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==unsigned(write)
             &&d.guard_strobe[p]==(write?~Quad(0):0)&&unpack<64>(d.guard_data[p])==wr,
             "actual shared boot guard request changed exact ordered full address, tag, value or phase");
        if(!bit(d.guard_req_ready,p))return;
        const bool last=index+1==boot_beats.size();
        flights[p]=Flight{beat,tag,write,last&&write&&boot_cut==BootCut::final_write,false,
                          backing.at(beat),wr,false,false,std::nullopt,last&&!write&&boot_cut==BootCut::compare};
        ++guard_transfers[p];
    }
    void boot_guard_return(const Flight& f) {
        need(boot_owner&&!boot_expected&&f.beat==boot_beats[*boot_owner]&&f.write==boot_issued_write
             &&!d.runtime_ready&&!d.lease_active,"boot terminal lost its own protected lease or exposed early runtime");
        const auto i=*boot_owner;
        if(f.write) {
            need(boot_committed==i&&boot_verified==i,"matching boot WRITE lost true previously verified prefix");
            if(f.error) {
                need(backing.at(f.beat)==f.old&&f.old==cold_backing(f.beat),"genuine failed boot WRITE modified physical image");
                boot_owner.reset();
                expect_boot_receipt(2,Word(f.beat*64));
            } else {
                need(backing.at(f.beat)==provisioned(f.beat),"boot guard paid write not physically backed by admitted frame");
                ++boot_committed;
                boot_issued_write=false;
            }
            return;
        }
        const auto actual=delivered_read(f);
        need(boot_committed==i+1&&boot_verified==i&&!f.error,"readback had no exact preceding physical boot WRITE");
        boot_owner.reset();
        if(actual!=provisioned(f.beat)) {
            need(f.invert_readback&&boot_cut==BootCut::compare,"clean mismatch was not the intentionally changed physical codeword");
            ++boot_compare_errors;
            expect_boot_receipt(5,Word(f.beat*64));
        } else if(++boot_verified==boot_beats.size()) {
            expect_boot_receipt(0,std::nullopt);
        }
    }
    BootRecord boot_outputs() const {
        return {d.boot_rsp_id,d.boot_rsp_fault_addr,d.boot_rsp_status,d.boot_rsp_committed_beats,
            d.boot_rsp_verified_beats,bool(d.boot_rsp_fault_addr_valid)};
    }
    void observe_boot() {
        if(held_boot_receipt) need(d.boot_rsp_valid,"immutable boot report was withdrawn before acceptance");
        const bool taking=d.boot_rsp_valid&&d.boot_rsp_ready;
        const bool allowed=taking&&boot_expected&&boot_expected->status==0&&d.phy_platform_ready
                         &&!(d.phy_witness_fault)&&!scope_unowned_seen&&!inject_unowned_phy;
        need(bool(d.boot_mount_fire)==allowed,"boot mount was not exclusively the actual still-healthy outward receipt edge");
        if(d.boot_mounted)
            need(boot_mounts==1&&boot_receipt==1&&d.phy_platform_ready&&!d.phy_witness_fault,
                 "live boot mount permit preceded accepted independently attested image");
        if(!d.boot_rsp_valid) return;
        const auto report=boot_outputs();
        need(boot_expected&&report==*boot_expected&&!boot_owner&&!flights[boot_client]&&!boot_receipt
             &&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire,
             "boot report replaced identity, typed physical prefix or spilled into P68 launch");
        if(held_boot_receipt) need(*held_boot_receipt==report,"old typed boot receipt changed under host backpressure or lost platform trust");
        if(taking) {
            ++boot_receipt;
            ++boot_receipts_total;
            boot_accept_cycle=cycles;
            held_boot_receipt.reset();
            if(allowed){++boot_mounts;++mounts_total;}
        } else {
            ++receipt_waits;
            held_boot_receipt=report;
        }
    }
'''

TICK = r'''    void tick() {
        need(cycles<24000,"bounded six-client boot/runtime gate exceeded cycle budget");
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.boot_protocol_fault,
                 "unexpected product fault or activity on non-owner physical slot1");
            const bool want_foreign=inject_unowned_phy||scope_unowned_seen;
            need((!d.phy_protocol_fault||want_foreign)&&(!d.phy_witness_fault||want_foreign)
                 &&!(d.phy_witness_fault&2)&&!(d.phy_protocol_fault&2),
                 "uncorrelated platform PHY diagnostics or wrong channel");
            need(bool(d.boot_guard_active)==(bit(d.guard_req_valid,boot_client)||bool(flights[boot_client])),
                 "boot transport activity did not preserve exact real sixth-client offer/debt");
            if(d.runtime_ready)
                need(boot_mounts==1&&boot_receipt==1&&boot_verified==boot_beats.size()
                     &&cycles>boot_accept_cycle+1&&d.boot_mounted&&d.phy_platform_ready&&!d.phy_witness_fault,
                     "runtime appeared on mount edge or without its following registered quiet/healthy proof");
            if(!boot_mounts) {
                need(!d.submit_ready&&!d.host_bind_fire&&!d.lease_active&&!d.boot_write&&!d.boot_start
                     &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!(d.guard_req_valid&31)
                     &&!d.publish_fire&&!d.raw_valid,
                     "real P66/DXA/ordinary runtime moved before accepted boot image permission");
            }
            auto* j=active;
            if(j)check_media_status();
            else need(!d.ordinary_protocol_fault&&!d.ordinary_quarantined&&!d.ordinary_fault_valid,
                      "boot fault leaked as unowned runtime ordinary diagnosis");
            boot_ingress();
            media(j);
            observe_boot();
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
                         "common actual P41 published before mounted image and both true CLAIM + EXPECT applications");
                    ++j->launches;
                }
                banks(*j); transfer(*j); projection(*j);
            } else need(!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,
                        "runtime stock/child traffic escaped controlled active stock ownership");
            for(unsigned r=0;r<2;++r) data(j?&j->member[r]:nullptr,r);
            observe_owners(j);
        }
        d.clk=1; d.eval(); ++cycles; settle();
    }
'''

BOOT_DRIVER = r'''    void reset_board(BootCut next) {
        active=nullptr;boot_cut=next;cut=Cut::normal;
        boot_identity=0x71a0008bu+0x10000u*boot_starts_total;
        boot_used=0;boot_committed=0;boot_verified=0;boot_receipt=0;boot_mounts=0;boot_accept_cycle=0;
        boot_started=false;boot_issued_write=true;inject_unowned_phy=false;scope_unowned_seen=false;
        boot_owner.reset();boot_expected.reset();held_boot_receipt.reset();
        d.clk=0;d.reset=1;d.phy_platform_ready=0;d.prepared_payload_alias=0;
        d.boot_start_valid=0;d.boot_start_id=boot_identity;d.boot_data_valid=0;
        d.boot_data_id=boot_identity;d.boot_data_addr=0;pack(d.boot_stream_data,Beat{});
        d.boot_rsp_ready=0;
        d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;d.ordinary_fault_ready=0;
        ip={};dp={};local_tag={};hold_wait_fetch={};flush_live={};flush_read_sent={};
        receptive={};read_paid={};ordinary_posted={};flights={};cpl_owner={};expected_fault.reset();
        for(unsigned r=0;r<2;++r) {
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.submit_seq[r]=0;d.submit_phase[r]=0;d.txbar_allow[r]=0;d.program_ack_allow[r]=0;
            d.owner_drain_allow[r]=0;d.drain_epoch[r]=0;d.drain_seq[r]=0;d.board_attest[r]=7;
        }
        initialize_media(); // Only cold, explicitly wrong modeled sentinel contents; never a warm seed.
        step(6);d.reset=0;tick();
        need(!d.runtime_ready&&!d.boot_mounted&&!d.boot_rsp_valid&&!d.boot_quarantined&&
             !d.phy_witness_fault&&!d.phy_protocol_fault,"coordinated reset left old platform ownership or report");
    }
    void feed_boot(BootCut next) {
        reset_board(next);
        const auto first_count=guard_transfers[boot_client];
        offer(0); // continuously legal, fully populated live runtime candidate, not merely readiness from zero pins
        d.boot_start_valid=1;settle();
        if(next==BootCut::normal) for(unsigned k=0;k<hold;++k) {
            need(!d.boot_start_ready&&!d.boot_data_ready&&!d.submit_ready&&!d.runtime_ready&&!d.lease_active
                 &&!d.guard_req_valid&&!d.boot_mount_fire,"uncertified cold board accepted boot or runtime");
            ++cold_refused;tick();
        }
        d.phy_platform_ready=1;settle();
        until([&]{return boot_started;},"board link qualified but exact identified boot could not start");
        d.boot_start_valid=0;d.boot_start_id=boot_identity^0x40000000u;
        for(unsigned i=0;i<boot_beats.size();++i) {
            d.boot_data_valid=1;d.boot_data_id=boot_identity;d.boot_data_addr=64*boot_beats[i];
            pack(d.boot_stream_data,provisioned(boot_beats[i]));settle();
            until([&]{return boot_used==i+1;},"actual next boot source frame could not transfer for exactly owned physical beat");
        }
        d.boot_data_valid=0;d.boot_data_id=boot_identity^0x10000u;d.boot_data_addr=0;pack(d.boot_stream_data,Beat{});settle();
        until([&]{return bool(d.boot_rsp_valid);},"actual complete boot stream did not settle on shared guard");
        const auto calls=next==BootCut::final_write?2*boot_beats.size()-1:2*boot_beats.size();
        need(guard_transfers[boot_client]==first_count+calls&&guard_returns[boot_client]==guard_transfers[boot_client]
             &&!flights[boot_client]&&!d.boot_guard_active,"boot result preceded actual complete physical request/guard return ledger");
        for(unsigned i=0;i<boot_beats.size();++i) {
            const auto beat=boot_beats[i];
            const auto want=(next==BootCut::final_write&&i+1==boot_beats.size())?cold_backing(beat):provisioned(beat);
            need(backing.at(beat)==want,"actual shared modeled storage diverged from agreed boot write status");
        }
        need(backing.at(6)==cold_backing(6)&&backing.at(7)==cold_backing(7),
             "boot wrote P41 descriptor memory before runtime owned its disjoint grant");
    }
    void reject_boot_refill() {
        d.boot_start_valid=1;d.boot_start_id=boot_identity^0x40000000u;settle();
        for(unsigned i=0;i<hold;++i) {
            need(!d.boot_start_ready&&!d.boot_data_ready&&!d.boot_mount_fire,
                 "already accepted or parked boot reopened private cold authority");
            ++boot_refills;tick();
        }
        d.boot_start_valid=0;settle();
    }
    void finish_boot(BootCut next) {
        constexpr unsigned total=boot_beats.size();
        const unsigned status=next==BootCut::final_write?2:next==BootCut::compare?5:0;
        const unsigned committed=total-unsigned(next==BootCut::final_write);
        const unsigned verified=total-unsigned(status!=0);
        const BootRecord want{boot_identity,status?Word(boot_beats.back()*64):0u,status,committed,verified,status!=0};
        for(unsigned k=0;k<hold;++k) {
            need(d.boot_rsp_valid&&boot_outputs()==want&&!d.boot_mounted&&!d.boot_mount_fire&&!d.runtime_ready
                 &&!d.submit_ready&&!d.host_bind_fire&&!d.guard_req_valid&&!d.lease_active
                 &&(!status||d.boot_quarantined),"stable boot report was mistaken for actual accepted qualified runtime permit");
            tick();
        }
        if(next==BootCut::unsolicited_phy) inject_unowned_phy=true;
        if(next==BootCut::platform_lost) d.phy_platform_ready=0;
        d.boot_rsp_ready=1;settle();
        if(next==BootCut::unsolicited_phy)
            need((d.phy_cpl_valid&d.phy_cpl_ready&1)&&(d.phy_witness_fault&1)&&d.boot_quarantined,
                 "unowned accepted complete PHY token did not poison mount in the same old-OK host edge");
        if(next==BootCut::platform_lost)
            need(d.boot_quarantined&&!d.phy_witness_fault,"reading clear report while platform withdrew its live qualification");
        const bool healthy=next==BootCut::normal;
        need(d.boot_rsp_valid&&boot_outputs()==want&&bool(d.boot_mount_fire)==healthy
             &&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire,
             "actual outward receipt acknowledgment changed old result or started runtime in place of registered mount");
        tick();
        inject_unowned_phy=false;d.boot_rsp_ready=0;settle();
        need(boot_receipt==1&&!d.boot_rsp_valid&&boot_mounts==unsigned(healthy)&&bool(d.boot_mounted)==healthy
             &&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire&&!d.lease_active,
             "receipt acceptance failed exact mount or omitted independent subsequent quiet edge");
        if(healthy) {
            d.submit_valid=0;settle();
            until([&]{return d.runtime_ready&&d.submit_ready&&d.bind_ranges_ok;},
                  "true postmount registered healthy state did not enable otherwise legal idle group");
            need(cycles>boot_accept_cycle+1&&d.boot_mounted&&!d.host_bind_fire,"runtime handoff did not wait actual quiet edge");
            ++live_handoffs;
        } else {
            d.phy_platform_ready=1;settle();
            for(unsigned k=0;k<hold;++k) {
                need(d.boot_quarantined&&!d.boot_mounted&&!d.runtime_ready&&!d.submit_ready&&!d.host_bind_fire
                     &&!d.raw_valid&&!d.guard_req_valid&&!d.lease_active,
                     "an unsafe already consumed boot or restored qualifier allowed replay or runtime refill");
                if(next==BootCut::unsolicited_phy)need(d.phy_witness_fault==1,"platform lost sticky exact offending channel");
                else need(!d.phy_witness_fault,"non-protocol matching media/trust outcome impersonated an unowned physical echo");
                ++blocked_fresh;tick();
            }
            d.submit_valid=0;
        }
        reject_boot_refill();
    }
    void check_runtime_ranges() {
        offer(0);d.prepared_payload_alias=1;settle();
        // Metadata and the current payload are adjacent: [0x580,0x600)
        // only conflicts with the entire pre-provisioned payload window.
        for(unsigned k=0;k<hold;++k){
            need(d.runtime_ready&&d.boot_mounted&&!d.bind_ranges_ok&&!d.submit_ready&&!d.host_bind_fire
                 &&!d.lease_active&&!d.guard_req_valid,
                 "metadata overwrote the reserved prepared payload outside the current runtime subset");
            ++refused_ranges;tick();
        }
        d.submit_valid=0;d.prepared_payload_alias=0;tick();
        offer(0);d.submit_case=2;settle();  // runtime payload [0x600,0x680), outside full mounted [0x500,0x600)
        for(unsigned k=0;k<hold;++k){
            need(d.runtime_ready&&d.boot_mounted&&!d.bind_ranges_ok&&!d.submit_ready&&!d.host_bind_fire
                 &&!d.lease_active&&!d.guard_req_valid,
                 "runtime used source grant without actual complete protected boot provenance");
            ++refused_ranges;tick();
        }
        offer(0);d.submit_valid=0;settle();
        until([&]{return d.bind_ranges_ok&&d.submit_ready;},"changing rejected candidates did not restore idle runtime bind");
    }
public:
    void run() {
        feed_boot(BootCut::normal);finish_boot(BootCut::normal);
        check_runtime_ranges();
        // No reset, seed rewrite or media mux occurs between the producer's
        // last shared boot read and the stock monitor's first claim/guard use.
        run_job(jobs[0]);
        const auto& j=jobs[0];
        need(d.runtime_ready&&d.boot_mounted&&!d.boot_quarantined&&j.host==1&&j.raw==1&&j.group_retires==1
             &&j.n_banks==12&&j.commits==12&&j.member[0].wakes==1&&j.member[1].wakes==1
             &&j.member[0].ordinary_returns==1&&j.member[1].ordinary_returns==1
             &&j.member[0].local_returns==1&&j.member[1].local_returns==1
             &&paid_backing_stores==2&&masked_reads==std::array<unsigned,2>{1,1}
             &&i_req==i_ret&&d_req==d_ret
             &&guard_transfers==std::array<unsigned,physical_clients>{2,2,5,2,2,24}
             &&guard_transfers==guard_returns&&native_retire==39,
             "end-to-end warm stock pair did not truly consume the protected ordinary/payload data and retire");
        need(backing.at(6)==descriptor(0,0)&&backing.at(7)==descriptor(0,1)
             &&backing.at(0x16)==provisioned(0x16)&&backing.at(0x17)==provisioned(0x17),
             "ordinary runtime pair did not write only own actual descriptor, or touched reserved unused payload");
        feed_boot(BootCut::final_write);finish_boot(BootCut::final_write);
        feed_boot(BootCut::compare);finish_boot(BootCut::compare);
        feed_boot(BootCut::unsolicited_phy);finish_boot(BootCut::unsolicited_phy);
        feed_boot(BootCut::platform_lost);finish_boot(BootCut::platform_lost);
        need(boot_starts_total==5&&boot_frames_total==60&&boot_receipts_total==5&&mounts_total==1&&live_handoffs==1
             &&guard_transfers==std::array<unsigned,physical_clients>{2,2,5,2,2,119}&&guard_returns==guard_transfers
             &&native_retire==134&&phy_writes==64&&phy_reads==70&&phy_errors==1
             &&boot_write_errors==1&&boot_compare_errors==1&&unsolicited_phy_total==1
             &&cold_refused==hold&&refused_ranges==2*hold&&blocked_fresh==4*hold
             &&boot_refills==5*hold&&receipt_waits>=5*hold&&boot_waits>hold,
             "whole test matrix did not preserve exact shared clients, HBM PHY, boot fault and real stock retirement accounting");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_boot_tile checks="<<checks<<" cycles="<<cycles
            <<" boots="<<boot_starts_total<<" boot_frames="<<boot_frames_total<<" boot_receipts="<<boot_receipts_total
            <<" mounts="<<mounts_total<<" registered_handoffs="<<live_handoffs
            <<" guard_boot="<<guard_transfers[boot_client]<<" guard_dxa_publish="<<guard_transfers[0]
            <<" guard_dxa_meta="<<guard_transfers[1]<<" guard_dxa_payload="<<guard_transfers[2]
            <<" guard_ordinary0="<<guard_transfers[3]<<" guard_ordinary1="<<guard_transfers[4]
            <<" native="<<native_retire<<" phy_writes="<<phy_writes<<" phy_reads="<<phy_reads<<" phy_errors="<<phy_errors
            <<" boot_write_errors="<<boot_write_errors<<" boot_clean_mismatches="<<boot_compare_errors
            <<" unowned_same_edge="<<unsolicited_phy_total<<" platform_same_edge=1"
            <<" ordinary_seed_reads="<<ordinary_guard_read[0]+ordinary_guard_read[1]
            <<" true_runtime_writes="<<paid_backing_stores<<" runtime_groups="<<j.raw
            <<" stock_wakes="<<j.member[0].wakes+j.member[1].wakes
            <<" stock_lmem_loads="<<j.member[0].local_returns+j.member[1].local_returns
            <<" stock_sram_commits="<<j.commits<<" group_retires="<<j.group_retires
            <<" rejected_runtime_grant="<<refused_ranges<<" blocked_after_failed_boot="<<blocked_fresh
            <<" held_boot_receipts="<<receipt_waits<<" held_boot_input="<<boot_waits<<"\n";
        d.final();
    }
'''

def cplusplus(c):
    c = c.replace(OLD, NEW)
    c = exact(c, "// Actual P68 production tile, with five real shared HBM clients and no external D responder.",
              "// Actual P70 production tile. Cold firmware seeds and raw payload arrive through shared boot client 5.")
    c = exact(c, "constexpr unsigned physical_clients=5;", "constexpr unsigned physical_clients=6, boot_client=5;")
    c = exact(c, "constexpr unsigned beat_of(Quad a){return unsigned(a/64);}", """\
constexpr unsigned beat_of(Quad a){return unsigned(a/64);}
constexpr std::array<unsigned,12> boot_beats{{
    0xc00,0xc01,0xc02,0xc03, 0xc40,0xc41,0xc42,0xc43, 0x14,0x15,0x16,0x17
}};
static_assert(beat_of(seed_addr(0,0))==boot_beats[0]&&beat_of(seed_addr(1,0))==boot_beats[5]
              &&beat_of(sink_addr(0))==boot_beats[2]&&beat_of(sink_addr(1))==boot_beats[7]);""")
    c = exact(c, "enum class Cut {normal, seed_read, final_write};", """\
enum class Cut {normal, seed_read, final_write};
enum class BootCut {normal, final_write, compare, unsolicited_phy, platform_lost};
struct BootRecord {
    Word id, fault_address;
    unsigned status, committed, verified;
    bool fault_address_valid;
    bool operator==(const BootRecord& b) const {
        return id==b.id&&status==b.status&&committed==b.committed&&verified==b.verified
            &&fault_address_valid==b.fault_address_valid&&(!fault_address_valid||fault_address==b.fault_address);
    }
};""")
    c = exact(c, "    std::optional<Stage> lower;\n};", "    std::optional<Stage> lower;\n    bool invert_readback=false;\n};")
    c = exact(c, "    Cut cut=Cut::normal;", """\
    Cut cut=Cut::normal;
    BootCut boot_cut=BootCut::normal;
    Word boot_identity=0;
    unsigned boot_used=0,boot_committed=0,boot_verified=0,boot_receipt=0,boot_mounts=0,boot_accept_cycle=0;
    unsigned boot_starts_total=0,boot_frames_total=0,boot_receipts_total=0,mounts_total=0,boot_waits=0,receipt_waits=0;
    unsigned unsolicited_phy_total=0,boot_write_errors=0,boot_compare_errors=0,live_handoffs=0,boot_refills=0;
    bool boot_started=false,boot_issued_write=true,inject_unowned_phy=false,scope_unowned_seen=false;
    std::optional<unsigned> boot_owner;
    std::optional<BootRecord> boot_expected,held_boot_receipt;
""".rstrip())
    c = exact(c, """        if(!ok) throw std::runtime_error("cycle="+std::to_string(cycles)+" group="+
            (active?std::to_string(active->index):"none")+" "+message);""", """\
        if(!ok) throw std::runtime_error("cycle="+std::to_string(cycles)+" boot="+std::to_string(unsigned(boot_cut))+
            "/"+std::to_string(boot_used)+" group="+(active?std::to_string(active->index):"none")+" "+message);""")
    c = span(c, "    void initialize_media()", "    bool held_physical", BOOT_MEDIA)
    c = exact(c, "                if(!n.write) v=encode(f.old);", "                if(!n.write) v=encode(delivered_read(f));")
    c = exact(c, """            pack(d.phy_cpl_rcode[lane],v);""", """\
            if(inject_unowned_phy&&lane==0) {
                need(!cpl_owner[lane],"fixture injection attempted to replace a genuine PHY reply");
                d.phy_cpl_valid|=1;
                d.phy_cpl_token[lane]=0x3f;
            }
            pack(d.phy_cpl_rcode[lane],v);""")
    c = exact(c, "    void record_guard_offer(Job& j,unsigned p) {", """\
    void record_guard_offer(Job* job,unsigned p) {
        if(p==boot_client) {
            boot_guard_offer();
            return;
        }
        need(job&&d.runtime_ready&&boot_receipt==1&&boot_mounts==1,
             "runtime client entered shared guard before actual counted physical boot handoff");
        auto& j=*job;""")
    c = exact(c, "(beat+1)*64<=ordinary_base(r)+0x400,", "(beat+1)*64<=ordinary_base(r)+0x100,")
    c = exact(c, "    void media(Job& j) {", "    void media(Job* job) {")
    c = exact(c, """        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            need(cpl_owner[lane]""", """\
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            if(inject_unowned_phy&&lane==0) {
                need(!cpl_owner[lane]&&!flights[boot_client]&&!job&&bit(d.phy_witness_fault,lane),
                     "unsolicited accepted public PHY token failed current-edge independent diagnosis");
                ++unsolicited_phy_total;scope_unowned_seen=true;
                continue;
            }
            need(cpl_owner[lane]""")
    c = exact(c, """            if(n.error) {
                if(p==2) {
                    need(j.media_error()""", """\
            if(n.error) {
                if(p==boot_client) {
                    need(!job&&boot_cut==BootCut::final_write&&n.write&&f.beat==boot_beats.back()
                         &&backing.at(f.beat)==f.old,"actual final provisioned write fault altered modeled storage");
                    ++boot_write_errors;
                } else {
                    need(job,"a non-boot media error arose without a runtime owner");
                    auto& j=*job;
                    if(p==2) {
                        need(j.media_error()""")
    c = exact(c, """                    ++seed_faults;
                }
                ++phy_errors;""", """\
                    ++seed_faults;
                    }
                }
                ++phy_errors;""")
    c = exact(c, "n.write||n.error?Beat{}:f->old", "n.write||n.error?Beat{}:delivered_read(*f)")
    c = exact(c, "f->write||f->error?Beat{}:f->old", "f->write||f->error?Beat{}:delivered_read(*f)")
    c = exact(c, "one of five original guard clients", "one of six original guard clients")
    c = exact(c, """            if(p<3) ++j.guard_done;
            else {
                const unsigned r=p-3;""", """\
            if(p==boot_client) {
                need(!job,"boot guard produced memory debt during runtime");
                boot_guard_return(*f);
                f.reset();
                ++guard_returns[p];
                continue;
            }
            need(job,"runtime guard terminal appeared without admitted stock scope");
            auto& j=*job;
            if(p<3) ++j.guard_done;
            else {
                const unsigned r=p-3;""")
    c = exact(c, "record_guard_offer(j,p);", "record_guard_offer(job,p);")
    c = exact(c, "accepted five-client address debt", "accepted six-client address debt")
    c = exact(c, """            n.due=((client==2&&n.error)||(client>=3&&(!f->write||n.write)))?never:cycles+3;""",
              """            n.due=((client==2&&n.error)||(client>=3&&client<boot_client&&(!f->write||n.write)))?never:cycles+3;""")
    c = span(c, "    void tick()", "    void dcr(", TICK)
    c = span(c, "    void reset_media(Cut next)", "};\n}\nint main", BOOT_DRIVER)
    for stale in ("d.board_media_ready", "d.overlap_request", "media(*j)", "five-client DV"):
        if stale in c:
            raise ValueError(f"stale P68-only observation {stale}")
    return c

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("p68_generated", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--sv-only", action="store_true")
    args = cli.parse_args()
    s = systemverilog(pinned(args.p68_generated / SV, SV_SHA))
    c = None if args.sv_only else cplusplus(pinned(args.p68_generated / CPP, CPP_SHA))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / ("tb_" + NEW + "_top.sv")).write_text(s, encoding="utf-8", newline="\n")
    if c is not None:
        (args.output / ("tb_" + NEW + ".cpp")).write_text(c, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
