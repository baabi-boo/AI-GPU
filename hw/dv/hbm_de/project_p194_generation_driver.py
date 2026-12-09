#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe the actual fourth protected generation without fourth submit."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="9d03e6e779aaf0b37a733f68ebb17144f57393799485ccbc9a46eb2ecf039fcd"

class Projection:
    def __init__(self,s): self.s=s
    def swap(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound warm driver role {a!r}")
        self.s=self.s.replace(a,b,1)

def project(s):
    p=Projection(s);r=p.swap
    r("    bool repeat_page=false;",
      "    bool repeat_page=false;\n    bool fourth_page=false;")
    for a,b in (("repeat_page ? 8u :","fourth_page ? 12u : repeat_page ? 8u :"),
                ("repeat_page ? 256u :","fourth_page ? 384u : repeat_page ? 256u :"),
                ("repeat_page ? 0x20u :","fourth_page ? 0x30u : repeat_page ? 0x20u :")):
        r(a,b)
    r("    static constexpr unsigned repeat_epoch=0x5165;",
      """    static constexpr unsigned repeat_epoch=0x5165;
    static constexpr unsigned fourth_epoch=0x6165;
    bool fourth_requested=false,fourth_scope=false,fourth_active=false,fourth_media=false,fourth_read_fault=false;
    unsigned fourth_books=0,fourth_reports=0,fourth_hold=0,fourth_stages=0,fourth_checked=0;
    unsigned fourth_revoke_offer=0,fourth_revoke_pay=0,fourth_reopen_offer=0,fourth_reopen_pay=0;""")
    r("        for(unsigned i=0;i<4;++i) bytes[8+i]=Byte(job.source()>>(8*i));",
      """        for(unsigned i=0;i<4;++i) bytes[8+i]=Byte(job.source()>>(8*i));
        if(job.fourth_page) bytes[86]=Byte(job.slot_b()?0x31:0x23);""")
    r("check(ledger_arms<(repeat_scope?3u:2u)","check(ledger_arms<(fourth_scope?4u:repeat_scope?3u:2u)")
    r("""            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,""",
      """            else if(ledger_arms==3)
                check(fourth_scope&&!fourth_media&&d.ledger_booked&&d.ledger_drained&&d.ledger_sealed&&
                      d.ledger_sealed_epoch==repeat_epoch&&d.ledger_sealed_end_ticket==384&&
                      d.retired_tail==384&&!d.slot_live&&!d.dispatch_owed,
                      "paid fourth generation lost the actual previously retired stock frontier");
            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,""")
    r("(ledger_arms==1?provisioning_epoch:ledger_arms==2?warm_epoch:repeat_epoch)",
      "(ledger_arms==1?provisioning_epoch:ledger_arms==2?warm_epoch:ledger_arms==3?repeat_epoch:fourth_epoch)")
    r("check(count>=1&&count<=3", "check(count>=1&&count<=4")
    r("count==1?provisioning_epoch:count==2?warm_epoch:repeat_epoch",
      "count==1?provisioning_epoch:count==2?warm_epoch:count==3?repeat_epoch:fourth_epoch")
    r("(repeat_scope?6u:4u)","(fourth_scope?8u:repeat_scope?6u:4u)")
    r("            ++stage_count; ++stage_goods;","            ++stage_count; ++stage_goods;\n            if(fourth_scope) ++fourth_stages;")
    r("        if(repeat_scope) observe_repeat_media();",
      "        if(fourth_scope) observe_fourth_media();\n        else if(repeat_scope) observe_repeat_media();")
    r("const unsigned write_generation=repeat_scope?2u:unsigned(warm_seeding);",
      "const unsigned write_generation=fourth_scope?3u:repeat_scope?2u:unsigned(warm_seeding);")
    r("const unsigned read_generation=repeat_active?2u:unsigned(warm_active);",
      "const unsigned read_generation=fourth_active?3u:repeat_active?2u:unsigned(warm_active);")
    r("(repeat_scope?repeat_media:warm_seeding?warm_error:seed_error)",
      "(fourth_scope?fourth_media:repeat_scope?repeat_media:warm_seeding?warm_error:seed_error)")
    a="(read_error||(repeat_active&&repeat_read_fault))"
    assert p.s.count(a)==2;p.s=p.s.replace(a,"(read_error||(repeat_active&&repeat_read_fault)||(fourth_active&&fourth_read_fault))")
    r("(repeat_scope?!repeat_reopen_offer:warm_seeding?!reopen_offers:!meta_rd_cfgs)",
      "(fourth_scope?!fourth_reopen_offer:repeat_scope?!repeat_reopen_offer:warm_seeding?!reopen_offers:!meta_rd_cfgs)")
    r("            if(third_run_requested&&repeat_scope) {",
      "            if(third_run_requested&&repeat_scope&&!fourth_scope) {")
    r("""                if(repeat_scope) {
                    check(repeat_active&&d.repeat_page_permit&&""",
      """                if(fourth_scope) {
                    check(fourth_active&&d.alloc_current_epoch==fourth_epoch&&
                          bool(d.ingress_report_stage_paid)==!fourth_read_fault&&
                          d.ingress_report_status==(fourth_read_fault?2:0),
                          "fourth stage lacked checked original media and queue ownership");
                    ++fourth_checked;
                } else if(repeat_scope) {
                    check(repeat_active&&d.repeat_page_permit&&""")
    r("""        if(repeat_scope) {
            d.stage_ticket=j.ticket();d.stage_epoch=j.epoch();d.ingest_page_epoch=repeat_epoch;""",
      """        if(fourth_scope||repeat_scope) {
            d.stage_ticket=j.ticket();d.stage_epoch=j.epoch();
            d.ingest_page_epoch=fourth_scope?fourth_epoch:repeat_epoch;""")
    r('            if(m=="repeat-read-denied") repeat_read_fault=true;',
      '''            if(m=="fourth-ok"||m=="fourth-media"||m=="fourth-read-denied") {
                fourth_requested=true; repeat_requested=true; third_run_requested=true;
            }
            if(m=="fourth-media") fourth_media=true;
            if(m=="fourth-read-denied") fourth_read_fault=true;
            if(m=="repeat-read-denied") repeat_read_fault=true;''')
    r("""            if(!third_original_b_error)
                reject_allocator(repeat_epoch,repeat_epoch+1,384,alloc_meta_start,alloc_meta_end);""",
      """            if(fourth_requested) fourth_page_run();""")
    r("const unsigned expected_gen=warm_error?1u:repeat_media?2u:repeat_requested?3u:2u;",
      "const unsigned expected_gen=fourth_requested?(fourth_media?3u:4u):warm_error?1u:repeat_media?2u:repeat_requested?3u:2u;")
    r("const unsigned expected_rot=repeat_requested?2u:1u;",
      "const unsigned expected_rot=fourth_requested?3u:repeat_requested?2u:1u;")
    r("        if(warm_error||repeat_media)","        if(warm_error||repeat_media||fourth_media)")
    r('PASS p193_generation_allocator','PASS p194_reusable_warm_lifecycle')
    r('<<" mode="<<(warm_error?',
      '<<" mode="<<(fourth_requested?(fourth_media?"fourth-media":fourth_read_fault?"fourth-read-denied":"fourth-ok"):warm_error?')
    r('<<" alloc_prior_b_held="<<alloc_prior_b_held',
      '''<<" alloc_prior_b_held="<<alloc_prior_b_held
                 <<" fourth_book="<<fourth_books<<" fourth_report="<<fourth_reports
                 <<" fourth_revoke="<<fourth_revoke_pay<<" fourth_reopen="<<fourth_reopen_pay
                 <<" fourth_hold="<<fourth_hold<<" fourth_stage="<<fourth_stages<<" fourth_checked="<<fourth_checked''')
    r("    void observe_banked_media() {",FOURTH_OBSERVATION+"    void observe_banked_media() {")
    r("    void report_p187() {",FOURTH_TASK+"    void report_p187() {")
    return p.s

FOURTH_OBSERVATION='''    void observe_fourth_media() {
        if(d.alloc_lower_fire) {
            check(!fourth_books&&d.alloc_lower_from_epoch==repeat_epoch&&d.alloc_lower_to_epoch==fourth_epoch&&
                  d.ledger_drained&&d.ledger_sealed_end_ticket==384&&total.outer==6&&cmp_b==12,
                  "fourth original rotate lacked the exact paid previous scope");
            ++fourth_books;
        }
        if(d.rotate_rsp_valid) {
            check(fourth_books==1&&d.alloc_prospective_valid&&!d.page_active&&d.page_epoch==repeat_epoch&&
                  d.rotate_rsp_from_epoch==repeat_epoch&&d.rotate_rsp_to_epoch==fourth_epoch&&
                  d.rotate_rsp_status==(fourth_media?3:0)&&d.rotate_rsp_paid_mask==(fourth_media?3:15)&&
                  d.rotate_rsp_revoke_paid&&bool(d.rotate_rsp_install_paid)==!fourth_media&&
                  bool(d.metadata_read_window_open)==!fourth_media&&!d.alloc_stage_allowed,
                  "fourth result lost exact ownership or opened intake before being paid");
            if(d.rotate_rsp_ready) ++fourth_reports;
            else ++fourth_hold;
        }
        if(d.seed_valid&&d.seed_ready) {
            check(seed_takes>=12&&seed_takes<16&&d.seed_index==seed_takes-12&&d.seed_epoch==fourth_epoch&&
                  unpack<64>(d.seed_data)==seed_image[seed_takes-12]&&fourth_revoke_pay==1,
                  "fourth actual seed lost index, epoch, bytes or paid revoke");
            ++seed_takes;
        }
        check(!d.metadata_wr_cfg_fire&&!d.metadata_wr_cfg_paid,"fourth page changed original writer custody");
        if(d.metadata_seed_req_fire) {
            check(seed_takes==meta_seed_offers+1&&meta_seed_offers>=12&&!d.metadata_activated&&
                  fourth_revoke_pay==1&&!fourth_reopen_offer&&d.fixture_metadata_wr_strobe==UINT64_MAX&&
                  d.fixture_metadata_wr_req_tag==0xe0u+meta_seed_offers-12u,
                  "fourth protected write lost exact tag or full strobe");
            ++meta_seed_offers;
        }
        if(d.metadata_seed_rsp_fire) {
            check(meta_seed_offers==meta_seed_acks+1&&meta_seed_acks>=12&&!fourth_reopen_offer&&
                  d.fixture_metadata_wr_rsp_tag==0xe0u+meta_seed_acks-12u&&
                  bool(d.fixture_metadata_wr_rsp_status!=0)==(fourth_media&&meta_seed_acks==14),
                  "fourth paid write lost original shaped status or tag");
            ++meta_seed_acks;
        }
        if(d.metadata_rd_cfg_fire) {
            if(d.p186_rd_cfg_tag==0xb7) {
                check(!fourth_revoke_offer&&fourth_books==1&&d.staged_tail==384&&d.qualified_tail==384&&
                      d.retired_tail==384&&!d.slot_live&&!d.dispatch_owed&&!d.src_axi_arvalid&&
                      !d.src_axi_rvalid&&!d.rsp_valid&&seed_commits==12&&!d.page_active,
                      "fourth revoke surpassed genuinely retired previous slots");
                ++fourth_revoke_offer;
            } else {
                check(d.p186_rd_cfg_tag==0xb8&&fourth_revoke_pay==1&&!fourth_reopen_offer&&
                      seed_commits==16&&meta_seed_acks==16&&!d.metadata_activated,
                      "fourth install arrived before the real full write group");
                ++fourth_reopen_offer;
            }
        }
        if(d.metadata_rd_cfg_paid) {
            if(d.p186_rd_cfg_tag==0xb7) {
                check(fourth_revoke_offer==1&&!fourth_revoke_pay&&d.p186_rd_cfg_status==1&&
                      !d.metadata_read_window_open,"fourth revoke did not actually close the reader");
                ++fourth_revoke_pay;
            } else {
                check(d.p186_rd_cfg_tag==0xb8&&fourth_reopen_offer==1&&!fourth_reopen_pay&&
                      d.p186_rd_cfg_status==0&&!d.metadata_activated,"fourth reader install was not truly paid");
                ++fourth_reopen_pay;
            }
        }
    }

'''
FOURTH_TASK='''    void fourth_page_run() {
        std::array<Job,2> next{jobs[1],jobs[2]};
        for(auto& j:next) {j.warm_page=true;j.repeat_page=true;j.fourth_page=true;}
        check(d.retired_tail==384&&d.staged_tail==384&&d.qualified_tail==384&&d.ledger_drained&&
              d.ledger_sealed_epoch==repeat_epoch&&d.ledger_sealed_end_ticket==384&&
              typed_third_retired==2&&total.outer==6&&cmp_b==12,
              "fourth fixture began without the actually retired prior third generation");
        fourth_scope=true;
        reject_allocator(warm_epoch,fourth_epoch,384,alloc_meta_start,alloc_meta_end);
        proposal(repeat_epoch,fourth_epoch,384);
        wait([&] {return fourth_revoke_pay==1;}, "fourth real reader revoke never paid");
        const auto previous=meta_storage;
        const auto lo=record_for(next[0]),hi=record_for(next[1]);
        check(lo!=hi,"fourth seed records must be independently distinguishable");
        for(unsigned lane=0;lane<4;++lane) {
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?lo:hi)[64*(lane&1u)+i];
            check(previous[lane]&&*previous[lane]!=encode(seed_image[lane]),
                  "fourth fixture did not change exact old stored codeword");
        }
        for(unsigned lane=0;lane<(fourth_media?3u:4u);++lane) {
            wait([&] { return d.seed_ready; },"fourth original seed ingress never offered READY");
            d.seed_index=lane;d.seed_epoch=fourth_epoch;pack(d.seed_data,seed_image[lane]);d.seed_valid=1;
            wait([&] { return seed_takes==13+lane; },"fourth seed was not taken in real order");
            d.seed_valid=0;
        }
        wait([&] {return d.rotate_rsp_valid;}, "fourth typed original result never appeared");
        command(next[0]);d.stage_ticket=448;d.stage_epoch=next[0].epoch();d.ingest_page_epoch=fourth_epoch;
        hold(hold_edges);
        check(!d.publish_ready&&!d.src_axi_arvalid&&fourth_hold>=hold_edges&&actual_ar==12&&stage_goods==6,
              "held fourth stock report admitted new descriptor reads");
        d.publish_valid=0;d.rotate_rsp_ready=1;
        wait([&] {return fourth_reports==1;}, "fourth original result was not paid");
        d.rotate_rsp_ready=0;
        if(fourth_media) {
            check(!d.alloc_last_report_activated&&d.alloc_generation_count==3&&
                  d.ledger_sealed_end_ticket==384&&d.ledger_drained&&!d.metadata_read_window_open&&
                  seed_takes==15&&seed_commits==14&&meta_seed_acks==15&&!fourth_reopen_pay&&
                  meta_storage[2]==previous[2]&&meta_storage[3]==previous[3],
                  "fourth matched write failure reopened the reader or erased paid prefix");
            for(unsigned lane=0;lane<2;++lane)
                check(meta_storage[lane]&&*meta_storage[lane]==encode(seed_image[lane]),
                      "fourth actual paid write prefix disappeared");
        } else {
            check(d.alloc_last_report_activated&&d.alloc_generation_count==4&&d.page_epoch==fourth_epoch&&
                  d.alloc_current_base==384&&d.alloc_current_first==448&&d.alloc_current_last==512&&
                  d.ledger_booked_epoch==fourth_epoch&&d.ledger_sealed_end_ticket==384&&ledger_arms==4&&
                  fourth_reopen_pay==1&&seed_commits==16&&meta_seed_acks==16,
                  "fourth paid original result did not activate same physical aperture under exact new logical range");
            fourth_active=true;
            command(next[0]);d.stage_ticket=448;d.stage_epoch=next[0].epoch();d.ingest_page_epoch=repeat_epoch;
            hold(hold_edges);
            check(!d.publish_ready&&!d.src_axi_arvalid&&actual_ar==12&&stage_goods==6,
                  "fourth intake admitted a stale prior generation epoch");
            d.publish_valid=0;
            if(fourth_read_fault) ingress_mode=InMode::ReadError;
            acquire(next[0]);
            if(!fourth_read_fault) acquire(next[1]);
            check(fourth_checked==(fourth_read_fault?1u:2u)&&fourth_stages==(fourth_read_fault?0u:2u)&&
                  actual_ar==(fourth_read_fault?14u:16u)&&actual_r==actual_ar,
                  "fourth actual checked stage or denied read count drifted");
        }
        const std::array<unsigned,4> wanted_writes=fourth_media
            ? std::array<unsigned,4>{4,4,4,3}:std::array<unsigned,4>{4,4,4,4};
        const std::array<unsigned,4> wanted_reads=fourth_media
            ? std::array<unsigned,4>{3,3,3,3}:fourth_read_fault
            ? std::array<unsigned,4>{4,4,3,3}:std::array<unsigned,4>{4,4,4,4};
        const unsigned want_failures=unsigned(fourth_media||fourth_read_fault);
        check(meta_writes==wanted_writes&&meta_native_writes==wanted_writes&&
              meta_reads==wanted_reads&&meta_native_reads==wanted_reads&&
              meta_phy_failures==want_failures&&meta_native_errors==want_failures,
              "fourth expected per-lane native and physical traffic or matched failure did not occur");
        for(unsigned lane=0;lane<4;++lane)
            check(meta_real_cpls[lane]==wanted_writes[lane]+wanted_reads[lane]&&
                  meta_native_returns[lane]==meta_real_cpls[lane]&&!meta_debt[lane],
                  "fourth expected protected result did not pay through both real layers");
        d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;
        hold(hold_edges);
        d.third_post_valid=0;
        check(total.launches==6&&total.outer==6&&cmp_b==12&&d.qualified_tail==384&&d.retired_tail==384&&
              d.staged_tail==((fourth_media||fourth_read_fault)?384u:512u)&&
              d.slot_live==((fourth_media||fourth_read_fault)?0u:3u)&&
              !d.dispatch_owed&&!d.rsp_valid&&!d.third_post_ready&&
              d.ledger_sealed_end_ticket==384&&d.ledger_sealed_epoch==repeat_epoch,
              "fourth page attempted unimplemented fourth POST, dispatch or retirement");
    }

'''

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P193 compiled driver role")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
