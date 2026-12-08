#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebind the original passive physical oracle to two bounded write owners."""
from pathlib import Path
from hashlib import sha256
import argparse,json
SRC="48b94c1685000c16f16e8bab8acc80e3cc9511b246a14065c3abfa7289c544d6"
OLD="hbm3e_axi_banked_guarded_rs_span_mixed"
NEW="hbm3e_axi_banked_guarded_rs_span_mixed_write_pair"
p=argparse.ArgumentParser(allow_abbrev=False)
p.add_argument("source",type=Path); p.add_argument("output",type=Path)
p.add_argument("--check",action="store_true")
o=p.parse_args()
raw=o.source.read_bytes()
if sha256(raw).hexdigest()!=SRC:raise ValueError("P107 direct oracle changed")
original=raw.decode();s=original;edits=[]
def edit(a,b):
    global s
    if s.count(a)!=1:raise ValueError("exact P107 anchor not found: "+a[:140])
    edits.append((a,b));s=s.replace(a,b,1)
def between(a,b,new):
    if s.count(a)!=1 or s.count(b)!=1 or s.index(a)>=s.index(b):raise ValueError(a)
    edit(s[s.index(a):s.index(b)],new)
edit(OLD+"_top.h",NEW+"_top.h")
edit("    Vtb_"+OLD+"_top d;","    Vtb_"+NEW+"_top d;")
edit("#include <cstdint>","#include <cstdint>\n#include <deque>")
edit("{scalar_last,0xa9,3,1,okay,false,{ScalarPatch,Works}}","{scalar_last,0x29,3,1,okay,false,{ScalarPatch,Works}}")
edit("{scalar_last,0x57,3,1,slverr,true,{Works,Works}}","{scalar_last,0xa9,3,1,slverr,true,{Works,Works}}")
edit("writes[ScalarStore].id==writes[BulkStore].id",
     "(writes[ScalarStore].id^writes[BulkStore].id)==0x80&&writes[BadScalarWrite].id==writes[BulkStore].id")
edit("    std::optional<WriteJob> aw_offer,writer_owner;",
"""    std::optional<WriteJob> aw_offer;
    std::array<std::optional<WriteJob>,2> write_context{};
    std::deque<WriteJob> w_expected;
""".rstrip())
edit("    unsigned scalar_phy_hold=0,scalar_b_hold_aw=0,scalar_read_while_b=0,b_turnover_edge=0;",
     "    unsigned scalar_phy_hold=0,both_b_hold=0,scalar_read_while_b=0,b_turnover_edge=0;\n"
     "    unsigned ordered_w_wait=0,ordered_w_release_edge=0,scalar_before_bulk_b=0,exact_b_reuse=0;")
edit("    bool scalar_b_blocked() const {return writer_owner==ScalarStore&&d.s_bvalid&&!d.s_bready;}",
"""    unsigned write_mask() const {
        return unsigned(bool(write_context[0]))|(unsigned(bool(write_context[1]))<<1);
    }
    bool scalar_b_blocked() const {
        return write_context[1]==ScalarStore&&d.s_bvalid&&d.s_bid==writes[ScalarStore].id&&!d.s_bready;
    }""")
edit("for(Cas x:{A0Read,A1Read,B0Read,ScalarNew})","for(Cas x:{A0Read,A1Read,B0Read,ScalarNew,Store0Write,Store1Write})")
edit("""    BHead write_head() {
        need(writer_owner.has_value(),"actual original profile emitted private B without an accepted public AW");
        const auto j=*writer_owner;const auto& t=writes[j];const auto& n=wstate[j];""",
"""    BHead write_head(unsigned p) {
        need(p<2&&write_context[p].has_value(),"actual original profile emitted private B without an accepted public AW");
        const auto j=*write_context[p];const auto& t=writes[j];const auto& n=wstate[j];""")
edit("""             bool(d.write_owned)==bool(writer_owner)&&
             d.write_profile==(writer_owner?wprofile(*writer_owner):0)&&""",
"""             d.write_owned==write_mask()&&bool(d.w_head_valid)==!w_expected.empty()&&
             d.w_head_profile==(!w_expected.empty()?wprofile(w_expected.front()):0)&&""")
