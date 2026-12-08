#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the P83 AXI board oracle and pinned P82 RS1 reference onto P90."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

AXI_NAME = "tb_hbm3e_axi_banked_guarded_secded_patrol_top.cpp"
AXI_SHA256 = "b48d1954bf426be058a44c269e4e250defc4fbdd8ddb5aacee2ad1659b42199d"
RS_NAME = "tb_hbm3e_banked_guarded_rs_patrol_service.cpp"
RS_SHA256 = "1ae57b050e0014cac80cd60a7daa251d5e5d65eaff4bccda9f26a18c143ff4b0"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_patrol_top.cpp"
OUTPUT_SHA256 = "6d26b59d63c4cf82219fabb1f9683f1e40d99e65be35746e9a252db723d85522"
OUTPUT_BYTES = 43756


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected exact P83 C++ anchor: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def section(t: str, first: str, after: str, new: str) -> str:
    if t.count(first) != 1 or t.count(after) != 1:
        raise ValueError(f"nonunique exact section: {first!r}, {after!r}")
    a, b = t.index(first), t.index(after)
    if a >= b:
        raise ValueError(f"invalid section order: {first!r}, {after!r}")
    return t[:a] + new + t[b:]


GEOMETRY = r"""constexpr unsigned lanes=4, reader=1, writer=0, first_patrol=2;
constexpr unsigned repair_lane=1, peer_lane=3, patrol_tag=0xa6, rs_format=1;
constexpr unsigned run_mask=(1u<<repair_lane)|(1u<<peer_lane);
constexpr Addr base=0x80004000ULL, y_addr=0xa2136400ULL;
constexpr std::uint64_t patch_mask=0x8140002080030201ULL;
constexpr unsigned okay=0, slverr=2, read=0, write=1, scrub=2;
enum Image { X, P, Q, Y, Bad, Peer, Images };
constexpr std::array<Addr,Images> address{base+64,base+128,base+192,y_addr,0x90004fc0ULL,0x90002dc0ULL};
constexpr unsigned lane(Image i) {return unsigned((address[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(address[i]>>8);}
constexpr unsigned lane_addr(Image i) {return local(i)*64;}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
static_assert(lane(X)==1 && lane(P)==2 && lane(Q)==3 && lane(Y)==0 && lane(Bad)==3 && lane(Peer)==3);
static_assert(lane_addr(X)==0x20001000 && local(Q)!=local(Bad) && local(Q)!=local(Peer) &&
              local(Bad)!=local(Peer) && patch_mask && patch_mask!=~std::uint64_t(0));
enum RDJob { Burst, PostB, Uncorrectable, Reads };
enum WRJob { Patch, Writes };
struct Tx {Addr addr; unsigned id, count, status;};
constexpr std::array<Tx,Reads> rtx{{
    {address[X],0x93,3,okay},{address[Y],0x47,1,okay},{address[Bad],0xfe,1,slverr}
}};
constexpr std::array<Tx,Writes> wtx{{{address[Y],0x35,1,okay}}};
enum Event { ScrubRD, RepairWR, XRead, PRead, QRead, YOld, YWR, YRead, PeerScrub, BadRead, Events };
struct Media {Image image; bool wr, corrected, error;};
constexpr std::array<Media,Events> media{{
    {X,false,true,false},{X,true,false,false},{X,false,false,false},
    {P,false,false,false},{Q,false,false,false},{Y,false,true,false},{Y,true,false,false},
    {Y,false,false,false},{Peer,false,false,false},{Bad,false,false,true}
}};
constexpr std::array<Event,3> read_cas{XRead,PRead,QRead};
constexpr std::array<std::array<Event,3>,lanes> lane_order{{
    {YOld,YWR,YRead},{ScrubRD,RepairWR,XRead},{PRead},{PeerScrub,QRead,BadRead}
}};
constexpr std::array<unsigned,lanes> lane_len{3,3,1,3};
enum Command : unsigned { Act, Pre, Rd, Wr, Ref };

"""


