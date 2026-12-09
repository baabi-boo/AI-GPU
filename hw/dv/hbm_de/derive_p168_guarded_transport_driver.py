#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Drive P167 through the trusted transport without removing P165 oracles."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

cli=ArgumentParser(allow_abbrev=False)
cli.add_argument("--source",type=Path,required=True)
cli.add_argument("--out",type=Path,required=True)
a=cli.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="325e3fabf0423dfb453c50ee010de4820626ba42e8b2af9d6861ee1f1609ad5e":
    raise ValueError("P167 driver no longer matches exact measured bytes")
s=raw.decode("ascii").replace("Vtb_p165_banked_descriptor_queue_top","Vtb_p168_guarded_host_transport_top")

def replace(old,new):
    global s
    if s.count(old)!=1:raise ValueError("lost unique P167 anchor "+repr(old[:100]))
    s=s.replace(old,new,1)

def replace_body(first,next_method,body):
    global s
    start=s.index(first)
    end=s.index(next_method,start+len(first))
    s=s[:start]+body+s[end:]

replace("    session_api::Session batch;",'''    session_api::Session batch;
    unsigned next_token=1, tr_captures=0, tr_takes=0, tr_cancels=0, tr_bad=0;
    unsigned tr_init_pays=0, tr_boot_pays=0, tr_ingest_pays=0, tr_post_pays=0, tr_completion_pays=0;
    unsigned true_aw=0, true_w=0, true_b=0, held_host_behind_hi=0;
    unsigned tr_take_token=0, tr_take_kind=0, tr_disposition_code=0;
    bool bad_command=false, late_stop=false;''')
replace_body("    void command(const Job& j) {","    void drive_phy() {",'''    void observe_transport() {
        if (d.tr_cmd_valid && d.tr_cmd_ready) ++tr_captures;
        if (d.tr_disposition_valid && d.tr_disposition_ready) {
            tr_take_token=d.tr_disposition_token;
            tr_take_kind=d.tr_disposition_kind;
            tr_disposition_code=d.tr_disposition_status;
            if (tr_disposition_code==0) ++tr_takes;
            else if (tr_disposition_code==1) ++tr_cancels;
            else if (tr_disposition_code==2) ++tr_bad;
            else check(false,"unknown management disposition");
        }
        if (d.ax_awvalid && d.ax_awready) ++true_aw;
        if (d.ax_wvalid && d.ax_wready) {
            check(d.ax_wstrb==15,"real stock writer used a partial word");
            ++true_w;
        }
        if (d.ax_bvalid && d.ax_bready) ++true_b;
        check(!d.ax_arvalid&&!d.ax_rready,"transport offered an unowned stock read");
        if (d.tr_init_valid && d.tr_init_ready) ++tr_init_pays;
        const bool boot=d.tr_boot_valid && d.tr_boot_ready;
        const bool ingest=d.tr_ingest_valid && d.tr_ingest_ready;
        const bool completion=d.tr_completion_valid && d.tr_completion_ready;
        check(boot==bool(d.boot_rsp_valid && d.boot_rsp_ready)
              && ingest==bool(d.ingress_report_valid && d.ingress_ready_to_report)
              && completion==bool(d.rsp_valid && d.rsp_ready),
              "upper handshake did not coincide with the real old typed payment");
        if (d.tr_completion_valid)
            check(d.tr_completion_payload_exact,"transport changed original full service payload");
        tr_boot_pays+=boot; tr_ingest_pays+=ingest; tr_completion_pays+=completion;
        if (d.tr_post_valid && d.tr_post_ready) {
            check(d.ax_bvalid&&d.ax_bready,"transport used a buffered or fabricated AXIL B");
            ++tr_post_pays;
        }
    }
    unsigned put(unsigned kind,unsigned epoch=0,unsigned tag=0,unsigned ticket=0,
                 unsigned index=0,const Beat& data=Beat{}) {
        check(!d.tr_cmd_valid,"overlapping upper command");
        const auto token=next_token++;
        const auto before=tr_captures, takes=tr_takes;
        d.tr_cmd_kind=kind; d.tr_cmd_token=token; d.tr_cmd_epoch=epoch;
        d.tr_cmd_tag=tag; d.tr_cmd_ticket=ticket; d.tr_cmd_index=index; pack(d.tr_cmd_data,data);
        d.tr_cmd_valid=1;
        wait([&] { return tr_captures==before+1; },"expected upper capture absent");
        d.tr_cmd_valid=0;
        check(tr_takes==takes,"upper capture created a lower-taken credit");
        return token;
    }
    void disposition(unsigned token,unsigned kind,unsigned code) {
        wait([&] { return d.tr_disposition_valid; },"owed management disposition missing");
        for(unsigned n=0;n<3;++n) {
            check(d.tr_disposition_valid && !d.tr_disposition_ready
                  && d.tr_disposition_token==token && d.tr_disposition_kind==kind
                  && d.tr_disposition_status==code,"held disposition changed identity or meaning");
            tick();
        }
        const auto before=tr_takes+tr_cancels+tr_bad;
        d.tr_disposition_ready=1; tick(); d.tr_disposition_ready=0;
        check(tr_takes+tr_cancels+tr_bad==before+1 && tr_take_token==token
              && tr_take_kind==kind && tr_disposition_code==code,
              "management receipt didn't pay exactly once");
    }
    void setup() {
        const unsigned token=put(0);
        wait([&] { return d.tr_init_valid; },"trusted fixed startup returned no receipt");
        check(d.tr_init_token==token && d.tr_init_mask==15 && !d.tr_init_bresp
              && true_aw==4 && true_w==4 && true_b==4 && !tr_takes,
              "setup receipt did not originate from four real stock writes");
        hold(hold_edges);
        check(d.tr_init_valid && d.tr_init_token==token && d.tr_init_mask==15
              && !d.tr_cmd_ready && !d.boot_valid && !d.seed_valid,
              "held setup receipt let fresh stock commands pass");
        d.tr_init_ready=1; tick(); d.tr_init_ready=0;
        check(tr_init_pays==1,"true setup result did not pay");
    }
''')
replace("        observe_outer();","        observe_transport();\n        observe_outer();")
replace_body("    void ax_write(unsigned addr,","    bool rejects_protocol()", "")
replace_body("    void legacy_stage(const Job& j,","    void begin(const Job& j)", "")
replace("        p={}; service_seen=seen_observer=allow_second=false;\n        d.rsp_ready=0;",
        "        p={}; service_seen=seen_observer=allow_second=false;\n        d.tr_completion_ready=0;")
