#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound mounted full-set clean PLRU verification from exact P141 R2."""
import hashlib
import json
import os
from pathlib import Path
import sys

SOURCE = "tb_p2_clean_paired_sram_empty_way_top.cpp"
SOURCE_SHA = "6fd904a9e5fac6bbc99cf8367c45fb11fc5a820327f180a7297867f4f621d0b2"
SOURCE_GIT = "34073caed0bb5ad3da7efefb7b1c186beaa92948"
OUTPUT = "tb_p2_clean_paired_sram_full_set_plru_top.cpp"


def hashes(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest())


def project(data):
    if hashes(data) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("not the exact P141 R2 mounted C++ fixture")
    value = data.decode()
    edits = []

    def edit(old, new, count=1):
        nonlocal value
        if not old or not new or value.count(old) != count:
            raise ValueError("missing exact P141 source anchor " + repr(old[:108]))
        value = value.replace(old, new)
        edits.append((new, old, count))

    def replace_body(left, right, new):
        if value.count(left) != 1 or value.count(right) != 1 or value.index(left) >= value.index(right):
            raise ValueError("missing or misordered P141 edit boundary")
        edit(value[value.index(left):value.index(right)], new)

    edit("""// Two distinct same-set clean lines coexist through the real P2 mesh, stock
// order, P132 ECC directory and actual paired data SRAM; only cold fills
// use the modeled RS backing. The same test must fail on frozen fixed way.""",
         """// Fill a real four-way paired data set, pay two real warm hits, and require
// the stock PLRU choice to differ from both fill-only state and the fixed
// hint. The NoC, typed directory, banks and modeled backing are real RTL.""")
    edit("Vtb_p2_clean_paired_sram_empty_way_top", "Vtb_p2_clean_paired_sram_full_set_plru_top", 2)
    edit("Hold = 8, PrefWay = 2, EmptyWay = 0;", "Hold = 8, PrefWay = 2, Ways = 4;")
    edit("constexpr Wide A = 0x2000, U = 0x2040, B = 0x2200, LowLimit = 0x2280;",
         "constexpr Wide A = 0x2000, U = 0x2040, B = 0x2200, C = 0x2400,\n"
         "               D = 0x2600, E = 0x2800, LowLimit = 0x2880;")
    edit("constexpr unsigned CrossId = 0xad;",
         "constexpr unsigned CrossId = 0xad, WarmA = 0xb3, WarmB = 0xb4;")
    edit("""constexpr unsigned data_way(Wide addr) { return addr == B ? EmptyWay : PrefWay; }
constexpr unsigned encoded_way(Wide addr) { return 2 * data_way(addr) + sector_index(addr); }
constexpr unsigned bank_row(Wide addr) { return (set(addr) / 2) * 8 + encoded_way(addr); }""",
         """constexpr unsigned encoded_way(Wide addr,unsigned way) { return 2 * way + sector_index(addr); }
constexpr unsigned bank_row(Wide addr,unsigned way) { return (set(addr) / 2) * 8 + encoded_way(addr,way); }""")
    replace_body("constexpr Wide Low=permission", "\n\nCode sram_code", CONSTANTS)
    edit("BankReq, BankAck, EndpointRsp, StorageRsp, DirCmd, LookupRead, LookupInput, LookupResult,",
         "BankReq, BankAck, LeafMiss, LeafPay, PolicyTouch, EndpointRsp, StorageRsp, DirCmd, LookupRead, LookupInput, LookupResult,")
    edit("Wide addr=0, old_row=0, new_row=0;",
         "Wide addr=0, old_row=0, new_row=0, victim_addr=0, observed_victim_tag=0;\n"
         "    unsigned expected_way=0;")
    edit("""    bool writes_permission() const { return kind==Kind::Fill||kind==Kind::Release; }
    unsigned dir_status() const { return writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader; }""",
         """    bool writes_permission() const { return (kind==Kind::Fill&&old_row!=new_row)||kind==Kind::Release; }
    unsigned dir_status() const { return writes_permission()?DirApplied:real_bank()?DirAlready:DirNotReader; }
    bool shaping_hit() const {
        return kind==Kind::Hit&&((addr==A&&packet_id==WarmA)||(addr==B&&packet_id==WarmB));
    }""")
    edit("unsigned closed_hold=0, held_a_phy=0, after_eject_hold=0, held_b_phy=0;",
         """unsigned closed_hold=0, held_a_phy=0, after_eject_hold=0;
    unsigned leaf_pay=0, line_miss_pay=0, sector_miss_pay=0;
    unsigned hit_touches=0, fill_touches=0, shaping_pays=0, shaping_touches=0;
    unsigned full_set_writes=0;""")
    edit("backing_code_{encode(data_a),encode(data_u),encode(data_b)}",
         "backing_code_{encode(data_a),encode(data_u),encode(data_b),encode(data_c),encode(data_d),encode(data_e)}")
    edit("data_a!=data_u&&data_a!=data_b&&data_u!=data_b&&",
         "distinct_payloads()&&")
    edit("""        empty_meta_=actual_empty_meta();
        empty_code_=unpack<72>(d_.h0_empty_way_codeword);
        need(empty_meta_==Meta{}, "reset left the alternate actual data way live or noncanonical");""",
         """        for(unsigned w=0;w<Ways;++w) {
            set0_meta_[w]=actual_set0_meta(w);
            set0_lower_[w]=actual_set0_lower(w);
            need(set0_meta_[w]==Meta{}, "reset left an actual data way live or noncanonical");
        }""")
    edit("const std::array<Code,3> backing_code_;", "const std::array<Code,6> backing_code_;")
    edit("""    Meta empty_meta_{};
    Code empty_code_{};""",
         """    std::array<Meta,Ways> set0_meta_{};
    std::array<Code,Ways> set0_lower_{};""")
    edit("""        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==B),
             "unexpected real media demand outside the three exact modeled cold sectors");
        return backing_code_[t.addr==A?0u:t.addr==U?1u:2u];""",
         """        need(t.external_read()&&known_sector(t.addr),
             "unexpected real media demand outside the bounded exact sector map");
        return backing_code_[t.addr==A?0u:t.addr==U?1u:t.addr==B?2u:t.addr==C?3u:t.addr==D?4u:5u];""")
    edit("""    Meta actual_empty_meta() const {
        return {d_.h0_empty_way_meta_tag,d_.h0_empty_way_meta_partition,d_.h0_empty_way_meta_valid,
                d_.h0_empty_way_meta_dirty,d_.h0_empty_way_meta_parity};
    }""",
         """    Meta actual_set0_meta(unsigned w) const {
        return {d_.h0_set0_meta_tag[w],d_.h0_set0_meta_partition[w],d_.h0_set0_meta_valid[w],
                d_.h0_set0_meta_dirty[w],d_.h0_set0_meta_parity[w]};
    }
    Code actual_set0_lower(unsigned w) const {return unpack<72>(d_.h0_set0_lower_codeword[w]);}
    bool actual_line(unsigned w,Wide address,unsigned valid,const Beat& data) const {
        return actual_set0_meta(w)==expected_meta(address,1,valid)&&actual_set0_lower(w)==sram_code(data);
    }""")
    edit("    void bank_edges();", "    void bank_edges();\n    void policy_edges();")
    edit("""    Trial& offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,bool hold=false);""",
         """    Trial& offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,
                 unsigned way,Wide victim=0,bool hold=false);""")
    edit("""    need(actual_empty_meta()==empty_meta_&&unpack<72>(d_.h0_empty_way_codeword)==empty_code_,
         "actual alternate paired data metadata/codeword changed without the earned SRAM write");""",
         """    for(unsigned w=0;w<Ways;++w)
        need(actual_set0_meta(w)==set0_meta_[w]&&actual_set0_lower(w)==set0_lower_[w],
             "a real set0 way or lower codeword changed outside the exact owned bank write");""")
    edit("""                 (!t.real_bank()||prior(t,BankAck))&&(!t.external_read()||prior(t,TypedPay)),""",
         """                 (!t.real_bank()||(prior(t,BankAck)&&prior(t,LeafPay)))&&
                 (!t.external_read()||prior(t,TypedPay)),""")
    edit("d_.storage_rsp_way[s]==data_way(t.addr)&&", "d_.storage_rsp_way[s]==t.expected_way&&")
    edit("""            need(exact_request(oq)&&prior(t,EndpointCmd)&&!t.seen(P2Req),
                 "original typed READ changed owner/full byte address, partition or payload");""",
         """            need(exact_request(oq)&&prior(t,EndpointCmd)&&prior(t,LeafMiss)&&!t.seen(P2Req),
                 "original typed READ lacked an earlier paid residency miss or changed exact owned identity");""")
    replace_body("void Bench::bank_edges() {", "void Bench::physical_edges() {", BANK_AND_POLICY)
    edit("""        bank_edges();
        storage();""", """        bank_edges();
        policy_edges();
        storage();""")
    edit("""Trial& Bench::offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,bool hold) {
    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==B),""",
         """Trial& Bench::offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,
                    unsigned way,Wide victim,bool hold) {
    need(c<Ports&&!offers_[c]&&id<256&&known_sector(addr)&&home(addr)==0&&set(addr)==0&&way<Ways&&
         (!victim||(kind==Kind::Fill&&(victim==(addr==E?D:B)))),""")
    edit("""    t.backing=data;t.release=!hold;t.old_row=before;t.new_row=after;
    t.time.fill(None);""",
         """    t.backing=data;t.release=!hold;t.old_row=before;t.new_row=after;
    t.expected_way=way;t.victim_addr=victim;
    t.time.fill(None);""")
    edit("offer(1,A,CrossId,Kind::Fill,data_a,0,Low,true)",
         "offer(1,A,CrossId,Kind::Fill,data_a,0,Low,PrefWay,0,true)")
    edit("offer(0,U,CrossId,Kind::Fill,data_u,Low,Both)",
         "offer(0,U,CrossId,Kind::Fill,data_u,Low,Both,PrefWay)")
    replace_body("    const auto a_low_code=", "\n} // namespace", SCENARIO)
    edit('"FAIL p2_clean_paired_sram_empty_way "', '"FAIL p2_clean_paired_sram_full_set_plru "')

    inverse = value
    for new, old, count in reversed(edits):
        if inverse.count(new) != count:
            raise ValueError("missing literal inverse " + repr(new[:108]))
        inverse = inverse.replace(new, old)
    if inverse.encode() != data:
        raise ValueError("failed byte-exact P141 inverse")
    return value.encode(), len(edits)


