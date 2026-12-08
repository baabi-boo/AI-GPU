#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project opt-in P127 mounted selector DV from exact generated P126 C++.

The physical C++ fixture and the earlier typed receipts retain their checks.
Only two explicit P127 modes continue after actual selected-binder payment.
"""
import argparse
import hashlib
import json
from pathlib import Path

SOURCE = "8bb83673b1feb9e98300558e2b165ce3d9ba7dc03f789f2e10006ad65e869967"
OUTPUT = "tb_stock_failed_source_route_custody.cpp"

EDITS = (
    ("real model header (only new board)", r'''#include "Vtb_dxa_stock_failed_source_binder_custody_top.h"''', r'''#include "Vtb_dxa_stock_failed_source_route_custody_top.h"'''),
    ("optional route and denied binder scenarios", r'''enum class BinderMode { None, Apply, DenyBadP125 };''', r'''enum class BinderMode { None, Apply, DenyBadP125 };
enum class SelectorMode { None, Apply, DenyBadP126 };'''),
    ("actual passive root ABI", r'''    Vtb_dxa_stock_failed_source_binder_custody_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;
    const CustodyMode custody_mode;
    const BinderMode binder_mode;''', r'''    Vtb_dxa_stock_failed_source_route_custody_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;
    const CustodyMode custody_mode;
    const BinderMode binder_mode;
    const SelectorMode selector_mode;'''),
    ("new retained route ledger", r'''    unsigned binder_result_hold=0,binder_denied_prior_hold=0,binder_retry_hold=0,binder_arm_hold=0;
    unsigned pre_dcr_write''', r'''    unsigned binder_result_hold=0,binder_denied_prior_hold=0,binder_retry_hold=0,binder_arm_hold=0;
    struct RouteScope {
        Word slot,source_epoch,group_epoch,source_base,source_end,metadata_base,metadata_end;
        Quad member_seq;
        bool operator==(const RouteScope& x) const {
            return slot==x.slot&&source_epoch==x.source_epoch&&group_epoch==x.group_epoch&&
                   source_base==x.source_base&&source_end==x.source_end&&
                   metadata_base==x.metadata_base&&metadata_end==x.metadata_end&&member_seq==x.member_seq;
        }
    };
    struct RouteHead {
        Word tag,prior_tag,lender_tag,maintenance_tag;
        RouteScope scope;
        unsigned status,before_live,after_failed;
        bool operator==(const RouteHead& x) const {
            return tag==x.tag&&prior_tag==x.prior_tag&&lender_tag==x.lender_tag&&
                   maintenance_tag==x.maintenance_tag&&scope==x.scope&&status==x.status&&
                   before_live==x.before_live&&after_failed==x.after_failed;
        }
    };
    std::optional<RouteScope> route_saved_scope;
    std::optional<LenderImage> route_saved_lenders;
    std::optional<RouteHead> route_held,route_paid_result;
    unsigned route_prior_at=0,route_prior_hold=0,route_books=0,route_cmd_at=0,route_take_at=0;
    unsigned route_transition_at=0,route_ack_at=0,route_result_at=0;
    unsigned route_result_hold=0,route_denied_hold=0,route_arm_hold=0,route_retry_hold=0;
    unsigned pre_dcr_write'''),
    ("old stock no route apply", r'''            no_binder_apply_before_p125();
            abort_edges();''', r'''            no_binder_apply_before_p125();
            no_new_route_effect();
            abort_edges();'''),
    ("old physical maintenance no route apply", r'''        observe_custody_predecessor();
        no_binder_apply_before_p125();
        retained_maintenance_fence();''', r'''        observe_custody_predecessor();
        no_binder_apply_before_p125();
        no_new_route_effect();
        retained_maintenance_fence();'''),
    ("old lender stage no route apply", r'''        observe_binder_predecessor();
        const bool require_safe=''', r'''        observe_binder_predecessor();
        no_new_route_effect();
        const bool require_safe='''),
    ("init new independent host pins", r'''        d.p126_cmd_valid=d.p126_result_ready=d.p126_cmd_slot=0;''', r'''        d.p127_cmd_valid=d.p127_result_ready=d.p127_cmd_slot=0;
        d.p127_cmd_tag=d.p127_cmd_prior_tag=d.p127_cmd_lender_tag=d.p127_cmd_maintenance_tag=0;
        d.p127_cmd_source_epoch=d.p127_cmd_group_epoch=d.p127_cmd_source_base=d.p127_cmd_source_end=0;
        d.p127_cmd_metadata_base=d.p127_cmd_metadata_end=0;d.p127_cmd_member_seq=0;
        d.p126_cmd_valid=d.p126_result_ready=d.p126_cmd_slot=0;'''),
    ("unchanged inherited late fault cannot enter new route", r'''                         &&!d.p126_cmd_ready&&!d.p126_actual_prior_book&&!early_binder_activity()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid''', r'''                         &&!d.p126_cmd_ready&&!d.p126_actual_prior_book&&!early_binder_activity()
                         &&!d.p127_cmd_ready&&!d.p127_actual_prior_book&&!premature_route_effect()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid'''),
    ("one deliberately wrong lineage case only", r'''        return d.p126_cmd_valid&&d.p126_cmd_tag==tag&&d.p126_cmd_prior_tag==custody_tag&&''', r'''        return d.p126_cmd_valid&&d.p126_cmd_tag==tag&&d.p126_cmd_prior_tag==binder_lender_identity()&&'''),
    ("drive entire otherwise exact P126 command", r'''        d.p126_cmd_valid=1;d.p126_cmd_tag=tag;d.p126_cmd_prior_tag=custody_tag;''', r'''        d.p126_cmd_valid=1;d.p126_cmd_tag=tag;d.p126_cmd_prior_tag=binder_lender_identity();'''),
    ("sample prior and fresh route authority before P126 result uptake", r'''        need(cycles<18000,"bounded mounted binder custody phase exhausted its simulation budget");
        settle();
        need(binder_lender_before''', r'''        need(cycles<18000,"bounded mounted binder custody phase exhausted its simulation budget");
        settle();
        observe_route_predecessor();
        need(binder_lender_before'''),
    ("P126 typed denial must not mutate binder", r'''            need(binder_apply_case()&&binder_cmd_at&&binder_cmd_at<cycles&&!cmd&&!moved&&''', r'''            need(binder_apply_case()&&!route_deny_bad_binder()&&binder_cmd_at&&binder_cmd_at<cycles&&!cmd&&!moved&&'''),
    ("expect genuine typed BAD_COMMAND only in new directed negative", r'''            const BinderHead want{binder_tag,custody_tag,maintenance_tag,1,source_epochs[1],epochs[0],
                                  Word(source_bases[1]),Word(source_bases[1]+128),seq_pair(0),0,1,1};''', r'''            const bool bad=route_deny_bad_binder();
            const BinderHead want{binder_tag,binder_lender_identity(),maintenance_tag,1,source_epochs[1],epochs[0],
                                  Word(source_bases[1]),Word(source_bases[1]+128),seq_pair(0),bad?1u:0u,1,bad?0u:1u};'''),
    ("deny only after actual binder command, no forged P126 native movement", r'''            need(binder_apply_case()&&moved&&binder_ack_at&&binder_ack_at<cycles&&!binder_paid_result&&
                 d.p126_busy&&!d.p126_taken&&!d.p126_ack_fire&&got==want&&(!binder_held||got==*binder_held),''', r'''            const bool causal=bad?binder_cmd_at&&binder_cmd_at<cycles&&!moved&&!binder_ack_at:
                                   moved&&binder_ack_at&&binder_ack_at<cycles;
            need(binder_apply_case()&&causal&&!binder_paid_result&&
                 d.p126_busy&&!d.p126_taken&&!d.p126_ack_fire&&got==want&&(!binder_held||got==*binder_held),'''),
    ("real P126 paid BAD_COMMAND branch with unmodified true P125 custody", r'''             "new binder phase lacked exact older paid retained/declined P125 predecessor");
        if(binder_apply_case()) {''', r'''             "new binder phase lacked exact older paid retained/declined P125 predecessor");
        if(route_deny_bad_binder()) {
            phase="accept P126 with one wrong P125 predecessor tag after actual P125 APPLIED";
            need(binder_apply_case()&&custody_paid_result->status==0&&custody_paid_result->tag==custody_tag&&
                 custody_paid_result->maintenance_tag==maintenance_tag&&custody_paid_result->before==3&&
                 custody_paid_result->after==1&&custody_paid_result->failed==2&&
                 binder_lender_identity()!=custody_paid_result->tag&&custody_rearm_is_held(),
                 "P126 BAD_COMMAND case lacked real P125 lower success and a single deliberate tag difference");
            binder_until([&]{return binder_cmd_at!=0;},"old qualified P125 did not admit actual P126 denial command");
            binder_until([&]{return bool(d.p126_result_valid);},"bad binder command did not make real typed denial");
            phase="hold actual P126 BAD_COMMAND alongside unchanged denied route administration";
            offer_route();
            for(unsigned n=0;n<hold;++n)binder_tick();
            d.p126_result_ready=1;
            binder_until([&]{return bool(binder_paid_result);},"host did not actually accept P126 BAD_COMMAND");
            d.p126_result_ready=0;
            need(binder_result_hold==hold&&binder_paid_result->status==1&&
                 !binder_take_at&&!binder_transition_at&&!binder_ack_at&&
                 d.p126_binder_parked&&!d.p126_binder_failed_custody&&d.p126_binder_owned_failed,
                 "typed bad P126 command rewrote actual original binder");
            run_route(j);
            return;
        }
        if(binder_apply_case()) {'''),
    ("hold exact route command over real P126 prior result", r'''            binder_until([&]{return bool(d.p126_result_valid);},"exact delayed binder ACK did not yield typed result");
            for(unsigned n=0;n<hold;++n)binder_tick();''', r'''            binder_until([&]{return bool(d.p126_result_valid);},"exact delayed binder ACK did not yield typed result");
            if(route_apply_case())offer_route();
            for(unsigned n=0;n<hold;++n)binder_tick();'''),
    ("start selected route only after entire earlier binder oracle", r'''                 "binder proof, host command, raw change, lower ACK and output pay were not distinct real edges");
        } else {''', r'''                 "binder proof, host command, raw change, lower ACK and output pay were not distinct real edges");
            if(route_apply_case()){run_route(j);return;}
        } else {'''),
    ("append independent actual selector proof before top runner", r'''    void mounted() {
        fill_both();run_job(jobs[0]);''', r'''    static constexpr Word route_tag=0x52541127;
    bool route_apply_case() const {return selector_mode==SelectorMode::Apply;}
    bool route_deny_bad_binder() const {return selector_mode==SelectorMode::DenyBadP126;}
    Word binder_lender_identity() const {
        // Only the P126 command's P125 tag is wrong in this case. The
        // actual P125 source/lender authority and original P124 remain.
        return route_deny_bad_binder()?custody_tag^0x02000000u:custody_tag;
    }
    RouteScope route_scope_now() const {
        return {d.selected_slot,d.selected_source_epoch,d.selected_group_epoch,d.selected_source_base,
                d.selected_source_end,d.selected_metadata_base,d.selected_metadata_end,d.selected_seq};
    }
    RouteScope route_scope_expected() const {
        return {1,source_epochs[1],epochs[0],Word(source_bases[1]),Word(source_bases[1]+128),
                Word(metadata_bases[1]),Word(metadata_bases[1]+128),seq_pair(0)};
    }
    bool premature_route_effect() const {
        return d.p127_taken||d.p127_ack_fire||d.p127_result_valid||d.p127_selector_failed;
    }
    void no_new_route_effect() {
        // Legacy modes may see a valid stored predecessor on its true
        // payment, but permission alone must never mutate the selector.
        if(premature_route_effect())
            need(false,"new route custody without actual prior and separate host acceptance");
    }
    bool route_offer_is(Word tag) const {
        const RouteScope s{d.p127_cmd_slot,d.p127_cmd_source_epoch,d.p127_cmd_group_epoch,d.p127_cmd_source_base,
            d.p127_cmd_source_end,d.p127_cmd_metadata_base,d.p127_cmd_metadata_end,d.p127_cmd_member_seq};
        return d.p127_cmd_valid&&d.p127_cmd_tag==tag&&d.p127_cmd_prior_tag==binder_tag&&
               d.p127_cmd_lender_tag==binder_lender_identity()&&d.p127_cmd_maintenance_tag==maintenance_tag&&
               s==route_scope_expected();
    }
    void offer_route(Word tag=route_tag) {
        const auto s=route_scope_expected();
        d.p127_cmd_valid=1;d.p127_cmd_tag=tag;d.p127_cmd_prior_tag=binder_tag;
        d.p127_cmd_lender_tag=binder_lender_identity();d.p127_cmd_maintenance_tag=maintenance_tag;
        d.p127_cmd_slot=s.slot;d.p127_cmd_source_epoch=s.source_epoch;d.p127_cmd_group_epoch=s.group_epoch;
        d.p127_cmd_source_base=s.source_base;d.p127_cmd_source_end=s.source_end;
        d.p127_cmd_metadata_base=s.metadata_base;d.p127_cmd_metadata_end=s.metadata_end;
        d.p127_cmd_member_seq=s.member_seq;
        settle();
    }

    void observe_route_predecessor() {
        no_new_route_effect();
        if(selector_mode==SelectorMode::None||!d.p127_cmd_valid)return;
        const bool pay=d.p126_result_valid&&d.p126_result_ready;
        const auto exact=route_scope_expected();
        need(route_offer_is(route_tag)&&d.p126_result_valid&&!d.p127_busy&&!d.p127_cmd_ready&&
             !d.p127_fault&&!d.p127_stopped&&!route_prior_at&&!route_saved_scope&&!route_saved_lenders&&
             d.p126_result_tag==binder_tag&&d.p126_result_prior_tag==binder_lender_identity()&&
             d.p126_result_maintenance_tag==maintenance_tag&&d.p126_result_slot==exact.slot&&
             d.p126_result_source_epoch==exact.source_epoch&&d.p126_result_group_epoch==exact.group_epoch&&
             d.p126_result_source_base==exact.source_base&&d.p126_result_source_end==exact.source_end&&
             d.p126_result_member_seq==exact.member_seq&&d.p126_result_before_parked&&
             d.p126_result_status==(route_apply_case()?0u:1u)&&
             bool(d.p126_result_after_failed_custody)==route_apply_case()&&
             bool(d.p127_actual_prior_book)==(pay&&route_apply_case()),
             "route proof or admin READY escaped held/same-edge binder payment or used the wrong predecessor");
        need(route_scope_now()==exact&&d.scope_valid&&d.scope_live&&d.selector_route_mask==2&&
             d.loan_adapter_active&&d.loan_adapter_quarantined&&d.loan_adapter_epoch==exact.group_epoch&&
             d.p126_binder_owned_failed&&bool(d.p126_binder_failed_custody)==route_apply_case()&&
             bool(d.p126_binder_parked)!=route_apply_case()&&binder_lender_before&&
             lender_image()==*binder_lender_before&&custody_rearm_is_held(),
             "binder report did not retain the actual old source+metadata route and both real lenders");
        if(pay){
            route_prior_at=cycles;
            route_saved_scope=route_scope_now();
            route_saved_lenders=lender_image();
            route_books+=unsigned(d.p127_actual_prior_book);
        }else ++route_prior_hold;
    }

    void route_tick() {
        need(cycles<18000,"bounded mounted route custody exhausted total fixture cycles");
        settle();
        need(route_saved_scope&&route_saved_lenders&&route_prior_at&&binder_paid_result&&
             custody_paid_result&&custody_paid_result->status==0&&
             maintenance_paid_result&&maintenance_paid_result->status==0&&
             maintenance_results==1&&maintenance_next==maintenance_ops()&&!maintenance_path_visible()&&!d.phy_cpl_valid&&
             !d.p124_cmd_ready&&!d.p124_result_valid&&!d.p124_busy&&
             !d.p125_cmd_ready&&!d.p125_result_valid&&!d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&
             !d.p126_cmd_ready&&!d.p126_result_valid&&!d.p126_busy&&!d.p126_taken&&!d.p126_ack_fire&&
             !d.p125_actual_prior_book&&!d.p126_actual_prior_book&&!d.p127_actual_prior_book&&
             d.p125_current_safe&&d.p126_current_safe&&!d.p125_fault&&!d.p126_fault&&!d.p127_fault&&
             !d.p125_parked&&!d.p126_stopped&&!d.p127_stopped&&
             !d.bulk_aw_active&&!d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&
             !d.lease_fill_req_fire&&!d.lease_fill_rsp_fire,
             "route phase did not preserve actual prior drained custody, eligibility and quiet memory paths");
        retained_maintenance_fence(1);
        const auto observed=route_scope_now();
        need(observed==*route_saved_scope&&observed==route_scope_expected()&&d.scope_valid&&d.scope_live&&
             d.selector_route_mask==2&&d.loan_adapter_active&&d.loan_adapter_quarantined&&
             d.loan_adapter_epoch==observed.group_epoch&&d.p126_binder_owned_failed&&
             bool(d.p126_binder_failed_custody)==route_apply_case()&&bool(d.p126_binder_parked)!=route_apply_case()&&
             lender_image()==*route_saved_lenders&&d.fill_source_write_paid==3&&
             d.audit_raw_source_prepared==d.fill_source_prepared&&custody_rearm_is_held(),
             "selected route, owned binder, lease/audit records, peer, or raw denied ARM changed");
        const bool now_failed=d.p127_selector_failed;
        if(now_failed) {
            need(route_apply_case()&&route_take_at&&route_take_at<cycles,
                 "selector acquired failed-route custody without its earlier actual accepted transition");
            if(!route_transition_at) {
                need(!d.p127_ack_fire&&!d.p127_result_valid,
                     "actual new route state was not observed separately before ACK or result");
                route_transition_at=cycles;
            }
        } else need(!route_transition_at,"retained FAILED_ROUTE_CUSTODY was lost");
        maintenance_transport(); // Existing full retained backing/row model; no new data CAS.

        const bool cmd=d.p127_cmd_valid&&d.p127_cmd_ready;
        if(cmd) {
            need(route_apply_case()&&route_books==1&&route_prior_at<cycles&&!route_cmd_at&&
                 route_offer_is(route_tag)&&d.p127_current_safe&&!route_take_at&&!d.p127_taken&&
                 !d.p127_ack_fire&&!d.p127_result_valid,
                 "admin acceptance escaped actual earlier binder credit or same-edge route take");
            route_cmd_at=cycles;
        }
        if(route_deny_bad_binder()) {
            need(route_offer_is(route_tag)&&!cmd&&!d.p127_cmd_ready&&!d.p127_busy&&
                 !route_books&&!now_failed&&!route_take_at&&!d.p127_taken&&!d.p127_ack_fire&&!d.p127_result_valid&&
                 binder_paid_result->status==1&&binder_paid_result->before_parked==1&&
                 binder_paid_result->after_failed==0&&d.p126_current_safe&&!d.p127_current_safe,
                 "genuine paid BAD_COMMAND plus no actual failed binder state created route authority");
            if(!d.p126_cmd_valid)++route_denied_hold;
        }
        if(d.p127_taken) {
            need(route_apply_case()&&route_cmd_at&&route_cmd_at<cycles&&!cmd&&!route_take_at&&!now_failed&&
                 d.p127_current_safe&&!d.p127_ack_fire&&!d.p127_result_valid&&
                 !d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire,
                 "actual new selector take escaped exact separate old-live qualification");
            route_take_at=cycles;
        }
        if(d.p127_ack_fire) {
            need(now_failed&&route_take_at&&route_transition_at&&route_transition_at<cycles&&
                 !route_ack_at&&d.p127_current_safe&&!d.p127_taken&&!d.p127_result_valid,
                 "selector ACK was not delayed until independently observed retained route state");
            route_ack_at=cycles;
        }

        const bool result=d.p127_result_valid&&d.p127_result_ready;
        if(route_held)need(d.p127_result_valid,"earned route-custody terminal was withdrawn before public pay");
        if(d.p127_result_valid) {
            const RouteScope s{d.p127_result_slot,d.p127_result_source_epoch,d.p127_result_group_epoch,
                d.p127_result_source_base,d.p127_result_source_end,d.p127_result_metadata_base,
                d.p127_result_metadata_end,d.p127_result_member_seq};
            const RouteHead got{d.p127_result_tag,d.p127_result_prior_tag,d.p127_result_lender_tag,
                d.p127_result_maintenance_tag,s,d.p127_result_status,d.p127_result_before_live,d.p127_result_after_failed};
            const RouteHead want{route_tag,binder_tag,custody_tag,maintenance_tag,route_scope_expected(),0,1,1};
            need(route_apply_case()&&now_failed&&route_ack_at&&route_ack_at<cycles&&!route_paid_result&&
                 d.p127_busy&&!d.p127_taken&&!d.p127_ack_fire&&got==want&&(!route_held||got==*route_held),
                 "held route response did not preserve exact lineage, source+metadata windows, or real settled route state");
            if(result){route_paid_result=got;route_result_at=cycles;route_held.reset();}
            else {route_held=got;++route_result_hold;}
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p127_cmd_valid=0;
        settle();
    }

    template<class F> void route_until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n)route_tick();
        need(done(),message);
    }
    void run_route(const Job& j) {
        need(selector_mode!=SelectorMode::None&&route_saved_scope&&route_saved_lenders&&route_prior_at&&
             route_prior_at==binder_result_at&&route_prior_hold==hold&&route_offer_is(route_tag)&&
             binder_paid_result&&!d.p126_result_valid&&!premature_route_effect()&&
             route_books==unsigned(route_apply_case()),
             "new selector phase lacked one actually paid earlier binder result and stable exact admin offer");
        if(route_apply_case()) {
            phase="separate admitted host then actual old live selector custody";
            need(binder_paid_result->status==0&&binder_paid_result->before_parked==1&&binder_paid_result->after_failed==1,
                 "selector custody did not receive actual applied binder predecessor");
            route_until([&]{return route_cmd_at!=0;},"exact later selector admin command never accepted");
            route_until([&]{return route_take_at!=0;},"accepted admin did not take actual live selector");
            route_until([&]{return route_ack_at!=0;},"observed selector state did not earn delayed actual lower ACK");
            phase="hold earned actual route custody receipt while old scope stays live";
            route_until([&]{return bool(d.p127_result_valid);},"actual lower selector ACK did not make a held result");
            for(unsigned n=0;n<hold;++n)route_tick();
            d.p127_result_ready=1;
            route_until([&]{return bool(route_paid_result);},"earned selector receipt was never paid");
            d.p127_result_ready=0;
            need(route_prior_at<route_cmd_at&&route_cmd_at<route_take_at&&route_take_at<route_transition_at&&
                 route_transition_at<route_ack_at&&route_ack_at<route_result_at&&route_result_hold==hold,
                 "actual earlier binder pay, command, selector change, observed state, ACK and result were not distinct");
        } else {
            phase="deny exact retained route after genuine paid P126 BAD_COMMAND and no actual binder transition";
            for(unsigned n=0;n<2*hold;++n)route_tick();
            need(route_denied_hold==2*hold&&!route_cmd_at&&!route_take_at&&!route_transition_at&&
                 !route_ack_at&&!route_result_at&&!route_paid_result&&!route_result_hold,
                 "paid failed binder request created route proof or an invented terminal");
        }

        phase="retain same route and deny later replay without reset or normal release";
        if(route_apply_case())offer_route(route_tag+1);
        offer_binder(binder_tag+1);
        offer_custody(custody_tag+1);
        offer_maintenance(j,maintenance_tag+1);
        for(unsigned n=0;n<hold;++n) {
            need(route_offer_is(route_tag+unsigned(route_apply_case()))&&
                 !d.p127_cmd_ready&&!d.p127_result_valid&&!d.p127_busy&&
                 binder_offer_is(binder_tag+1)&&!d.p126_cmd_ready&&!d.p126_result_valid&&
                 custody_offer_is(custody_tag+1)&&!d.p125_cmd_ready&&!d.p125_result_valid&&
                 d.p124_cmd_valid&&!d.p124_cmd_ready&&!d.p124_result_valid&&custody_rearm_is_held()&&
                 !d.fill_release_fire&&!d.loan_release_valid&&!d.scope_clear_fire&&!d.group_retire_fire,
                 "one of the retained route, binder or lender authorities authorized normal reuse or replay");
            ++route_arm_hold;++route_retry_hold;
            route_tick();
        }
        need(!route_held&&route_arm_hold==hold&&route_retry_hold==hold&&bool(route_paid_result)==route_apply_case()&&
             maintenance_writes==2&&maintenance_reads==2&&!maintenance_errors&&
             !upload[0].release_checks&&!upload[1].release_checks,
             "route custody changed measured prior physical work or normal lender releases");
        const auto old=route_scope_now();
        std::cout<<"PASS dxa_stock_failed_source_route_custody_"
                 <<(route_apply_case()?"mounted":"bad_p126_denied")
                 <<" checks="<<checks<<" cycles="<<cycles
                 <<" p124_status="<<maintenance_paid_result->status<<" p125_status="<<custody_paid_result->status
                 <<" p126_status="<<binder_paid_result->status<<" p126_result_paid="<<unsigned(bool(binder_paid_result))
                 <<" p126_paid_at="<<route_prior_at<<" p126_held="<<route_prior_hold
                 <<" p126_takes="<<unsigned(bool(binder_take_at))<<" p126_acks="<<unsigned(bool(binder_ack_at))
                 <<" route_proof_books="<<route_books<<" admin_commands="<<unsigned(bool(route_cmd_at))
                 <<" admin_command_at="<<route_cmd_at<<" route_takes="<<unsigned(bool(route_take_at))
                 <<" route_take_at="<<route_take_at<<" route_transition_at="<<route_transition_at
                 <<" route_acks="<<unsigned(bool(route_ack_at))<<" route_ack_at="<<route_ack_at
                 <<" route_results="<<unsigned(bool(route_paid_result))<<" route_result_at="<<route_result_at
                 <<" route_result_held="<<route_result_hold<<" route_status="<<(route_paid_result?route_paid_result->status:0u)
                 <<" denied_bad_p126_hold="<<route_denied_hold<<" route_failed="<<unsigned(d.p127_selector_failed)
                 <<" retained_route_mask="<<unsigned(d.selector_route_mask)<<" retained_scope_live="<<unsigned(d.scope_live)
                 <<" retained_slot="<<old.slot<<" retained_source_epoch="<<old.source_epoch
                 <<" retained_group_epoch="<<old.group_epoch<<" retained_member_seq="<<old.member_seq
                 <<" retained_source_base="<<old.source_base<<" retained_source_end="<<old.source_end
                 <<" retained_meta_base="<<old.metadata_base<<" retained_meta_end="<<old.metadata_end
                 <<" retained_binder_failed="<<unsigned(d.p126_binder_failed_custody)
                 <<" retained_binder_parked="<<unsigned(d.p126_binder_parked)
                 <<" retained_adapter_active="<<unsigned(d.loan_adapter_active)
                 <<" retained_adapter_quarantined="<<unsigned(d.loan_adapter_quarantined)
                 <<" retained_lender_prepared="<<unsigned(d.fill_source_prepared)
                 <<" retained_lender_loaned="<<unsigned(d.p125_lender_loaned)
                 <<" retained_lender_failed_held="<<unsigned(d.p125_lender_failed_held)
                 <<" retained_lender_write_mask="<<unsigned(d.fill_source_write_paid_mask)
                 <<" retained_lender_b_paid="<<unsigned(d.fill_source_b_paid)
                 <<" retained_lender_leases="<<unsigned(d.fill_lease_active)
                 <<" peer_qualified="<<unsigned(d.qualified_source)<<" original_revoked="<<unsigned(d.p123_revoked_source)
                 <<" old_phy_writes="<<maintenance_writes<<" old_phy_reads="<<maintenance_reads
                 <<" arm_held="<<route_arm_hold<<" retry_held="<<route_retry_hold
                 <<" release_a="<<upload[0].release_checks<<" release_b="<<upload[1].release_checks<<'\n';
    }
    void mounted() {
        fill_both();run_job(jobs[0]);'''),
    ("construct only chosen new mode", r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm,BinderMode bm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),binder_mode(bm),event(media_events(m)) {''', r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm,BinderMode bm,SelectorMode sm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),binder_mode(bm),selector_mode(sm),event(media_events(m)) {'''),
    ("preserve default route behavior", r'''    BinderMode binder_mode=BinderMode::None;
    if(argc==2){''', r'''    BinderMode binder_mode=BinderMode::None;
    SelectorMode selector_mode=SelectorMode::None;
    if(argc==2){'''),
    ("new independent flags only", r'''        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;''', r'''        else if(flag=="--p127-route-custody"||flag=="--p127-bad-p126-denied"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
            binder_mode=BinderMode::Apply;
            selector_mode=flag=="--p127-route-custody"?SelectorMode::Apply:SelectorMode::DenyBadP126;
        }
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;'''),
    ("same eleven predecessor diagnostic names", r'''    try{Bench b(mode,late_probe,maintenance_mode,custody_mode,binder_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(binder_mode!=BinderMode::None?"dxa_stock_failed_source_binder_custody":''', r'''    try{Bench b(mode,late_probe,maintenance_mode,custody_mode,binder_mode,selector_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(selector_mode!=SelectorMode::None?"dxa_stock_failed_source_route_custody":
                            binder_mode!=BinderMode::None?"dxa_stock_failed_source_binder_custody":'''),
)


def replace_once(text, prior, after, label):
    if text.count(prior) != 1:
        raise ValueError(f"expected one exact projection anchor: {label}")
    return text.replace(prior, after, 1)


def derive(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("not the exact projected P126 stock DV input")
    original = raw.decode("ascii")
    out = original
    for label, old, new in EDITS:
        out = replace_once(out, old, new, label)
    restored = out
    for label, old, new in reversed(EDITS):
        restored = replace_once(restored, new, old, "inverse: " + label)
    if restored.encode("ascii") != raw:
        raise ValueError("projection failed exact inverse")
    return out.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("choose --check or one nonexisting output directory")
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