replace('''        d.publish_valid=1; d.publish_tag=id.tag;
        d.stage_ticket=id.ticket; d.stage_epoch=id.epoch;
        job_ar=job_r=0;
        const unsigned before=ingest_book, reports=ingest_responses;
        wait([&] { return ingest_book==before+1; }, "trusted ingress command never accepted");
        d.publish_valid=0;''','''        job_ar=job_r=0;
        const unsigned before=ingest_book, reports=ingest_responses;
        const unsigned token=put(3,id.epoch,id.tag,static_cast<unsigned>(id.ticket));
        disposition(token,3,0);
        check(ingest_book==before+1,"management took without real matching stock ingress");''')
replace("wait([&] { return d.ingress_report_valid; },","wait([&] { return d.tr_ingest_valid; },")
replace('''        const session_api::IngestReceipt result{{d.ingress_report_ticket,d.ingress_report_epoch,d.ingress_report_tag},
            d.ingress_report_status,d.ingress_report_meta_beats,bool(d.ingress_report_stage_paid)};
        d.ingress_ready_to_report=1;
        wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");
        d.ingress_ready_to_report=0;''','''        check(d.tr_ingest_token==token,"wrong owned ingest transport token");
        const session_api::IngestReceipt result{{d.tr_ingest_ticket,d.tr_ingest_epoch,d.tr_ingest_tag},
            d.tr_ingest_status,d.tr_ingest_beats,bool(d.tr_ingest_stage_paid)};
        d.tr_ingest_ready=1;
        wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");
        d.tr_ingest_ready=0;''')