edit("            const bool offer=d.media_open&&!writer_owner;",
"""            bool duplicate=false;
            for(auto owner:write_context)if(owner&&writes[*owner].id==t.id)duplicate=true;
            const bool offer=d.media_open&&!write_context[p]&&!duplicate;
            if(j==BadScalarWrite&&duplicate)
                need(bit(d.profile_awready,1)&&!aw&&!d.s_awready&&!d.profile_awvalid,
                     "an exact still-live bulk BID did not fence a genuinely ready scalar AW");""")
between("        if(w_offer) {","        const unsigned old_bulk_offer=",
"""        if(w_offer) {
            const auto p=*w_offer;const auto& t=writes[p.job];
            const bool offer=!w_expected.empty();
            need(d.s_wstrb==wstrobe(p.job)&&d.s_wlast==unsigned(p.beat+1==t.count)&&
                 unpack<64>(d.s_wdata)==wdata(p.job,p.beat)&&
                 d.profile_wvalid==(offer?(1u<<wprofile(w_expected.front())):0)&&
                 (!w||(w_expected.front()==p.job&&wstate[p.job].w==p.beat&&
                       d.profile_w_fire==(1u<<wprofile(p.job)))),
                 "literal original W did not stay with the oldest actual AW data debt");
            if(!offer){
                need(!w&&!d.s_wready&&!d.profile_wvalid&&!d.scalar_w_buffer_valid,
                     "unowned W arrived in an actual original buffer");
                if(d.media_open&&!d.s_awvalid&&!write_mask()) {
                    need(bit(d.profile_wready,1),"pre-AW refusal lacked actual willing original scalar WREADY");
                    ++early_w;
                }
            }
            if(p.job==BulkStore&&p.beat==1&&owed(Store0Write)&&write_context[1]==ScalarStore) {
                need(write_mask()==3&&w_expected.size()==2&&w_expected.front()==BulkStore&&
                     bit(d.profile_wready,1)&&!bit(d.profile_wready,0)&&
                     d.profile_wvalid==1&&!w&&!d.scalar_w_buffer_valid&&!wstate[ScalarStore].w,
                     "genuine willing scalar W endpoint stole debt from the older blocked bulk second W");
                // Count forced delay and the subsequent still-owed pay sample separately.
                if(!allow[Store0Write])++ordered_w_wait;else ++ordered_w_release_edge;
            }
        } else need(!d.profile_wvalid&&!d.profile_w_fire,"unowned profile W offer or admission");
        if(d.scalar_w_buffer_valid)
            need(write_context[1]&&wstate[*write_context[1]].w,
                 "pre-AW/peer W left a private scalar store credit");

""")
edit("""            need(scalar_b_blocked()&&aw_offer==BulkStore&&w_offer&&w_offer->job==BulkStore,
                 "independent original scalar readback did not pay while scalar B blocked a live bulk AW and W");""",
"""            need(scalar_b_blocked()&&owed(Store1Write)&&write_context[0]==BulkStore&&write_mask()==3,
                 "independent scalar readback did not pay under real held scalar B and old bulk WRITE debt");""")
