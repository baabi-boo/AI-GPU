#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise fifth real metadata staging without a fifth doorbell."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="524fab3f3f84d50de1f5cc6187c3f45496eaf6dc5b04ec52f22cc428f56e4eb7"

def project(s):
    def edit(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound exact fifth driver role {a!r}")
        s=s.replace(a,b,1)
    edit("    bool fourth_page=false;","    bool fourth_page=false;\n    bool fifth_page=false;")
    for a,b in (("fourth_page ? 12u :","fifth_page ? 16u : fourth_page ? 12u :"),
                ("fourth_page ? 384u :","fifth_page ? 512u : fourth_page ? 384u :"),
                ("fourth_page ? 0x30u :","fifth_page ? 0x40u : fourth_page ? 0x30u :")):
        edit(a,b)
    edit("    static constexpr unsigned fourth_epoch=0x6165;",
         """    static constexpr unsigned fourth_epoch=0x6165,fifth_epoch=0x7165;
    bool fifth_requested=false,fifth_scope=false,fifth_active=false,fifth_media=false,fifth_read_fault=false;
    bool fifth_prior_b_error=false;
    unsigned fifth_books=0,fifth_reports=0,fifth_hold=0,fifth_stage=0,fifth_checked=0,fifth_denied_prior=0;
    unsigned fifth_revoke_offer=0,fifth_revoke_pay=0,fifth_reopen_offer=0,fifth_reopen_pay=0;""")
    edit("        if(job.fourth_page) bytes[86]=Byte(job.slot_b()?0x31:0x23);",
         """        if(job.fifth_page) bytes[86]=Byte(job.slot_b()?0x64:0x57);
        else if(job.fourth_page) bytes[86]=Byte(job.slot_b()?0x31:0x23);""")
    edit("ledger_arms<(fourth_scope?4u:repeat_scope?3u:2u)",
         "ledger_arms<(fifth_scope?5u:fourth_scope?4u:repeat_scope?3u:2u)")
    edit("""            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,""",
         """            else if(ledger_arms==4)
                check(fifth_scope&&!fifth_media&&d.ledger_booked&&d.ledger_drained&&d.ledger_sealed&&
                      d.ledger_sealed_epoch==fourth_epoch&&d.ledger_sealed_end_ticket==512&&
                      d.retired_tail==512&&!d.slot_live&&!d.dispatch_owed,
                      "paid fifth generation lost actual original fourth retirements");
            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,""")
    edit("ledger_arms==3?repeat_epoch:fourth_epoch","ledger_arms==3?repeat_epoch:ledger_arms==4?fourth_epoch:fifth_epoch")
    edit("count>=1&&count<=4","count>=1&&count<=5")
    edit("count==3?repeat_epoch:fourth_epoch","count==3?repeat_epoch:count==4?fourth_epoch:fifth_epoch")
    edit("(fourth_scope?8u:repeat_scope?6u:4u)","(fifth_scope?10u:fourth_scope?8u:repeat_scope?6u:4u)")
    edit("            if(fourth_scope) ++fourth_stages;",
         "            if(fifth_scope) ++fifth_stage;\n            else if(fourth_scope) ++fourth_stages;")
    edit("        if(fourth_scope) observe_fourth_media();",
         "        if(fifth_scope) observe_fifth_media();\n        else if(fourth_scope) observe_fourth_media();")
    edit("const unsigned write_generation=fourth_scope?3u:","const unsigned write_generation=fifth_scope?4u:fourth_scope?3u:")
    edit("const unsigned read_generation=fourth_active?3u:","const unsigned read_generation=fifth_active?4u:fourth_active?3u:")
    edit("(fourth_scope?fourth_media:repeat_scope?repeat_media:warm_seeding?warm_error:seed_error)",
         "(fifth_scope?fifth_media:fourth_scope?fourth_media:repeat_scope?repeat_media:warm_seeding?warm_error:seed_error)")
    a="(read_error||(repeat_active&&repeat_read_fault)||(fourth_active&&fourth_read_fault))"
    assert s.count(a)==2;s=s.replace(a,"(read_error||(repeat_active&&repeat_read_fault)||(fourth_active&&fourth_read_fault)||(fifth_active&&fifth_read_fault))")
    edit("(fourth_scope?!fourth_reopen_offer:repeat_scope?!repeat_reopen_offer:warm_seeding?!reopen_offers:!meta_rd_cfgs)",
         "(fifth_scope?!fifth_reopen_offer:fourth_scope?!fourth_reopen_offer:repeat_scope?!repeat_reopen_offer:warm_seeding?!reopen_offers:!meta_rd_cfgs)")
    edit("            if(fourth_post_requested&&fourth_scope) {","            if(fourth_post_requested&&fourth_scope&&!fifth_scope) {")
    edit("""                if(fourth_scope) {
                    check(fourth_active&&d.alloc_current_epoch==fourth_epoch&&""",
         """                if(fifth_scope) {
                    check(fifth_active&&d.alloc_current_epoch==fifth_epoch&&
                          bool(d.ingress_report_stage_paid)==!fifth_read_fault&&d.ingress_report_status==(fifth_read_fault?2:0),
                          "fifth checked result did not retain exact protected scope or read failure");
                    ++fifth_checked;
                } else if(fourth_scope) {
                    check(fourth_active&&d.alloc_current_epoch==fourth_epoch&&""")
    edit("if(fourth_scope||repeat_scope) {","if(fifth_scope||fourth_scope||repeat_scope) {")
    edit("d.ingest_page_epoch=fourth_scope?fourth_epoch:repeat_epoch;",
         "d.ingest_page_epoch=fifth_scope?fifth_epoch:fourth_scope?fourth_epoch:repeat_epoch;")
    edit("if(fourth_post_requested&&fourth_scope&&j.slot_b()&&status==0)",
         "if(fourth_post_requested&&fourth_scope&&!fifth_scope&&j.slot_b()&&status==0)")
    edit('            if(m=="fourth-media") fourth_media=true;',
         '''            if(m=="fifth-ok"||m=="fifth-media"||m=="fifth-read-denied"||m=="fifth-prior-b-error") {
                fifth_requested=true;fourth_requested=true;repeat_requested=true;
                third_run_requested=true;fourth_post_requested=true;
                fifth_media=m=="fifth-media";fifth_read_fault=m=="fifth-read-denied";
                fifth_prior_b_error=m=="fifth-prior-b-error";fourth_host_error=fifth_prior_b_error;
            }
            if(m=="fourth-media") fourth_media=true;''')
    edit("        if(fourth_post_requested) dispatch_fourth(next);",
         """        if(fourth_post_requested) dispatch_fourth(next);
        if(fifth_prior_b_error) deny_fifth_unretired();
        else if(fifth_requested) fifth_page_run();""")
    edit("    void observe_fourth_media() {",FIFTH_OBSERVATION+"    void observe_fourth_media() {")
    edit("    void report_p187() {",FIFTH_TASK+"    void report_p187() {")
    edit("const unsigned expected_gen=fourth_requested?",
         "const unsigned expected_gen=(fifth_requested&&!fifth_prior_b_error)?(fifth_media?4u:5u):fourth_requested?")
    edit("const unsigned expected_rot=fourth_requested?3u:",
         "const unsigned expected_rot=(fifth_requested&&!fifth_prior_b_error)?4u:fourth_requested?3u:")
    edit("if(warm_error||repeat_media||fourth_media)","if(warm_error||repeat_media||fourth_media||fifth_media)")
    edit("PASS p196_scoped_post_client","PASS p197_fifth_generation_fence")
    edit('<<" mode="<<(fourth_post_requested?',
         '<<" mode="<<(fifth_requested?(fifth_prior_b_error?"fifth-prior-b-error":fifth_media?"fifth-media":fifth_read_fault?"fifth-read-denied":"fifth-ok"):fourth_post_requested?')
    edit('<<" scoped_stock_nonreusable="<<scoped_stock_nonreusable',
         '''<<" scoped_stock_nonreusable="<<scoped_stock_nonreusable
                 <<" fifth_book="<<fifth_books<<" fifth_report="<<fifth_reports
                 <<" fifth_revoke="<<fifth_revoke_pay<<" fifth_reopen="<<fifth_reopen_pay
                 <<" fifth_hold="<<fifth_hold<<" fifth_stage="<<fifth_stage
                 <<" fifth_checked="<<fifth_checked<<" fifth_prior_b_denial="<<fifth_denied_prior''')
    return s

FIFTH_OBSERVATION='''    void observe_fifth_media() {
        if(d.alloc_lower_fire) {
            check(!fifth_books&&d.alloc_lower_from_epoch==fourth_epoch&&d.alloc_lower_to_epoch==fifth_epoch&&
                  d.ledger_drained&&d.ledger_sealed_end_ticket==512&&total.outer==8&&cmp_b==16,
                  "fifth original rotate lacked the actual paid fourth pair");
            ++fifth_books;
        }
        if(d.rotate_rsp_valid) {
            check(fifth_books==1&&d.alloc_prospective_valid&&!d.page_active&&d.page_epoch==fourth_epoch&&
                  d.rotate_rsp_from_epoch==fourth_epoch&&d.rotate_rsp_to_epoch==fifth_epoch&&
                  d.rotate_rsp_status==(fifth_media?3:0)&&d.rotate_rsp_paid_mask==(fifth_media?3:15)&&
                  d.rotate_rsp_revoke_paid&&bool(d.rotate_rsp_install_paid)==!fifth_media&&
                  bool(d.metadata_read_window_open)==!fifth_media&&!d.alloc_stage_allowed,
                  "fifth original result lost ownership or opened checked intake before payment");
            if(d.rotate_rsp_ready) ++fifth_reports;
            else ++fifth_hold;
        }
        if(d.seed_valid&&d.seed_ready) {
            check(seed_takes>=16&&seed_takes<20&&d.seed_index==seed_takes-16&&d.seed_epoch==fifth_epoch&&
                  unpack<64>(d.seed_data)==seed_image[seed_takes-16]&&fifth_revoke_pay==1,
                  "fifth actual seed lost index, epoch, or paid original closure");
            ++seed_takes;
        }
        check(!d.metadata_wr_cfg_fire&&!d.metadata_wr_cfg_paid,"fifth page changed original writer custody");
        if(d.metadata_seed_req_fire) {
            check(seed_takes==meta_seed_offers+1&&meta_seed_offers>=16&&!d.metadata_activated&&
                  fifth_revoke_pay==1&&!fifth_reopen_offer&&d.fixture_metadata_wr_strobe==UINT64_MAX&&
                  d.fixture_metadata_wr_req_tag==0xf0u+meta_seed_offers-16u,
                  "real fifth write escaped retained ordinal-one-before-cap tag group");
            ++meta_seed_offers;
        }
        if(d.metadata_seed_rsp_fire) {
            check(meta_seed_offers==meta_seed_acks+1&&meta_seed_acks>=16&&!fifth_reopen_offer&&
                  d.fixture_metadata_wr_rsp_tag==0xf0u+meta_seed_acks-16u&&
                  bool(d.fixture_metadata_wr_rsp_status!=0)==(fifth_media&&meta_seed_acks==18),
                  "fifth paid write lost exact full tag or modeled media result");
            ++meta_seed_acks;
        }
        if(d.metadata_rd_cfg_fire) {
            if(d.p186_rd_cfg_tag==0xb9) {
                check(!fifth_revoke_offer&&fifth_books==1&&d.staged_tail==512&&d.qualified_tail==512&&
                      d.retired_tail==512&&!d.slot_live&&!d.dispatch_owed&&!d.src_axi_arvalid&&
                      !d.src_axi_rvalid&&!d.rsp_valid&&seed_commits==16&&!d.page_active,
                      "fifth revoke bypassed actual fully retired old pair");
                ++fifth_revoke_offer;
            } else {
                check(d.p186_rd_cfg_tag==0xba&&fifth_revoke_pay==1&&!fifth_reopen_offer&&
                      seed_commits==20&&meta_seed_acks==20&&!d.metadata_activated,
                      "fifth reader install preceded actual full new codeword group");
                ++fifth_reopen_offer;
            }
        }
        if(d.metadata_rd_cfg_paid) {
            if(d.p186_rd_cfg_tag==0xb9) {
                check(fifth_revoke_offer==1&&!fifth_revoke_pay&&d.p186_rd_cfg_status==1&&
                      !d.metadata_read_window_open,"fifth revoke did not actually close the reader");
                ++fifth_revoke_pay;
            } else {
                check(d.p186_rd_cfg_tag==0xba&&fifth_reopen_offer==1&&!fifth_reopen_pay&&
                      d.p186_rd_cfg_status==0&&!d.metadata_activated,"fifth reader install was not actually paid");
                ++fifth_reopen_pay;
            }
        }
    }

'''

FIFTH_TASK='''    void deny_fifth_unretired() {
        check(d.fourth_actual_stock_tail==512&&d.qualified_tail==512&&d.retired_tail==384&&d.slot_live==3&&
              d.dispatch_owed&&d.ledger_host_paid==1&&!d.ledger_retire_seen&&d.ledger_terminal_failed&&
              d.ledger_sealed_end_ticket==384&&scoped_stock_nonreusable==1,
              "fifth negative is not a genuine original fourth completion failure");
        reject_allocator(fourth_epoch,fifth_epoch,512,alloc_meta_start,alloc_meta_end);
        check(alloc_requests==3&&alloc_lowers==3&&d.metadata_read_window_open&&d.page_epoch==fourth_epoch&&
              d.retired_tail==384&&d.slot_live==3&&seed_takes==16&&meta_seed_acks==16&&
              total.launches==7&&cmp_b==14&&!fifth_revoke_offer&&!fifth_reopen_offer,
              "unretired fourth B failure accepted exact fresh fifth proposal or disturbed old window/slots");
        ++fifth_denied_prior;
    }
    void fifth_page_run() {
        std::array<Job,2> next{jobs[1],jobs[2]};
        for(auto& j:next) {j.warm_page=true;j.repeat_page=true;j.fourth_page=true;j.fifth_page=true;}
        check(d.retired_tail==512&&d.staged_tail==512&&d.qualified_tail==512&&d.fourth_actual_stock_tail==512&&
              d.ledger_drained&&d.ledger_sealed_epoch==fourth_epoch&&d.ledger_sealed_end_ticket==512&&
              scoped_retires==2&&scoped_actor.successful_pair()&&total.outer==8&&cmp_b==16,
              "fifth fixture began without original retired fourth pair and true sealed frontier");
        fifth_scope=true;
        reject_allocator(repeat_epoch,fifth_epoch,512,alloc_meta_start,alloc_meta_end);
        proposal(fourth_epoch,fifth_epoch,512);
        wait([&] {return fifth_revoke_pay==1;}, "fifth original paid revoke did not arrive");
        const auto previous=meta_storage;
        const auto lo=record_for(next[0]),hi=record_for(next[1]);
        check(lo!=hi,"fifth seed records must be independently distinguishable");
        for(unsigned lane=0;lane<4;++lane) {
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?lo:hi)[64*(lane&1u)+i];
            check(previous[lane]&&*previous[lane]!=encode(seed_image[lane]),"fifth actual codeword must differ from prior data");
        }
        for(unsigned lane=0;lane<(fifth_media?3u:4u);++lane) {
            wait([&] {return d.seed_ready;},"fifth protected seed did not offer real READY");
            d.seed_index=lane;d.seed_epoch=fifth_epoch;pack(d.seed_data,seed_image[lane]);d.seed_valid=1;
            wait([&] {return seed_takes==17+lane;},"fifth seed was not taken in exact order");
            d.seed_valid=0;
        }
        wait([&] {return d.rotate_rsp_valid;}, "fifth original result never appeared");
        command(next[0]);d.stage_ticket=576;d.stage_epoch=next[0].epoch();d.ingest_page_epoch=fifth_epoch;
        hold(hold_edges);
        check(!d.publish_ready&&!d.src_axi_arvalid&&fifth_hold>=hold_edges&&actual_ar==16&&stage_goods==8,
              "held fifth result opened fresh actual reads");
        d.publish_valid=0;d.rotate_rsp_ready=1;
        wait([&] {return fifth_reports==1;},"fifth original result did not pay");
        d.rotate_rsp_ready=0;
        if(fifth_media) {
            check(!d.alloc_last_report_activated&&d.alloc_generation_count==4&&d.ledger_sealed_end_ticket==512&&
                  d.ledger_drained&&!d.metadata_read_window_open&&seed_takes==19&&seed_commits==18&&
                  meta_seed_acks==19&&!fifth_reopen_pay&&meta_storage[2]==previous[2]&&meta_storage[3]==previous[3],
                  "fifth matched later write failure opened otherwise closed reader or erased paid prefix");
            for(unsigned lane=0;lane<2;++lane)
                check(meta_storage[lane]&&*meta_storage[lane]==encode(seed_image[lane]),"fifth paid prefix disappeared");
        } else {
            check(d.alloc_last_report_activated&&d.alloc_generation_count==5&&d.page_epoch==fifth_epoch&&
                  d.alloc_current_base==512&&d.alloc_current_first==576&&d.alloc_current_last==640&&
                  d.ledger_booked_epoch==fifth_epoch&&d.ledger_sealed_end_ticket==512&&ledger_arms==5&&
                  fifth_reopen_pay==1&&seed_commits==20&&meta_seed_acks==20,
                  "genuine fifth payment did not reopen exact physical aperture with a new allocation");
            fifth_active=true;
            command(next[0]);d.stage_ticket=576;d.stage_epoch=next[0].epoch();d.ingest_page_epoch=fourth_epoch;
            hold(hold_edges);
            check(!d.publish_ready&&!d.src_axi_arvalid&&actual_ar==16&&stage_goods==8,
                  "stale fourth intake offered new fifth authorization");
            d.publish_valid=0;
            if(fifth_read_fault) ingress_mode=InMode::ReadError;
            acquire(next[0]);
            if(!fifth_read_fault) acquire(next[1]);
            check(fifth_checked==(fifth_read_fault?1u:2u)&&fifth_stage==(fifth_read_fault?0u:2u)&&
                  actual_ar==(fifth_read_fault?18u:20u)&&actual_r==actual_ar,
                  "fifth real checked stage or own read-failure receipt count differed");
        }
        const std::array<unsigned,4> writes=fifth_media
            ? std::array<unsigned,4>{5,5,5,4}:std::array<unsigned,4>{5,5,5,5};
        const std::array<unsigned,4> reads=fifth_media
            ? std::array<unsigned,4>{4,4,4,4}:fifth_read_fault
            ? std::array<unsigned,4>{5,5,4,4}:std::array<unsigned,4>{5,5,5,5};
        const unsigned faults=unsigned(fifth_media||fifth_read_fault);
        check(meta_writes==writes&&meta_native_writes==writes&&meta_reads==reads&&meta_native_reads==reads&&
              meta_phy_failures==faults&&meta_native_errors==faults,
              "fifth actual per-lane native/physical counts and modeled failure must agree");
        for(unsigned lane=0;lane<4;++lane)
            check(meta_real_cpls[lane]==writes[lane]+reads[lane]&&meta_native_returns[lane]==meta_real_cpls[lane]&&
                  !meta_debt[lane],"fifth modeled memory retained unpaid or mismatched native debt");
        hold(hold_edges);
        check(total.launches==8&&total.outer==8&&cmp_b==16&&d.fourth_actual_stock_tail==512&&
              d.qualified_tail==512&&d.retired_tail==512&&
              d.staged_tail==((fifth_media||fifth_read_fault)?512u:640u)&&
              d.slot_live==((fifth_media||fifth_read_fault)?0u:3u)&&
              !d.dispatch_owed&&!d.rsp_valid&&!d.fourth_post_ready&&
              d.ledger_sealed_end_ticket==512&&d.ledger_sealed_epoch==fourth_epoch,
              "fifth actual stage must not POST, dispatch, return an original result, or retire");
    }

'''

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P196 mounted client driver")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