replace('''        const session_api::Completion got{{d.host_ticket,d.host_epoch,d.rsp_tag},
            bool(d.host_success),d.host_first_bresp,d.host_second_bresp};
        d.rsp_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.rsp_ready=0;''','''        check(d.tr_completion_valid,"completion missing after paid HI and genuine stock terminal");
        const session_api::Completion got{{d.tr_completion_ticket,d.tr_completion_epoch,d.tr_completion_tag},
            bool(d.tr_completion_success),d.tr_completion_b0,d.tr_completion_b1};
        d.tr_completion_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.tr_completion_ready=0;''')
replace('''            if(m=="bad-span") span_error=true;
            check(m=="normal"||m=="read-media"||m=="seed-media"||m=="bad-span"||m=="fail-second-b",''','''            if(m=="bad-span") span_error=true;
            if(m=="bad-command") bad_command=true;
            if(m=="late-stop") late_stop=true;
            check(m=="normal"||m=="read-media"||m=="seed-media"||m=="bad-span"||m=="fail-second-b"
                  ||m=="bad-command"||m=="late-stop",''')
replace("unsigned(span_error)+unsigned(fail_transport)<=1","unsigned(span_error)+unsigned(fail_transport)+unsigned(bad_command)+unsigned(late_stop)<=1")
replace('''        d.boot_valid=0; d.boot_epoch=provisioning_epoch; d.boot_rsp_ready=0;
        d.seed_valid=0; d.seed_epoch=provisioning_epoch; d.seed_index=0; pack(d.seed_data,Beat{});
        d.ingress_enabled=0; d.ingress_ready_to_report=0; d.trusted_profile_enabled=0; d.stop_new=0;''','''        d.tr_enabled=d.tr_cmd_valid=d.tr_disposition_ready=d.tr_init_ready=0;
        d.tr_boot_ready=d.tr_ingest_ready=d.tr_post_ready=d.tr_completion_ready=0;
        d.tr_cmd_kind=d.tr_cmd_token=d.tr_cmd_epoch=d.tr_cmd_ticket=d.tr_cmd_tag=d.tr_cmd_index=0;
        d.tr_let_aw=d.tr_let_w=1;
        pack(d.tr_cmd_data,Beat{});
        d.ingress_enabled=0; d.trusted_profile_enabled=0; d.stop_new=0;''')
replace('''        d.stage_ticket=0; d.stage_epoch=0;
        d.ax_awvalid=0; d.ax_awaddr=0; d.ax_wvalid=0; d.ax_wdata=0; d.ax_wstrb=15; d.ax_bready=0;
        d.ax_arvalid=0; d.ax_araddr=0; d.ax_rready=0;
''','')
replace("d.publish_terminal_allow = d.aggregate_terminal_allow = d.rsp_ready = 0;","d.publish_terminal_allow = d.aggregate_terminal_allow = 0;")
replace("        command(jobs[0]); d.publish_valid = 0;\n","")
replace("    bool bad_command=false, late_stop=false;","    bool bad_command=false, late_stop=false, setup_stop=false;")
replace('''        if (d.ax_awvalid && d.ax_awready) ++true_aw;
        if (d.ax_wvalid && d.ax_wready) {
            check(d.ax_wstrb==15,"real stock writer used a partial word");''','''        constexpr std::array<unsigned,6> expect_addr{0x110,0x114,0x0,0x11c,0x120,0x124};
        constexpr std::array<unsigned,6> expect_data{0x1000,0,1,1,128,0};
        if (d.ax_awvalid && d.ax_awready) {
            check(true_aw<6 && d.ax_awaddr==expect_addr[true_aw],"real AW skipped a fixed owned word");
            ++true_aw;
        }
        if (d.ax_wvalid && d.ax_wready) {
            check(d.ax_wstrb==15 && true_w<6 && d.ax_wdata==expect_data[true_w],
                  "real stock writer used a partial or wrong word");''')
