#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the exact qualified upper mesh oracle with actual clean directory PUTS."""
import argparse
import hashlib
import json
from pathlib import Path


SOURCE = "f275fe74a4c16099c4c4bc112668c3da4eb48290758387511950e91ba1c8ec64"
OUTPUT = "tb_p2_upper_clean_release_guarded_rs_soc_top.cpp"
RELEASE = r'''
void Bench::release_round(unsigned actual_a_way) {
    need(actual_a_way<4&&low_way_[actual_a_way]&&low_way_[actual_a_way]->valid&&
         low_way_[actual_a_way]->sharers==2&&actual_meta(0)==upper_meta(A,1)&&
         unpack<72>(d_.raw_codeword[0][1])==sram_code(data_a),
         "release fixture lacked already paid, real stock upper A and the existing core1 S bit");
    const auto owned_code=unpack<72>(d_.raw_codeword[0][1]);
    const auto sibling_code=unpack<72>(d_.raw_codeword[0][0]);
    const auto old_meta=actual_meta(0);
    const auto phy_reads=n_.phy_reads, typed_read=n_.typed_read, bank_writes=n_.bank_write;
    const auto owned_row_same=[&] {
        return actual_meta(0)==old_meta&&unpack<72>(d_.raw_codeword[0][1])==owned_code&&
               unpack<72>(d_.raw_codeword[0][0])==sibling_code&&n_.phy_reads==phy_reads&&
               n_.typed_read==typed_read&&n_.bank_write==bank_writes;
    };
    phase_="actual core0 joins currently shared same upper A through real same-node mesh and paired SRAM";
    auto& second=offer(0,A,0x91,Kind::Hit,data_a,false,Upper,GetS,1,{},2);
    take(second);
    need(second.dir_way==actual_a_way&&low_way_[actual_a_way]&&low_way_[actual_a_way]->valid&&
         low_way_[actual_a_way]->state==DirS&&low_way_[actual_a_way]->sharers==3&&
         second.seen(BankAck)&&!second.seen(P2Req)&&owned_row_same(),
         "two genuine physical readers did not establish 0011 on the same original directory way");
    release_shared_way_=actual_a_way;
    release_double_shared_at_=second.time[FinalDir];

    phase_="first original core1 PUTS removes itself only, real WB_ACK held past local retirement";
    auto& first=offer(1,A,0x92,Kind::Release,{},false,Upper,Op::COH_REQ_PUTS,1,{},3);
    until([&]{return first.held.has_value();},"first genuine directory-only WB_ACK never exposed");
    need(first.dir_way==actual_a_way&&first.seen(FinalDir)&&first.seen(OrderRetire)&&
         prior(first,OrderRetire)&&first.ord_slot<2&&!order_slot(d_.ord_active[0][first.ord_slot]).valid&&
         !first.seen(PublicPay)&&core_owned_[1]==&first&&bit(d_.core_busy,1)&&
         low_way_[actual_a_way]->valid&&low_way_[actual_a_way]->state==DirS&&low_way_[actual_a_way]->sharers==1&&
         owned_row_same()&&!d_.storage_cmd_valid&&!d_.fg_req_valid&&!d_.commit_fire&&!d_.snp_cmd_valid,
         "first checked release did not leave only actual core0 with unchanged data row before public payment");
    release_first_commit_at_=first.time[FinalDir];

    phase_="other exact same-line upper PUTS waits through older real public WB_ACK pay";
    auto& last=offer(0,A,0x93,Kind::Release,{},false,Upper,Op::COH_REQ_PUTS,1,{},1);
    const auto held_first=*first.held;
    for(unsigned i=0;i<Hold;++i) {
        need(first.held&&*first.held==held_first&&!first.seen(PublicPay)&&bit(d_.core_busy,1)&&
             core_owned_[1]==&first&&offers_[0]==&last&&words<21>(d_.req_in[0])==last.offer&&
             !bit(d_.req_ready,0)&&!last.seen(Intake)&&!d_.actual_guarded_issue&&!d_.dir_commit_valid&&
             low_way_[actual_a_way]->valid&&low_way_[actual_a_way]->sharers==1&&owned_row_same(),
             "waiting same-line PUTS or immutable older WB_ACK was spent before actual public payment");
        ++n_.release_hold_after_retire;
        tick();
    }
    need(!last.seen(Intake)&&!bit(d_.req_ready,0)&&!first.seen(PublicPay),
         "same-line exact contender reached the actual old public pay edge already eligible");
    take(first,false);
    need(!last.seen(Intake)&&offers_[0]==&last&&last.refused_hold==Hold+1&&
         prior(first,PublicPay)&&owned_row_same(),
         "younger last-reader admission spent the same edge as older public WB_ACK");
    release_first_paid_at_=first.time[PublicPay];
    n_.release_peer_denied=last.refused_hold;
    until([&]{return last.seen(Intake);},"same exact waiting last-reader PUTS never took after old public payment");
    need(first.time[PublicPay]<last.time[Intake],"same-line original releases did not consume distinct public edges");
    release_last_intake_at_=last.time[Intake];
    take(last);
    need(last.dir_way==actual_a_way&&last.seen(FinalDir)&&low_way_[actual_a_way]&&
         !low_way_[actual_a_way]->valid&&low_way_[actual_a_way]->state==DirI&&!low_way_[actual_a_way]->sharers&&
         !low_way_[actual_a_way]->tracked&&low_way_[actual_a_way]->tag==(A>>7)&&owned_row_same(),
         "true last reader did not remove only same-way directory authority while retaining real upper data");
    release_last_commit_at_=last.time[FinalDir];
    release_last_paid_at_=last.time[PublicPay];

    phase_="actual vacant duplicate is admitted to directory but earns clean NACK without update/storage";
    auto& vacant=offer(0,A,0x94,Kind::ReleaseDenied,{},false,Upper,Op::COH_REQ_PUTS,1,{},0);
    take(vacant);
    need(vacant.seen(Lookup)&&vacant.seen(OrderRetire)&&!vacant.seen(FinalDir)&&!vacant.seen(StorageCmd)&&
         !low_way_[actual_a_way]->valid&&owned_row_same(),
         "vacant exact duplicate created authority, backing or an invented release write");

    phase_="real cold-directory reacquire loads still-resident upper SRAM without any external PHY";
    const auto before_bank_reads=n_.bank_read;
    auto& reacq=offer(1,A,0x95,Kind::Hit,data_a,false,Upper,GetS,1,{},0);
    take(reacq);
    need(reacq.seen(Transient)&&reacq.seen(BankAck)&&reacq.seen(StorageRsp)&&reacq.seen(FinalDir)&&
         !reacq.seen(P2Req)&&!reacq.seen(Cas)&&n_.bank_read==before_bank_reads+1&&owned_row_same()&&
         low_way_[reacq.dir_way]&&low_way_[reacq.dir_way]->valid&&low_way_[reacq.dir_way]->sharers==2,
         "cold-directory genuine reacquire did not use a warm upper row before sole shared DATA_S");
    release_reacquire_at_=reacq.time[FinalDir];

    phase_="otherwise exact non-sharer PUTS sees genuine other reader and clean NACK, no commit";
    auto& foreign=offer(0,A,0x96,Kind::ReleaseDenied,{},false,Upper,Op::COH_REQ_PUTS,1,{},2);
    take(foreign);
    need(foreign.dir_way==reacq.dir_way&&foreign.seen(Lookup)&&foreign.seen(OrderRetire)&&
         !foreign.seen(FinalDir)&&!foreign.seen(StorageCmd)&&low_way_[reacq.dir_way]->valid&&
         low_way_[reacq.dir_way]->state==DirS&&low_way_[reacq.dir_way]->sharers==2&&owned_row_same()&&
         n_.bank_read==before_bank_reads+1,
         "genuine other reader changed when an exact non-owner PUTS was denied");
}
'''
EDITS = (
    ("actual optional release ABI header",
     '#include "Vtb_p2_upper_clean_guarded_rs_soc_top.h"',
     '#include "Vtb_p2_upper_clean_release_guarded_rs_soc_top.h"'),
    ("actual optional release ABI model",
     "    Vtb_p2_upper_clean_guarded_rs_soc_top d_;",
     "    Vtb_p2_upper_clean_release_guarded_rs_soc_top d_;"),
    ("bounded upper GETS and real clean release scenarios",
     "enum class Kind { Fill, Hit, MediaError, Reject };",
     "enum class Kind { Fill, Hit, MediaError, Reject, Release, ReleaseDenied };"),
    ("exact stock directory enums for accepted clean release and preflight denial",
     "constexpr unsigned DirI = 0, DirS = 1, DirIS = 5, ReasonStorage = 5;",
     """constexpr unsigned DirI = 0, DirS = 1, DirIS = 5, DirSI = 17, DirDenied = 20;
constexpr unsigned ReasonOwner = 3, ReasonStorage = 5;"""),
    ("separate directory authority from storage hit or miss",
     r'''    bool legal() const { return kind != Kind::Reject; }
    bool err() const { return kind == Kind::MediaError; }''',
     r'''    unsigned prior_sharers = 0, prior_rrpv = 0;
    bool legal() const { return kind != Kind::Reject; }
    bool err() const { return kind == Kind::MediaError; }
    bool storage_read() const { return real_bank() || err(); }
    bool release_ok() const { return kind == Kind::Release; }
    bool release_denied() const { return kind == Kind::ReleaseDenied; }
    bool releasing() const { return release_ok() || release_denied(); }
    bool cold_dir() const { return prior_sharers == 0; }
    unsigned order_state() const {
        return release_ok()?DirSI:release_denied()?DirDenied:cold_dir()?DirIS:DirS;
    }
    unsigned slice_reason() const { return release_denied()?ReasonOwner:err()?ReasonStorage:0; }
    unsigned resulting_sharers() const {
        return release_ok()?prior_sharers&~(1u<<core):prior_sharers|(1u<<core);
    }'''),
    ("count observed directory-only retirements separately",
     "    unsigned closed_hold = 0, held_a_phy = 0, hold_a_after_retire = 0, warm_owner_denied = 0;",
     """    unsigned closed_hold = 0, held_a_phy = 0, hold_a_after_retire = 0, warm_owner_denied = 0;
    unsigned release_drop = 0, release_last = 0, release_ack = 0, release_nack = 0;
    unsigned release_hold_after_retire = 0, release_peer_denied = 0, mesh_same_node = 0;"""),
    ("record exact actual shared/release/order/host timeline",
     "    unsigned mount_write_ = 0, peer_paid_a_owed_ = 0, boundary_checks_ = 0;",
     """    unsigned mount_write_ = 0, peer_paid_a_owed_ = 0, boundary_checks_ = 0;
    unsigned release_shared_way_ = None, release_double_shared_at_ = 0;
    unsigned release_first_commit_at_ = 0, release_first_paid_at_ = 0;
    unsigned release_last_intake_at_ = 0, release_last_commit_at_ = 0, release_last_paid_at_ = 0;
    unsigned release_reacquire_at_ = 0;"""),
    ("tell oracle the actual expected share mask, never drive an ownership bit",
     r'''                 unsigned partition = None, const Beat& operand = {});
    void choose_format''',
     r'''                 unsigned partition = None, const Beat& operand = {}, unsigned prior_sharers = None);
    void release_round(unsigned actual_a_way);
    void choose_format'''),
    ("real active stock order state depends on directory operation",
     "                 item.state==(t->kind==Kind::Hit?DirS:DirIS),",
     "                 item.state==t->order_state(),"),
    ("real local mesh injection permitted without relaxing full physical provenance",
     r'''            need(t&&t->legal()&&t->h!=c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "local reject or incorrect physical requester/home reached real guard-to-NIU");
            later(*t,Guard,Intake,"guard issued before real original request intake");
            mark(*t,MeshIn);
            ++n_.guard; ++n_.mesh_in;''',
     r'''            need(t&&t->legal()&&t->core==c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "local reject or incorrect physical requester/home reached real guard-to-NIU");
            later(*t,Guard,Intake,"guard issued before real original request intake");
            mark(*t,MeshIn);
            ++n_.guard; ++n_.mesh_in; n_.mesh_same_node+=(t->h==c);'''),
    ("real ejection returns to exactly retained physical requester class",
     r'''            need(t&&t->legal()&&t->h!=c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "actual core ejection changed its registered requester/home or consumed an unowned record");''',
     r'''            need(t&&t->legal()&&t->core==c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "actual core ejection changed its registered requester/home or consumed an unowned record");'''),
    ("typed actual slice response checks commit for success, no storage result for PUTS",
     r'''            need(d_.rsp_reason[s]==(t.err()?ReasonStorage:0)&&bit(d_.rsp_storage_valid,s)&&
                 d_.rsp_storage_status[s]==t.storage_status(),
                 "actual home slice lost distinct typed READ_FILLED/HIT/error status before NIU");
            later(t,SliceRsp,FinalDir,"slice response preceded accepted shared or invalidated directory update");''',
     r'''            need(d_.rsp_reason[s]==t.slice_reason()&&bit(d_.rsp_storage_valid,s)==t.storage_read()&&
                 d_.rsp_storage_status[s]==(t.storage_read()?t.storage_status():0u)&&
                 (!t.releasing()||(!t.seen(StorageCmd)&&!t.seen(EndpointCmd)&&!t.seen(P2Req)&&
                  !t.seen(BankReq)&&!t.seen(Cas)&&(!t.release_denied()||!t.seen(FinalDir)))),
                 "home response conflated directory-only release/denial with typed storage or skipped real provenance");
            later(t,SliceRsp,t.release_denied()?Lookup:FinalDir,
                  "slice response preceded required real directory commit or denied lookup");'''),
    ("capture real prior share mask even on resident reacquire with cold directory",
     r'''            const bool hit=t.kind==Kind::Hit;
            const auto pre=dir_entry(d_.sf_eval_dir_entry[s]);
            t.dir_way=hit?d_.sf_eval_dir_way[s]:d_.sf_eval_alloc_way[s];
            need(t.dir_way<4&&bit(d_.sf_eval_dir_hit,s)==hit&&bit(d_.sf_eval_need_alloc,s)==!hit&&
                 !bit(d_.sf_eval_need_back_inv,s)&&pre.valid==hit&&pre.state==(hit?DirS:DirI)&&
                 !pre.owner&&!pre.dirty&&!pre.poison&&pre.sharers==(hit?(1u<<t.core):0u)&&
                 (!hit||pre.tag==(t.addr>>7)),
                 "original real directory did not select expected vacant or shared hit way");
            later(t,Lookup,OrderIssue,"snoop-filter evaluation was not from actual queued issue");''',
     r'''            const bool hit=!t.cold_dir();
            const auto pre=dir_entry(d_.sf_eval_dir_entry[s]);
            t.dir_way=hit?d_.sf_eval_dir_way[s]:d_.sf_eval_alloc_way[s];
            t.prior_rrpv=pre.rrpv;
            need(t.dir_way<4&&bit(d_.sf_eval_dir_hit,s)==hit&&
                 bit(d_.sf_eval_need_alloc,s)==(!hit&&t.storage_read())&&
                 !bit(d_.sf_eval_need_back_inv,s)&&pre.valid==hit&&pre.state==(hit?DirS:DirI)&&
                 !pre.owner&&!pre.dirty&&!pre.poison&&pre.sharers==t.prior_sharers&&
                 (!hit||(pre.tag==(t.addr>>7)&&pre.tracked))&&
                 (!t.releasing()||bit(pre.sharers,t.core)==t.release_ok()),
                 "actual real directory changed the expected vacant/shared hit, caller bit or authority");
            later(t,Lookup,OrderIssue,"snoop-filter evaluation was not from actual queued issue");'''),
    ("precise order enum at genuine alloc",
     "                 d_.ord_alloc_state[s]==(t.kind==Kind::Hit?DirS:DirIS),",
     "                 d_.ord_alloc_state[s]==t.order_state(),"),
    ("strict real same-way commit for actual reader-only release",
     r'''        if(!t.seen(StorageRsp)) {
            need(t.external_read()&&ent.valid&&ent.state==DirIS&&ent.tag==(t.addr>>7)&&!ent.owner&&''',
     r'''        if(t.releasing()) {
            const auto remaining=t.resulting_sharers();
            need(t.release_ok()&&t.seen(OrderAlloc)&&t.prior_sharers&&bit(t.prior_sharers,t.core)&&
                 !t.seen(StorageCmd)&&!t.seen(EndpointCmd)&&!t.seen(BankReq)&&!t.seen(P2Req)&&
                 !t.seen(Transient)&&ent.tag==(t.addr>>7)&&ent.rrpv==t.prior_rrpv&&
                 !ent.owner&&!ent.dirty&&!ent.poison&&ent.sharers==remaining&&
                 ent.valid==bool(remaining)&&ent.tracked==bool(remaining)&&ent.state==(remaining?DirS:DirI),
                 "actual same-way release changed more than current reader's share/directory validity");
            later(t,FinalDir,Lookup,"genuine release commit preceded the matching directory lookup");
            if(remaining)++n_.release_drop;
            else ++n_.release_last;
        } else if(!t.seen(StorageRsp)) {
            need(t.storage_read()&&t.cold_dir()&&ent.valid&&ent.state==DirIS&&ent.tag==(t.addr>>7)&&!ent.owner&&'''),
    ("cold directory on warm data still has its own real transient",
     "            need(!t.external_read()||prior(t,Transient),\"no true tentative directory authority to finish\");",
     "            need(!t.cold_dir()||prior(t,Transient),\"no true tentative directory authority to finish\");"),
    ("stable shared GETS adds current core to actual pre-existing share mask",
     "ent.tag==(t.addr>>7)&&!ent.owner&&ent.sharers==(1u<<t.core)&&",
     "ent.tag==(t.addr>>7)&&!ent.owner&&ent.sharers==t.resulting_sharers()&&"),
    ("only GETS reaches actual projected storage",
     "            need(prior(t,Lookup)&&(!t.external_read()||prior(t,Transient))&&!t.seen(StorageCmd)&&",
     "            need(t.storage_read()&&prior(t,Lookup)&&(!t.cold_dir()||prior(t,Transient))&&!t.seen(StorageCmd)&&"),
    ("no synthetic typed storage response for semantic PUTS results",
     "            need(prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&",
     "            need(t.storage_read()&&prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&"),
    ("exact public WB_ACK/I or genuine clean semantic NACK",
     "        const auto expected_op=!t->legal()?Rsp::COH_RSP_ERR:t->err()?Rsp::COH_RSP_NACK:Rsp::COH_RSP_DATA_S;",
     """        const auto expected_op=!t->legal()?Rsp::COH_RSP_ERR:
            (t->err()||t->release_denied())?Rsp::COH_RSP_NACK:
             t->release_ok()?Rsp::COH_RSP_WB_ACK:Rsp::COH_RSP_DATA_S;"""),
    ("count only truly paid clean release result kinds",
     "            mark(*t,PublicPay);t->held.reset();++n_.core_out;",
     """            mark(*t,PublicPay);t->held.reset();++n_.core_out;
            n_.release_ack+=t->release_ok(); n_.release_nack+=t->release_denied();"""),
    ("assign explicit expected directory mask while preserving frozen older callers",
     r'''                    bool hold, unsigned mask, Op op, unsigned partition, const Beat& operand) {
    need(c<Ports&&!offers_[c]&&id<256,"test tried to replace actual pending public request");''',
     r'''                    bool hold, unsigned mask, Op op, unsigned partition, const Beat& operand,
                    unsigned prior_sharers) {
    need(c<Ports&&!offers_[c]&&id<256&&
         ((kind!=Kind::Release&&kind!=Kind::ReleaseDenied)||(op==Op::COH_REQ_PUTS&&prior_sharers<4)),
         "test tried to replace actual pending public request or fabricate release shape");'''),
    ("data and directory histories are independent",
     "    t.sector_mask=mask;t.addr=addr;t.op=op;t.kind=kind;t.input=operand;t.backing=backing_data;t.release=!hold;",
     """    t.sector_mask=mask;t.addr=addr;t.op=op;t.kind=kind;t.input=operand;t.backing=backing_data;t.release=!hold;
    t.prior_sharers=prior_sharers==None?(kind==Kind::Hit?(1u<<c):0u):prior_sharers;"""),
    ("retain a truly malformed local-only PUTS rather than reject valid new release",
     "    auto& puts=offer(1,A,0x82,Kind::Reject,{},false,Upper,Op::COH_REQ_PUTS);",
     "    auto& puts=offer(1,A,0x82,Kind::Reject,{},false,Upper,Op::COH_REQ_PUTS,1,pattern(0x39));"),
    ("actual release lifetime after inherited true upper data and no previous data write",
     r'''    take(alias,false);++boundary_checks_;
}
void Bench::media_error() {''',
     r'''    take(alias,false);++boundary_checks_;
    release_round(a.dir_way);
}
'''+RELEASE+"void Bench::media_error() {"),
    ("reconcile native GETS versus no-storage admitted semantic release",
     r'''    const unsigned expected_legal=good?4:cold?0:1, expected_local=good?9:cold?1:0;
    const unsigned expected_rd=good?2:cold?0:1;''',
     r'''    const unsigned expected_legal=good?10:cold?0:1, expected_local=good?9:cold?1:0;
    const unsigned expected_rd=good?2:cold?0:1, expected_storage=good?6:cold?0:1;'''),
    ("bound distinct real bank reads, directory operations and orderly releases",
     r'''         n_.storage==expected_legal&&n_.phy_reads==expected_rd&&n_.phy_pay==expected_rd&&
         n_.p2==expected_rd&&n_.backing==expected_rd&&n_.foreground==expected_rd&&n_.typed_read==expected_rd&&
         n_.bank_ack==n_.bank_read+n_.bank_write&&n_.bank_write==(good?2u:0u)&&n_.bank_read==(good?2u:0u)&&
         n_.sf_hit==(good?2u:0u)&&n_.transient==expected_rd&&n_.publish==(good?4u:0u)&&''',
     r'''         n_.storage==expected_storage&&n_.phy_reads==expected_rd&&n_.phy_pay==expected_rd&&
         n_.p2==expected_rd&&n_.backing==expected_rd&&n_.foreground==expected_rd&&n_.typed_read==expected_rd&&
         n_.bank_ack==n_.bank_read+n_.bank_write&&n_.bank_write==(good?2u:0u)&&n_.bank_read==(good?4u:0u)&&
         n_.sf_hit==(good?6u:0u)&&n_.transient==(good?3u:expected_rd)&&n_.publish==(good?6u:0u)&&
         n_.release_drop==unsigned(good)&&n_.release_last==unsigned(good)&&n_.release_ack==(good?2u:0u)&&
         n_.release_nack==(good?2u:0u)&&n_.mesh_same_node==(good?4u:0u)&&
         n_.release_peer_denied==(good?Hold+1:0u)&&n_.release_hold_after_retire==(good?Hold:0u)&&
         (!good||(release_shared_way_<4&&release_double_shared_at_<release_first_commit_at_&&
                  release_first_commit_at_<release_first_paid_at_&&release_first_paid_at_<release_last_intake_at_&&
                  release_last_intake_at_<release_last_commit_at_&&release_last_commit_at_<release_last_paid_at_&&
                  release_last_paid_at_<release_reacquire_at_))&&'''),
    ("distinct default receipt, physically unchanged old media/cold receipt labels",
     r'''    std::cout<<"PASS p2_upper_clean_guarded_rs_soc_"
             <<(good?"mounted":cold?"wrong_first":"upper_media_error")''',
     r'''    std::cout<<"PASS "<<(good?"p2_upper_clean_release_guarded_rs_soc_mounted":
             cold?"p2_upper_clean_guarded_rs_soc_wrong_first":"p2_upper_clean_guarded_rs_soc_upper_media_error")'''),
    ("actual release/drop and held ownership chronology on only the new default",
     r'''             <<" high_exclusive_end="<<(good?H+64:0)<<'\n';
    d_.final();''',
     r'''             <<" high_exclusive_end="<<(good?H+64:0);
    if(good)
        std::cout<<" local_mesh="<<n_.mesh_same_node<<" release_drop="<<n_.release_drop
                 <<" release_last="<<n_.release_last<<" release_acks="<<n_.release_ack<<" semantic_nack="<<n_.release_nack
                 <<" release_hold_after_retire="<<n_.release_hold_after_retire<<" release_peer_denied="<<n_.release_peer_denied
                 <<" actual_dir_way="<<release_shared_way_<<" double_shared_at="<<release_double_shared_at_
                 <<" first_release_commit_at="<<release_first_commit_at_<<" first_release_pay_at="<<release_first_paid_at_
                 <<" last_release_intake_at="<<release_last_intake_at_<<" last_release_commit_at="<<release_last_commit_at_
                 <<" last_release_pay_at="<<release_last_paid_at_<<" reacquire_commit_at="<<release_reacquire_at_;
    std::cout<<'\n';
    d_.final();'''),
    ("distinct failure provenance",
     '        std::cerr<<"FAIL p2_upper_clean_guarded_rs_soc "<<e.what()<<',
     '        std::cerr<<"FAIL p2_upper_clean_release_guarded_rs_soc "<<e.what()<<'),
)


def project(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("not the exact qualified P129 mesh driver")
    body=raw.decode("utf-8")
    for name,old,new in EDITS:
        if old==new or body.count(old)!=1:
            raise ValueError("nonunique or ineffective P130 anchor: "+name)
        body=body.replace(old,new,1)
    inverse=body
    for name,old,new in reversed(EDITS):
        if inverse.count(new)!=1:
            raise ValueError("nonunique P130 inverse: "+name)
        inverse=inverse.replace(new,old,1)
    if inverse.encode("utf-8")!=raw:
        raise ValueError("P130 inverse did not restore exact P129 bytes")
    return body.encode("utf-8")


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("out",type=Path,nargs="?")
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    if args.check==(args.out is not None):
        parser.error("provide a new output directory or --check")
    body=project(args.source.read_bytes())
    if args.out is not None:
        args.out.mkdir()
        with (args.out/OUTPUT).open("xb") as f:
            f.write(body)
    print(json.dumps({"input_sha256":SOURCE,"filename":OUTPUT,"bytes":len(body),"edits":len(EDITS),
                      "inverse_verified":True,"sha256":hashlib.sha256(body).hexdigest()},sort_keys=True))


if __name__=="__main__":
    main()