between("    std::optional<BHead> check_b() {","    void install_edges(",
"""    std::optional<BHead> check_b() {
        const bool fire=d.s_bvalid&&d.s_bready;
        need(onehot0(d.profile_bready)&&d.profile_bready==d.profile_b_fire&&
             d.profile_b_fire==(d.profile_bvalid&d.profile_bready)&&bool(d.profile_b_fire)==fire,
             "mixed public B did not spend exclusively the original exact selected B");
        std::array<std::optional<BHead>,2> heads{};
        for(unsigned p=0;p<2;++p)if(bit(d.profile_bvalid,p)){
            auto x=write_head(p);
            need(fields(d.profile_bid,8,p)==x.id&&fields(d.profile_bresp,2,p)==x.status,
                 "real private B changed exact accepted AWID or typed original completion");
            heads[p]=x;
        }
        if(!d.s_bvalid) {
            need(!held_b&&!d.profile_bvalid,"held original B withdrawn or an actual eligible B ignored");
            return {};
        }
        std::optional<BHead> chosen;
        for(const auto& x:heads)if(x&&x->id==d.s_bid){need(!chosen,"two live private B share an exact ID");chosen=x;}
        need(chosen&&chosen->status==d.s_bresp&&(!held_b||*held_b==*chosen)&&
             (!fire||d.profile_b_fire==(1u<<wprofile(chosen->job))),
             "public B switched a held actual responder, lost status, or paid a different owner");
        if(chosen->job==ScalarStore&&heads[0]&&!d.s_bready){
            need(held_b&&held_b->job==ScalarStore&&heads[0]->job==BulkStore&&terminal[Store1Write]&&!d.profile_bready,
                 "held scalar B did not retain a real newly eligible bulk peer without spending it");
            ++both_b_hold;
        }
        if(chosen->job==BulkStore&&aw_offer==BadScalarWrite) {
            need(bit(d.profile_awready,1)&&!d.s_awready&&!d.profile_awvalid&&!d.profile_aw_fire&&
                 w_offer&&w_offer->job==BadScalarWrite&&!d.profile_wvalid&&!d.s_wready,
                 "same full AWID recycled on the existing original B retirement edge");
            if(fire)++b_turnover_edge;
        }
        if(!fire){held_b=chosen;return {};}
        held_b.reset();return chosen;
    }

""")
between("        if(d.profile_aw_fire){","        if(r) {",
"""        if(d.profile_w_fire){
            const auto offered=*w_offer;
            need(!w_expected.empty()&&w_expected.front()==offered.job&&
                 write_context[wprofile(offered.job)]==offered.job,
                 "W credit crossed the oldest prior actual AW profile");
            auto& n=wstate[offered.job];++n.w;++ws[wprofile(offered.job)];w_offer.reset();
            if(n.w==writes[offered.job].count)w_expected.pop_front();
        }
        if(d.profile_aw_fire){
            const auto j=*aw_offer;const auto p=wprofile(j);
            need(!write_context[p]&&(!b||wprofile(b->job)!=p)&&!wstate[j].admitted,
                 "AW acquisition reused the still owned original profile");
            if(j==BadScalarWrite){
                need(wstate[BulkStore].done&&b_turnover_edge==1&&!b&&!d.profile_w_fire,
                     "same full AWID did not reacquire only after true old original B credit");
                ++exact_b_reuse;
            }
            write_context[p]=j;w_expected.push_back(j);
            wstate[j].admitted=true;aw_offer.reset();++aws[p];
        }
""")
edit("""            need(writer_owner==b->job,"paid public B did not spend the exact original owner");
            ++bs[wprofile(b->job)];if(writes[b->job].status!=okay)++rejected_b;
            wstate[b->job].done=true;writer_owner.reset();""",
"""            const unsigned p=wprofile(b->job);
            need(write_context[p]==b->job,"paid public B did not spend the exact original owner");
            if(b->job==ScalarStore){
                need(write_context[0]==BulkStore&&!wstate[BulkStore].done,
                     "newer distinct scalar B was not actually accepted ahead of the original bulk B");
                ++scalar_before_bulk_b;
            }
            ++bs[p];if(writes[b->job].status!=okay)++rejected_b;
            wstate[b->job].done=true;write_context[p].reset();""")
edit("""            need(writer_owner&&c==(wprofile(*writer_owner)?scalar:writer),"guard WRITE crossed its actual accepted prior AW profile");
            const auto j=*writer_owner;const auto& t=writes[j];const auto& n=wstate[j];""",
"""            need((c==scalar||c==writer)&&write_context[unsigned(c==scalar)],
                 "guard WRITE crossed its actual accepted prior AW profile");
            const auto j=*write_context[unsigned(c==scalar)];const auto& t=writes[j];const auto& n=wstate[j];""")