DATA_FUNCS = r"""    bool owed(Event x) const {
        const auto& f=live[lane(media[x].image)];
        return f&&f->kind==x&&f->token&&!f->phy_paid;
    }
    bool repair_held() const {return owed(RepairWR)&&!release_repair;}
    const Beat& value(Event x) const {
        if(x==YWR||x==YRead)return merged;
        return payload[media[x].image];
    }
    const Code& write_code(Event x) const {return x==YWR?merged_code:clean[X];}
    const Beat& wdata(WRJob) const {return patch;}
    static std::uint64_t strobe(WRJob) {return patch_mask;}
    static Event read_event(RDJob j,unsigned i) {
        return j==Burst?read_cas[i]:(j==PostB?YRead:BadRead);
    }
    static Event write_event(WRJob) {return YWR;}
    void seed() {
        Beat known{};
        for(unsigned i=0;i<known.size();++i)known[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchor=encode(known);
        need(std::equal(parity.begin(),parity.end(),anchor.begin()+64),"independent RS1 parity orientation changed");
        for(unsigned i=0;i<Images;++i){
            payload[i]=pattern(0x17+19*i);clean[i]=encode(payload[i]);backing[i]=clean[i];
            for(unsigned j=0;j<i;++j)need(clean[i]!=clean[j]&&address[i]!=address[j],"fixture aliased two physical backings");
        }
        backing[X][0]^=0xa1;backing[X][1]^=0x13; // One symbol in each interleave.
        backing[Y][34]^=0x81;backing[Y][51]^=0x2d; // Correct both old symbols before merging.
        backing[Bad][0]^=4;backing[Bad][10]^=1; // Known same-interleave UE.
        initial=backing;
        for(unsigned i=0;i<64;++i){
            patch[i]=payload[Y][i]^Byte(1+(19*i)%255);
            merged[i]=bit(patch_mask,i)?patch[i]:payload[Y][i];
            need((merged[i]!=payload[Y][i])==bit(patch_mask,i),"weak repaired-old-data WSTRB evidence");
        }
        merged_code=encode(merged);
        need(backing[X]!=clean[X]&&backing[Y]!=clean[Y]&&backing[Bad]!=clean[Bad]&&merged_code!=backing[Y]
             &&!bit(patch_mask,34)&&!bit(patch_mask,51),"old corrected bits or UE did not create an observable difference");
    }
"""


PATROL = r"""    void check_patrol() {
        for(unsigned l=0;l<lanes;++l){
            auto& p=patrol_state[l];
            if(bit(d.patrol_reserve_fire,l)){
                need(bit(run_mask,l)&&p.opened&&!p.reserved,"actual patrol reserved before admission or in unrelated lane");
                p.reserved=true;
            }
            if(bit(d.patrol_guard_return,l)){
                const bool repair=l==repair_lane;
                need(bit(run_mask,l)&&p.guard_tag==unsigned(d.patrol_guard_tag[l])&&!p.raw_paid
                     &&d.patrol_guard_op[l]==scrub&&bit(d.patrol_guard_zero,l)
                     &&bit(d.patrol_guard_corrected,l)==repair&&!bit(d.patrol_guard_error,l)
                     &&terminal[repair?RepairWR:PeerScrub],
                     "patrol return lacked exact lane-local owner, media payment or correction witnesses");
                if(!repair)need(repair_held(),"independent clean patrol did not retire during old repair debt");
                p.raw_paid=true;
            }
            if(p.held)need(bit(d.patrol_rsp_valid,l),"backpressured lane-local patrol receipt was withdrawn");
            if(!bit(d.patrol_rsp_valid,l))continue;
            const bool repair=l==repair_lane;
            const std::array<unsigned,10> receipt{
                d.patrol_rsp_tag[l],d.patrol_rsp_status[l],d.patrol_rsp_next_addr[l],
                d.patrol_rsp_attempted[l],d.patrol_rsp_clean[l],d.patrol_rsp_repaired[l],
                unsigned(bit(d.patrol_rsp_failed_valid,l)),d.patrol_rsp_failed_addr[l],
                d.patrol_rsp_port_status[l],d.patrol_rsp_elapsed_cycles[l]};
            const auto end=lane_addr(repair?X:Peer)+64;
            need(bit(run_mask,l)&&p.raw_paid&&!p.retired&&
                 receipt==std::array<unsigned,10>{patrol_tag,0,end,1,unsigned(!repair),unsigned(repair),0,0,0,receipt[9]}&&
                 receipt[9]>0&&receipt[9]<1200,"typed local patrol receipt lost tag, cursor, counts or timing");
            if(p.held)need(receipt==*p.held,"held typed patrol fields changed");
            if(bit(d.patrol_rsp_ready,l)){p.retired=true;p.held.reset();}
            else {++p.held_edges;p.held=receipt;}
        }
    }

"""

