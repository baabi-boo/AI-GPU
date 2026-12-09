#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project only the mounted P141 empty-way DV scenario from the exact P133 C++."""
import hashlib
import json
import os
from pathlib import Path
import sys

SOURCE = "tb_p2_clean_paired_permission_guarded_rs_soc_top.cpp"
SOURCE_SHA = "dff85df6ab6bc5dcc3e4403866cf30a56a56f6a4e4ff8915cfbde0e622679aae"
SOURCE_GIT = "005d41748e94c1b48e90a607616dd8bd6073b9d4"
OUTPUT = "tb_p2_clean_paired_sram_empty_way_top.cpp"


def fingerprint(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest())


def project(source):
    if fingerprint(source) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("not the exact P133 mounted C++ source")
    value = source.decode("utf-8")
    inverse = []

    def edit(old, new, count=1):
        nonlocal value
        if not old or not new or value.count(old) != count:
            raise ValueError("nonunique exact fixture selector: " + repr(old[:90]))
        value = value.replace(old, new)
        inverse.append((new, old, count))

    edit("// The same physical line holds two clean permissions through real P2 mesh,\n"
         "// stock order, paired data SRAM, P132 ECC directory and modeled RS backing.",
         "// Two distinct same-set clean lines coexist through the real P2 mesh, stock\n"
         "// order, P132 ECC directory and actual paired data SRAM; only cold fills\n"
         "// use the modeled RS backing. The same test must fail on frozen fixed way.")
    edit("Vtb_p2_clean_paired_permission_guarded_rs_soc_top",
         "Vtb_p2_clean_paired_sram_empty_way_top", 2)
    edit("Hold = 8, PrefWay = 2;", "Hold = 8, PrefWay = 2, EmptyWay = 0;")
    edit("constexpr Wide A = 0x2000, U = 0x2040, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);",
         "constexpr Wide A = 0x2000, U = 0x2040, B = 0x2200, LowLimit = 0x2280;")
    edit("constexpr unsigned encoded_way(Wide addr) { return 2 * PrefWay + sector_index(addr); }",
         "constexpr unsigned data_way(Wide addr) { return addr == B ? EmptyWay : PrefWay; }\n"
         "constexpr unsigned encoded_way(Wide addr) { return 2 * data_way(addr) + sector_index(addr); }")
    edit("""constexpr Wide Low=permission(A,1,2,0), Both=permission(A,1,2,1), Upper=permission(A,1,0,1);
constexpr Wide High=permission(H,6,0,1);
static_assert(Low==0x8052&&Both==0x8076&&Upper==0x8064);
static_assert(home(A)==0&&home(U)==0&&home(H)==1&&(A>>7)==(U>>7)&&H+64==FourGiB);
static_assert(stripe(A)==0&&stripe(U)==1&&stripe(H)==3&&dir_set(A)==0&&dir_set(U)==0&&dir_set(H)==7);
static_assert(bank(A)==0&&bank(U)==0&&bank_row(A)==4&&bank_row(U)==5&&bank(H)==1&&bank_row(H)==13);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1);""",
         """constexpr Wide Low=permission(A,1,2,0), Both=permission(A,1,2,1), Other=permission(B,1,1,0);
static_assert(Low==0x8052&&Both==0x8076&&Other==0x8851);
static_assert(home(A)==0&&home(U)==0&&home(B)==0&&home(0x2100)==1&&
              (A>>7)==(U>>7)&&(A>>7)!=(B>>7)&&B+128==LowLimit);
static_assert(stripe(A)==0&&stripe(U)==1&&stripe(B)==0&&
              dir_set(A)==0&&dir_set(U)==0&&dir_set(B)==4);
static_assert((A>>9)==0x10&&(B>>9)==0x11&&set(A)==0&&set(U)==0&&set(B)==0&&
              bank(A)==0&&bank(U)==0&&bank(B)==0&&bank_row(A)==4&&bank_row(U)==5&&bank_row(B)==0);
static_assert(physical(0,0,0,32)==A&&physical(1,0,0,32)==U&&physical(0,0,0,34)==B);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_b=pattern(0xb7);""")
    edit("unsigned public_hold=0, refused_hold=0, dir_way=None, ord_slot=None;",
         "unsigned public_hold=0, refused_hold=0, dir_way=None, ord_slot=None;\n"
         "    unsigned bank_observed_row=None, bank_observed_way=None;\n"
         "    unsigned phy_observed_lane=None, phy_observed_col=None;")
    edit("unsigned p2=0, backing=0, foreground=0, typed_read=0, phy_reads=0, phy_pay=0, phy_errors=0, read_lane_mask=0;",
         "unsigned p2=0, backing=0, foreground=0, typed_read=0, phy_reads=0, phy_pay=0, phy_errors=0, read_lane_mask=0;\n"
         "    unsigned backing_writes=0, phy_writes=0;")
    edit("unsigned closed_hold=0, held_a_phy=0, after_eject_hold=0, peer_before_lower_phy=0;",
         "unsigned closed_hold=0, held_a_phy=0, after_eject_hold=0, held_b_phy=0;")
    edit("backing_code_{encode(data_a),encode(data_u),encode(data_h)}",
         "backing_code_{encode(data_a),encode(data_u),encode(data_b)}")
    edit("""             data_a!=data_u&&data_a!=data_h&&data_u!=data_h&&
             directory_code(Low)==DirectoryCode{0x8052,0x74}&&
             directory_code(Both)==DirectoryCode{0x8076,0xe4}&&directory_code(Upper)==DirectoryCode{0x8064,0xac},
             "independent RS/Hsiao reference or distinctive lower/upper/peer vectors changed");""",
         """             data_a!=data_u&&data_a!=data_b&&data_u!=data_b&&
             directory_code(Low)==DirectoryCode{0x8052,0x74}&&
             directory_code(Both)==DirectoryCode{0x8076,0xe4},
             "independent RS/Hsiao reference or distinct three-sector vectors changed");""")
    edit("""            for(unsigned sec=0;sec<2;++sec)rows_[s][sec]=unpack<72>(d_.raw_codeword[s][sec]);
        }
        d_.reset=0;d_.eval();""",
         """            for(unsigned sec=0;sec<2;++sec)rows_[s][sec]=unpack<72>(d_.raw_codeword[s][sec]);
        }
        empty_meta_=actual_empty_meta();
        empty_code_=unpack<72>(d_.h0_empty_way_codeword);
        need(empty_meta_==Meta{}, "reset left the alternate actual data way live or noncanonical");
        d_.reset=0;d_.eval();""")
    edit("std::array<Meta,Ports> meta_shadow_{};",
         "std::array<Meta,Ports> meta_shadow_{};\n    Meta empty_meta_{};\n    Code empty_code_{};")
    edit("unsigned mount_write_=0,low_way_=None,high_way_=None;", "unsigned mount_write_=0;")
    edit("""        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==H),
             "unexpected real media demand outside exact modeled lower/upper/peer fixture");""",
         """        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==B),
             "unexpected real media demand outside the three exact modeled cold sectors");""")
    edit("""    Meta actual_meta(unsigned s) const {
        return {d_.meta_tag[s],d_.meta_partition[s],d_.meta_valid[s],d_.meta_dirty[s],d_.meta_parity[s]};
    }""",
         """    Meta actual_meta(unsigned s) const {
        return {d_.meta_tag[s],d_.meta_partition[s],d_.meta_valid[s],d_.meta_dirty[s],d_.meta_parity[s]};
    }
    Meta actual_empty_meta() const {
        return {d_.h0_empty_way_meta_tag,d_.h0_empty_way_meta_partition,d_.h0_empty_way_meta_valid,
                d_.h0_empty_way_meta_dirty,d_.h0_empty_way_meta_parity};
    }""")
    edit("""    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
    for(unsigned s=0;s<Ports;++s) {""",
         """    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
    need(actual_empty_meta()==empty_meta_&&unpack<72>(d_.h0_empty_way_codeword)==empty_code_,
         "actual alternate paired data metadata/codeword changed without the earned SRAM write");
    for(unsigned s=0;s<Ports;++s) {""")
    edit("t.sector_mask==(1u<<sector_index(t.addr))&&d_.storage_rsp_way[s]==PrefWay&&",
         "t.sector_mask==(1u<<sector_index(t.addr))&&d_.storage_rsp_way[s]==data_way(t.addr)&&")
    edit("""                 d_.bank_rsp_way[s][b]==encoded_way(t->addr)&&
                 (t->kind==Kind::Fill||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==sram_code(t->backing)),""",
         """                 d_.bank_rsp_way[s][b]==t->bank_observed_way&&
                 t->bank_observed_way==encoded_way(t->addr)&&t->bank_observed_row==bank_row(t->addr)&&
                 (t->kind==Kind::Fill||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==sram_code(t->backing)),""")
    edit("""             !d_.bank_req_is_scrub[s]&&bit(d_.commit_fire,s)==write&&
             d_.bank_req_set[s][b]==set(current.addr)&&d_.bank_req_way[s][b]==encoded_way(current.addr)&&
             current.sector_mask==(1u<<sector_index(current.addr))&&
             d_.bank_req_row[s][b]==bank_row(current.addr),
             "cache accessed an unowned, duplicated or incorrect half of the widened physical bank row");
        if(write) {
            const auto code=sram_code(current.backing);
            need(prior(current,TypedPay)&&!current.err()&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code,
                 "SRAM install was before actual matched media result or used the wrong complete codeword");
            const auto old=actual_meta(s);
            need(!(old.valid&current.sector_mask)&&(!old.valid||(old.tag==current.addr>>9&&old.part==current.partition)),
                 "clean paired install replaced a live or foreign data sector instead of extending the actual line");
            rows_[s][sector_index(current.addr)]=code;
            meta_shadow_[s]=expected_meta(current.addr,current.partition,old.valid|current.sector_mask);
            ++n_.bank_write;
        } else {
            const auto old=actual_meta(s);
            need(!current.seen(P2Req)&&(old.valid&current.sector_mask)&&
                 old==expected_meta(current.addr,current.partition,old.valid),
                 "warm paired data read did not address an actual retained selected bit of the original line");
            ++n_.bank_read;
        }
        mark(current,BankReq);""",
         """             !d_.bank_req_is_scrub[s]&&bit(d_.commit_fire,s)==write&&
             d_.bank_req_set[s][b]==set(current.addr)&&current.sector_mask==(1u<<sector_index(current.addr)),
             "cache accessed an unowned or incorrect physical bank/set or substituted a scrub");
        const unsigned actual_way=d_.bank_req_way[s][b], actual_row=d_.bank_req_row[s][b];
        const bool alternate=current.addr==B;
        if(alternate&&write) {
            need(s==0&&b==0&&prior(current,TypedPay)&&prior(current,PhyPay)&&
                 current.phy_observed_lane==0&&current.phy_observed_col==34&&
                 actual_meta(0)==expected_meta(A,1,3)&&actual_empty_meta()==Meta{}&&
                 unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
                 unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u)&&
                 d_.bank_req_word_en[s][b]==255&&unpack<72>(d_.bank_req_wdata_cw[s][b])==sram_code(data_b),
                 "B install lacked exact paid cold READ, live paired A or genuinely empty alternate metadata");
            need(actual_way==0&&actual_row==0,
                 "same-set B install did not select empty bank0 row0 instead of live A bank0 row4");
        }
        need(actual_way==encoded_way(current.addr)&&actual_row==bank_row(current.addr),
             "cache selected the wrong actual physical way, row or half");
        const auto old=alternate?actual_empty_meta():actual_meta(s);
        if(write) {
            const auto code=sram_code(current.backing);
            need(prior(current,TypedPay)&&!current.err()&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code,
                 "SRAM install was before actual matched media result or used the wrong complete codeword");
            need(!(old.valid&current.sector_mask)&&(!old.valid||(old.tag==current.addr>>9&&old.part==current.partition)),
                 "clean paired install replaced a live or foreign data sector instead of adding an actual sector");
            const auto committed=expected_meta(current.addr,current.partition,old.valid|current.sector_mask);
            if(alternate) { empty_code_=code; empty_meta_=committed; }
            else { rows_[s][sector_index(current.addr)]=code; meta_shadow_[s]=committed; }
            ++n_.bank_write;
        } else {
            need(!current.seen(P2Req)&&(old.valid&current.sector_mask)&&
                 old==expected_meta(current.addr,current.partition,old.valid),
                 "warm paired data read did not address an actual retained selected bit of the original line");
            ++n_.bank_read;
        }
        current.bank_observed_way=actual_way;
        current.bank_observed_row=actual_row;
        mark(current,BankReq);""")
    edit("""        const auto code=unpack<72>(d_.phy_cmd_wcode[l]);
        need(op<=Ref&&b<8&&op!=Write&&code==Code{},"clean-only modeled PHY observed a WRITE or unknown/data opcode");""",
         """        const auto code=unpack<72>(d_.phy_cmd_wcode[l]);
        if(op==Write)++n_.phy_writes;
        need(op<=Ref&&b<8&&op!=Write&&code==Code{},"clean-only modeled PHY observed a WRITE or unknown/data opcode");""")
    edit("""        later(t,Cas,FgReq,"data CAS preceded actual guarded foreground READ");
        f=Flight{&t,token,n_.cycles+4,backing(t)};""",
         """        later(t,Cas,FgReq,"data CAS preceded actual guarded foreground READ");
        t.phy_observed_lane=l;
        t.phy_observed_col=col;
        f=Flight{&t,token,n_.cycles+4,backing(t)};""")
    edit("""        const bool ret=field<18>(rr,570,1), fg=bit(d_.fg_req_valid,s), fr=bit(d_.fg_rsp_valid,s);
        if(!(p2||req||rsp||ret||fg||fr))continue;""",
         """        const bool ret=field<18>(rr,570,1), fg=bit(d_.fg_req_valid,s), fr=bit(d_.fg_rsp_valid,s);
        if(req&&bit(d_.backing_req_ready,s)&&field<20>(bq,636,1))++n_.backing_writes;
        if(!(p2||req||rsp||ret||fg||fr))continue;""")
    edit("""p2_ref::Sector512 sector(const Beat& data) {
    p2_ref::Sector512 result{};
    for (unsigned i = 0; i < data.size(); ++i) result[i/8] |= Wide(data[i]) << (8*(i%8));
    return result;
}
Beat bytes(const p2_ref::Sector512& data) {""",
         "Beat bytes(const p2_ref::Sector512& data) {")
    edit("id<256&&(addr==A||addr==U||addr==H),", "id<256&&(addr==A||addr==U||addr==B),")

    start = "\nvoid Bench::run() {\n"
    stop = "\n} // namespace\n\nint main("
    if value.count(start) != 1 or value.count(stop) != 1:
        raise ValueError("exact P133 test driver boundary is missing")
    left = value.index(start)
    right = value.index(stop, left)
    edit(value[left:right], SCENARIO)
    edit('"FAIL p2_clean_paired_permission_guarded_rs_soc "',
         '"FAIL p2_clean_paired_sram_empty_way "')

    restored = value
    for old, new, count in reversed(inverse):
        if restored.count(old) != count:
            raise ValueError("nonunique inverse: " + repr(old[:90]))
        restored = restored.replace(old, new)
    if restored.encode("utf-8") != source:
        raise ValueError("P133 mounted source failed exact inverse")
    return value.encode("utf-8"), len(inverse)