edit("if(wr)++wstate[*writer_owner].issued;","if(wr)++wstate[*write_context[unsigned(c==scalar)]].issued;")
edit("if(x==ScalarOld)need(writer_owner==ScalarStore&&wstate[ScalarStore].w==1&&!d.s_bvalid,",
     "if(x==ScalarOld)need(write_context[1]==ScalarStore&&wstate[ScalarStore].w==1&&owed(Store1Write)&&!d.s_bvalid,")
edit("need(writer_owner==j&&d.s_bid==writes[j].id&&d.s_bresp==writes[j].status,",
     "need(write_context[wprofile(j)]==j&&d.s_bid==writes[j].id&&d.s_bresp==writes[j].status,")
between("    void writes_and_readback() {","        phase=\"read both unchanged original bulk store bytes",
"""    void writes_and_readback() {
        phase="real older bulk first WRITE is held; distinct original scalar AW becomes live";
        need(early_w>=hold&&w_offer&&w_offer->job==BulkStore&&!d.scalar_w_buffer_valid&&
             !d.write_owned&&!wstate[BulkStore].w,"older literal W was not held without any original AW");
        offer_aw(BulkStore);
        until([&]{return owed(Store0Write);},"original W0 never reached the true modeled bulk WRITE");
        need(wstate[BulkStore].w==1&&write_context[0]==BulkStore&&!terminal[Store0Write]&&
             backing[Dst0]==initial[Dst0],"bulk W0 changed backing before matching WRITE");
        offer_aw(ScalarStore);
        until([&]{return wstate[ScalarStore].admitted;},"distinct scalar original AW did not coexist with the actual bulk owner");
        phase="old bulk W1 is held ahead of willing actual scalar W while bulk W0 remains unpaid";
        offer_w(BulkStore,1);steps(hold);
        need(ordered_w_wait==hold&&owed(Store0Write)&&write_mask()==3&&
             wstate[BulkStore].w==1&&!wstate[ScalarStore].w&&!d.scalar_w_buffer_valid,
             "real younger scalar willingness did not exercise original AW ordering");
        allow[Store0Write]=true;
        until([&]{return owed(Store1Write);},"second genuine bulk W/WRITE did not follow the matched first terminal");
        need(terminal[Store0Write]&&wstate[BulkStore].w==2&&!w_expected.empty()&&w_expected.front()==ScalarStore&&
             backing[Dst0]==encode(bulk_write[0])&&backing[Dst1]==initial[Dst1],
             "bulk data order or first real matching commit not preserved");
        phase="younger original scalar W/RMW on actual lane3 while older lane1 WRITE remains owed";
        offer_w(ScalarStore,0);
        until([&]{return owed(ScalarNew);},"newer scalar masked W did not reach the true distinct native WRITE");
        need(owed(Store1Write)&&wstate[ScalarStore].w==1&&ticket[ScalarPatch].lane_paid&&
             terminal[ScalarOld]&&phy_paid[ScalarOld]&&backing[Final]==initial[Final],
             "actual masked W did not pay under genuine earlier distinct physical debt");
        for(unsigned n=0;n<hold;++n){
            need(owed(Store1Write)&&owed(ScalarNew)&&!phy_paid[ScalarNew]&&!d.s_bvalid&&
                 write_mask()==3&&backing[Final]==initial[Final],"unpaid simultaneous WRITE debt or scalar preimage changed");
            ++scalar_phy_hold;tick();
        }
        allow[ScalarNew]=true;
        until([&]{return scalar_b_blocked();},"matching true masked WRITE did not expose the original younger B");
        tick();
        start_read(ScalarVerify);take_r(ScalarVerify,0);
        need(scalar_read_while_b==1&&scalar_b_blocked()&&owed(Store1Write)&&backing[Final]==encode(merged),
             "original scalar readback did not return actual masked bytes under independent old WRITE debt");
        phase="held original scalar B stays stable when completed older original bulk B becomes eligible";
        allow[Store1Write]=true;
        until([&]{return d.profile_bvalid==3;},"actual older bulk B did not join already held actual scalar B");
        steps(hold);
        need(both_b_hold>=hold&&held_b&&held_b->job==ScalarStore&&!wstate[BulkStore].done,
             "both original completed Bs did not exercise true held arbitration");
        take_b(ScalarStore);
        phase="actual bulk response still owns the identical ID through B edge; next scalar local reject can then take";
        offer_aw(BadScalarWrite);offer_w(BadScalarWrite,0);steps(hold);
        take_b(BulkStore);
        need(b_turnover_edge==1&&!wstate[BadScalarWrite].admitted&&aw_offer==BadScalarWrite&&w_offer&&
             w_offer->job==BadScalarWrite&&!d.scalar_w_buffer_valid,
             "same full ID took before the actual original B retirement edge");
        until([&]{return wstate[BadScalarWrite].admitted;},"same full ID could not reuse free real scalar engine after B");
        take_b(BadScalarWrite);

""")
between("        offer_aw(BadScalarWrite);\n        until(","        need(rejected_r==3",
        "")