CONSTANTS = r'''constexpr Wide Low=permission(A,1,2,0), Both=permission(A,1,2,1), BPerm=permission(B,1,1,0),
               CPerm=permission(C,1,1,0), DPerm=permission(D,1,1,0), EPerm=permission(E,1,1,0);
constexpr bool known_sector(Wide addr) {return addr==A||addr==U||addr==B||addr==C||addr==D||addr==E;}
static_assert(Low==0x8052&&Both==0x8076&&BPerm==0x8851&&CPerm==0x9051&&DPerm==0x9851&&EPerm==0xa051);
static_assert(home(A)==0&&home(U)==0&&home(B)==0&&home(C)==0&&home(D)==0&&home(E)==0&&
              home(0x2100)==1&&home(0x2700)==1&&E+128==LowLimit);
static_assert(dir_set(A)==0&&dir_set(B)==4&&dir_set(C)==0&&dir_set(D)==4&&dir_set(E)==0);
static_assert(set(A)==0&&set(U)==0&&set(B)==0&&set(C)==0&&set(D)==0&&set(E)==0&&
              bank_row(A,2)==4&&bank_row(U,2)==5&&bank_row(B,0)==0&&bank_row(C,1)==2&&bank_row(D,3)==6);
static_assert(physical(0,0,0,32)==A&&physical(1,0,0,32)==U&&physical(0,0,0,34)==B&&
              physical(0,0,0,36)==C&&physical(0,0,0,38)==D&&physical(0,0,0,40)==E);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_b=pattern(0xb7),
           data_c=pattern(0x33),data_d=pattern(0x94),data_e=pattern(0xe1);
bool distinct_payloads() {
    const std::array<Beat,6> data{data_a,data_u,data_b,data_c,data_d,data_e};
    for(unsigned j=0;j<data.size();++j)for(unsigned k=0;k<j;++k)if(data[j]==data[k])return false;
    return true;
}'''