RUNNERS = r"""    void check_closed() {
        need(!d.s_awready&&!d.s_wready&&!d.s_arready&&!d.s_bvalid&&!d.s_rvalid
             &&!d.writer_aw_offer&&!d.writer_w_offer&&!d.reader_ar_offer
             &&!d.writer_aw_take&&!d.writer_w_take&&!d.reader_ar_take&&!d.reader_r_take
             &&!d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid
             &&!d.patrol_run_ready&&!d.patrol_ctrl_ready&&!d.patrol_run_fire&&!d.patrol_reserve_fire
             &&!d.patrol_busy&&!d.patrol_rsp_valid&&!d.patrol_guard_return,
             "closed format leaked an actual child AXI or patrol admission, valid offer, or invented result");
        for(unsigned l=0;l<lanes;++l) {
            need(!d.lane_guard_valid[l]&&!d.lane_guard_fire[l],"closed format let a guard client reach a real lane");
            if(bit(d.phy_cmd_valid,l))need(d.phy_cmd_op[l]!=Rd&&d.phy_cmd_op[l]!=Wr,
                                         "closed format emitted a physical demand CAS");
        }
    }
    void check_format() {
        need(d.storage_format==rs_format,"opt-in RS wrapper changed direct storage format");
        need(bool(d.media_open)==(format_count==1&&!wrong_case)
             &&bool(d.media_format_fault)==(format_count==1&&wrong_case)
             &&bool(d.media_format_ready)==!format_count,
             "mount changed before/without its exact first format edge or reopened");
        if(!d.media_open)check_closed();
        if(d.media_format_valid&&d.media_format_ready) {
            need(!format_count&&d.media_format==(wrong_case?0u:rs_format),"wrong or repeated actual format transfer");
            ++format_count;
        }
    }
    void tick() {
        need(cycle<5000,"bounded RS AXI witness exhausted");
        d.clk=0; drive_phy(); d.eval();
        need(!d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault
             &&!d.router_protocol_fault&&!d.patrol_control_fault&&!d.patrol_protocol_fault
             &&!d.axi_write_protocol_fault&&!d.axi_read_protocol_fault&&!d.axi_read_corrected_pulse,
             "AXI read correction/patrol/transport diagnostics escaped their expected owners");
        check_format();
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)
             &&bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)
             &&bool(d.reader_ar_offer)==bool(d.media_open&&d.s_arvalid)
             &&bool(d.writer_aw_take)==bool(d.s_awvalid&&d.s_awready)
             &&bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready)
             &&bool(d.reader_ar_take)==bool(d.s_arvalid&&d.s_arready)
             &&bool(d.reader_r_take)==bool(d.s_rvalid&&d.s_rready)
             &&d.patrol_run_fire==(d.patrol_run_valid&d.patrol_run_ready),
             "external format fence did not match actual leaf acceptance/gating");
        if(active_r)need(!d.s_arready&&!d.axi_read_drained,"read engine drained before all ordered host R");
        if(repair_held()&&rs[Burst].ticket[0].guard) {
            need(!bit(d.lane_native_req_valid,repair_lane)&&!d.s_rvalid
                 &&!bit(d.patrol_rsp_valid,repair_lane)&&backing[X]==initial[X],
                 "real accepted same-beat READ bypassed the matching old repair write");
            ++queued_x;
        }
        if(repair_held()&&rs[Burst].ticket[1].paid) {
            need(rs[Burst].issued==2&&rs[Burst].returned==0&&!bit(d.bridge_req_valid,reader),
                 "younger actual read response released a third credit without ordered host R");
            ++full_credit;
        }
        if(owed(YWR)&&!release_y) {
            need(!d.s_bvalid&&backing[Y]==initial[Y]&&repair_held(),"B/storage advanced before actual held masked WRITE");
            ++held_y;
        }
        check_adapter();check_public_results();check_admissions();check_native();check_phy();check_patrol();
        const bool clear_ar=d.s_arvalid&&d.s_arready,clear_aw=d.s_awvalid&&d.s_awready;
        const bool clear_format=d.media_format_valid&&d.media_format_ready;
        const unsigned clear_pat=d.patrol_run_valid&d.patrol_run_ready;
        check_host_requests();
        d.clk=1;d.eval();++cycle;
        d.clk=0;
        if(clear_ar)d.s_arvalid=0;
        if(clear_aw)d.s_awvalid=0;
        if(clear_format)d.media_format_valid=0;
        d.patrol_run_valid&=~clear_pat;
        d.eval();
    }
    void offer_run(unsigned l,Image i) {
        need(l==lane(i)&&!bit(d.patrol_run_valid,l)&&!patrol_state[l].opened,"patrol offer in an occupied lane");
        d.patrol_run_tag[l]=patrol_tag;d.patrol_run_start_addr[l]=lane_addr(i);
        d.patrol_run_end_addr[l]=lane_addr(i)+64;
        d.patrol_run_max_attempts[l]=1;d.patrol_run_max_cycles[l]=1200;d.patrol_run_gap_cycles[l]=1;
        d.patrol_run_valid|=1u<<l;
    }
    void early_w() {
        d.s_wvalid=1;d.s_wlast=1;d.s_wstrb=patch_mask;pack(d.s_wdata,patch);
    }
    void wrong_mount() {
        phase="wrong first actual declaration, held AW/early W/AR/patrol, no data";
        launch(Burst);early_w();offer_run(repair_lane,X);
        need(!aw_offer,"initial AW is already occupied");
        aw_offer=Patch;d.s_awvalid=1;d.s_awaddr=wtx[Patch].addr;d.s_awid=wtx[Patch].id;d.s_awlen=0;
        d.s_bready=1;d.s_rready=1;
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first format never paid its unique sticky failure");
        d.media_format=rs_format;d.media_format_valid=1; // A distinct correct offer, never accepted.
        until([&]{return closed_refs[0]&&closed_refs[1]&&closed_refs[2]&&closed_refs[3];},
              "wrong binding blocked actual peer REF commands");
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_format_fault&&!d.media_format_ready&&!d.media_open
             &&d.media_format_valid&&d.media_format==rs_format&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid
             &&d.s_awaddr==wtx[Patch].addr&&d.s_awid==wtx[Patch].id&&d.s_awlen==0&&d.s_wlast
             &&d.s_wstrb==patch_mask&&unpack<64>(d.s_wdata)==patch
             &&d.s_araddr==rtx[Burst].addr&&d.s_arid==rtx[Burst].id&&d.s_arlen==2
             &&d.patrol_run_valid==(1u<<repair_lane)&&d.patrol_run_tag[repair_lane]==patrol_tag
             &&d.patrol_run_start_addr[repair_lane]==lane_addr(X)&&d.patrol_run_end_addr[repair_lane]==lane_addr(X)+64
             &&aw_offer==Patch&&ar_offer==Burst&&!aw_total&&!w_total&&!b_total&&!ar_total&&!r_total
             &&!lower_w&&!lower_r&&!guard_admits&&!rd&&!wr&&!native_terms&&!phy_terms&&backing==initial,
             "wrong first mount spent a held offer, fabricated a result, or changed modeled storage");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_patrol_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" format_fault="<<unsigned(d.media_format_fault)
                 <<" aw="<<aw_total<<" w="<<w_total<<" ar="<<ar_total<<" b="<<b_total<<" r="<<r_total
                 <<" lane_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr
                 <<" closed_ref0="<<closed_refs[0]<<" closed_ref1="<<closed_refs[1]
                 <<" closed_ref2="<<closed_refs[2]<<" closed_ref3="<<closed_refs[3]<<'\n';
        // No denied producer withdraws a real asserted VALID at the tail.
    }
    void mounted() {
        phase="correct registered format and actual held lane1 RS repair";
        offer_run(repair_lane,X);
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"correct format did not open on its registered edge");
        until([&]{return repair_held();},"real RS1 lane1 repaired WRITE never became owed");
        phase="older lane1 repair held, independent lane0 RMW and younger lane2 AXI read";
        offer_run(peer_lane,Peer);launch(Burst);early_w();
        for(unsigned n=0;n<6;++n){
            tick();
            need(d.s_wvalid&&d.writer_w_offer&&!d.s_wready&&!d.writer_w_take&&!d.s_bvalid&&!d.s_awvalid&&!w_total,
                 "early literal W did not remain unaccepted without a real AW owner");
            ++early_w_hold;
        }
        launch(Patch);
        until([&]{return rs[Burst].ticket[1].paid&&owed(YWR)&&bit(d.patrol_rsp_valid,peer_lane);},
              "young lane2 read, held lane0 write and independent lane3 patrol did not all materialize");
        for(unsigned n=0;n<9;++n)tick();
        release_y=true;
        until([&]{return d.s_bvalid;},"paid actual lane0 masked WRITE did not expose B");
        for(unsigned n=0;n<7;++n)tick();
        take_B(Patch);
        until([&]{return peer_refs[0]&&peer_refs[2]&&peer_refs[3];},"healthy peer REF did not overlap old repair");
        need(younger_before_repair==1&&b_before_repair==1&&rmw_correction==1
             &&full_credit>=9&&queued_x>=9&&held_y>=9&&rs[Burst].issued==2&&rs[Burst].ticket[0].guard
             &&backing[Y]==merged_code&&backing[X]==initial[X],
             "independent peer receipts, masked merge, same-beat wait or two live credits not observed");
        launch(PostB);
        phase="matching repair ack, retained two read credits, independent patrol result sinks";
        release_repair=true;
        until([&]{return d.s_rvalid&&((d.patrol_rsp_valid&run_mask)==run_mask);},"repair ACK did not expose both actual typed sinks and ordered head");
        for(unsigned n=0;n<11;++n)tick();
        need(ar_offer==PostB&&!rs[PostB].opened&&held_head>=11
             &&patrol_state[repair_lane].held_edges>=11&&patrol_state[peer_lane].held_edges>=11,
             "held ordered head or one lane-local result failed to preserve its independent ownership");
        d.patrol_rsp_ready=1u<<repair_lane;tick();d.patrol_rsp_ready=0;
        need(patrol_state[repair_lane].retired&&!patrol_state[peer_lane].retired&&bit(d.patrol_rsp_valid,peer_lane),
             "real lane1 result retirement wrongly spent the held same-tag lane3 result");
        take_R(Burst);
        until([&]{return active_r==PostB;},"fresh held post-B AR did not accept after ordered R drain");
        take_R(PostB);
        d.patrol_rsp_ready=1u<<peer_lane;tick();d.patrol_rsp_ready=0;
        need(patrol_state[peer_lane].retired&&backing[X]==clean[X]&&backing[Y]==merged_code,
             "actual ordered readback lost repaired and merged data or did not drain peer receipt");
        phase="known actual same-interleave lane3 uncorrectable read, zero SLVERR and no rewrite";
        launch(Uncorrectable);
        until([&]{return active_r==Uncorrectable&&d.s_rvalid;},"independent uncorrectable backing did not reach typed AXI error");
        for(unsigned n=0;n<7;++n)tick();
        take_R(Uncorrectable);
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_open&&!d.media_format_fault&&!d.media_format_valid
             &&cursor==lane_len&&ar_total==3&&r_total==5&&aw_total==1&&w_total==1&&b_total==1
             &&lower_r==5&&lower_w==1&&guard_admits==8&&native_terms==Events&&rd==8&&wr==2&&phy_terms==Events
             &&ue_r==1&&rmw_correction==1&&early_w_hold==6&&held_ar>=11
             &&d.axi_read_drained&&!d.s_rvalid&&!d.s_bvalid&&!d.patrol_rsp_valid,
             "mounted RS/AXI counts, true failure or ordered terminal did not close");
        for(unsigned x=0;x<Events;++x)need(cas[x]&&phy_paid[x]&&terminal[x],"unpaid physical/native event");
        for(unsigned l=0;l<lanes;++l)need(!live[l],"stranded lane-local transport");
        for(unsigned i=0;i<Images;++i)
            need(backing[i]==(i==Y?merged_code:i==Bad?initial[Bad]:clean[i]),
                 "unexpected rewrite, incomplete exact masked merge, aliased or corrupted clean backing");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_patrol_mounted checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" aw="<<aw_total<<" w="<<w_total<<" b="<<b_total
                 <<" ar="<<ar_total<<" r="<<r_total<<" lane_admits="<<guard_admits
                 <<" native_returns="<<native_terms<<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms
                 <<" younger_before_repair="<<younger_before_repair<<" b_before_repair="<<b_before_repair
                 <<" accepted_same_beat_wait="<<queued_x<<" full_credit_hold="<<full_credit
                 <<" head_hold="<<held_head<<" next_ar_hold="<<held_ar<<" masked_wr_hold="<<held_y
                 <<" early_w_hold="<<early_w_hold<<" rmw_corrected_pulses="<<rmw_correction<<" ue_r="<<ue_r
                 <<" patrol1_hold="<<patrol_state[repair_lane].held_edges<<" patrol3_hold="<<patrol_state[peer_lane].held_edges
                 <<" peer0_ref="<<peer_refs[0]<<" peer2_ref="<<peer_refs[2]<<" peer3_ref="<<peer_refs[3]<<'\n';
    }
public:
    explicit Bench(bool wrong): wrong_case(wrong) {}
    void run() {
        seed();reset();
        if(wrong_case)wrong_mount();
        else mounted();
        d.final();
    }
};
} // namespace

int main(int argc,char** argv) {
    bool wrong=false;
    if(argc==2&&std::string(argv[1])=="--wrong-first")wrong=true;
    else if(argc!=1){
        std::cerr<<"usage: "<<argv[0]<<" [--wrong-first]\n";return 2;
    }
    Verilated::commandArgs(argc,argv);
    try {Bench b(wrong);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL hbm3e_axi_banked_guarded_rs_patrol_top "<<e.what()<<'\n';return 1;
    }
}
"""

