// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_frame_pair_reader_mounted_rs_top.h"
#include "verilated.h"
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
using Byte=std::uint8_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned hold=8, frame_bytes=70;
constexpr std::uint32_t source_base=0x3080, source_end=0x3100, frame_base=0x3098;
constexpr unsigned slot=1, source_epoch=0x13572468, group_epoch=0x224;
constexpr unsigned rslot=6, rs_format=1;
constexpr std::array<std::uint64_t,2> masks{0xffffffffff000000ULL,0x000000003fffffffULL};
constexpr std::array<unsigned,2> nbytes{40,30}, lane_for{2,3};
enum Mode {Normal, UpperError, LowerError, CorrectedFinal, BadSpan, TransportAfterOffer};
enum Command {Act, Pre, Rd, Wr, Ref};
constexpr bool bit(unsigned v,unsigned i){return ((v>>i)&1u)!=0;}
constexpr unsigned base_beat(unsigned half){return (source_base>>6)+half;}
constexpr unsigned local_beat(unsigned half){return base_beat(half)>>2;}
constexpr unsigned request_tag(unsigned half){return ((group_epoch<<1)|half)&0xff;}
static_assert((base_beat(0)&3)==lane_for[0]&&(base_beat(1)&3)==lane_for[1]);
template<class W,class T>void pack(W& w,const T& d){
    for(unsigned i=0;i<d.size()/4;++i)
        w[i]=std::uint32_t(d[i*4])|(std::uint32_t(d[i*4+1])<<8)
            |(std::uint32_t(d[i*4+2])<<16)|(std::uint32_t(d[i*4+3])<<24);
}
template<class T,class W>T unpack(const W& w){
    T d{};
    for(unsigned i=0;i<d.size();++i)d[i]=Byte(w[i/4]>>(8*(i%4)));
    return d;
}
// Independent parity reference. Solve the four zero-syndrome conditions
// for each alternating byte lane instead of reusing the generator RTL.
Byte multiply(Byte a,Byte b){
    unsigned x=a,y=b,out=0;
    while(y){if(y&1)out^=x;y>>=1;x<<=1;if(x&0x100)x^=0x11d;}
    return Byte(out);
}
Byte power(Byte b,unsigned exponent){
    Byte value=1;
    while(exponent){if(exponent&1)value=multiply(value,b);b=multiply(b,b);exponent>>=1;}
    return value;
}
Code encode(const Beat& data){
    Code out{};for(unsigned b=0;b<data.size();++b)out[b]=data[b];
    for(unsigned part=0;part<2;++part){
        std::array<std::array<Byte,5>,4> system{};
        for(unsigned y=0;y<4;++y){
            const auto root=power(2,y+1);
            for(unsigned i=0;i<32;++i)system[y][4]^=multiply(data[2*i+part],power(root,35-i));
            for(unsigned x=0;x<4;++x)system[y][x]=power(root,3-x);
        }
        for(unsigned col=0;col<4;++col){
            unsigned p=col;
            while(p<4&&!system[p][col])++p;
            if(p==4)throw std::logic_error("singular independently assembled RS parity system");
            std::swap(system[p],system[col]);
            const auto inverse=power(system[col][col],254);
            for(unsigned x=col;x<5;++x)system[col][x]=multiply(system[col][x],inverse);
            for(unsigned y=0;y<4;++y)if(y!=col){
                const auto factor=system[y][col];
                for(unsigned x=col;x<5;++x)system[y][x]^=multiply(factor,system[col][x]);
            }
        }
        for(unsigned i=0;i<4;++i)out[64+2*i+part]=system[i][4];
    }
    return out;
}