edit("!held_r&&!held_b&&!ar_offer&&!aw_offer&&!w_offer&&!writer_owner&&!read_mask()&&",
     "!held_r&&!held_b&&!ar_offer&&!aw_offer&&!w_offer&&!write_mask()&&w_expected.empty()&&!read_mask()&&")
edit("scalar_phy_hold==hold&&scalar_b_hold_aw>=hold&&scalar_read_while_b==1&&b_turnover_edge==1&&",
     "scalar_phy_hold==hold&&both_b_hold>=hold&&scalar_read_while_b==1&&b_turnover_edge==1&&\n"
     "             ordered_w_wait==hold&&ordered_w_release_edge>0&&scalar_before_bulk_b==1&&exact_b_reuse==1&&")
edit("<<\" scalar_b_blocks_aw_w=\"<<scalar_b_hold_aw<<\" scalar_r_under_b=\"<<scalar_read_while_b",
     "<<\" both_b_held=\"<<both_b_hold<<\" scalar_r_under_b=\"<<scalar_read_while_b\n"
     "                 <<\" ordered_w_wait=\"<<ordered_w_wait<<\" ordered_w_release_edge=\"<<ordered_w_release_edge<<\" scalar_b_before_bulk=\"<<scalar_before_bulk_b\n"
     "                 <<\" exact_b_reuse=\"<<exact_b_reuse")
edit("offer_w(ScalarStore,0);steps(4);\n        d.media_format=rs_format;",
     "offer_w(BulkStore,0);steps(4);\n        d.media_format=rs_format;")
edit("!d.scalar_w_buffer_valid&&w_offer&&w_offer->job==ScalarStore,\n             \"post-mount",
     "!d.scalar_w_buffer_valid&&w_offer&&w_offer->job==BulkStore,\n             \"post-mount")
edit("!read_mask()&&!writer_owner&&!phy_reads", "!read_mask()&&!write_mask()&&w_expected.empty()&&!phy_reads")
edit('std::cout<<"PASS '+OLD+'_','std::cout<<"PASS '+NEW+'_')
edit('std::cerr<<"FAIL '+OLD+'_top','std::cerr<<"FAIL '+NEW+'_top')
if "writer_owner" in s or "scalar_b_hold_aw" in s:raise ValueError("single-writer oracle remains")
inverse=s
for a,b in reversed(edits):
    # Only one edit drops a section, using its original following verified anchor.
    if not b:
        marker="        need(rejected_r==3"
        if inverse.count(marker)!=1:raise ValueError("absent local reject inverse")
        inverse=inverse.replace(marker,a+marker,1)
        continue
    if inverse.count(b)!=1:raise ValueError("ambiguous inverse: "+b[:120])
    inverse=inverse.replace(b,a,1)
if inverse!=original:raise ValueError("P107 C++ inverse failed")
if o.check:
    if o.output.read_bytes()!=s.encode():raise ValueError("actual generated oracle drift")
else:
    with o.output.open("xb") as f:f.write(s.encode())
print(json.dumps({"exact_old_sha256":SRC,"output_sha256":sha256(s.encode()).hexdigest(),
                  "edit_count":len(edits),"inverse":True},sort_keys=True))