FIELDS = r"""    Vtb_hbm3e_axi_banked_guarded_rs_patrol_top d;
    const bool wrong_case;
    std::array<Beat,Images> payload{};
    std::array<Code,Images> clean{},backing{},initial{};
    Beat patch{},merged{};
    Code merged_code{};
    std::array<ReadState,Reads> rs{};
    std::array<WriteState,Writes> ws{};
    std::optional<RDJob> ar_offer,active_r;
    std::optional<WRJob> aw_offer,active_w;
    std::array<std::optional<Flight>,lanes> live{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> cursor{},peer_refs{},closed_refs{};
    std::array<bool,Events> cas{},phy_paid{},terminal{};
    struct PatrolState {
        bool opened=false,reserved=false,raw_paid=false,retired=false;
        std::optional<unsigned> guard_tag;
        std::optional<std::array<unsigned,10>> held;
        unsigned held_edges=0;
    };
    std::array<PatrolState,lanes> patrol_state{};
    bool release_repair=false,release_y=false,held_r=false,held_b=false;
    unsigned cycle=0,checks=0,format_count=0,ar_total=0,r_total=0,aw_total=0,w_total=0,b_total=0;
    unsigned lower_r=0,lower_w=0,guard_admits=0,native_terms=0,rd=0,wr=0,phy_terms=0;
    unsigned younger_before_repair=0,b_before_repair=0,queued_x=0,full_credit=0;
    unsigned held_head=0,held_ar=0,held_y=0,ue_r=0,rmw_correction=0,early_w_hold=0;
"""