struct LaneDebt {
    bool handed=false,guarded=false,request=false,physical=false,phy_paid=false,native_paid=false,received=false;
    unsigned lane_token=0,native_tag=0,due=0,received_cycle=0;
};
class Bench {
    VerilatedContext context;
    Vtb_dxa_v2_guarded_frame_pair_reader_mounted_rs_top d{&context};
    const Mode mode;
    std::array<Beat,2> data{};
    std::array<Code,2> backing{},reply{};
    std::array<LaneDebt,2> debt{};
    std::array<bool,2> allow{};
    std::array<std::array<std::optional<unsigned>,8>,4> open_row{};
    unsigned cycle=0,checks=0,mounts=0,accepted=0,physical=0,paid=0,stored=0;
    unsigned writes=0,guard_count=0,return_mask=0,delivered=0,prefix=0,corrected=0;
    unsigned second_while_first_owed=0,both_cas_before_pay=0,hold_before_older=0;
    unsigned hold_output=0,hold_receipt=0,hold_owed_after_error=0,refresh=0;
    const char* stage="reset and mount";
    void need(bool good,const char* why){
        ++checks;
        if(!good)throw std::runtime_error(std::string(stage)+": "+why+" at cycle "+std::to_string(cycle));
    }
    template<class Pred>void until(Pred p,const char* why){
        for(unsigned i=0;i<520;++i){if(p())return;tick();}
        need(p(),why);
    }
    bool expected_error(unsigned half)const{
        return (mode==UpperError&&half==1)||(mode==LowerError&&half==0);
    }
    bool expected_corrected(unsigned half)const{return mode==CorrectedFinal&&half==1;}
    unsigned expected_status()const{
        if(mode==BadSpan)return 1;
        if(mode==UpperError||mode==LowerError)return 2;
        if(mode==TransportAfterOffer)return 3;
        return 0;
    }
    unsigned expected_output(unsigned index)const{
        if(mode==BadSpan||mode==LowerError)return 2;
        if(mode==UpperError&&index>0)return 2;
        return index<2?index:2;
    }
    unsigned terminal_bytes()const{return mode==BadSpan||mode==LowerError?0:mode==UpperError?40:70;}
    unsigned guard_owned()const{
        return unsigned(debt[0].handed&&!debt[0].received)|(unsigned(debt[1].handed&&!debt[1].received)<<1);
    }
    void settle(){
        d.clk=0;d.phy_cpl_valid=0;d.phy_cpl_write=0;d.phy_cpl_error=0;
        for(unsigned lane=0;lane<4;++lane){d.phy_cpl_token[lane]=0;pack(d.phy_cpl_rcode[lane],Code{});}
        for(unsigned h=0;h<2;++h){
            const auto& t=debt[h];const auto lane=lane_for[h];
            if(allow[h]&&t.physical&&!t.phy_paid&&cycle>=t.due){
                d.phy_cpl_valid|=(1u<<lane);
                d.phy_cpl_token[lane]=t.lane_token;
                if(expected_error(h))d.phy_cpl_error|=(1u<<lane);
                else pack(d.phy_cpl_rcode[lane],reply[h]);
            }
        }
        d.eval();
    }
    void init(){
        context.assertOn(true);
        for(unsigned h=0;h<2;++h){
            for(unsigned b=0;b<64;++b)data[h][b]=Byte((b*0x53+h*0x83+0x41)^(b*b+0x13*h));
            backing[h]=encode(data[h]);
            reply[h]=backing[h];
        }
        if(mode==CorrectedFinal)reply[1][17]^=1;
        d.clk=0;d.reset=1;d.media_format_valid=0;d.media_format=rs_format;d.phy_cmd_ready=15;d.foreground_busy_hint=0;
        d.scope_lease_active=1;d.scope_transport_fault=0;d.scope_slot=slot;d.scope_source_epoch=source_epoch;
        d.scope_group_epoch=group_epoch;d.scope_source_base=source_base;d.scope_source_end=source_end;
        d.cmd_valid=d.out_ready=d.rsp_ready=0;
        d.cmd_frame_base=mode==BadSpan?source_end-1:frame_base;d.cmd_frame_bytes=mode==BadSpan?2:frame_bytes;
        for(unsigned i=0;i<4;++i){settle();d.clk=1;d.eval();d.clk=0;}
        d.reset=0;settle();
        need(!d.media_open&&d.media_format_ready&&!d.cmd_ready&&!d.active&&!d.owed_mask,"real cold mount not idle");
        d.media_format_valid=1;
        until([&]{return d.media_open;},"good RS1 declaration did not really open");
        need(mounts==1&&d.storage_format==rs_format&&!d.media_format_ready,"accepted format was not the mounted RS1 declaration");
    }
    void guard_requests(){
        need(d.owed_mask==guard_owned(),"reader debt was not tied to the previously sampled foreground request");
        need(d.fg_req_valid==(d.guard_req_valid?1u<<rslot:0)&&d.fg_rsp_ready==(d.guard_rsp_ready?1u<<rslot:0)
             &&!(d.fg_rsp_valid&0x3f)&&!d.fg_req_write&&(d.guard_rsp_valid==bit(d.fg_rsp_valid,rslot)),
             "any nonselected original foreground client saw actual demand or spent a reply");
        if(d.guard_req_valid){
            const unsigned h=unsigned(d.guard_req_beat==base_beat(1));
            auto& q=debt[h];
            need(mode!=BadSpan&&accepted==1&&!q.handed&&d.guard_req_beat==base_beat(h)&&d.guard_req_tag==request_tag(h)
                 &&d.fg_req_beat[rslot]==base_beat(h)&&d.fg_req_tag[rslot]==request_tag(h)
                 &&d.guard_req_op==0&&d.guard_req_strobe==0&&unpack<Beat>(d.guard_req_data)==Beat{},
                 "unowned/duplicated/mutated original c6 READ");
            if(d.guard_req_ready){
                need(bit(d.fg_req_ready,rslot),"first true leaf request did not pay real mounted c6");
                if(h==1){
                    need(debt[0].handed&&!debt[0].received,"second native debt was not concurrent with original first c6 debt");
                    ++second_while_first_owed;
                }
                q.handed=true;
            }
        }
    }
    void guard_responses(){
        if(d.guard_rsp_valid){
            unsigned h=unsigned(d.guard_rsp_tag==request_tag(1));
            auto& q=debt[h];
            need(q.handed&&q.native_paid&&!q.received&&d.guard_rsp_tag==request_tag(h)&&d.guard_rsp_op==0
                 &&d.guard_rsp_error==expected_error(h)&&d.guard_rsp_corrected==expected_corrected(h)
                 &&unpack<Beat>(d.guard_rsp_data)==(expected_error(h)?Beat{}:data[h]),
                 "authentic mounted c6 typed result had wrong earlier payment, stable data or tag");
            if(d.guard_rsp_ready){
                q.received=true;q.received_cycle=cycle;return_mask|=1u<<h;++stored;
            }
        }
    }
    void physical_edges(){
        for(unsigned l=0;l<4;++l){
            const bool live=l>=2;
            const unsigned h=live?l-2:0;
            auto& q=debt[h];
            const unsigned lane_fire=(d.lane_guard_fire>>(l*7))&0x7f;
            if(lane_fire){
                need(live&&lane_fire==(1u<<rslot)&&q.handed&&!q.guarded&&d.lane_guard_op[l][rslot]==0
                     &&d.lane_guard_beat[l][rslot]==local_beat(h)&&d.lane_guard_tag[l][rslot]==request_tag(h),
                     "real lane guard admission crossed client, stripe, operation or address");
                q.guarded=true;++guard_count;
            }
            if(bit(d.lane_native_req_fire,l)){
                need(live&&q.guarded&&!q.request&&!bit(d.lane_native_req_write,l)
                     &&d.lane_native_req_beat[l]==local_beat(h),"native READ did not originate from its exact prior lane grant");
                q.request=true;q.native_tag=d.lane_native_req_tag[l];
            }
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)){
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                need(bank<8&&op<=Ref,"unrecognized physical model command");
                auto& current=open_row[l][bank];
                if(op==Act){need(!current,"ACT reused an open bank");current=row;}
                else if(op==Pre){need(current.has_value(),"PRE without real ACT");current.reset();}
                else if(op==Ref){need(!current,"REF with open bank");++refresh;}
                else{
                    need(live&&q.request&&!q.physical&&op==Rd&&current==row&&(row*8+bank)*64+col==local_beat(h)
                         &&unpack<Code>(d.phy_cmd_wcode[l])==Code{},"invalid physical READ command/token/data");
                    q.physical=true;q.lane_token=d.phy_cmd_token[l];q.due=cycle+4;++physical;
                    if(physical==2){need(!debt[0].phy_paid&&!debt[1].phy_paid,"both real READ debts not concurrently physical");++both_cas_before_pay;}
                    if(op==Wr)++writes;
                }
            }
            if(bit(d.phy_cpl_valid,l)){
                need(live&&q.physical&&!q.phy_paid&&allow[h]&&cycle>=q.due&&bit(d.phy_cpl_ready,l)
                     &&d.phy_cpl_token[l]==q.lane_token&&bit(d.phy_cpl_error,l)==expected_error(h)
                     &&!bit(d.phy_cpl_write,l)&&unpack<Code>(d.phy_cpl_rcode[l])==(expected_error(h)?Code{}:reply[h]),
                     "model tried to pay unmatched physical READ or a changed codeword");
                q.phy_paid=true;++paid;
            }
            if(bit(d.lane_native_rsp_fire,l)){
                need(live&&q.phy_paid&&!q.native_paid&&!bit(d.lane_native_rsp_write,l)
                     &&d.lane_native_rsp_tag[l]==q.native_tag&&bit(d.lane_native_rsp_error,l)==expected_error(h)
                     &&bit(d.lane_native_rsp_corrected,l)==expected_corrected(h),
                     "real native return changed matched lane token, typed error or correction");
                q.native_paid=true;
            }
        }
    }
    void frame_edges(){
        if(d.cmd_valid&&d.cmd_ready){need(accepted==0&&!d.active&&!d.owed_mask,"frame was double booked");++accepted;}
        if(d.out_valid){
            const unsigned h=expected_output(delivered);
            need(h<2&&debt[h].received&&!expected_error(h)&&!d.rsp_valid&&d.out_beat==base_beat(h)
                 &&d.out_strobe==masks[h]&&d.out_last==(h==1)&&d.out_corrected==expected_corrected(h),
                 "ordered usable output beat, strobe, LAST or correction changed");
            Beat expected{};
            for(unsigned b=0;b<64;++b)if((masks[h]>>b)&1)expected[b]=data[h][b];
            need(unpack<Beat>(d.out_data)==expected,"ordered output carried wrong data or nonzero masked bytes");
            if(d.out_ready){
                prefix+=nbytes[h];++delivered;
                if(d.out_corrected)corrected|=(1u<<h);
            }
        }
        if(d.rsp_valid){
            const unsigned done=mode==BadSpan?0:3;
            need(!d.out_valid&&!d.owed_mask&&d.rsp_status==expected_status()&&d.rsp_slot==slot
                 &&d.rsp_source_epoch==source_epoch&&d.rsp_group_epoch==group_epoch
                 &&d.rsp_source_base==source_base&&d.rsp_source_end==source_end
                 &&d.rsp_frame_base==(mode==BadSpan?source_end-1:frame_base)
                 &&d.rsp_frame_bytes==(mode==BadSpan?2:frame_bytes)&&d.rsp_prefix_bytes==terminal_bytes()
                 &&d.rsp_prefix_bytes==prefix&&d.rsp_issued_mask==done&&d.rsp_paid_mask==done
                 &&d.rsp_corrected_mask==corrected&&return_mask==done,
                 "receipt invented completion, lost exact scope/prefix, or overtook accepted guard debt");
        }
    }
    void tick(){
        need(cycle<4000,"bounded test exhausted");
        settle();
        need(!d.media_format_fault&&!d.span_busy&&!d.span_rsp_valid&&!d.span_protocol_fault
             &&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&!d.router_protocol_fault
             &&!d.phy_protocol_fault&&!d.patrol_protocol_fault&&!d.refresh_overdue,
             "unexpected original mount, guard, router, span, lane or PHY fault");
        const bool format=d.media_format_valid&&d.media_format_ready;
        if(format)++mounts;
        const bool command=d.cmd_valid&&d.cmd_ready;
        // All checkers observe the old immutable wires before a rising edge.
        // This ordering also permits a same-cycle guard-to-PHY transition
        // without treating a prospective upstream event as completed debt.
        frame_edges();guard_requests();physical_edges();guard_responses();
        d.clk=1;d.eval();++cycle;d.clk=0;
        if(format)d.media_format_valid=0;
        if(command)d.cmd_valid=0;
        settle();
    }
    void take_output(unsigned expected){
        until([&]{return d.out_valid;}, "expected real ordered output never appeared");
        need(d.out_beat==base_beat(expected),"different actual data beat blocked output");
        for(unsigned n=0;n<hold;++n){need(d.out_valid&&!d.out_ready,"valid output was not actually held");++hold_output;tick();}
        if(mode==TransportAfterOffer&&expected==1){
            d.scope_transport_fault=1;
            for(unsigned n=0;n<hold;++n){
                need(d.out_valid&&d.out_last,"new scope fault revoked an already exposed final output");
                ++hold_output;tick();
            }
            need(d.protocol_fault,"live scope transport fault did not diagnose");
        }
        d.out_ready=1;tick();d.out_ready=0;settle();
    }
    void hold_and_pay_receipt(){
        until([&]{return d.rsp_valid;},"exact typed acknowledged terminal never offered");
        for(unsigned n=0;n<hold;++n){need(d.rsp_valid&&!d.rsp_ready,"actual terminal receipt did not hold");++hold_receipt;tick();}
        d.rsp_ready=1;tick();d.rsp_ready=0;settle();
        need(!d.rsp_valid&&!d.owed_mask&&!d.active,"accepted terminal left active or fabricated owed state");
        const bool error=mode==UpperError||mode==LowerError||mode==TransportAfterOffer;
        need(bool(d.parked)==error,"terminal ownership did not preserve intended park policy");
        if(!error){
            d.cmd_valid=1;settle();
            need(!d.cmd_ready&&!d.guard_req_valid,"a consumed exact full group reacquired before reset");
            tick();
        }
    }