replace("            if(m==\"late-stop\") late_stop=true;","            if(m==\"late-stop\") late_stop=true;\n            if(m==\"setup-stop\") setup_stop=true;")
replace('||m=="bad-command"||m=="late-stop",','||m=="bad-command"||m=="late-stop"||m=="setup-stop",')
replace("unsigned(bad_command)+unsigned(late_stop)<=1","unsigned(bad_command)+unsigned(late_stop)+unsigned(setup_stop)<=1")
replace('''        wait([&] { return d.tr_init_valid; },"trusted fixed startup returned no receipt");
        check(d.tr_init_token==token && d.tr_init_mask==15 && !d.tr_init_bresp
              && true_aw==4 && true_w==4 && true_b==4 && !tr_takes,''','''        if (setup_stop) {
            wait([&] { return true_b==1; },"missing first genuine setup response");
            d.tr_enabled=0;  // Gap before even booking the next setup word.
        }
        const unsigned mask=setup_stop?1:15, words=setup_stop?1:4;
        wait([&] { return d.tr_init_valid; },"trusted fixed startup returned no receipt");
        check(d.tr_init_token==token && d.tr_init_mask==mask && !d.tr_init_bresp
              && bool(d.tr_init_interrupted)==setup_stop
              && true_aw==words && true_w==words && true_b==words && !tr_takes,''')
replace('''check(d.tr_init_valid && d.tr_init_token==token && d.tr_init_mask==15''',
        '''check(d.tr_init_valid && d.tr_init_token==token && d.tr_init_mask==mask''')
replace("    void take_after_second() {","    void take_after_second(unsigned unpaid_hi=0) {")
replace('''        check(d.retired_tail==current->ticket()-64 && d.slot_live && d.dispatch_owed,
              "actual transport pair completed but host hold did not retain lease");
        const unsigned index=current->slot_b()?1u:0u;''','''        check(d.retired_tail==current->ticket()-64 && d.slot_live && d.dispatch_owed,
              "actual transport pair completed but host hold did not retain lease");
        if (unpaid_hi) {
            for(unsigned n=0;n<hold_edges;++n) {
                check(d.rsp_valid && !d.rsp_ready && !d.tr_completion_valid && d.ax_bvalid
                      && !d.ax_bready && !d.retired_tail && d.slot_live==3
                      && batch.phase()==session_api::Phase::high_receipt,
                      "original HOST overtook the actual held HI B");
                ++held_host_behind_hi;
                tick();
            }
            pay_post(unpaid_hi,true);
        }
        const unsigned index=current->slot_b()?1u:0u;''')