GUARD_OWNS = r"""    bool guard_owns(Event x) const {
        switch(x) {
            case ScrubRD: return patrol_state[repair_lane].guard_tag.has_value();
            case RepairWR: return patrol_state[repair_lane].guard_tag && terminal[ScrubRD];
            case XRead: return rs[Burst].ticket[0].guard && terminal[RepairWR];
            case PRead: return rs[Burst].ticket[1].guard;
            case QRead: return rs[Burst].ticket[2].guard && rs[Burst].returned>=1;
            case YOld: return ws[Patch].ticket.guard;
            case YWR: return ws[Patch].ticket.guard && terminal[YOld];
            case YRead: return rs[PostB].ticket[0].guard && ws[Patch].b_paid && rs[Burst].returned==3;
            case PeerScrub: return patrol_state[peer_lane].guard_tag.has_value() && repair_held();
            case BadRead: return rs[Uncorrectable].ticket[0].guard && rs[PostB].returned==1;
            default: return false;
        }
    }
"""


def project(axi: bytes, rs: bytes) -> bytes:
    if hashlib.sha256(axi).hexdigest() != AXI_SHA256:
        raise ValueError("expected exact P83 AXI driver bytes")
    if hashlib.sha256(rs).hexdigest() != RS_SHA256:
        raise ValueError("expected exact P82 independent RS driver bytes")
    source = rs.decode("utf-8", errors="strict")
    begin, end = "// Independent parity oracle:", "Data pattern(unsigned seed)"
    if source.count(begin) != 1 or source.count(end) != 1:
        raise ValueError("nonunique P82 independent GF section")
    oracle = source[source.index(begin):source.index(end)]
    oracle = swap(oracle, "const Data& data", "const Beat& data")
    t = axi.decode("utf-8", errors="strict")
    t = swap(t, "hbm3e_axi_banked_guarded_secded_patrol_top", "hbm3e_axi_banked_guarded_rs_patrol_top", 4)
    t = swap(t, "#include <array>", "#include <algorithm>\n#include <array>")
    t = section(t, "constexpr unsigned lanes=", "template<class Wide,std::size_t N>", GEOMETRY)
    t = section(t, "// Independent extended Hamming reference:", "struct Ticket {", oracle)
    t = section(t, "    Vtb_hbm3e_axi_banked_guarded_rs_patrol_top d;", '    const char* phase="reset";', FIELDS)
    t = section(t, "    bool owed(Event x) const {", "    void reset() {", DATA_FUNCS)
    t = swap(t, "        d.clk=0; d.reset=1;\n",
             "        d.clk=0; d.reset=1;\n        d.media_format_valid=0;d.media_format=0;\n")
    t = swap(t, "        d.phy_cmd_ready=0; d.phy_cpl_valid=d.phy_cpl_error=0;",
             "        d.phy_cmd_ready=0; d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;")
    t = swap(t, '        need(d.axi_read_drained&&d.s_arready&&d.s_awready&&!d.s_rvalid&&!d.s_bvalid,'
                '"independent directions did not reset empty");',
             """        need(d.axi_read_drained&&!d.media_open&&d.media_format_ready&&!d.media_format_fault
             &&!d.s_arready&&!d.s_awready&&!d.s_wready&&!d.s_rvalid&&!d.s_bvalid,"format gate did not reset closed and empty");""")
    t = swap(t, """            if(legal)
                need(s.ticket[i].paid&&terminal[read_event(j,i)],"R was published before its real ordered guard/native terminal");""",
             """            need(s.ticket[i].paid&&terminal[read_event(j,i)]
                 &&(!legal)==media[read_event(j,i)].error,"typed R was published without exact real ordered native payment");""")
    t = swap(t, "                if(!legal) ++rejected_r;", "                if(!legal) ++ue_r;")
    t = swap(t, "                if(t.status!=okay) ++rejected_b;\n", "")
    t = swap(t, """    void check_adapter() {
        if(bit(d.bridge_req_valid,reader)) {
            need(active_r&&rtx[*active_r].status==okay,"rejected AR emitted a native demand offer");""",
             """    void check_adapter() {
        const bool corrected_write=bit(d.bridge_rsp_fire,writer)&&d.bridge_rsp_op[writer]==write
                                  &&bit(d.bridge_rsp_corrected,writer)&&!bit(d.bridge_rsp_error,writer);
        need(bool(d.axi_rmw_corrected_pulse)==corrected_write,
             "masked RMW correction pulse not the real accepted lower WRITE result");
        if(d.axi_rmw_corrected_pulse)++rmw_correction;
        if(bit(d.bridge_req_valid,reader)) {
            need(active_r.has_value(),"unowned AR emitted a native demand offer");""")
    t = swap(t, """                 d.bridge_rsp_op[reader]==read && !bit(d.bridge_rsp_error|d.bridge_rsp_corrected,reader) &&
                 unpack<64>(d.bridge_rsp_data[reader])==value(read_event(j,i)),""",
             """                 d.bridge_rsp_op[reader]==read && !bit(d.bridge_rsp_corrected,reader)
                 &&bit(d.bridge_rsp_error,reader)==media[read_event(j,i)].error
                 &&unpack<64>(d.bridge_rsp_data[reader])==(media[read_event(j,i)].error?Beat{}:value(read_event(j,i))),""")
    t = swap(t, """                 d.bridge_rsp_op[writer]==write && !bit(d.bridge_rsp_error|d.bridge_rsp_corrected,writer) &&""",
             """                 d.bridge_rsp_op[writer]==write && !bit(d.bridge_rsp_error,writer) && bit(d.bridge_rsp_corrected,writer) &&""")
    t = swap(t, """                    need(c==patrol&&l==0&&patrol_opened&&!scrub_tag&&op==scrub&&b==local(X),
                         "unsolicited patrol ingress or wrong normalized stripe");
                    scrub_tag=tag;""",
             """                    auto& p=patrol_state[l];
                    need(c==first_patrol+l&&bit(run_mask,l)&&p.opened&&p.reserved&&!p.guard_tag
                         &&op==scrub&&b==local(l==repair_lane?X:Peer),
                         "unsolicited patrol ingress or wrong client/local stripe");
                    p.guard_tag=tag;""")
    t = section(t, "    bool guard_owns(Event x) const {", "    void check_native() {", GUARD_OWNS)
    t = swap(t, """                     bit(d.lane_native_rsp_corrected,l)==m.corrected&&!bit(d.lane_native_rsp_error,l)&&
                     unpack<64>(d.lane_native_rsp_data[l])==(m.wr?Beat{}:value(x)),""",
             """                     bit(d.lane_native_rsp_corrected,l)==m.corrected&&bit(d.lane_native_rsp_error,l)==m.error&&
                     unpack<64>(d.lane_native_rsp_data[l])==((m.wr||m.error)?Beat{}:value(x)),""")
    t = swap(t, "d.phy_cmd_ready=15; d.phy_cpl_valid=d.phy_cpl_error=0;",
             "d.phy_cmd_ready=15; d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;")
    t = swap(t, "            d.phy_cpl_valid|=1u<<l; d.phy_cpl_token[l]=*f.token;",
             """            d.phy_cpl_valid|=1u<<l; d.phy_cpl_token[l]=*f.token;
            if(media[x].wr)d.phy_cpl_write|=1u<<l;""")
    t = swap(t, "direction or SECDED codeword", "direction or independent RS1 codeword")
    t = swap(t, "if(x==PRead||x==YOld||x==YWR)", "if(x==PRead||x==YOld||x==YWR||x==PeerScrub)")
    t = swap(t, """                    else {need(!row,"accepted REF with open bank"); if(l!=0&&repair_held()) ++peer_refs[l];}""",
             """                    else {
                        need(!row,"accepted REF with open bank");
                        if(d.media_format_fault&&!d.media_open)++closed_refs[l];
                        if(l!=repair_lane&&repair_held())++peer_refs[l];
                    }""")
    t = swap(t, "&&d.phy_cpl_token[l]==*f.token&&!bit(d.phy_cpl_error,l)&&",
             "&&d.phy_cpl_token[l]==*f.token&&bit(d.phy_cpl_write,l)==m.wr&&!bit(d.phy_cpl_error,l)&&")
    t = section(t, "    void check_patrol() {", "    void check_host_requests() {", PATROL)
    t = swap(t, """        if(d.patrol_run_valid&d.patrol_run_ready) {
            need((d.patrol_run_valid&d.patrol_run_ready)==1&&!patrol_opened,"wrong trusted run acceptance");
            patrol_opened=true;
        }""", """        for(unsigned l=0;l<lanes;++l)if(bit(d.patrol_run_fire,l)) {
            auto& p=patrol_state[l]; const auto i=l==repair_lane?X:Peer;
            need(d.media_open&&bit(run_mask,l)&&!p.opened&&d.patrol_run_tag[l]==patrol_tag
                 &&d.patrol_run_start_addr[l]==lane_addr(i)&&d.patrol_run_end_addr[l]==lane_addr(i)+64
                 &&d.patrol_run_max_attempts[l]==1&&d.patrol_run_max_cycles[l]==1200&&d.patrol_run_gap_cycles[l]==1,
                 "actual lane-local patrol admission changed mount, interval or witness identity");
            p.opened=true;
        }""")
    marker = "    void tick() {\n"
    if t.count(marker) != 1:
        raise ValueError("missing exact P83 scenario tail")
    t = t[:t.index(marker)] + RUNNERS
    return t.encode("utf-8")


def derive(axi: bytes, rs: bytes) -> bytes:
    result = project(axi, rs)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P90 C++ differs from its sealed receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p83_cpp", type=Path, help=f"exact {AXI_NAME}")
    parser.add_argument("p82_cpp", type=Path, help=f"exact {RS_NAME}")
    parser.add_argument("out_dir", nargs="?", type=Path, help="new directory for one C++ driver")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p83_cpp.read_bytes(), args.p82_cpp.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as output:
            output.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
