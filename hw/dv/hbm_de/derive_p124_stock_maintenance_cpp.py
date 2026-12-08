#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the opt-in P124 mounted native checker from exact P123 R4 DV.

No simulator or network is used. A reversible, source-bound edit sequence keeps
the five existing modes and their pre-maintenance scoreboards intact. The
optional phase uses the same model's already paid backing and open-bank state.
"""
import argparse
import hashlib
import json
from pathlib import Path

SOURCE = "93d50e658804e7b156bc8cf8bb2a87ae3dc4f3a390b80e6f7d8bc897af8ac6a7"
OUTPUT = "tb_stock_failed_source_window_maintenance.cpp"

EDITS = (
    ("model header", r'''#include "Vtb_dxa_stock_failed_source_audit_revoke_top.h"''', r'''#include "Vtb_dxa_stock_failed_source_window_maintenance_top.h"'''),
    ("extra mode and exact client roles", r'''enum Mode { Good, AuditMismatch, UpperMedia, Wrong };
constexpr unsigned lanes=4, writer=0, first_stock=4, payload_client=6, audit_client=7;
constexpr unsigned payload_port=2, first_patrol=8, clients=first_patrol+lanes;''', r'''enum Mode { Good, AuditMismatch, UpperMedia, Wrong };
enum class MaintenanceMode { None, Verify, UpperWriteError };
constexpr unsigned lanes=4, writer=0, first_stock=4, payload_client=6, audit_client=7;
constexpr unsigned payload_port=2, maintenance_client=8, first_patrol=9, clients=first_patrol+lanes;'''),
    ("model class and orthogonal mode", r'''    Vtb_dxa_stock_failed_source_audit_revoke_top d;
    const Mode mode;
    const bool late_probe;''', r'''    Vtb_dxa_stock_failed_source_window_maintenance_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;'''),
    ("independent maintenance ledger", r'''    unsigned revocations=0,revoke_acks=0,revoke_results=0,revoke_holds=0,revoke_cycle=0;
    unsigned pre_dcr_write''', r'''    unsigned revocations=0,revoke_acks=0,revoke_results=0,revoke_holds=0,revoke_cycle=0;
    struct MaintenanceFlight {
        unsigned bridge=0,lane=0,native=0,cas=0,phy_pay=0,native_pay=0,guard_pay=0;
        unsigned bridge_tag=0,native_tag=0,phy_token=0,physical_hold=0;
        bool allow_completion=false;
        Code codeword{};
    };
    struct MaintenanceHead {
        Word tag,slot,source_epoch,group_epoch,base,end,status;
        std::array<unsigned,6> masks;
        bool operator==(const MaintenanceHead& x) const {
            return tag==x.tag&&slot==x.slot&&source_epoch==x.source_epoch&&group_epoch==x.group_epoch&&
                   base==x.base&&end==x.end&&status==x.status&&masks==x.masks;
        }
    };
    std::array<MaintenanceFlight,4> maintenance{};
    std::array<Code,Images> maintenance_preimage{};
    std::optional<MaintenanceHead> maintenance_hold,maintenance_paid_result;
    bool maintenance_running=false;
    unsigned maintenance_revoke_pay=0,maintenance_blocked=0,maintenance_cmd=0,maintenance_next=0;
    unsigned maintenance_writes=0,maintenance_reads=0,maintenance_errors=0,maintenance_native=0;
    unsigned maintenance_results=0,maintenance_held=0,maintenance_retry_hold=0;
    unsigned pre_dcr_write'''),
    ("use same physical model only after the old proof", r'''        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;
        for(unsigned l=0;l<lanes;++l) {''', r'''        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;
        if(maintenance_running){drive_maintenance_phy();return;}
        for(unsigned l=0;l<lanes;++l) {'''),
    ("unchanged old c0 through c7 bridge", r'''        for(unsigned c=0;c<first_patrol;++c) {''', r'''        for(unsigned c=0;c<maintenance_client;++c) {'''),
    ("strict legacy path still excludes separately added c8 and patrol", r'''                need(c<first_patrol&&x!=Events&&!debt[x].guard&&debt[x].forwarded&&''', r'''                need(c<maintenance_client&&x!=Events&&!debt[x].guard&&debt[x].forwarded&&'''),
    ("closed mount admits no maintenance", r'''             !d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid&&
             !d.exchange_req_valid&&!d.exchange_rsp_valid&&!d.loan_adapter_active&&''', r'''             !d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid&&
             !d.p124_cmd_ready&&!d.p124_result_valid&&
             !d.exchange_req_valid&&!d.exchange_rsp_valid&&!d.loan_adapter_active&&'''),
    ("sample the preexisting actual P123 handshake", r'''            const unsigned prior_abort_results=abort_results, prior_snapshot_results=snapshot_results;
            abort_edges();''', r'''            const unsigned prior_abort_results=abort_results, prior_snapshot_results=snapshot_results;
            observe_maintenance_before_revoke_payment();
            abort_edges();'''),
    ("new passive fixture host pins start clear", r'''        d.submit_slot=0;d.raw_ready=0;d.p120_result_allow=0;d.p121_result_ready=0;d.p122_result_ready=0;d.p123_result_ready=0;
        d.audit_cmd_valid''', r'''        d.submit_slot=0;d.raw_ready=0;d.p120_result_allow=0;d.p121_result_ready=0;d.p122_result_ready=0;d.p123_result_ready=0;
        d.p124_cmd_valid=d.p124_result_ready=d.p124_cmd_slot=0;
        d.p124_cmd_tag=d.p124_cmd_source_epoch=d.p124_cmd_group_epoch=d.p124_cmd_source_base=d.p124_cmd_source_end=0;
        d.audit_cmd_valid'''),
    ("old late control never leaks c8 authority", r'''                    need(d.tile_faults&&d.p123_fault&&!d.control_take[0]&&!d.control_take[1]
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid''', r'''                    need(d.tile_faults&&d.p123_fault&&!d.control_take[0]&&!d.control_take[1]
                         &&!d.p124_cmd_ready&&!d.p124_result_valid&&!maintenance_path_visible()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid'''),
    ("present exact held new command before original audit receipt payment", r'''            until([&]{return d.p123_result_valid;},"actual P111 qualification write/ACK did not yield revoke result");
            step(hold);
            d.p123_result_ready=1;''', r'''            until([&]{return d.p123_result_valid;},"actual P111 qualification write/ACK did not yield revoke result");
            if(maintenance_mode!=MaintenanceMode::None)offer_maintenance(j);
            step(hold);
            d.p123_result_ready=1;'''),
    ("retained old proof before first new accepted command or physical bytes", r'''            d.p123_result_ready=0;
            step(4);
            need(revocations==1&&revoke_acks==1&&revoke_results==1&&revoke_holds>=hold,''', r'''            d.p123_result_ready=0;
            if(maintenance_mode!=MaintenanceMode::None) {
                need(revocations==1&&revoke_acks==1&&revoke_results==1&&revoke_holds>=hold&&
                     maintenance_revoke_pay&&maintenance_blocked>=hold&&!maintenance_path_visible()&&
                     !d.p124_result_valid&&d.p124_cmd_valid,
                     "new command did not remain exact through original independently accepted P123 result");
                return; // The unchanged paid stock/physical ledger is checked before c8 can capture.
            }
            step(4);
            need(revocations==1&&revoke_acks==1&&revoke_results==1&&revoke_holds>=hold,'''),
    ("dedicated real c8 proof phases", r'''    void mounted() {
        fill_both();run_job(jobs[0]);''', r'''    static constexpr Word maintenance_tag=0x4d543124;
    bool maintenance_write_error() const {return maintenance_mode==MaintenanceMode::UpperWriteError;}
    unsigned maintenance_ops() const {return maintenance_write_error()?2u:4u;}
    static constexpr Image maintenance_image(unsigned n) {return src_image(1,n&1u);}
    static constexpr bool maintenance_write(unsigned n) {return n<2u;}
    bool maintenance_error(unsigned n) const {return maintenance_write_error()&&n==1u;}
    static constexpr unsigned maintenance_guard_tag(unsigned n) {
        return ((source_epochs[1]<<2)|n)&255u;
    }

    bool bridge_maintenance_visible() const {
        return bit(d.bridge_req_valid|d.bridge_req_fire|d.bridge_rsp_valid|d.bridge_rsp_fire,
                   maintenance_client);
    }
    bool maintenance_path_visible() const {
        if(bridge_maintenance_visible()||d.lane_native_req_c8_owner||d.lane_c8_rsp_valid)return true;
        for(unsigned l=0;l<lanes;++l)if(bit(d.lane_guard_valid[l],maintenance_client))return true;
        return false;
    }
    static const Code& maintenance_zero_code() {
        static const Code zero=encode(Beat{});
        return zero;
    }
    void observe_maintenance_before_revoke_payment() {
        // Keep historical check counts and receipts unchanged when the opt-in
        // interface is idle, but never silently accept spontaneous c8 work.
        if(maintenance_path_visible()||d.p124_result_valid)
            need(false,"maintenance offered work before a distinct command and paid P123");
        if(maintenance_mode==MaintenanceMode::None||!d.p124_cmd_valid)return;
        need(d.p123_result_valid&&!d.p124_cmd_ready&&!d.p124_busy&&!maintenance_revoke_pay&&
             d.p124_cmd_tag==maintenance_tag&&d.p124_cmd_slot==1&&
             d.p124_cmd_source_epoch==source_epochs[1]&&d.p124_cmd_group_epoch==epochs[0]&&
             d.p124_cmd_source_base==source_bases[1]&&d.p124_cmd_source_end==source_bases[1]+128,
             "exact maintenance command was not held behind original unpaid P123, including its payment edge");
        if(d.p123_result_ready)maintenance_revoke_pay=cycles;
        else ++maintenance_blocked;
    }
    void offer_maintenance(const Job& job,Word tag=maintenance_tag) {
        need(job.slot()==1&&job.epoch()==epochs[0]&&job.source_epoch()==source_epochs[1]&&job.media_error(),
             "test command did not name the original failing selected scope");
        d.p124_cmd_tag=tag;d.p124_cmd_slot=job.slot();d.p124_cmd_source_epoch=job.source_epoch();
        d.p124_cmd_group_epoch=job.epoch();d.p124_cmd_source_base=Word(source_bases[job.slot()]);
        d.p124_cmd_source_end=d.p124_cmd_source_base+128u;d.p124_cmd_valid=1;
        settle();
    }
    void drive_maintenance_phy() {
        if(maintenance_next>=maintenance_ops())return;
        const unsigned n=maintenance_next,l=stripe(maintenance_image(n));
        const auto& t=maintenance[n];
        if(!t.cas||t.phy_pay||!t.allow_completion||cycles<t.cas+4)return;
        d.phy_cpl_valid=1u<<l;d.phy_cpl_token[l]=t.phy_token;
        d.phy_cpl_write=maintenance_write(n)?(1u<<l):0;
        d.phy_cpl_error=maintenance_error(n)?(1u<<l):0;
        pack(d.phy_cpl_rcode[l],maintenance_write(n)?Code{}:t.codeword);
    }

    void retained_maintenance_fence() {
        const auto& j=jobs[0];
        need(active==&j&&j.media_error()&&j.raw==1&&j.decoded_bytes==37&&j.banks[0]*8==32&&j.banks[2]*8==32&&
             !j.group_retires&&!j.cleared&&!jobs[1].host&&!jobs[1].reserved&&
             !upload[0].loans&&!upload[0].released&&!upload[1].released&&
             j.member[0].wait_write==0&&j.member[1].wait_write==0&&
             j.member[0].wakes==0&&j.member[1].wakes==0&&j.member[0].local_returns==0&&
             j.member[1].local_returns==0&&snapshot_owner==&j&&snapshot_failed&&origin_mask()==1&&
             snapshot_error_paid==1&&snapshot_disposed_writes==1&&snapshot_dispose_acks==1&&snapshot_results==1&&
             revocations==1&&revoke_acks==1&&revoke_results==1&&abort_commits==1&&abort_results==1,
             "maintenance changed the original c6 failure, stock committed prefix, or historical ownership ledger");
        need(d.media_open&&d.storage_format==rs_format&&d.group_quarantined&&d.scope_valid&&d.scope_live&&
             d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined&&d.selected_slot==1&&
             d.selected_source_epoch==j.source_epoch()&&d.selected_group_epoch==j.epoch()&&
             d.selected_seq==seq_pair(0)&&d.selected_source_base==source_bases[1]&&
             d.selected_source_end==source_bases[1]+128u&&d.selected_metadata_base==metadata_bases[1]&&
             d.selected_metadata_end==metadata_bases[1]+128u&&d.tile_sealed==3&&d.p121_abort_quiesced==3&&
             d.snapshot_scope_active&&d.snapshot_idle&&d.snapshot_media_error&&d.snapshot_valid_mask==0&&d.p122_disposed,
             "maintenance displaced original failed selected source, stock tombstones, or disposed snapshot");
        need(d.fill_lease_active==3&&d.fill_source_b_paid==3&&d.fill_source_write_paid_mask==15&&
             d.fill_source_paid_prefix_bytes==0x8080&&d.fill_quarantined==2&&d.fill_source_prepared==3&&
             field(d.fill_lease_epoch,32,0)==source_epochs[0]&&field(d.fill_lease_epoch,32,1)==source_epochs[1]&&
             field(d.fill_status,4,0)==1&&field(d.fill_status,4,1)==6&&d.qualified_source==1&&
             field(d.qualified_epoch,32,0)==source_epochs[0]&&field(d.qualified_epoch,32,1)==0&&
             d.p123_revoked_source==2&&d.p123_audit_record_live==3&&
             field(d.p123_audit_record_epoch,32,0)==source_epochs[0]&&
             field(d.p123_audit_record_epoch,32,1)==source_epochs[1]&&
             d.audit_slot_parked==2&&d.audit_slot_transport_fault==2,
             "maintenance changed original B write accounting or unselected A lease and audit record");
        need(!d.submit_ready&&!d.host_bind_fire&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire&&
             !d.loan_valid&&!d.loan_release_valid&&!d.fill_release_fire&&!d.group_retire_fire&&!d.fill_arm_ready&&
             !d.raw_valid&&!d.guard_req_valid&&!d.guard_rsp_valid&&!d.dxa_req_valid[0]&&!d.dxa_req_valid[1]&&
             !d.snapshot_demand_fire&&!d.snapshot_hit_fire&&!d.snapshot_miss_fire&&!d.snapshot_fill_fire&&
             !d.snapshot_guard_pay_fire&&!d.audit_cmd_fire&&!d.audit_rsp_fire&&!d.audit_active&&!d.audit_guard_owed&&
             !d.p120_state_fire&&!d.p120_actual_write&&!d.p121_abort_commit&&!d.p121_result_valid&&
             !d.p122_dispose_taken&&!d.p122_result_valid&&!d.p123_revoke_taken&&!d.p123_ack_fire&&
             !d.p123_result_valid&&!d.boot_start&&!d.bank_fire&&!d.txbar_offer[0]&&!d.txbar_offer[1]&&
             !d.stock_unlock[0]&&!d.stock_unlock[1]&&!d.span_take&&!d.span_busy&&!d.span_rsp_valid&&
             !d.child_run_fire&&!d.scrub_req_valid,
             "maintenance reopened stock, generated ordinary or patrol work, mutated audit or released a lease");
        for(unsigned r=0;r<2;++r)
            need(d.member_lease[r]&&d.member_epoch[r]==j.epoch()&&d.member_seq[r]==j.member[r].seq()&&
                 !d.control_take[r]&&!d.i_req_valid[r]&&!d.d_req_valid[r]&&
                 !d.i_rsp_valid[r]&&!d.d_rsp_valid[r],
                 "fenced maintenance touched the actual stock core I/D/control or original member lease");
        need(!d.p120_provenance_fault&&!d.p121_fault&&!d.p122_fault&&!d.p123_fault&&!d.p124_fault&&
             !d.tile_faults&&!d.loan_adapter_protocol_fault&&!d.selector_protocol_fault&&!d.snapshot_protocol_fault&&
             !d.protocol_fault&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault&&!d.refresh_overdue&&
             !d.lane_guard_protocol_fault&&!d.router_protocol_fault&&!d.audit_common_fault&&
             !d.fill_protocol_fault&&!d.fill_common_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault,
             "matching maintenance-owned error/clear work polluted historical transport diagnostics");
    }

    void maintenance_physical(MaintenanceFlight& t,unsigned n) {
        const Image image=maintenance_image(n);
        const unsigned owned_lane=stripe(image);
        const bool wr=maintenance_write(n);
        for(unsigned l=0;l<lanes;++l) {
            const bool accepted_cmd=bit(d.phy_cmd_valid&d.phy_cmd_ready,l);
            if(accepted_cmd) {
                const unsigned op=d.phy_cmd_op[l],b=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                need(op<=Ref&&b<8,"unknown real maintenance PHY command or bank");
                auto& open=rows[l][b];
                if(op==Rd||op==Wr) {
                    need(n<maintenance_ops()&&l==owned_lane&&t.native&&t.native<cycles&&!t.cas&&
                         open&&*open==row&&(row*8+b)*64+col==local(image)&&op==(wr?Wr:Rd)&&
                         code==(wr?maintenance_zero_code():Code{}),
                         "c8 true PHY CAS was extra, wrong actual address/order, or not the full independent zero codeword");
                    t.cas=cycles;t.phy_token=d.phy_cmd_token[l];t.codeword=wr?code:backing[image];
                    if(wr)++maintenance_writes;else ++maintenance_reads;
                    if(wr)need(backing[image]==maintenance_preimage[image]&&backing[image]!=code,
                               "c8 WRITE changed the test backing before its own physical acknowledgement");
                    else need(maintenance[0].guard_pay&&maintenance[1].guard_pay&&
                              t.codeword==maintenance_zero_code(),
                              "explicit readback did not read the genuinely paid written zero codeword");
                } else {
                    need(!d.phy_cmd_token[l]&&code==Code{},"non-data PHY command carried a token or codeword");
                    if(op==Act){need(!open,"real ACT reused an open bank");open=row;}
                    else if(op==Pre){need(open.has_value(),"real PRE lacked an open bank");open.reset();}
                    else need(!open,"real autonomous REF failed to close its bank");
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(n<maintenance_ops()&&l==owned_lane&&t.cas&&t.cas+4<=cycles&&!t.phy_pay&&
                     t.allow_completion&&bit(d.phy_cpl_ready,l)&&d.phy_cpl_token[l]==t.phy_token&&
                     bit(d.phy_cpl_write,l)==wr&&bit(d.phy_cpl_error,l)==maintenance_error(n)&&
                     unpack<72>(d.phy_cpl_rcode[l])==(wr?Code{}:t.codeword)&&
                     d.p124_execution_safe&&!d.p124_issue_safe,
                     "maintenance payment was not the actual owned lane/token/direction or leaked the fresh-issue fence");
                if(wr) {
                    need(backing[image]==maintenance_preimage[image],
                         "maintenance backing changed before matching true physical WRITE result");
                    if(!maintenance_error(n))backing[image]=t.codeword;
                }
                if(maintenance_error(n))++maintenance_errors;
                t.phy_pay=cycles;
            }
        }
    }

    void maintenance_transport() {
        const bool running_op=maintenance_next<maintenance_ops();
        const unsigned n=maintenance_next;
        // Provide a bounded inactive record for row maintenance after all c8
        // data work is paid. Data activity in that state is rejected.
        MaintenanceFlight inactive{};
        auto& t=running_op?maintenance[n]:inactive;
        const Image image=maintenance_image(n);
        const unsigned owned_lane=stripe(image);
        const unsigned guard_op=maintenance_write(n)?write:read;
        const unsigned guard_tag=maintenance_guard_tag(n);
        const bool expect_error=maintenance_error(n);
        const unsigned c=maintenance_client;
        const bool req=bit(d.bridge_req_valid,c),rsp=bit(d.bridge_rsp_valid,c);
        const bool issue=bit(d.bridge_req_fire,c),pay=bit(d.bridge_rsp_fire,c);
        constexpr unsigned old_clients_mask=(1u<<maintenance_client)-1u;
        need(!((d.bridge_req_valid|d.bridge_req_fire|d.bridge_rsp_valid|d.bridge_rsp_fire)&old_clients_mask)&&
             issue==bool(req&&bit(d.bridge_req_ready,c))&&pay==bool(rsp&&bit(d.bridge_rsp_ready,c))&&
             (!(req||rsp)||running_op)&&!(req&&rsp),
             "maintenance escaped dedicated c8 or observed invalid bridge acceptance");
        if(req) {
            need(maintenance_cmd&&maintenance_cmd<cycles&&!t.bridge&&
                 (n==0||(maintenance[n-1].guard_pay&&maintenance[n-1].guard_pay<cycles))&&
                 d.bridge_req_op[c]==guard_op&&d.bridge_req_beat[c]==physical[image]/64&&
                 d.bridge_req_tag[c]==guard_tag&&
                 d.bridge_req_strobe[c]==(maintenance_write(n)?~Quad(0):Quad(0))&&
                 unpack<64>(d.bridge_req_data[c])==Beat{},
                 "c8 did not offer lower W/upper W/lower R/upper R with exact full beat, byte-enable and tag");
            if(issue){t.bridge=cycles;t.bridge_tag=d.bridge_req_tag[c];}
        }
        need(d.lane_c8_rsp_fire==(d.lane_c8_rsp_valid&d.lane_c8_rsp_ready)&&
             d.lane_c8_rsp_fire==(pay?(1u<<owned_lane):0u),
             "c8 bridge payment was not the own actual lane guard response handshake");
        for(unsigned l=0;l<lanes;++l) {
            const bool lane_req=bit(d.lane_guard_valid[l],c);
            const bool lane_issue=bit(d.lane_guard_fire[l],c);
            const bool nr=bit(d.lane_native_req_valid,l),ns=bit(d.lane_native_rsp_valid,l);
            need((d.lane_guard_valid[l]&~(1u<<c))==0&&
                 d.lane_guard_fire[l]==(d.lane_guard_valid[l]&d.lane_guard_ready[l])&&
                 (!(lane_req||nr||ns||bit(d.lane_c8_rsp_valid,l))|| (running_op&&l==owned_lane)),
                 "old or peer client generated new lane work, or c8 used the wrong physical stripe");
            if(lane_req) {
                need(t.bridge&&t.bridge<cycles&&!t.lane&&d.lane_guard_op[l][c]==guard_op&&
                     d.lane_guard_beat[l][c]==local(image)&&d.lane_guard_tag[l][c]==t.bridge_tag&&
                     unpack<64>(d.lane_c8_req_data[l])==Beat{}&&
                     d.lane_c8_req_strobe[l]==(maintenance_write(n)?~Quad(0):Quad(0)),
                     "actual lane guard lost original c8 allocation, normalized beat or full strobe/data");
                if(lane_issue)t.lane=cycles;
            }
            if(nr) {
                need(t.lane&&t.lane<cycles&&!t.native&&bit(d.lane_native_req_c8_owner,l)&&
                     bit(d.lane_native_req_write,l)==maintenance_write(n)&&
                     d.lane_native_req_beat[l]==local(image)&&unpack<64>(d.lane_native_req_data[l])==Beat{},
                     "c8 lower guarded op did not produce its true owned WRITE/READ, or ran a pre-read RMW");
                if(bit(d.lane_native_req_ready,l)){t.native=cycles;t.native_tag=d.lane_native_req_tag[l];}
            }
            if(ns) {
                need(t.phy_pay&&t.phy_pay<cycles&&!t.native_pay&&
                     d.lane_native_rsp_tag[l]==t.native_tag&&bit(d.lane_native_rsp_write,l)==maintenance_write(n)&&
                     !bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==expect_error&&
                     unpack<64>(d.lane_native_rsp_data[l])==Beat{},
                     "c8 native terminal did not follow own true physical payment, or misreported media outcome");
                if(bit(d.lane_native_rsp_ready,l)){t.native_pay=cycles;++maintenance_native;}
            }
            if(bit(d.lane_c8_rsp_valid,l))
                need(t.native_pay&&t.native_pay<cycles&&!t.guard_pay&&d.lane_c8_rsp_op[l]==guard_op&&
                     d.lane_c8_rsp_tag[l]==t.bridge_tag&&!bit(d.lane_c8_rsp_corrected,l)&&
                     bit(d.lane_c8_rsp_error,l)==expect_error&&unpack<64>(d.lane_c8_rsp_data[l])==Beat{},
                     "c8 lane terminal did not carry the exact settled lower op/tag/status/data");
        }
        if(rsp)
            need(t.native_pay&&t.native_pay<cycles&&!t.guard_pay&&bit(d.lane_c8_rsp_valid,owned_lane)&&
                 d.bridge_rsp_op[c]==guard_op&&d.bridge_rsp_tag[c]==t.bridge_tag&&
                 !bit(d.bridge_rsp_corrected,c)&&bit(d.bridge_rsp_error,c)==expect_error&&
                 unpack<64>(d.bridge_rsp_data[c])==Beat{},
                 "c8 owner received an unowned, nonzero, corrected, or imprecise guard response");
        if(t.cas&&!t.allow_completion&&!t.phy_pay&&t.cas<cycles) {
            need(!d.phy_cpl_valid&&!rsp&&!d.p124_result_valid&&!req,
                 "unpaid true c8 physical completion allowed new command or public result");
            ++t.physical_hold;
        }
        maintenance_physical(t,n);
        if(pay){t.guard_pay=cycles;++maintenance_next;}
        for(unsigned k=0;k<Images;++k) {
            const bool written=(k==BSrc0&&maintenance[0].phy_pay)||
                               (k==BSrc1&&maintenance[1].phy_pay&&!maintenance_write_error());
            need(backing[k]==(written?maintenance_zero_code():maintenance_preimage[k]),
                 "only actual matching clean P124 WRITE may change selected backing; peer/metadata changed");
        }
    }

    void maintenance_tick() {
        need(cycles<18000,"bounded true maintenance phase exceeded total stock checkpoint budget");
        settle();
        retained_maintenance_fence();
        const bool cmd=d.p124_cmd_valid&&d.p124_cmd_ready;
        if(cmd) {
            need(maintenance_revoke_pay&&cycles>maintenance_revoke_pay&&!maintenance_cmd&&
                 d.p124_issue_safe&&d.p124_execution_safe&&!d.phy_cpl_valid&&!d.p124_result_valid&&
                 !bridge_maintenance_visible()&&d.p124_cmd_tag==maintenance_tag&&d.p124_cmd_slot==1&&
                 d.p124_cmd_source_epoch==source_epochs[1]&&d.p124_cmd_group_epoch==epochs[0]&&
                 d.p124_cmd_source_base==source_bases[1]&&d.p124_cmd_source_end==source_bases[1]+128,
                 "maintenance accepted a retry or unregistered/stale/wrong host authority");
            maintenance_cmd=cycles;
        }
        const unsigned prior_settled=maintenance_next;
        maintenance_transport();
        const bool result=d.p124_result_valid&&d.p124_result_ready;
        if(maintenance_hold)need(d.p124_result_valid,"earned maintenance terminal was withdrawn under hold");
        if(d.p124_result_valid) {
            std::array<unsigned,6> paid{};
            for(unsigned n=0;n<maintenance.size();++n) {
                const auto& t=maintenance[n];
                const unsigned mask=1u<<(n&1u);
                if(maintenance_write(n)) {
                    if(t.bridge)paid[0]|=mask;
                    if(t.guard_pay)paid[1]|=mask;
                    if(t.guard_pay&&!maintenance_error(n))paid[2]|=mask;
                } else {
                    if(t.bridge)paid[3]|=mask;
                    if(t.guard_pay){paid[4]|=mask;paid[5]|=mask;}
                }
            }
            const MaintenanceHead got{d.p124_result_tag,d.p124_result_slot,d.p124_result_source_epoch,
                d.p124_result_group_epoch,d.p124_result_source_base,d.p124_result_source_end,d.p124_result_status,
                {d.p124_result_write_issued_mask,d.p124_result_write_paid_mask,d.p124_result_write_confirmed_mask,
                 d.p124_result_read_issued_mask,d.p124_result_read_paid_mask,d.p124_result_verified_mask}};
            const MaintenanceHead want{maintenance_tag,1,source_epochs[1],epochs[0],Word(source_bases[1]),
                Word(source_bases[1]+128),maintenance_write_error()?3u:0u,
                maintenance_write_error()?std::array<unsigned,6>{3,3,1,0,0,0}:
                                          std::array<unsigned,6>{3,3,3,3,3,3}};
            need(maintenance_cmd&&prior_settled==maintenance_ops()&&!maintenance_results&&
                 maintenance[maintenance_ops()-1].guard_pay<cycles&&
                 (maintenance_write_error()||maintenance[3].guard_pay+2<=cycles)&&!maintenance_path_visible()&&
                 d.p124_busy&&bool(d.p124_parked)==maintenance_write_error()&&
                 got==want&&got.masks==paid&&(!maintenance_hold||got==*maintenance_hold),
                 "unstable, premature or incorrect typed c8 result/masks (paid is not confirmed or verified)");
            if(result) {maintenance_paid_result=got;maintenance_hold.reset();++maintenance_results;}
            else {maintenance_hold=got;++maintenance_held;}
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p124_cmd_valid=0;
        settle();
    }

    template<class F> void maintenance_until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n)maintenance_tick();
        need(done(),message);
    }

    void run_maintenance() {
        auto& j=jobs[0];
        need(mode==UpperMedia&&maintenance_mode!=MaintenanceMode::None&&maintenance_revoke_pay&&
             maintenance_blocked>=hold&&revoke_results==1&&revoke_holds>=hold&&d.p124_cmd_valid&&
             !d.p123_result_valid&&!bridge_maintenance_visible()&&phy_reads==8&&phy_writes==6&&phy_errors==1&&
             guard_admits==14&&native_retire==14&&debt[payload_event(0,first_upper)].phy&&
             debt[payload_event(0,first_upper)].returned&&
             backing[BSrc0]==uploaded_code[BSrc0]&&backing[BSrc1]==uploaded_code[BSrc1],
             "maintenance lacked frozen actual preimage, later c6 failure and earlier paid P123 checkpoint");
        maintenance_preimage=backing;
        maintenance_running=true;
        phase="accept distinct exact host command after original P123 payment";
        maintenance_until([&]{return maintenance_cmd!=0;},"exact post-P123 maintenance command never accepted");
        for(unsigned n=0;n<maintenance_ops();++n) {
            phase=n==0?"hold actual selected lower zero WRITE":
                  n==1?"hold actual selected upper zero WRITE":
                  n==2?"hold actual selected lower READ verification":"hold actual selected upper READ verification";
            auto& t=maintenance[n];
            maintenance_until([&]{return t.cas!=0;},"maintenance did not reach genuine physical CAS");
            for(unsigned x=0;x<hold;++x)maintenance_tick();
            need(t.physical_hold==hold&&!t.phy_pay&&!t.native_pay&&!t.guard_pay&&!d.p124_result_valid,
                 "did not hold a genuine unpaid maintenance physical token for the full interval");
            t.allow_completion=true;
            maintenance_until([&]{return t.guard_pay!=0;},"actual maintenance lower debt did not settle");
            need(t.bridge<t.lane&&t.lane<t.native&&t.native<t.cas&&t.cas<t.phy_pay&&
                 t.phy_pay<t.native_pay&&t.native_pay<t.guard_pay&&maintenance_next==n+1,
                 "actual c8 edge-by-edge provenance was incomplete or unordered");
        }
        phase="hold exact earned c8 typed result under public backpressure";
        maintenance_until([&]{return bool(d.p124_result_valid);},"paid c8 operations did not make a result");
        for(unsigned n=0;n<hold;++n)maintenance_tick();
        d.p124_result_ready=1;
        maintenance_until([&]{return maintenance_results==1;},"public c8 result was not accepted");
        d.p124_result_ready=0;
        phase="retain the same source lease and refuse a second maintenance command";
        offer_maintenance(j,maintenance_tag+1);
        d.fill_arm_epoch=set_field(d.fill_arm_epoch,32,1,source_epochs[1]+1);
        d.fill_arm_valid=2;
        for(unsigned n=0;n<hold;++n) {
            need(d.p124_cmd_valid&&!d.p124_cmd_ready&&!d.p124_result_valid&&!d.p124_busy&&
                 !d.fill_arm_ready&&d.fill_arm_valid==2,
                 "maintenance receipt authorized replay, re-arm, or a second terminal");
            ++maintenance_retry_hold;maintenance_tick();
        }
        need(maintenance_held>=hold&&maintenance_results==1&&maintenance_writes==2&&
             maintenance_reads==(maintenance_write_error()?0u:2u)&&
             maintenance_errors==unsigned(maintenance_write_error())&&maintenance_native==maintenance_ops()&&
             maintenance_next==maintenance_ops()&&
             backing[BSrc0]==maintenance_zero_code()&&
             backing[BSrc1]==(maintenance_write_error()?maintenance_preimage[BSrc1]:maintenance_zero_code())&&
             !maintenance_hold&&maintenance_paid_result&&bool(d.p124_parked)==maintenance_write_error()&&
             phy_reads==8&&phy_writes==6&&phy_errors==1&&guard_admits==14&&native_retire==14,
             "maintenance wrote/verified the wrong prefix, duplicated obligations, or rewrote frozen original accounting");
        const auto& paid=*maintenance_paid_result;
        std::cout<<"PASS dxa_stock_failed_source_window_maintenance_"
                 <<(maintenance_write_error()?"upper_write_media_error":"mounted")
                 <<" checks="<<checks<<" cycles="<<cycles<<" original_reads="<<phy_reads
                 <<" original_writes="<<phy_writes<<" original_errors="<<phy_errors
                 <<" original_native="<<native_retire<<" original_guard="<<guard_admits
                 <<" original_decoded="<<j.decoded_bytes<<" original_role0_bytes="<<8*j.banks[0]
                 <<" original_role2_bytes="<<8*j.banks[2]<<" p123_paid="<<revoke_results
                 <<" snapshot_dispose="<<snapshot_disposed_writes<<" snapshot_dispose_ack="<<snapshot_dispose_acks
                 <<" snapshot_dispose_held="<<snapshot_result_hold<<" release_a="<<upload[0].release_checks
                 <<" release_b="<<upload[1].release_checks
                 <<" p123_paid_at="<<maintenance_revoke_pay<<" maintenance_cmd_at="<<maintenance_cmd
                 <<" maintenance_predecessor_held="<<maintenance_blocked
                 <<" maintenance_commands="<<unsigned(bool(maintenance_cmd))
                 <<" maintenance_phy_writes="<<maintenance_writes<<" maintenance_phy_reads="<<maintenance_reads
                 <<" maintenance_phy_errors="<<maintenance_errors<<" maintenance_native="<<maintenance_native
                 <<" maintenance_guard="<<maintenance_next
                 <<" held_w0="<<maintenance[0].physical_hold<<" held_w1="<<maintenance[1].physical_hold
                 <<" held_r0="<<maintenance[2].physical_hold<<" held_r1="<<maintenance[3].physical_hold
                 <<" typed_status="<<paid.status<<" write_issued_mask="<<paid.masks[0]
                 <<" write_paid_mask="<<paid.masks[1]<<" write_confirmed_mask="<<paid.masks[2]
                 <<" read_issued_mask="<<paid.masks[3]<<" read_paid_mask="<<paid.masks[4]<<" verified_mask="<<paid.masks[5]
                 <<" typed_results="<<maintenance_results<<" typed_held="<<maintenance_held
                 <<" retry_held="<<maintenance_retry_hold<<" peer_qualified="<<unsigned(d.qualified_source)
                 <<" retained_leases="<<unsigned(d.fill_lease_active)
                 <<" original_revoked="<<unsigned(d.p123_revoked_source)<<'\n';
    }
    void mounted() {
        fill_both();run_job(jobs[0]);'''),
    ("no changed accounting in the frozen five modes", r'''        verify_media_and_roles();
        report(mode==Good?"mounted":mode==AuditMismatch?"upper_b_audit_mismatch":"upper_b_read_media_error");''', r'''        verify_media_and_roles();
        if(maintenance_mode!=MaintenanceMode::None)run_maintenance();
        else report(mode==Good?"mounted":mode==AuditMismatch?"upper_b_audit_mismatch":"upper_b_read_media_error");'''),
    ("construct explicitly selected operation", r'''    explicit Bench(Mode m,bool probe):mode(m),late_probe(probe),event(media_events(m)) {''', r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm):mode(m),late_probe(probe),maintenance_mode(mm),event(media_events(m)) {'''),
    ("new independent invocation values", r'''    Mode mode=Good;
    bool late_probe=false;
    if(argc==2){''', r'''    Mode mode=Good;
    bool late_probe=false;
    MaintenanceMode maintenance_mode=MaintenanceMode::None;
    if(argc==2){'''),
    ("preserve existing control modes and add fresh focused cases", r'''        if(flag=="--p123-late-dcr"){mode=UpperMedia;late_probe=true;}
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;''', r'''        if(flag=="--p123-late-dcr"){mode=UpperMedia;late_probe=true;}
        else if(flag=="--p124-maintenance"){mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;}
        else if(flag=="--p124-upper-write-media-error"){mode=UpperMedia;maintenance_mode=MaintenanceMode::UpperWriteError;}
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;'''),
    ("launch chosen fixture", r'''    try{Bench b(mode,late_probe);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile "<<e.what()<<'\n';return 1;}''', r'''    try{Bench b(mode,late_probe,maintenance_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(maintenance_mode==MaintenanceMode::None?
            "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile":
            "dxa_stock_failed_source_window_maintenance")<<' '<<e.what()<<'\n';
        return 1;
    }'''),
)


def replace_once(text, prior, after, label):
    if text.count(prior) != 1:
        raise ValueError(f"expected one exact projection anchor: {label}")
    return text.replace(prior, after, 1)


def derive(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("not the exact P123 R4 native stock DV input")
    original = raw.decode("ascii")
    out = original
    for label, old, new in EDITS:
        out = replace_once(out, old, new, label)
    inverse = out
    for label, old, new in reversed(EDITS):
        inverse = replace_once(inverse, new, old, "inverse: " + label)
    if inverse.encode("ascii") != raw:
        raise ValueError("projection does not restore the byte-exact P123 input")
    return out.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("choose --check or one fresh output directory")
    try:
        out = derive(args.source.read_bytes())
        if args.out_dir is not None:
            args.out_dir.mkdir()
            (args.out_dir / OUTPUT).write_bytes(out)
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps({"input_sha256": SOURCE, "filename": OUTPUT, "bytes": len(out),
                      "sha256": hashlib.sha256(out).hexdigest(), "edits": len(EDITS),
                      "inverse_verified": True}, sort_keys=True))


if __name__ == "__main__":
    main()