replace_body("    void provision() {","    void output()",'''    void provision() {
        const auto a=record_for(jobs[1]);
        auto b=record_for(jobs[2]);
        if (span_error) for(unsigned i=0;i<4;++i) b[8+i]=Byte(src_base>>(8*i));
        for(unsigned lane=0;lane<4;++lane)
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?a:b)[64*(lane&1u)+i];

        auto input=[](const Job& j,unsigned source) {
            vortex::dxa::le128::Descriptor record{};
            record.source=source; record.rank=1; record.element_log2=2;
            record.expected_bytes=20; record.axes[0]={5,5,0,j.stride};
            return session_api::Job{j.epoch(),static_cast<std::uint8_t>(j.tag),record};
        };
        std::array<session_api::Job,2> work{{input(jobs[1],jobs[1].source()),
                                          input(jobs[2],span_error?src_base:jobs[2].source())}};
        check(batch.prepare(provisioning_epoch,work).status==session_api::Preparation::ready,
              "software could not encode both exact modeled jobs");
        work={};
        const auto boot=batch.pending();
        const auto* cmd=boot?std::get_if<session_api::Boot>(&*boot):nullptr;
        check(cmd && cmd->epoch==provisioning_epoch,"software failed to offer owned bootstrap");
        const auto bt=put(1,cmd->epoch);
        disposition(bt,1,0);
        check(bootstrap_book==1 && batch.accept_offer(*boot)==session_api::Event::advanced,
              "actual boot accept was not owned");
        unsigned unissued=0;
        for(unsigned lane=0;lane<4;++lane) {
            const auto pending=batch.pending();
            const auto* seed=pending?std::get_if<session_api::Seed>(&*pending):nullptr;
            check(seed && seed->index==lane && seed->epoch==provisioning_epoch && seed->data==seed_image[lane],
                  "codec-owned private seed drifted from independent fixture bytes");
            const unsigned token=put(2,seed->epoch,0,0,seed->index,seed->data);
            if (seed_error && lane==3) {
                check(seed_takes==3 && !d.seed_valid && !d.seed_ready && !d.boot_rsp_valid,
                      "required younger capture was not behind the unpaid existing seed");
                unissued=token;
                break;
            }
            disposition(token,2,0);
            check(seed_takes==lane+1 && batch.accept_offer(*pending)==session_api::Event::advanced,
                  "actual guarded seed was not paid to software in order");
        }
        wait([&] { return d.tr_boot_valid; },"media seed did not reach true final proof");
        // The original lower BOOT result can become visible before the
        // bridge registers cancellation of the independently captured seed.
        // Hold both unaccepted; wait for the real cancellation to be offered.
        if (unissued)
            wait([&] { return d.tr_disposition_valid; },"captured unissued seed did not get a separate disposition");
        const auto pending_phase=seed_error?session_api::Phase::seed:session_api::Phase::boot_receipt;
        for(unsigned n=0;n<hold_edges;++n) {
            check(batch.phase()==pending_phase && !batch.boot_result() && !d.boot_rsp_ready
                  && !d.publish_valid && !d.metadata_activated && d.boot_rsp_valid
                  && bool(d.metadata_read_window_open)==!seed_error,
                  "held boot receipt advanced software or hardware authorization");
            if (unissued) check(d.tr_disposition_valid && d.tr_disposition_token==unissued
                   && d.tr_disposition_status==1 && !d.seed_valid && seed_takes==3,
                   "captured younger seed received a fabricated lower offer/take");
            tick();
        }
        check(d.tr_boot_token==bt,"typed boot token does not identify the actual earliest command");
        const session_api::BootReceipt result{d.tr_boot_epoch,d.tr_boot_status,d.tr_boot_mask,
            bool(d.tr_boot_wr_cfg),bool(d.tr_boot_rd_cfg)};
        d.tr_boot_ready=1;
        wait([&] { return bootstrap_report==1; },"true held boot proof not paid");
        d.tr_boot_ready=0;
        check(batch.accept_boot(result)==(seed_error?session_api::Event::halted:session_api::Event::advanced)
              && batch.boot_result() && !batch.pending(),"boot pay skipped receipt or activation gate");
        if (unissued) {
            check(d.tr_disposition_valid && !tr_cancels && tr_boot_pays==1,
                  "paying original boot falsely consumed the separate cancellation");
            disposition(unissued,2,1);
        } else {
            wait([&] { return d.metadata_activated; },"paid boot did not register actual activation");
            check(batch.observe_activation()==session_api::Event::advanced,"live hardware activation was not observed");
        }
    }
    unsigned ring(bool high) {
        const auto pending=batch.pending();
        const auto* w=pending?std::get_if<session_api::Doorbell>(&*pending):nullptr;
        const unsigned word=high?0x124:0x120;
        check(w && w->address==word && w->data==(high?0:128)&&w->strobe==15,
              "runtime did not own the exact full-word doorbell");
        const unsigned aw=true_aw, ws=true_w;
        d.tr_let_aw=high; d.tr_let_w=!high;
        const auto token=put(high?5:4);
        wait([&] { return high?true_aw==aw+1:true_w==ws+1; },"selected genuine AW/W half never paid");
        if (late_stop) d.tr_enabled=0;
        for(unsigned n=0;n<hold_edges;++n) {
            check(!d.tr_disposition_valid && !d.ax_bvalid
                  && true_aw==aw+unsigned(high) && true_w==ws+unsigned(!high)
                  && (high?bool(d.tr_w_offer):bool(d.tr_aw_offer)),
                  "other half was dropped, reported, or paid ahead of genuine join");
            tick();
        }
        d.tr_let_aw=d.tr_let_w=1;
        disposition(token,high?5:4,0);
        check(true_aw==aw+1 && true_w==ws+1 && batch.accept_offer(*pending)==session_api::Event::advanced,
              "management disposition did not attribute both actual AW/W");
        ++batch_doorbells;
        wait([&] { return d.tr_post_valid; },"old B not available through typed transport");
        return token;
    }
    void pay_post(unsigned token,bool high) {
        const unsigned before=true_b, pays=tr_post_pays;
        for(unsigned n=0;n<hold_edges;++n) {
            check(d.tr_post_valid && d.tr_post_token==token && bool(d.tr_post_hi)==high
                  && !d.tr_post_bresp && !d.ax_bready && d.ax_bvalid && !batch.pending() && !batch.completed()[0],
                  "held upper post receipt did not preserve actual B debt");
            ++held_doorbell;
            tick();
        }
        d.tr_post_ready=1; tick(); d.tr_post_ready=0;
        check(true_b==before+1 && tr_post_pays==pays+1
              && batch.accept_doorbell({high?0x124u:0x120u,0})==session_api::Event::advanced,
              "upper post pay did not coincide with matching physical B");
        ++batch_doorbell_paid;
    }
    void all() {
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,true);
        d.tr_enabled=1;
        if (bad_command) {
            const auto id=put(5,0,0,128);
            disposition(id,5,2);
            hold(hold_edges);
            check(d.tr_parked && !true_aw && !true_w && !true_b && !bootstrap_book
                  && !ingest_book && !d.tr_cmd_ready && !d.tr_boot_valid,
                  "bad rounded-up command reached a stock request or fabricated result");
            output();
            return;
        }
        setup();
        if (setup_stop) {
            hold(hold_edges);
            check(d.tr_parked && true_aw==1 && true_w==1 && true_b==1
                  && !bootstrap_book && !d.tr_cmd_ready && !tr_cancels && !tr_takes,
                  "late setup stop erased paid prefix or emitted a younger word");
            output();
            return;
        }
        d.trusted_profile_enabled=1; d.ingress_enabled=1;
        check(!d.metadata_activated&&!ingest_book&&!actual_ar&&!d.publish_valid&&!d.queue_busy,
              "bare profile enable allowed ingress before provisioning");
        provision();
        if(seed_error) {
            hold(hold_edges);
            check(seed_takes==3&&seed_commits==2&&meta_seed_acks==3&&meta_wr_paid==1&&!meta_rd_cfgs&&
                  !meta_rd_paid&&!actual_ar&&!actual_r&&!stage_count&&!total.launches&&tr_cancels==1&&
                  meta_phy_failures==1&&meta_native_errors==1&&!meta_storage[2]&&!meta_storage[3]&&
                  batch.reason()==session_api::Reason::boot_denied&&!batch.pending(),
                  "actual seed failure did not retain exact successful prefix / zero younger effects");
            output();
            return;
        }
        check(seed_takes==4&&seed_commits==4&&meta_seed_acks==4&&meta_wr_paid==1&&meta_rd_paid==1&&
              meta_writes==std::array<unsigned,4>{1,1,1,1}&&!actual_ar,
              "metadata activation lacked all distinct real paid protected seeds");
        acquire(jobs[1]);
        if (read_error||span_error)
            ingress_mode=read_error?InMode::ReadError:InMode::BadSpan;
        acquire(jobs[2]);
        if(read_error||span_error) {
            hold(hold_edges);
            check(ingest_book==2&&actual_ar==4&&actual_r==4&&ingest_responses==2&&host_typed_failures==1&&
                  meta_reads==std::array<unsigned,4>{1,1,1,1}&&meta_phy_failures==unsigned(read_error)&&
                  meta_native_errors==unsigned(read_error)&&stage_count==1&&d.slot_live==1&&d.staged_tail==64&&
                  !d.qualified_tail&&!d.retired_tail&&!total.launches&&!total.commit&&!cmp_aw&&!batch_doorbells&&
                  batch.staged()[0]&&batch.staged()[0]->stage_paid&&batch.staged()[1]&&!batch.staged()[1]->stage_paid&&
                  batch.reason()==session_api::Reason::ingest_denied&&!batch.pending(),
                  "second typed ingress denial lost staged A or incorrectly let the batch post");
            output();
            return;
        }
        check(ingest_book==2&&ingest_responses==2&&actual_ar==4&&actual_r==4&&stage_goods==2&&
              d.slot_live==3&&d.staged_tail==128&&!d.qualified_tail&&!total.launches,
              "stock metadata reads staged with a false dispatch or lease alias");
        begin(jobs[1]);
        pay_post(ring(false),false);
        hold(hold_edges);
        check(!p.launch&&!d.rsp_valid&&!d.qualified_tail&&!d.write_req_valid,
              "uncommitted stock LO opened the device descriptor path");
        if(late_stop) {
            batch.observe_transport_loss();
            check(d.tr_parked&&!d.tr_cmd_ready&&true_aw==5&&true_w==5&&true_b==5&&
                  !batch.pending()&&d.slot_live==3&&!d.retired_tail,
                  "late stop canceled exposed AW/W or allowed younger HI");
            output();
            return;
        }
        const auto hi=ring(true);
        for(unsigned i=0;i<(fail_transport?1u:2u);++i) {
            if(i) begin(jobs[2]);
            wait([&] { return p.launch==1; },"validated metadata job did not reach real P34");
            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                 "actual separate device HBM source read not present");
            hold(3); flight->due=cycles;
            deliver_ctas();
            wait([&] { return cmp_b==2*i+1&&cmp_phase==CmpPhase::B; },
                 "actual legacy host result path did not owe the second B");
            take_after_second(i?0:hi);
        }
        check(held_host_behind_hi==hold_edges && true_aw==6 && true_w==6 && true_b==6
              && tr_post_pays==2,"missing actual contested HI B and HOST receipts");
        if(fail_transport) {
            hold(hold_edges);
            check(d.queue_parked&&d.slot_live==3&&!d.retired_tail&&total.launches==1&&total.commit==10&&cmp_b==2&&
                  batch.reason()==session_api::Reason::completion_transport&&!batch.pending()&&
                  !batch.completed()[1]&&batch.completed()[0]&&!batch.completed()[0]->success,
                  "real second B failure falsely reused a slot or paid younger work");
            output();
            return;
        }
        current=nullptr;
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
        check(meta_reads==std::array<unsigned,4>{1,1,1,1}&&meta_real_cpls==std::array<unsigned,4>{2,2,2,2}&&
              meta_native_writes==meta_writes&&meta_native_reads==meta_reads&&meta_native_returns==meta_real_cpls&&
              !meta_phy_failures&&!meta_native_errors&&total.launches==2&&total.commit==20&&total.stock_read==27&&
              total.outer==2&&cmp_b==4&&batch.phase()==session_api::Phase::finished&&!batch.pending()
              && batch.completed()[0]&&batch.completed()[1]&&d.retired_tail==128&&!d.slot_live,
              "exact new software+transport+stock completion evidence differs");
        output();
    }
''')
replace("PASS p167_guarded_batch","PASS p168_guarded_transport")
replace('<<(seed_error?"seed-media":read_error?"read-media":span_error?"bad-span":fail_transport?"fail-second-b":"normal")',
        '<<(seed_error?"seed-media":read_error?"read-media":span_error?"bad-span":fail_transport?"fail-second-b":bad_command?"bad-command":late_stop?"late-stop":setup_stop?"setup-stop":"normal")')
replace('''                 <<" retired="<<d.retired_tail<<" live="<<unsigned(d.slot_live)''',
        '''                 <<" retired="<<d.retired_tail<<" live="<<unsigned(d.slot_live)
                 <<" tr_captures="<<tr_captures<<" tr_takes="<<tr_takes<<" tr_cancels="<<tr_cancels
                 <<" tr_bad="<<tr_bad<<" init_paid="<<tr_init_pays<<" boot_upper_pay="<<tr_boot_pays
                 <<" ingest_upper_pay="<<tr_ingest_pays<<" post_upper_pay="<<tr_post_pays
                 <<" completion_upper_pay="<<tr_completion_pays<<" ax_aw="<<true_aw<<" ax_w="<<true_w<<" ax_b="<<true_b
                 <<" held_host_behind_hi="<<held_host_behind_hi''')
with a.out.open("x",encoding="ascii") as f:
    f.write(s)