BANK_AND_POLICY = r'''void Bench::bank_edges() {
    for(unsigned s=0;s<Ports;++s) {
        auto* t=awaiting_bank_[s];
        need(d_.bank_rsp_valid[s]==(t?(1u<<bank(t->addr)):0u),
             "actual bank ACK did not match one earlier selected transaction");
        if(t) {
            const unsigned b=bank(t->addr);
            need(t->time[BankReq]+1==n_.cycles&&bool(bit(d_.bank_rsp_was_write[s],b))==(t->kind==Kind::Fill)&&
                 !d_.bank_rsp_was_scrub[s]&&d_.bank_rsp_set[s][b]==set(t->addr)&&
                 d_.bank_rsp_way[s][b]==t->bank_observed_way&&
                 t->bank_observed_way==encoded_way(t->addr,t->expected_way)&&
                 t->bank_observed_row==bank_row(t->addr,t->expected_way)&&
                 (t->kind==Kind::Fill||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==sram_code(t->backing)),
                 "actual bank ACK changed physical way, type or exact raw hit codeword");
            mark(*t,BankAck);awaiting_bank_[s]=nullptr;++n_.bank_ack;
        }
        if(!d_.bank_req_valid[s]) {
            need(!bit(d_.commit_fire,s)&&!d_.bank_req_is_scrub[s],
                 "typed install or scrub appeared without an actual bank request");
            continue;
        }
        auto& t_now=slice(s);
        const unsigned b=bank(t_now.addr);
        const auto way=t_now.expected_way;
        const bool write=t_now.kind==Kind::Fill;
        need(s==0&&b==0&&way<Ways&&t_now.real_bank()&&!awaiting_bank_[s]&&prior(t_now,EndpointCmd)&&
             d_.bank_req_valid[s]==1&&d_.bank_req_write[s]==unsigned(write)&&
             !d_.bank_req_is_scrub[s]&&bit(d_.commit_fire,s)==write&&d_.bank_req_set[s][b]==0&&
             t_now.sector_mask==(1u<<sector_index(t_now.addr)),
             "owned clean bank access changed bank/set/op/half or performed unrelated scrub");
        const unsigned actual_way=d_.bank_req_way[s][b],actual_row=d_.bank_req_row[s][b];
        const auto code=sram_code(t_now.backing);
        if(write)
            need(prior(t_now,TypedPay)&&prior(t_now,PhyPay)&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code&&t_now.phy_observed_lane==stripe(t_now.addr),
                 "owned SRAM install lacked actual matched backing credit or exact encoded data");

        if(write&&t_now.addr==E) {
            need(n_.shaping_pays==2&&t_now.phy_observed_col==40&&d_.h0_plru_query_set==0&&
                 d_.h0_plru_ways_valid==15&&actual_line(2,A,3,data_a)&&actual_line(0,B,1,data_b)&&
                 actual_line(1,C,1,data_c)&&actual_line(3,D,1,data_d),
                 "E replacement lacked all four real clean victims, exact READ pay, or both earlier warm payments");
            // Independent fixed-control discriminator: do not require observed warm-update
            // count or prospective policy victim before the true divergent physical offer.
            if(actual_way!=6||actual_row!=6) {
                const auto why=std::string("full-set E bank offer did not evict W3 after both actual warm hits")+
                    " observed_way="+std::to_string(actual_way/2)+
                    " observed_encoded_way="+std::to_string(actual_way)+" observed_row="+std::to_string(actual_row)+
                    " stock_victim="+std::to_string(d_.h0_plru_victim_way)+
                    " paid_warm="+std::to_string(n_.shaping_pays)+" touched_warm="+std::to_string(n_.shaping_touches);
                need(false,why.c_str());
            }
            need(d_.h0_plru_victim_way==3&&n_.shaping_touches==2&&n_.fill_touches==5,
                 "E at physical row6 was not supported by the stock victim and both real warm touches");
        }
        if(write&&t_now.victim_addr==B) {
            need(t_now.addr==D&&t_now.phy_observed_col==38&&d_.h0_plru_query_set==0&&
                 d_.h0_plru_ways_valid==15&&d_.h0_plru_victim_way==0,
                 "true D refetch did not see the next real full clean-set PLRU victim W0");
        }
        need(actual_way==encoded_way(t_now.addr,way)&&actual_row==bank_row(t_now.addr,way),
             "actual bank issued a different physical way/row from the independently expected half");
        const auto old=actual_set0_meta(way);
        const bool same_line=old.valid&&old.tag==(t_now.addr>>9)&&old.part==t_now.partition;
        if(write) {
            if(t_now.victim_addr) {
                need(!same_line&&old==expected_meta(t_now.victim_addr,t_now.partition,1)&&
                     actual_set0_lower(way)==sram_code(t_now.victim_addr==D?data_d:data_b),
                     "full-set clean install did not displace the actual expected old clean line");
                t_now.observed_victim_tag=old.tag;++n_.full_set_writes;
            } else {
                need(!old.valid||(same_line&&!(old.valid&t_now.sector_mask)),
                     "empty placement or missing sibling unexpectedly replaced live paired data");
            }
            const auto committed=expected_meta(t_now.addr,t_now.partition,
                                              (same_line?old.valid:0u)|t_now.sector_mask);
            set0_meta_[way]=committed;
            const auto sec=sector_index(t_now.addr);
            if(!sec)set0_lower_[way]=code;
            else need(t_now.addr==U&&way==PrefWay,"an upper write escaped the nominated incumbent row");
            if(way==PrefWay){rows_[s][sec]=code;meta_shadow_[s]=committed;}
            ++n_.bank_write;
        } else {
            need(!t_now.victim_addr&&!t_now.seen(P2Req)&&same_line&&
                 (old.valid&t_now.sector_mask)&&old==expected_meta(t_now.addr,t_now.partition,old.valid),
                 "warm hit failed to read the exact selected retained clean physical data");
            ++n_.bank_read;
        }
        t_now.bank_observed_way=actual_way;t_now.bank_observed_row=actual_row;
        mark(t_now,BankReq);awaiting_bank_[s]=&t_now;
    }
}
void Bench::policy_edges() {
    if(!d_.h0_leaf_rsp_pay) {
        need(!d_.h0_plru_touch,"stock PLRU aged before the genuine residency result payment");
        return;
    }
    auto& t=slice(0);
    const unsigned status=d_.h0_leaf_rsp_status;
    need(prior(t,EndpointCmd)&&d_.h0_leaf_rsp_id==t.packet_id&&d_.h0_leaf_rsp_addr==t.addr&&
         d_.h0_leaf_rsp_partition==t.partition,
         "paid real residency result changed original ID, full byte address or partition");
    if(status==1||status==2) {
        const bool sibling=t.addr==U;
        need(t.external_read()&&!t.seen(LeafMiss)&&!t.seen(BankReq)&&!t.seen(BankAck)&&
             !t.seen(LeafPay)&&!t.seen(P2Req)&&!d_.h0_plru_touch&&
             status==(sibling?2u:1u)&&d_.h0_leaf_rsp_way==(sibling?PrefWay:0u),
             "actual cold residency probe did not pay its exact line/sector miss without a policy touch");
        mark(t,LeafMiss);
        n_.line_miss_pay+=unsigned(status==1);n_.sector_miss_pay+=unsigned(status==2);
        return;
    }
    const bool hit=t.kind==Kind::Hit;
    need(t.real_bank()&&prior(t,BankAck)&&!t.seen(EndpointRsp)&&
         (hit?!t.seen(LeafMiss):(prior(t,LeafMiss)&&prior(t,TypedPay)))&&
         status==(hit?0u:3u)&&d_.h0_leaf_rsp_way==t.expected_way,
         "policy-side residency success did not pay its exact old successful bank access");
    mark(t,LeafPay);++n_.leaf_pay;
    if(t.shaping_hit())++n_.shaping_pays;
    if(d_.h0_plru_touch) {
        need(bool(d_.h0_plru_touch_is_hit)==hit&&d_.h0_plru_touch_set==0&&
             d_.h0_plru_touch_way==t.expected_way,
             "actual stock PLRU touch changed accepting set, way or hit/insert kind");
        mark(t,PolicyTouch);
        if(hit)++n_.hit_touches;else ++n_.fill_touches;
        if(t.shaping_hit())++n_.shaping_touches;
    }
}
'''


