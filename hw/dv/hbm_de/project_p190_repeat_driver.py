#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Score a third protected page using actual posts, write payments and AR/R."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "5f22428b113786d06303396205c88e1dd5d84f4fa86385bccac5ddd5977cdb6b"

class Projection:
    def __init__(self, text):
        self.text = text
    def replace(self, old, new):
        if self.text.count(old) != 1:
            raise ValueError(f"unbound repeat driver role {old[:80]!r}")
        self.text = self.text.replace(old, new, 1)
    def every(self, old, new, count):
        if self.text.count(old) != count:
            raise ValueError(f"wrong expected multiplicity for {old!r}: {self.text.count(old)}")
        self.text = self.text.replace(old, new)

def project(s):
    p = Projection(s)
    r = p.replace
    r("    bool warm_page=false;", "    bool warm_page=false;\n    bool repeat_page=false;")
    r("(warm_page ? 4u : 0u)", "(repeat_page ? 8u : warm_page ? 4u : 0u)")
    r("(warm_page ? 128u : 0u)", "(repeat_page ? 256u : warm_page ? 128u : 0u)")
    r("(warm_page ? 0x10u : 0u)", "(repeat_page ? 0x20u : warm_page ? 0x10u : 0u)")
    r("    bool lost_retire_control=false;",
      """    bool lost_retire_control=false;
    bool repeat_scope=false, repeat_requested=false, repeat_media=false, repeat_active=false, repeat_read_fault=false;
    static constexpr unsigned repeat_epoch=0x5165;
    unsigned repeat_books=0, repeat_reports=0, repeat_hold=0, repeat_denials=0;
    unsigned repeat_revoke_offer=0, repeat_revoke_pay=0, repeat_reopen_offer=0, repeat_reopen_pay=0;""")
    r('            if(m=="lost-retire-control") lost_retire_control=true;',
      '''            if(m=="lost-retire-control") lost_retire_control=true;
            if(m=="repeat-ok"||m=="repeat-media"||m=="repeat-read-denied") repeat_requested=true;
            if(m=="repeat-read-denied") repeat_read_fault=true;
            if(m=="repeat-media") repeat_media=true;''')
    r('check(ledger_arms<2,"unowned third generation");',
      'check(ledger_arms<(repeat_scope?3u:2u),"unowned generation");')
    r('''            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,''',
      '''            else if(ledger_arms==2)
                check(repeat_scope&&!repeat_media&&d.ledger_booked&&d.ledger_drained&&d.ledger_sealed&&
                      d.ledger_sealed_epoch==warm_epoch&&d.ledger_sealed_end_ticket==256&&
                      d.retired_tail==256&&!d.slot_live&&!d.dispatch_owed,
                      "paid third generation lost actual prior frontier");
            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,''')
    r("(ledger_arms==1?provisioning_epoch:warm_epoch)", "(ledger_arms==1?provisioning_epoch:ledger_arms==2?warm_epoch:repeat_epoch)")
    r("check(stage_count<4 && warm_active==(stage_count>=2)", "check(stage_count<(repeat_scope?6u:4u) && warm_active==(stage_count>=2)")
    r('''    void observe_banked_media() {
        check(!d.metadata_protocol_fault&&!d.metadata_refresh_overdue,
              "unexpected banked metadata protocol/timing-model fault");
        if(d.boot_valid''',
      '''    void observe_repeat_media() {
        check(!d.repeat_protocol_fault&&!d.repeat_transport_fault,
              "repeat admission reported an unexpected transport or shape fault");
        if(d.rotate_valid&&d.rotate_ready) {
            check(!repeat_books&&d.repeat_eligible&&d.rotate_from_epoch==warm_epoch&&
                  d.rotate_to_epoch==repeat_epoch&&d.page_epoch==warm_epoch&&
                  d.ledger_drained&&d.ledger_sealed_end_ticket==256&&total.outer==4&&cmp_b==8,
                  "repeat took before its real predecessor or under stale identity");
            ++repeat_books;
        }
        if(d.rotate_rsp_valid) {
            check(repeat_books==1&&d.repeat_owned&&!d.page_active&&d.page_epoch==warm_epoch&&
                  d.rotate_rsp_from_epoch==warm_epoch&&d.rotate_rsp_to_epoch==repeat_epoch&&
                  d.rotate_rsp_status==(repeat_media?3:0)&&d.rotate_rsp_paid_mask==(repeat_media?3:15)&&
                  d.rotate_rsp_revoke_paid&&bool(d.rotate_rsp_install_paid)==!repeat_media&&
                  bool(d.metadata_read_window_open)==!repeat_media&&!d.repeat_page_permit,
                  "repeat result took authority from an unpaid or failed generation");
            if(d.rotate_rsp_ready) ++repeat_reports;
            else {
                check(!d.publish_ready&&!d.src_axi_arvalid,"third page acquired on an unaccepted result");
                ++repeat_hold;
            }
        }
        if(d.seed_valid&&d.seed_ready) {
            check(seed_takes>=8&&seed_takes<12&&d.seed_index==seed_takes-8&&d.seed_epoch==repeat_epoch&&
                  unpack<64>(d.seed_data)==seed_image[seed_takes-8]&&repeat_revoke_pay==1,
                  "actual additional seed lost exact index, epoch, bytes or real revoke");
            ++seed_takes;
        }
        check(!d.metadata_wr_cfg_fire&&!d.metadata_wr_cfg_paid,"original writer grant was spuriously replaced");
        if(d.metadata_seed_req_fire) {
            check(seed_takes==meta_seed_offers+1&&meta_seed_offers>=8&&!d.metadata_activated&&
                  repeat_revoke_pay==1&&!repeat_reopen_offer&&d.fixture_metadata_wr_strobe==UINT64_MAX&&
                  d.fixture_metadata_wr_req_tag==0xd0u+meta_seed_offers-8u,
                  "additional real protected WRITE lost ownership, tag or full strobe");
            ++meta_seed_offers;
        }
        if(d.metadata_seed_rsp_fire) {
            check(meta_seed_offers==meta_seed_acks+1&&meta_seed_acks>=8&&!repeat_reopen_offer&&
                  d.fixture_metadata_wr_rsp_tag==0xd0u+meta_seed_acks-8u&&
                  bool(d.fixture_metadata_wr_rsp_status!=0)==(repeat_media&&meta_seed_acks==10),
                  "additional accepted true WRITE reply lost its scoped status/tag");
            ++meta_seed_acks;
        }
        if(d.metadata_rd_cfg_fire) {
            if(d.p186_rd_cfg_tag==0xb5) {
                check(!repeat_revoke_offer&&repeat_books==1&&total.outer==4&&cmp_b==8&&
                      d.staged_tail==256&&d.qualified_tail==256&&d.retired_tail==256&&!d.slot_live&&
                      !d.dispatch_owed&&!host_read_debt&&!d.src_axi_arvalid&&!d.src_axi_rvalid&&
                      !d.rsp_valid&&seed_commits==8&&!d.page_active,
                      "additional revoke outran the real second drain");
                ++repeat_revoke_offer;
            } else {
                check(d.p186_rd_cfg_tag==0xb6&&repeat_revoke_pay==1&&!repeat_reopen_offer&&
                      seed_commits==12&&meta_seed_acks==12&&!d.metadata_activated,
                      "third read install outran four newly committed physical writes");
                ++repeat_reopen_offer;
            }
        }
        if(d.metadata_rd_cfg_paid) {
            if(d.p186_rd_cfg_tag==0xb5) {
                check(repeat_revoke_offer==1&&!repeat_revoke_pay&&d.p186_rd_cfg_status==1&&
                      !d.metadata_read_window_open,"second revoke was not a real closed-window terminal");
                ++repeat_revoke_pay;
            } else {
                check(d.p186_rd_cfg_tag==0xb6&&repeat_reopen_offer==1&&!repeat_reopen_pay&&
                      d.p186_rd_cfg_status==0&&!d.metadata_activated,"third install was not actually paid");
                ++repeat_reopen_pay;
            }
        }
    }

    void observe_banked_media() {
        check(!d.metadata_protocol_fault&&!d.metadata_refresh_overdue,
              "unexpected banked metadata protocol/timing-model fault");
        if(repeat_scope) observe_repeat_media();
        else {
        if(d.boot_valid''')
    r('''        for(unsigned lane=0;lane<4;++lane) {
            const unsigned bit=1u<<lane;
            if(d.metadata_native_fire&bit) {''',
      '''        }
        const unsigned write_generation=repeat_scope?2u:unsigned(warm_seeding);
        const unsigned read_generation=repeat_active?2u:unsigned(warm_active);
        for(unsigned lane=0;lane<4;++lane) {
            const unsigned bit=1u<<lane;
            if(d.metadata_native_fire&bit) {''')
    p.every("unsigned(warm_seeding)", "write_generation", 4+1)
    # Keep generation definitions from introducing accidental self-use.
    r("const unsigned write_generation=repeat_scope?2u:write_generation;",
      "const unsigned write_generation=repeat_scope?2u:unsigned(warm_seeding);")
    p.every("unsigned(warm_active)", "read_generation", 4)
    r("const unsigned read_generation=repeat_active?2u:read_generation;",
      "const unsigned read_generation=repeat_active?2u:unsigned(warm_active);")
    r("(warm_seeding?warm_error:seed_error)", "(repeat_scope?repeat_media:warm_seeding?warm_error:seed_error)")
    r("(!f.write&&read_error&&lane==1)", "(!f.write&&(read_error||(repeat_active&&repeat_read_fault))&&lane==1)")
    r("(warm_seeding?!reopen_offers:!meta_rd_cfgs)&&!d.src_axi_arvalid",
      "(repeat_scope?!repeat_reopen_offer:warm_seeding?!reopen_offers:!meta_rd_cfgs)&&!d.src_axi_arvalid")
    r("((read_error&&job_r==1)?2:0)", "(((read_error||(repeat_active&&repeat_read_fault))&&job_r==1)?2:0)")
    r("""            if(warm_active)
                accepted(warm_api::Ingest""", """            if(warm_active&&!repeat_scope)
                accepted(warm_api::Ingest""")
    r("""                if(warm_active) {
                    check(warm_session.accept_ingest""",
      """                if(repeat_scope) {
                    check(repeat_active&&d.repeat_page_permit&&
                          bool(d.ingress_report_stage_paid)==!repeat_read_fault&&
                          d.ingress_report_status==(repeat_read_fault?2:0),"third stage lacked paid protected intake ownership");
                } else if(warm_active) {
                    check(warm_session.accept_ingest""")
    r("""        if(warm_active) {
            const auto offer=present_warm<warm_api::Ingest>();""",
      """        if(repeat_scope) {
            d.stage_ticket=j.ticket();d.stage_epoch=j.epoch();d.ingest_page_epoch=repeat_epoch;
        } else if(warm_active) {
            const auto offer=present_warm<warm_api::Ingest>();""")
    r('''    void report_p187() {
''',
      '''    void deny_repeat(unsigned from) {
        d.rotate_from_epoch=from;d.rotate_to_epoch=repeat_epoch;d.rotate_valid=1;
        hold(hold_edges);
        check(!d.rotate_ready&&!d.repeat_eligible&&!d.repeat_owned&&!d.rotate_rsp_valid,
              "stale or unsealed predecessor authorized an additional page");
        d.rotate_valid=0;
        ++repeat_denials;
    }
    void repeat_page() {
        repeat_scope=true;
        deny_repeat(provisioning_epoch);
        d.rotate_from_epoch=warm_epoch;d.rotate_to_epoch=repeat_epoch;d.rotate_valid=1;
        wait([&] { return repeat_books==1; },"verified old page did not hand off its exact new owner");
        d.rotate_valid=0;
        wait([&] { return repeat_revoke_pay==1; },"second genuine REVOKED event did not close the reader");
        check(repeat_revoke_offer==1&&!d.page_active&&!d.metadata_activated&&!d.metadata_read_window_open&&
              d.page_epoch==warm_epoch&&seed_takes==8&&seed_commits==8&&actual_ar==8&&actual_r==8,
              "third rearm was not a separate paid closed-window boundary");
        const auto previous=meta_storage;
        std::array<Job,2> jobs3{jobs[1],jobs[2]};
        for(auto& j:jobs3) { j.warm_page=true;j.repeat_page=true; }
        const auto a=record_for(jobs3[0]), b=record_for(jobs3[1]);
        for(unsigned lane=0;lane<4;++lane)
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?a:b)[64*(lane&1u)+i];
        check(previous[0]&&previous[2]&&*previous[0]!=encode(seed_image[0])&&
              *previous[2]!=encode(seed_image[2]),"third page bytes did not differ from both old records");
        for(unsigned lane=0;lane<(repeat_media?3u:4u);++lane) {
            wait([&] { return d.seed_ready; },"real retained writer was never ready for an additional word");
            d.seed_index=lane;d.seed_epoch=repeat_epoch;pack(d.seed_data,seed_image[lane]);d.seed_valid=1;
            wait([&] { return seed_takes==9+lane; },"actual additional seed offer did not take");
            d.seed_valid=0;
        }
        wait([&] { return d.rotate_rsp_valid; },"missing genuine repeat result");
        command(jobs3[0]);d.stage_ticket=320;d.stage_epoch=jobs3[0].epoch();d.ingest_page_epoch=repeat_epoch;
        hold(hold_edges);
        check(!d.publish_ready&&!d.repeat_page_permit&&repeat_hold>=hold_edges&&
              !d.src_axi_arvalid&&stage_goods==4&&actual_ar==8,"held additional result authorized a new stage");
        d.publish_valid=0;d.rotate_rsp_ready=1;
        wait([&] { return repeat_reports==1; },"actual owner failed to pay the additional result");
        d.rotate_rsp_ready=0;
        if(repeat_media) {
            check(d.repeat_failed&&!d.repeat_released&&!d.repeat_page_permit&&!d.metadata_read_window_open&&
                  d.page_epoch==warm_epoch&&d.ledger_sealed_end_ticket==256&&ledger_arms==2&&
                  seed_takes==11&&seed_commits==10&&meta_seed_acks==11&&!repeat_reopen_pay&&
                  meta_storage[2]==previous[2]&&meta_storage[3]==previous[3]&&actual_ar==8&&stage_goods==4,
                  "third media failure did not preserve two paid prefix writes and no reopen");
            for(unsigned lane=0;lane<2;++lane)
                check(meta_storage[lane]&&*meta_storage[lane]==encode(seed_image[lane]),
                      "paid additional write prefix was lost");
        } else {
            check(d.repeat_released&&d.repeat_page_permit&&d.metadata_read_window_open&&
                  d.page_epoch==repeat_epoch&&d.ledger_booked_epoch==repeat_epoch&&
                  d.ledger_booked_base==256&&d.ledger_sealed_end_ticket==256&&ledger_arms==3&&
                  repeat_reopen_offer==1&&repeat_reopen_pay==1&&seed_commits==12&&meta_seed_acks==12,
                  "fresh observer did not rebook true new page scope after all paid phases");
            command(jobs3[0]);d.stage_ticket=320;d.stage_epoch=jobs3[0].epoch();d.ingest_page_epoch=warm_epoch;
            hold(hold_edges);
            check(!d.publish_ready&&!d.src_axi_arvalid&&actual_ar==8,"stale page reopened real reads");
            d.publish_valid=0;
            repeat_active=true;
            if(repeat_read_fault) {
                ingress_mode=InMode::ReadError;
                acquire(jobs3[0]);
                check(d.ledger_terminal_failed&&d.ledger_transport_fault&&d.ledger_ingest_paid==1&&
                      !d.ledger_stage_seen&&d.staged_tail==256&&!d.slot_live&&
                      actual_ar==10&&actual_r==10&&stage_goods==4&&meta_native_errors==1,
                      "third metadata READ error was not attributed without a fake stage");
                command(jobs3[0]);d.stage_ticket=320;d.stage_epoch=jobs3[0].epoch();d.ingest_page_epoch=repeat_epoch;
                hold(hold_edges);
                check(!d.publish_ready&&!d.src_axi_arvalid&&ingest_book==5&&actual_ar==10,
                      "failed third intake retried through fresh ingress");
                d.publish_valid=0;
                ++repeat_denials;
            } else {
            acquire(jobs3[0]);acquire(jobs3[1]);
            check(d.staged_tail==384&&d.qualified_tail==256&&d.retired_tail==256&&d.slot_live==3&&
                  !d.dispatch_owed&&stage_goods==6&&actual_ar==12&&actual_r==12&&
                  total.launches==4&&total.outer==4&&cmp_b==8&&d.ledger_ingest_paid==3&&d.ledger_metadata_paid==10&&
                  meta_reads==std::array<unsigned,4>{3,3,3,3},
                  "true third-page intake did not stage or accidentally issued third POST/dispatch");
            deny_repeat(repeat_epoch);
            }
        }
        check(meta_wr_cfgs==1&&meta_wr_paid==1&&total.outer==4&&cmp_b==8&&post_commands==1,
              "repeat touched older writer, host receipts or split POST");
    }

    void report_p187() {
''')
    r('''        std::cout<<"PASS p189_drain_ledger''',
      '''        if(repeat_requested) repeat_page();
        else if(warm_error||warm_cmp_error||lost_retire_control) deny_repeat(warm_epoch);
        std::cout<<"PASS p190_repeat_metadata''')
    r('''lost_retire_control?"lost-retire-control":"warm-ok")''',
      '''lost_retire_control?"lost-retire-control":repeat_media?"repeat-media":repeat_read_fault?"repeat-read-denied":repeat_requested?"repeat-ok":"warm-ok")''')
    r(r'''<<" ledger_attributed_failure="<<unsigned(d.ledger_terminal_failed)<<'\n';''',
      r'''<<" ledger_attributed_failure="<<unsigned(d.ledger_terminal_failed)
                 <<" repeat_books="<<repeat_books<<" repeat_reports="<<repeat_reports
                 <<" repeat_revoke="<<repeat_revoke_pay<<" repeat_reopen="<<repeat_reopen_pay
                 <<" repeat_hold="<<repeat_hold<<" repeat_denials="<<repeat_denials
                 <<" staged_tail="<<d.staged_tail<<" qualified_tail="<<d.qualified_tail<<'\n';''')
    return p.text

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("changed exact P189 mounted driver")
    text=project(raw.decode())
    with a.out.open("x") as f:
        f.write(text)

if __name__=="__main__":
    main()