SCENARIO = r'''
void Bench::run() {
    phase_="real directory initialization and unopened-media fence";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,0,Low,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    until([&]{return d_.directory_init_done==3;},"both physical directories did not complete their real init writes");
    check_closed_offer(a);
    choose_format(Rs);

    phase_="same-line upper waits behind true lower PHY debt and retains its original input";
    until([&]{return owed(a);},"A lower READ never reached an actual modeled CAS");
    const unsigned a_token=flights_[stripe(A)]->token;
    auto& u=offer(0,U,CrossId,Kind::Fill,data_u,Low,Both);
    const auto u_waits=[&] {
        return offers_[0]==&u&&!u.seen(Intake)&&words<21>(d_.req_in[0])==u.offer&&
               !bit(d_.req_ready,0)&&!bit(d_.core_busy,0)&&core_owned_[1]==&a&&!a.seen(PublicPay);
    };
    for(unsigned i=0;i<Hold;++i) {
        need(u_waits()&&owed(a)&&flights_[stripe(A)]->token==a_token&&!bit(d_.phy_cpl_valid,stripe(A))&&
             bit(d_.owner_busy&d_.owner_backing_owed,0)&&!a.seen(StorageRsp)&&!a.seen(DirCmd),
             "upper sibling advanced while true lower modeled debt and original source were still owned");
        ++n_.held_a_phy;tick();
    }

    phase_="real lower row4 grant still fences same-line upper through exact public payment";
    a.release=true;
    until([&]{return a.held.has_value();},"A lower did not pay its physical and guarded stages");
    need(u_waits()&&a.bank_observed_row==4&&prior(a,PhyPay)&&prior(a,OrderRetire)&&prior(a,Eject)&&
         a.ord_slot<2&&!order_slot(d_.ord_active[0][a.ord_slot]).valid&&a.dir_way<4&&
         actual_meta(0)==expected_meta(A,1,1)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
         actual_dir_code(d_.dir_ram_rows[0][a.dir_way][dir_set(A)])==directory_code(Low),
         "real lower result missed stock row4, verified permission, or prior same-line transport/order handoff");
    for(unsigned i=0;i<Hold;++i) {
        need(u_waits()&&a.held&&!order_slot(d_.ord_active[0][a.ord_slot]).valid,
             "same-line upper escaped while original lower public result was still held");
        ++n_.after_eject_hold;tick();
    }
    take(a,false);
    need(!u.seen(Intake)&&offers_[0]==&u&&u.refused_hold>Hold,
         "same-line contender accepted on the older actual public payment edge");
    until([&]{return u.seen(Intake);},"exact original upper did not accept on a later healthy edge");
    take(u);
    const auto a_low_code=sram_code(data_a),a_upper_code=sram_code(data_u),b_code=sram_code(data_b);
    const auto a_pair_stays=[&] {
        return a.dir_way<4&&actual_meta(0)==expected_meta(A,1,3)&&
               unpack<72>(d_.raw_codeword[0][0])==a_low_code&&
               unpack<72>(d_.raw_codeword[0][1])==a_upper_code&&
               actual_dir_code(d_.dir_ram_rows[0][a.dir_way][dir_set(A)])==directory_code(Both);
    };
    need(a.time[PublicPay]<u.time[Intake]&&u.dir_way==a.dir_way&&u.bank_observed_row==5&&
         u.phy_observed_lane==1&&prior(u,PhyPay)&&prior(u,VerifyResult)&&a_pair_stays()&&
         actual_empty_meta()==Meta{},
         "actual upper installed outside A logical way or failed to retain both real A sectors");

    phase_="different-line B misses in the same real SRAM set with the preferred paired way still occupied";
    auto& b=offer(0,B,0xb0,Kind::Fill,data_b,0,Other,true);
    until([&]{return owed(b);},"B never issued its exact same-home modeled READ");
    const unsigned b_token=flights_[stripe(B)]->token;
    for(unsigned i=0;i<Hold;++i) {
        need(owed(b)&&flights_[stripe(B)]->token==b_token&&!bit(d_.phy_cpl_valid,stripe(B))&&
             b.phy_observed_lane==0&&b.phy_observed_col==34&&!b.seen(TypedPay)&&!b.seen(BankReq)&&
             !b.seen(DirCmd)&&a_pair_stays()&&actual_empty_meta()==Meta{}&&
             core_owned_[b.core]==&b&&bit(d_.owner_busy&d_.owner_backing_owed,0),
             "B install or directory permission escaped actual modeled READ, or old A changed while B waited");
        ++n_.held_b_phy;tick();
    }
    b.release=true;
    const auto b_stays=[&] {
        return b.dir_way<4&&actual_empty_meta()==expected_meta(B,1,1)&&
               unpack<72>(d_.h0_empty_way_codeword)==b_code&&
               actual_dir_code(d_.dir_ram_rows[0][b.dir_way][dir_set(B)])==directory_code(Other);
    };
    take(b);
    need(b.seen(TypedPay)&&b.prior(TypedPay,b.time[BankReq])&&b.prior(BankAck,b.time[StorageRsp])&&
         b.prior(StorageRsp,b.time[DirCmd])&&b.prior(VerifyResult,b.time[DirectoryPay])&&
         b.bank_observed_row==0&&a_pair_stays()&&b_stays(),
         "B did not pay through distinct real row0 and its own verified directory set while retaining A");
    const unsigned cold_reads=n_.phy_reads,cold_returns=n_.phy_pay;
    need(cold_reads==3&&cold_returns==3,"cold fills must pay A lower, A upper and B lower exactly once");

    phase_="all three warm reads require real SRAM and ALREADY without a new modeled READ";
    auto& wa=offer(1,A,0xb1,Kind::Hit,data_a,Both,Both);take(wa);
    auto& wu=offer(0,U,0xb2,Kind::Hit,data_u,Both,Both);take(wu);
    auto& wb=offer(0,B,0xb3,Kind::Hit,data_b,Other,Other);take(wb);
    const auto saw_warm=[&](const Trial& t,const Trial& seed,unsigned row) {
        return t.bank_observed_row==row&&t.seen(BankAck)&&t.seen(StorageRsp)&&t.seen(DirectoryPay)&&
               t.dir_way==seed.dir_way&&!t.seen(P2Req)&&!t.seen(Cas)&&!t.seen(DirectoryWrite)&&!t.seen(VerifyRead);
    };
    step(Hold);
    need(saw_warm(wa,a,4)&&saw_warm(wu,u,5)&&saw_warm(wb,b,0)&&a_pair_stays()&&b_stays()&&
         n_.phy_reads==cold_reads&&n_.phy_pay==cold_returns&&
         !offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "real warm A lower/upper or B did not read its retained SRAM row without modeled refill");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{6,0}&&
         n_.declarations==1&&n_.legal==6&&!n_.rejected&&n_.core_in==6&&n_.core_out==6&&
         n_.guard==6&&n_.mesh_in==6&&n_.mesh_out==6&&n_.slice_in==6&&n_.slice_out==6&&n_.eject==6&&
         n_.order_issue==6&&n_.order_alloc==6&&n_.order_retire==6&&n_.mesh_same_node==4&&
         n_.storage==6&&n_.storage_results==6&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         !n_.phy_errors&&!n_.phy_writes&&!n_.backing_writes&&n_.read_lane_mask==3&&
         n_.bank_write==3&&n_.bank_read==3&&n_.bank_ack==6&&n_.shared==6&&!n_.release_ack&&!n_.release_nack&&
         n_.dir_issue==6&&n_.dir_pay==6&&n_.lookup==6&&n_.lookup_words==24&&n_.verify_reads==3&&
         n_.verify_ok==3&&n_.dir_enc==3&&n_.dir_writes==3&&n_.dir_already==3&&!n_.dir_denied&&
         n_.closed_hold>=Hold&&n_.held_a_phy==Hold&&n_.held_b_phy==Hold&&n_.after_eject_hold==Hold,
         "actual P2, order, typed backing, physical SRAM and independent directory ledgers did not reconcile");
    std::cout<<"PASS p2_clean_paired_sram_empty_way_mounted"
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" init_low_physical_rows="<<4*init_rows_[0]<<" init_high_physical_rows="<<4*init_rows_[1]
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" shared="<<n_.shared
             <<" guard="<<n_.guard<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" backing_write="<<n_.backing_writes<<" phy_write="<<n_.phy_writes
             <<" phy_read_lanes="<<n_.read_lane_mask<<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" dir_take="<<n_.dir_issue<<" dir_pay="<<n_.dir_pay<<" dir_lookup="<<n_.lookup
             <<" dir_write="<<n_.dir_writes<<" dir_verify_reads="<<n_.verify_reads<<" dir_verified="<<n_.verify_ok
             <<" dir_already="<<n_.dir_already
             <<" a_dir_set="<<dir_set(a.addr)<<" a_dir_way="<<a.dir_way
             <<" b_dir_set="<<dir_set(b.addr)<<" b_dir_way="<<b.dir_way
             <<" a_lower_row="<<a.bank_observed_row<<" a_upper_row="<<u.bank_observed_row
             <<" b_lower_row="<<b.bank_observed_row<<" b_encoded_way="<<b.bank_observed_way
             <<" a_final_valid="<<actual_meta(0).valid<<" b_final_valid="<<actual_empty_meta().valid
             <<" b_phy_lane="<<b.phy_observed_lane<<" b_phy_col="<<b.phy_observed_col
             <<" b_phy_hold="<<n_.held_b_phy<<" a_ejection_hold="<<n_.after_eject_hold
             <<" a_public_at="<<a.time[PublicPay]<<" u_accepted_at="<<u.time[Intake]
             <<" b_cas_at="<<b.time[Cas]<<" b_phy_pay_at="<<b.time[PhyPay]
             <<" b_typed_pay_at="<<b.time[TypedPay]<<" b_bank_write_at="<<b.time[BankReq]
             <<" b_bank_ack_at="<<b.time[BankAck]<<" b_storage_pay_at="<<b.time[StorageRsp]
             <<" b_dir_pay_at="<<b.time[DirectoryPay]<<" b_public_at="<<b.time[PublicPay]
             <<" last_warm_public_at="<<wb.time[PublicPay]<<'\n';
    d_.final();
}
'''


def main(argv):
    if len(argv) != 3:
        raise ValueError("usage: derive_p141_clean_paired_sram_empty_way_cpp.py <exact P133 CPP> <new-dir|--check>")
    src = Path(argv[1])
    if src.name != SOURCE or src.is_symlink() or not src.is_file():
        raise ValueError("expected regular exact named P133 C++ source")
    data, edits = project(src.read_bytes())
    sha, blob = fingerprint(data)
    if argv[2] != "--check":
        dest = Path(argv[2])
        if os.path.lexists(dest) or not dest.parent.is_dir() or dest.parent.is_symlink():
            raise ValueError("output directory must be new under an existing non-symlink parent")
        dest.mkdir(mode=0o700)
        with (dest / OUTPUT).open("xb") as out:
            out.write(data)
    print(json.dumps({"bytes": len(data), "edits": edits, "filename": OUTPUT,
                      "git_blob": blob, "input_git_blob": SOURCE_GIT, "input_sha256": SOURCE_SHA,
                      "inverse_verified": True, "sha256": sha}, sort_keys=True))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (ValueError, OSError) as exc:
        print(f"p141 fixture: {exc}", file=sys.stderr)
        sys.exit(2)
