#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Drive and observe the reusable client on the exact original fourth route."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="04521c4e75128dc3c06e2b7b642cb3dc838815e37e3540e0e6036ba8b9ea3cb4"

def project(s):
    def edit(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound P195 typed witness role {a!r}")
        s=s.replace(a,b,1)
    edit('#include "dxa_third_post_client.h"', '''#include "dxa_third_post_client.h"
#include "dxa_scoped_post_client.h"
namespace scoped_api=vortex::dxa::scoped_post_client;''')
    edit("    unsigned fourth_hosts=0,fourth_host_retires=0;",
         """    unsigned fourth_hosts=0,fourth_host_retires=0;
    scoped_api::Session scoped_actor;
    unsigned scoped_activation=0,scoped_intake=0,scoped_stages=0,scoped_post_capture=0,scoped_post_paid=0;
    unsigned scoped_grant=0,scoped_hosts=0,scoped_retires=0,scoped_nonretiring_observations=0;
    unsigned scoped_stock_nonreusable=0;""")
    edit("    warm_api::Frontier frontier() const {",
         """    scoped_api::Scope scoped_window() const {
        return {d.alloc_current_epoch,d.alloc_current_base,d.alloc_current_first,d.alloc_current_last};
    }
    scoped_api::LedgerFacts scoped_ledger() const {
        scoped_api::LedgerFacts out{};
        out.scope={d.ledger_booked_epoch,d.ledger_booked_base,d.ledger_first_ticket,d.ledger_last_ticket};
        out.booked=d.ledger_booked;out.drained=d.ledger_drained;out.sealed=d.ledger_sealed;
        out.fault=d.ledger_protocol_fault||d.ledger_transport_fault||d.ledger_terminal_failed;
        out.sealed_epoch=d.ledger_sealed_epoch;out.sealed_end=d.ledger_sealed_end_ticket;
        out.ingress_seen=d.ledger_ingress_seen;out.stage_seen=d.ledger_stage_seen;
        out.ingest_paid=d.ledger_ingest_paid;out.host_paid=d.ledger_host_paid;out.retire_seen=d.ledger_retire_seen;
        out.metadata_paid={static_cast<std::uint8_t>(d.ledger_metadata_paid&3u),
                          static_cast<std::uint8_t>((d.ledger_metadata_paid>>2u)&3u)};
        return out;
    }
    scoped_api::LiveScope scoped_live() const {
        return {scoped_window(),active_page(),scoped_ledger(),bool(d.alloc_current_live),bool(d.fourth_route),
                bool(d.alloc_previous_valid),d.alloc_previous_epoch,d.alloc_previous_last};
    }
    warm_api::Frontier frontier() const {""")
    edit("""                      "fourth outward original detailed result lost the paid scoped route or committed service bytes");
                ++fourth_hosts;""",
         """                      "fourth outward original detailed result lost the paid scoped route or committed service bytes");
                check(scoped_actor.accept_original_paid(exact,frontier())==
                      (fail_transport?scoped_api::Event::stopped:scoped_api::Event::progressed),
                      "reusable actor did not attribute actual original result before the stock retirement edge");
                ++scoped_hosts;
                ++fourth_hosts;""")
    edit("""        d.clk = 1;
        d.eval();
        ++cycles;""",
         """        const bool scoped_original_pay=fourth_running&&d.rsp_valid&&d.rsp_ready;
        const bool stock_nonreusable=scoped_original_pay&&d.scoped_actual_original_nonreusable;
        std::optional<scoped_api::OriginalRetire> stock_retire;
        if(scoped_original_pay&&d.fourth_original_retire_fire)
            stock_retire=scoped_api::OriginalRetire{d.fourth_original_retire_ticket,d.fourth_original_retire_epoch};
        d.clk = 1;
        d.eval();
        if(scoped_original_pay) {
            const auto note=scoped_actor.observe_retirement(stock_retire,frontier(),scoped_ledger(),stock_nonreusable);
            if(stock_nonreusable) ++scoped_stock_nonreusable;
            check(note==(fail_transport?scoped_api::Event::stopped:scoped_api::Event::progressed),
                  "reusable actor did not reconcile the independently observed stock retire edge");
            if(stock_retire) ++scoped_retires; else ++scoped_nonretiring_observations;
        }
        ++cycles;""")
    edit("""            if(d.rotate_rsp_ready) ++fourth_reports;
            else ++fourth_hold;""",
         """            if(d.rotate_rsp_ready) {
                if(fourth_post_requested) {
                    const scoped_api::ActivateReceipt paid{{d.rotate_rsp_from_epoch,d.rotate_rsp_to_epoch},
                         d.rotate_rsp_status,d.rotate_rsp_paid_mask,bool(d.rotate_rsp_revoke_paid),
                         bool(d.rotate_rsp_install_paid)};
                    check(scoped_actor.accept_activation(paid,bool(d.scoped_actual_original_activate))==
                          scoped_api::Event::progressed,
                          "actual stock activation receipt and its distinct committed event did not bind scoped client");
                    ++scoped_activation;
                }
                ++fourth_reports;
            } else ++fourth_hold;""")
    edit("""            ++ingest_book;
        }
        if (d.src_axi_arvalid) {""",
         """            if(fourth_post_requested&&fourth_scope) {
                const scoped_api::Ingest took{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}};
                check(scoped_actor.observe_ingest_take(took)==scoped_api::Event::progressed,
                      "reusable actor lost the actual externally accepted intake identity");
                ++scoped_intake;
            }
            ++ingest_book;
        }
        if (d.src_axi_arvalid) {""")
    edit("""                    ++fourth_checked;
                } else if(repeat_scope) {""",
         """                    if(fourth_post_requested) {
                        check(scoped_actor.accept_ingest_paid(receipt,frontier())==scoped_api::Event::progressed,
                              "reusable actor did not attribute the genuine checked intake terminal");
                        ++scoped_stages;
                    }
                    ++fourth_checked;
                } else if(repeat_scope) {""")
    edit("""        fourth_scope=true;
        reject_allocator(warm_epoch,fourth_epoch,384,alloc_meta_start,alloc_meta_end);""",
         """        if(fourth_post_requested) {
            const scoped_api::PriorDrain old{scoped_window(),active_page(),frontier(),scoped_ledger(),
                     bool(d.alloc_current_live),bool(d.scoped_actual_previous_routes_quiet)};
            std::array<scoped_api::Identity,2> expected{};
            for(unsigned index=0;index<expected.size();++index)
                expected[index]={next[index].ticket(),next[index].epoch(),static_cast<std::uint8_t>(next[index].tag)};
            check(scoped_actor.prepare(old,fourth_epoch,expected)==scoped_api::Preparation::prepared,
                  "reusable actor rejected the actual settled prior third drain");
        }
        fourth_scope=true;
        reject_allocator(warm_epoch,fourth_epoch,384,alloc_meta_start,alloc_meta_end);""")
    edit("""            fourth_active=true;
            command(next[0]);""",
         """            fourth_active=true;
            if(fourth_post_requested) {
                wait([&] {return d.fourth_route&&d.alloc_current_live;},
                     "actual separately registered fourth route did not appear");
                check(scoped_actor.observe_live(scoped_live(),frontier())==scoped_api::Event::progressed,
                      "reusable actor did not bind real current authority plus old exact history");
            }
            command(next[0]);""")
    edit("""            ++fourth_post_books;
        }
        if(d.fourth_post_aw_fire) {""",
         """            check(scoped_actor.accept_post_capture({d.fourth_post_page_epoch,d.fourth_post_expected_end})==
                  scoped_api::Event::progressed,"reusable actor lost actual upper POST capture");
            ++scoped_post_capture;
            ++fourth_post_books;
        }
        if(d.fourth_post_aw_fire) {""")
    edit("""            if(d.fourth_post_rsp_ready) ++fourth_post_paid;
            else ++fourth_held_report;""",
         """            if(d.fourth_post_rsp_ready) {
                const scoped_api::ScopedPostReceipt paid{d.fourth_post_rsp_page_epoch,d.fourth_post_rsp_base,
                     d.fourth_post_rsp_last,d.fourth_post_rsp_status,d.fourth_post_rsp_paid_mask,
                     d.fourth_post_rsp_lo_bresp,d.fourth_post_rsp_hi_bresp};
                check(scoped_actor.accept_post_paid(paid,frontier(),d.fourth_actual_stock_tail)==
                      scoped_api::Event::progressed,
                      "reusable actor confused actual checked POST receipt with stock or host pay");
                ++scoped_post_paid;
                ++fourth_post_paid;
            } else ++fourth_held_report;""")
    edit("""        begin(pair[0]);
        d.fourth_post_expected_end=512;d.fourth_post_valid=1;""",
         """        begin(pair[0]);
        const auto preview=scoped_actor.pending_post();
        check(preview&&preview->page_epoch==fourth_epoch&&preview->last==512&&
              !scoped_actor.present_post(false,scoped_live(),frontier(),d.fourth_actual_stock_tail),
              "reusable actor offered an unexpected fourth pair or bypassed independent READY");
        d.fourth_post_valid=0;d.fourth_post_page_epoch=preview->page_epoch;d.fourth_post_expected_end=preview->last;
        d.clk=0;d.eval();
        const auto offer=scoped_actor.present_post(bool(d.fourth_post_ready),scoped_live(),frontier(),d.fourth_actual_stock_tail);
        check(offer&&offer->page_epoch==preview->page_epoch&&offer->last==preview->last,
              "reusable actor failed independent actual READY and immutable exact POST echo");
        d.fourth_post_valid=1;""")
    edit("""        wait([&] { return d.rsp_valid&&d.fourth_post_host_allowed; },"registered fourth grant did not open real raw host debt");""",
         """        check(scoped_actor.observe_host_grant(false,scoped_live(),frontier(),d.fourth_actual_stock_tail)==
              scoped_api::Event::waiting,"no separately produced host grant was treated as authority");
        wait([&] { return d.rsp_valid&&d.fourth_post_host_allowed; },"registered fourth grant did not open real raw host debt");
        check(scoped_actor.observe_host_grant(bool(d.fourth_post_host_allowed),scoped_live(),frontier(),d.fourth_actual_stock_tail)==
              scoped_api::Event::progressed,"reusable actor did not see the actual distinct registered host grant");
        ++scoped_grant;""")
    edit("""            return;
        }
        check(!d.queue_parked&&d.retired_tail==448""",
         """            const auto& paid=scoped_actor.completions()[0];
            check(scoped_actor.stopped()&&paid&&paid->original.second_response==2&&
                  paid->service.committed_bytes[0]==20&&paid->service.committed_bytes[2]==20&&
                  scoped_hosts==1&&!scoped_retires&&scoped_nonretiring_observations==1&&
                  scoped_stock_nonreusable==1&&!scoped_actor.successful_pair(),
                  "reusable actor lost actual detailed committed service or invented a retirement");
            return;
        }
        check(!d.queue_parked&&d.retired_tail==448""")
    edit("""              cmp_b==16&&cmp_store==16,"both real fourth original slots did not retire and seal exact 512");""",
         """              cmp_b==16&&cmp_store==16,"both real fourth original slots did not retire and seal exact 512");
        check(scoped_actor.successful_pair()&&scoped_hosts==2&&scoped_retires==2&&
              !scoped_nonretiring_observations&&!scoped_stock_nonreusable,
              "reusable actor finished without both independently observed real stock retires");""")
    edit('PASS p195_scoped_fourth_post','PASS p196_scoped_post_client')
    edit('<<" fourth_actual_tail="<<d.fourth_actual_stock_tail',
         '''<<" fourth_actual_tail="<<d.fourth_actual_stock_tail
                 <<" scoped_activation="<<scoped_activation<<" scoped_intake="<<scoped_intake
                 <<" scoped_stages="<<scoped_stages<<" scoped_post_capture="<<scoped_post_capture
                 <<" scoped_post_paid="<<scoped_post_paid<<" scoped_grant="<<scoped_grant
                 <<" scoped_hosts="<<scoped_hosts<<" scoped_retires="<<scoped_retires
                 <<" scoped_nonretiring_observations="<<scoped_nonretiring_observations
                 <<" scoped_stock_nonreusable="<<scoped_stock_nonreusable''')
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P195 fourth stock driver")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