public:
    explicit Bench(Mode m):mode(m){}
    void run(){
        init();d.cmd_valid=1;
        if(mode==BadSpan){
            stage="accepted whole frame straddles protected exclusive end";
            hold_and_pay_receipt();
            need(accepted==1&&!physical&&!stored&&!guard_count&&!delivered,"local rejected span reached mounted work");
        }else{
            stage="two distinct real c6 operations accepted and owed before either physical return";
            until([&]{return physical==2;},"wanted two concurrent real physical READs of one exact c6");
            need(debt[0].handed&&debt[1].handed&&second_while_first_owed==1
                 &&both_cas_before_pay==1&&d.owed_mask==3&&!d.out_valid&&!d.rsp_valid,
                 "two admitted physical reads were not simultaneously owned before the first return");
            if(mode==LowerError){
                stage="real lower media error leaves previously accepted upper READ still owed";
                allow[0]=true;
                until([&]{return debt[0].received;},"genuine older media error did not pay its exact c6 debt");
                for(unsigned n=0;n<hold;++n){
                    need(d.owed_mask==2&&!d.out_valid&&!d.rsp_valid&&!debt[1].phy_paid,
                         "lower media error skipped actual upper drain or exposed payload");
                    ++hold_owed_after_error;tick();
                }
                allow[1]=true;
            }else{
                stage="true upper physical completion pays first while older READ remains owed";
                allow[1]=true;
                until([&]{return debt[1].received;},"not an actual earlier paid upper c6 response");
                for(unsigned n=0;n<hold;++n){
                    need(d.owed_mask==1&&!debt[0].phy_paid&&!d.out_valid&&!d.rsp_valid,
                         "early upper reply leaked out of order or spent lower debt");
                    ++hold_before_older;tick();
                }
                allow[0]=true;
                stage="real older output prefix before any usable younger output";
                take_output(0);
                if(mode!=UpperError){stage="real younger final data after older acceptance";take_output(1);}
            }
            stage="matching typed receipt after accepted payload and independently settled real debts";
            hold_and_pay_receipt();
            need(accepted==1&&physical==2&&guard_count==2&&paid==2&&stored==2&&return_mask==3&&!writes
                 &&prefix==terminal_bytes()&&(delivered==(mode==LowerError?0u:mode==UpperError?1u:2u)),
                 "real physical or paid stream ledger did not reconcile");
            if(mode==LowerError)need(hold_owed_after_error==hold&&debt[0].received_cycle<debt[1].received_cycle,
                                     "old-error drain was not both actual held and subsequently paid");
            else need(hold_before_older==hold&&debt[1].received_cycle<debt[0].received_cycle,
                      "younger physical return was not truly accepted first");
        }
        std::cout<<"PASS guarded_frame_pair_mounted checks="<<checks<<" cycles="<<cycle
                 <<" cmd="<<accepted<<" guard="<<guard_count<<" phy="<<physical<<" paid="<<paid
                 <<" returns="<<stored<<" prefix="<<prefix<<" outputs="<<delivered<<" corrected_mask="<<corrected
                 <<" second_with_older="<<second_while_first_owed<<" both_phy_before_pay="<<both_cas_before_pay
                 <<" older_held="<<hold_before_older<<" drain_held="<<hold_owed_after_error
                 <<" output_held="<<hold_output<<" receipt_held="<<hold_receipt
                 <<" status="<<expected_status()<<" ref="<<refresh<<'\n';
        d.final();
    }
};
}
int main(int argc,char** argv){
    Mode mode=Normal;
    if(argc==2){
        const std::string s=argv[1];
        if(s=="--upper-error")mode=UpperError;
        else if(s=="--lower-error")mode=LowerError;
        else if(s=="--corrected-final")mode=CorrectedFinal;
        else if(s=="--bad-span")mode=BadSpan;
        else if(s=="--scope-loss-under-last")mode=TransportAfterOffer;
        else return 2;
    } else if(argc!=1)return 2;
    Verilated::commandArgs(argc,argv);
    try{Bench b(mode);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL guarded_frame_pair_mounted "<<e.what()<<'\n';return 1;}
}