SCENARIO = r'''    const auto a_stays=[&] {
        return actual_line(2,A,3,data_a)&&unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u)&&
               a.dir_way<4&&actual_dir_code(d_.dir_ram_rows[0][a.dir_way][dir_set(A)])==directory_code(Both);
    };
    need(a.time[PublicPay]<u.time[Intake]&&u.dir_way==a.dir_way&&u.bank_observed_row==5&&
         u.phy_observed_lane==1&&prior(u,PhyPay)&&prior(u,VerifyResult)&&u.seen(PolicyTouch)&&a_stays(),
         "real upper sibling did not extend the existing way2/row5 and verified paired permission");

    phase_="fill remaining exact empty logical ways W0/W1/W3 in one physical data set";
    auto& b=offer(0,B,0xb0,Kind::Fill,data_b,0,BPerm,0);take(b);
    auto& c=offer(0,C,0xb1,Kind::Fill,data_c,0,CPerm,1);take(c);
    auto& d=offer(0,D,0xb2,Kind::Fill,data_d,0,DPerm,3);take(d);
    need(a_stays()&&actual_line(0,B,1,data_b)&&actual_line(1,C,1,data_c)&&actual_line(3,D,1,data_d)&&
         b.bank_observed_row==0&&c.bank_observed_row==2&&d.bank_observed_row==6&&
         a.seen(PolicyTouch)&&b.seen(PolicyTouch)&&c.seen(PolicyTouch)&&d.seen(PolicyTouch)&&
         n_.fill_touches==5&&!n_.hit_touches&&n_.phy_reads==5&&n_.phy_pay==5&&!n_.full_set_writes,
         "the planned four real incumbent paired lines were not filled and inserted before the warm hits");
    const auto d_directory_stays=[&] {
        return d.dir_way<4&&actual_dir_code(d_.dir_ram_rows[0][d.dir_way][dir_set(D)])==directory_code(DPerm);
    };

    phase_="genuine warm A then B pay without new media, shaping the actual stock PLRU tree";
    auto& shape_a=offer(1,A,WarmA,Kind::Hit,data_a,Both,Both,2);take(shape_a);
    auto& shape_b=offer(0,B,WarmB,Kind::Hit,data_b,BPerm,BPerm,0);take(shape_b);
    need(a_stays()&&actual_line(0,B,1,data_b)&&actual_line(1,C,1,data_c)&&actual_line(3,D,1,data_d)&&
         n_.shaping_pays==2&&n_.phy_reads==5&&n_.phy_pay==5&&
         shape_a.prior(LeafPay,shape_b.time[LeafPay])&&shape_a.prior(PublicPay,shape_b.time[Intake]),
         "two exact pre-E warm data/authority results did not pay before the tested full-set miss");

    phase_="E true full-set cold READ then distinct W3 bank offer after both paid warm hits";
    auto& e=offer(0,E,0xb5,Kind::Fill,data_e,0,EPerm,3,D);take(e);
    need(e.observed_victim_tag==(D>>9)&&e.bank_observed_row==6&&
         shape_b.prior(PolicyTouch,e.time[BankReq])&&shape_a.prior(PolicyTouch,shape_b.time[PolicyTouch])&&
         a_stays()&&actual_line(0,B,1,data_b)&&actual_line(1,C,1,data_c)&&actual_line(3,E,1,data_e)&&
         d_directory_stays()&&n_.phy_reads==6&&n_.phy_pay==6&&n_.full_set_writes==1,
         "eligible E eviction did not retain A/B/C, original clean D authority, and its own selected row6");

    phase_="true warm A/B/C/E prove precisely the surviving data tags with zero extra backing";
    auto& warm_a=offer(1,A,0xb6,Kind::Hit,data_a,Both,Both,2);take(warm_a);
    auto& warm_b=offer(0,B,0xb7,Kind::Hit,data_b,BPerm,BPerm,0);take(warm_b);
    auto& warm_c=offer(0,C,0xb8,Kind::Hit,data_c,CPerm,CPerm,1);take(warm_c);
    auto& warm_e=offer(0,E,0xb9,Kind::Hit,data_e,EPerm,EPerm,3);take(warm_e);
    const auto true_warm=[&](const Trial& t,const Trial& seed,unsigned row) {
        return t.bank_observed_row==row&&t.seen(LeafPay)&&t.seen(PolicyTouch)&&t.seen(StorageRsp)&&
               t.seen(DirectoryPay)&&t.dir_way==seed.dir_way&&!t.seen(P2Req)&&!t.seen(Cas)&&
               !t.seen(DirectoryWrite)&&!t.seen(VerifyRead);
    };
    need(true_warm(warm_a,a,4)&&true_warm(warm_b,b,0)&&true_warm(warm_c,c,2)&&true_warm(warm_e,e,6)&&
         n_.phy_reads==6&&n_.phy_pay==6&&d_directory_stays(),
         "one of the original true A/B/C/E survivors unexpectedly missed or changed directory authority");

    phase_="evicted original D refetches from actual modeled READ, keeping independent ALREADY permission";
    auto& refetch=offer(0,D,0xba,Kind::Fill,data_d,DPerm,DPerm,0,B);take(refetch);
    step(Hold);
    need(refetch.prior(PhyPay,refetch.time[TypedPay])&&refetch.prior(TypedPay,refetch.time[BankReq])&&
         refetch.prior(BankAck,refetch.time[LeafPay])&&refetch.prior(StorageRsp,refetch.time[DirCmd])&&
         refetch.seen(PublicPay)&&refetch.phy_observed_col==38&&refetch.phy_observed_lane==0&&
         refetch.observed_victim_tag==(B>>9)&&refetch.bank_observed_row==0&&refetch.dir_way==d.dir_way&&
         !refetch.seen(DirectoryWrite)&&!refetch.seen(VerifyRead)&&refetch.dir_status()==DirAlready&&
         a_stays()&&actual_line(0,D,1,data_d)&&actual_line(1,C,1,data_c)&&actual_line(3,E,1,data_e)&&
         d_directory_stays()&&actual_dir_code(d_.dir_ram_rows[0][b.dir_way][dir_set(B)])==directory_code(BPerm)&&
         !offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "D did not refill its original clean data on real backing while the directory returned exact ALREADY");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{13,0}&&
         n_.declarations==1&&n_.legal==13&&!n_.rejected&&n_.core_in==13&&n_.core_out==13&&
         n_.guard==13&&n_.mesh_in==13&&n_.mesh_out==13&&n_.slice_in==13&&n_.slice_out==13&&n_.eject==13&&
         n_.order_issue==13&&n_.order_alloc==13&&n_.order_retire==13&&n_.mesh_same_node==10&&
         n_.storage==13&&n_.storage_results==13&&n_.p2==7&&n_.backing==7&&n_.foreground==7&&n_.typed_read==7&&
         n_.phy_reads==7&&n_.phy_pay==7&&!n_.phy_errors&&!n_.phy_writes&&!n_.backing_writes&&n_.read_lane_mask==3&&
         n_.bank_write==7&&n_.bank_read==6&&n_.bank_ack==13&&n_.shared==13&&!n_.release_ack&&!n_.release_nack&&
         n_.leaf_pay==13&&n_.line_miss_pay==6&&n_.sector_miss_pay==1&&
         n_.fill_touches==7&&n_.hit_touches==6&&n_.shaping_pays==2&&n_.shaping_touches==2&&
         n_.full_set_writes==2&&n_.dir_issue==13&&n_.dir_pay==13&&n_.lookup==13&&n_.lookup_words==52&&
         n_.verify_reads==6&&n_.verify_ok==6&&n_.dir_enc==6&&n_.dir_writes==6&&n_.dir_already==7&&!n_.dir_denied&&
         n_.closed_hold>=Hold&&n_.held_a_phy==Hold&&n_.after_eject_hold==Hold,
         "real clean physical installs, paid recency, directory outcomes and modeled read ledgers did not reconcile");
    std::cout<<"PASS p2_clean_paired_sram_full_set_plru_mounted"
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" shared="<<n_.shared
             <<" guard="<<n_.guard<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results<<" leaf_pay="<<n_.leaf_pay
             <<" leaf_line_miss_pay="<<n_.line_miss_pay<<" leaf_sector_miss_pay="<<n_.sector_miss_pay
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" backing_write="<<n_.backing_writes<<" phy_write="<<n_.phy_writes
             <<" phy_read_lanes="<<n_.read_lane_mask<<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" fill_touches="<<n_.fill_touches<<" hit_touches="<<n_.hit_touches
             <<" shaping_pays="<<n_.shaping_pays<<" shaping_touches="<<n_.shaping_touches
             <<" full_set_writes="<<n_.full_set_writes<<" dir_write="<<n_.dir_writes
             <<" dir_verified="<<n_.verify_ok<<" dir_already="<<n_.dir_already
             <<" a_lower_row="<<a.bank_observed_row<<" a_upper_row="<<u.bank_observed_row
             <<" b_cold_row="<<b.bank_observed_row<<" c_cold_row="<<c.bank_observed_row<<" d_cold_row="<<d.bank_observed_row
             <<" e_row="<<e.bank_observed_row<<" e_victim_tag="<<e.observed_victim_tag
             <<" d_refetch_row="<<refetch.bank_observed_row<<" d_refetch_victim_tag="<<refetch.observed_victim_tag
             <<" d_original_dir_way="<<d.dir_way<<" d_refetch_dir_way="<<refetch.dir_way
             <<" a_touch_at="<<shape_a.time[PolicyTouch]<<" b_touch_at="<<shape_b.time[PolicyTouch]
             <<" e_cas_at="<<e.time[Cas]<<" e_typed_pay_at="<<e.time[TypedPay]<<" e_bank_write_at="<<e.time[BankReq]
             <<" e_public_at="<<e.time[PublicPay]<<" d_refetch_cas_at="<<refetch.time[Cas]
             <<" d_refetch_bank_write_at="<<refetch.time[BankReq]<<" d_refetch_public_at="<<refetch.time[PublicPay]<<'\n';
    d_.final();
}
'''


def main(argv):
    if len(argv) != 3:
        raise ValueError("usage: derive_p143_clean_paired_full_set_plru_cpp.py <exact P141 R2 CPP> <new-dir|--check>")
    source = Path(argv[1])
    if source.name != SOURCE or source.is_symlink() or not source.is_file():
        raise ValueError("expected regular exact named P141 R2 source")
    data, edits = project(source.read_bytes())
    sha, git_blob = hashes(data)
    if argv[2] != "--check":
        out = Path(argv[2])
        if os.path.lexists(out) or out.parent.is_symlink() or not out.parent.is_dir():
            raise ValueError("output directory must be new below an existing non-symlink parent")
        out.mkdir(mode=0o700)
        with (out / OUTPUT).open("xb") as f:
            f.write(data)
    print(json.dumps({"bytes": len(data), "edits": edits, "filename": OUTPUT, "git_blob": git_blob,
                      "input_git_blob": SOURCE_GIT, "input_sha256": SOURCE_SHA,
                      "inverse_verified": True, "sha256": sha}, sort_keys=True))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (ValueError, OSError) as exc:
        print(f"p143 fixture: {exc}", file=sys.stderr)
        sys.exit(2)
