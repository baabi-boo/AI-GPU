// SPDX-License-Identifier: Apache-2.0
// P71 scalar stock I-cache transport, real DCR mux, and native HBM modeled PHY.
#include "Vtb_dxa_v2_rv64_guarded_instruction_mem_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <limits>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Quad = std::uint64_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr Quad base=0x20000, end=0x20400, first_fetch=base+0x34, last_fetch=end-4;
constexpr unsigned hold=7, deadline=750, never=std::numeric_limits<unsigned>::max();
constexpr unsigned fetch=0, local_flush=1, malformed=2, unowned=3;
constexpr unsigned bad_shape=1, outside=2, media=3, protocol=4;

template<std::size_t N,class Wide> std::array<Byte,N> unpack(const Wide& x) {
    std::array<Byte,N> bytes{};
    for (unsigned i=0;i<N;++i) bytes[i]=Byte(x[i/4]>>(8*(i%4)));
    return bytes;
}
template<std::size_t N,class Wide> void pack(Wide& x,const std::array<Byte,N>& bytes) {
    static_assert(N%4==0);
    for (unsigned i=0;i<N/4;++i) {
        Word v=0;
        for (unsigned k=0;k<4;++k) v|=Word(bytes[4*i+k])<<(8*k);
        x[i]=v;
    }
}
Beat physical_image(unsigned beat) {
    Beat bytes{};
    for(unsigned i=0;i<64;++i)
        bytes[i]=Byte((i*91u)^(i>>2)^((beat*131u)>>(i%4))^(beat>>4)^0xb3u);
    return bytes;
}
Word opcode(Quad address) {
    const unsigned off=unsigned(address%64);
    const auto b=physical_image(unsigned(address/64));
    Word word=0;
    for(unsigned i=0;i<4;++i) word|=Word(b[off+i])<<(8*i);
    return word;
}
Code encode(const Beat& bytes) {
    Code out{};
    for (unsigned lane=0;lane<8;++lane) {
        std::array<unsigned,73> cell{};
        unsigned payload=0;
        for (unsigned p=1;p<=71;++p) if(p&(p-1)) {
            cell[p]=(bytes[8*lane+payload/8]>>(payload%8))&1u;
            ++payload;
        }
        for(unsigned h=1;h<=64;h*=2)
            for(unsigned p=1;p<=71;++p) if(p!=h&&(p&h)) cell[h]^=cell[p];
        for(unsigned p=1;p<=71;++p) cell[72]^=cell[p];
        for(unsigned p=0;p<72;++p) out[9*lane+p/8]|=Byte(cell[p+1]<<(p%8));
    }
    return out;
}
enum class Mode { clean, correctable, failed, early, wrong, late, rejected };
struct Req {
    Quad addr;
    unsigned tag;
    Word data=0;
    unsigned mask=15, attr=0;
    bool write=false;
    bool operator==(const Req& b) const {
        return addr==b.addr&&tag==b.tag&&data==b.data&&mask==b.mask&&attr==b.attr&&write==b.write;
    }
};
struct Returned {
    unsigned tag;
    Word data;
    bool operator==(const Returned& b) const {return tag==b.tag&&data==b.data;}
};
struct Receipt {
    unsigned status,tag,operation;
    Quad address;
    bool operator==(const Receipt& b) const {
        return status==b.status&&tag==b.tag&&operation==b.operation&&address==b.address;
    }
};
struct Flight {
    unsigned beat,tag;
    unsigned native_tag=0,token=0,due=never;
    bool native=false,cas=false,phy_paid=false,native_paid=false,error=false,corrected=false;
};
struct ExactGuard {
    unsigned op,tag;
    bool error,corrected;
    Beat data;
    bool operator==(const ExactGuard& b) const {
        return op==b.op&&tag==b.tag&&error==b.error&&corrected==b.corrected&&data==b.data;
    }
};
struct Counts {
    unsigned cases=0,cycles=0,checks=0,cpu_sent=0,stock_taken=0,upper_reads=0;
    unsigned guard_sent=0,guard_done=0,native_sent=0,native_done=0,phy_reads=0,phy_errors=0;
    unsigned corrected=0,flushes=0,flush_dones=0,faults=0,extras=0;
    unsigned req_hold=0,media_hold=0,upper_hold=0,fence_lower_hold=0,fence_upper_hold=0,fault_hold=0;
};

class Bench {
    Vtb_dxa_v2_rv64_guarded_instruction_mem_top d;
    Counts n;
    Mode mode=Mode::clean;
    std::string scope;
    unsigned token=0;
    bool hold_phy=false, flush_done_seen=false, expect_l1=true;
    bool read_guard_paid=false;
    unsigned fence_credit=0,reported=0;
    std::optional<Req> source, pitched, owner, rejected;
    std::optional<Receipt> fault;
    std::optional<Flight> flight;
    std::optional<ExactGuard> held_guard;
    std::optional<Returned> upper, held_upper;
    std::optional<std::array<unsigned,3>> held_request;
    unsigned rejection_code=0;

    bool bit(unsigned v,unsigned index) const {return v&(1u<<index);}
    void need(bool pass,const char* why) {
        ++n.checks;
        if (!pass) throw std::runtime_error("case="+scope+" cycle="+std::to_string(n.cycles)+" "+why);
    }
    void drive_phy() {
        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code code{};
            if (flight&&flight->cas&&!flight->phy_paid&&(flight->beat&1)==lane&&flight->due<=n.cycles) {
                code=encode(physical_image(flight->beat));
                if(flight->corrected) code[37]^=0x20;
                d.phy_cpl_valid|=1u<<lane;
                d.phy_cpl_error|=unsigned(flight->error)<<lane;
                d.phy_cpl_token[lane]=flight->token;
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void settle() {d.clk=0;drive_phy();d.eval();}
    void step(unsigned cycles) {while(cycles--) tick();}
    template<class F> void until(F done,const char* why) {
        for (unsigned i=0;i<deadline&&!done();++i) tick();
        need(done(),why);
    }
    Req source_pins() const {
        return {Quad(d.cpu_word)*4,d.cpu_tag,d.cpu_data,d.cpu_strobe,d.cpu_attr,bool(d.cpu_write)};
    }
    Req stock_pins() const {
        return {Quad(d.stock_word)*4,d.stock_tag,d.stock_data,d.stock_strobe,d.stock_attr,bool(d.stock_write)};
    }
    Receipt fault_pins() const {return {d.fault_status,d.fault_tag,d.fault_op,d.fault_addr};}
    void expect_fault(unsigned status,unsigned tag,Quad address,unsigned op) {
        need(!fault,"modeled a duplicate first cause");
        fault=Receipt{status,tag,op,address};
    }
    void accept_source() {
        if (!(d.cpu_valid&&d.cpu_ready)) return;
        need(source&&!pitched&&source_pins()==*source,"independent I source duplicated or changed the originally offered request");
        pitched=source;
        source.reset();
        ++n.cpu_sent;
    }
    void accept_inbound() {
        need(bool(d.ingress_empty)==!d.stock_valid,"native I ingress-empty indicator ignored visible stock request");
        if (!d.stock_valid) return;
        const auto q=stock_pins();
        if (!d.direct_stock&&(q.attr&1)) {
            need(d.flush_req&&!q.write&&q.addr==0&&!q.data&&q.tag==1&&q.attr==1&&q.mask==unsigned(expect_l1),
                 "actual stock port-0 DCR mux did not emit precisely its real full-tag flush token");
        } else need(pitched&&q==*pitched,"stock I route erased word address, type, original full tag, mask or payload");
        if(!d.stock_ready) return;
        ++n.stock_taken;
        need(!owner&&!upper&&!flight&&!fault,"stock I accepted new debt ahead of actual old transport or while parked");
        if(!d.direct_stock&&(q.attr&1)) {
            need(!pitched&&!d.flush_done,"stock flush duplicate credit or ambiguous I-owner selection");
            upper=Returned{1,0};
            return;
        }
        pitched.reset();
        if(mode==Mode::rejected) {
            need(rejected&&q==*rejected&&rejection_code,"unexpected modeled invalid stock offer");
            expect_fault(rejection_code,q.tag,q.addr,rejection_code==outside?fetch:(q.attr&1)?local_flush:malformed);
            return;
        }
        need(!q.write&&q.addr>=base&&q.addr<end&&!q.data&&q.mask==15&&!q.attr&&!(q.tag&1),
             "healthy visible stock I request was not exact read-only code within configured aperture");
        owner=q;
        read_guard_paid=false;
    }
    void accept_upper() {
        if(held_upper) need(d.stock_rsp_valid,"previously offered real I result withdrawn during higher-level hold");
        if(!d.stock_rsp_valid) {
            need(!d.cpu_rsp_valid,"stock arbiter made unsolicited fetch response");
            return;
        }
        const Returned got{d.stock_rsp_tag,d.stock_rsp_data};
        need(upper&&got==*upper,"upper accepted-response wire lost actual paid data or complete original stock I tag");
        if(held_upper)need(*held_upper==got,"selected repaired/clean I word changed under original upper backpressure");
        if(got.tag==1&&!d.direct_stock) {
            need(!d.cpu_rsp_valid&&d.stock_rsp_ready&&d.flush_req&&got.data==0,
                 "actual local fence response went outside its matching DCR owner");
        } else {
            need(d.cpu_rsp_valid&&d.cpu_rsp_tag==got.tag&&d.cpu_rsp_data==got.data
                 &&bool(d.stock_rsp_ready)==bool(d.cpu_rsp_ready)&&read_guard_paid,
                 "actual stock port-0 response arbiter lost tag, selected lane or load credit");
        }
        if (!d.stock_rsp_ready) {
            held_upper=got;
            ++n.upper_hold;
            return;
        }
        if(got.tag==1&&!d.direct_stock) {
            ++n.flushes;
            ++fence_credit;
        } else ++n.upper_reads;
        held_upper.reset();
        upper.reset();
    }
    void accept_extra() {
        if(!d.extra_valid) return;
        need(d.extra_fire&&!d.real_rsp_ready,"extra echo spent true real media return or was not independently recognized");
        if(mode==Mode::early) {
            need(owner&&!flight&&d.mem_req_valid&&!d.mem_req_ready&&d.extra_tag==d.mem_req_tag&&!d.extra_op,
                 "negative early same-type reply was not strictly before true accepted guard request");
        } else if(mode==Mode::wrong) {
            need(owner&&flight&&flight->native_paid&&d.real_rsp_valid&&d.extra_tag==(flight->tag^0x80)&&!d.extra_op,
                 "negative wrong complete tag did not coexist with retained genuine media terminal");
        } else {
            need(mode==Mode::late&&!owner&&!flight&&upper&&held_upper&&d.stock_rsp_valid,
                 "late independent stale reply was not alongside old genuine held upper I word");
        }
        if(owner) expect_fault(protocol,owner->tag,owner->addr,fetch);
        else expect_fault(protocol,0,0,unowned);
        ++n.extras;
    }
    void accept_phy() {
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            need(flight&&flight->cas&&!flight->phy_paid&&flight->token==d.phy_cpl_token[lane]
                 &&(flight->beat&1)==lane&&flight->error==bit(d.phy_cpl_error,lane),
                 "modeled PHY settled wrong genuine command token, lane or response cause");
            if(flight->error) ++n.phy_errors;
            flight->phy_paid=true;
        }
    }
    void accept_native() {
        if(!d.native_rsp_valid) return;
        need(flight&&flight->native&&flight->phy_paid&&!flight->native_paid&&!d.native_rsp_write
             &&d.native_rsp_tag==flight->native_tag&&bool(d.native_rsp_error)==flight->error
             &&bool(d.native_rsp_corrected)==flight->corrected
             &&unpack<64>(d.native_rsp_data)==(flight->error?Beat{}:physical_image(flight->beat)),
             "real controller lost physical read data, full native ID or precise ECC/media outcome");
        if(d.native_rsp_ready){flight->native_paid=true;++n.native_done;}
    }
    void accept_guard() {
        if(held_guard) need(d.real_rsp_valid,"actual paid guard return withdrawn or spent by an extra echo");
        bool corrected_now=false;
        if(d.real_rsp_valid) {
            const ExactGuard echo{d.real_rsp_op,d.real_rsp_tag,bool(d.real_rsp_error),bool(d.real_rsp_corrected),
                                  unpack<64>(d.real_rsp_data)};
            need(owner&&flight&&flight->native_paid&&echo.op==0&&echo.tag==flight->tag
                 &&echo.error==flight->error&&echo.corrected==flight->corrected
                 &&echo.data==(flight->error?Beat{}:physical_image(flight->beat)),
                 "real guard return altered corresponding PHY and full ECC result");
            if(held_guard)need(*held_guard==echo,"true retained guard return changed under leaf test hold");
            if(d.real_rsp_ready) {
                held_guard.reset();
                ++n.guard_done;
                if(!fault) {
                    if(echo.error) expect_fault(media,owner->tag,owner->addr,fetch);
                    else {
                        upper=Returned{owner->tag,opcode(owner->addr)};
                        read_guard_paid=true;
                        corrected_now=echo.corrected;
                        if(corrected_now)++n.corrected;
                    }
                }
                owner.reset();
                flight.reset();
            } else {
                held_guard=echo;
                ++n.media_hold;
            }
        }
        need(bool(d.corrected_pulse)==corrected_now,"corrected pulse was not the uniquely paid real qualified ECC event");
    }
    void issue_guard() {
        if(held_request)need(d.mem_req_valid,"held genuine guard READ withdrawn before real acceptance");
        if(!d.mem_req_valid) return;
        const std::array<unsigned,3> now{d.mem_req_op,d.mem_req_beat,d.mem_req_tag};
        need(owner&&!flight&&now==std::array<unsigned,3>{0,unsigned(owner->addr/64),token}
             &&!d.mem_req_strobe&&unpack<64>(d.mem_req_data)==Beat{},
             "actual guarded I demand not the exact read-only whole beat and opaque locally assumed token");
        if(held_request) need(*held_request==now,"held I guard request changed physical address, token or mode");
        if(!d.mem_req_ready) {
            held_request=now;
            ++n.req_hold;
            return;
        }
        held_request.reset();
        flight=Flight{};
        flight->beat=d.mem_req_beat;
        flight->tag=token++;
        ++n.guard_sent;
    }
    void issue_native() {
        if(!d.native_req_valid) return;
        need(flight&&!flight->native&&!d.native_req_write&&d.native_req_beat==flight->beat
             &&unpack<64>(d.native_req_data)==Beat{},"native controller received a wrong physical fetch or spurious writer");
        if(d.native_req_ready) {flight->native=true;flight->native_tag=d.native_req_tag;++n.native_sent;}
    }
    void issue_phy() {
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            need(op!=3,"read-only stock I emitted a physical WRITE");
            if(op!=2) continue;
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            need(flight&&flight->native&&!flight->cas&&flight->beat==beat,
                 "underlying HBM read concerned wrong channel/bank/row/column or no authentic stock I debt");
            flight->cas=true;
            flight->token=d.phy_cmd_token[lane];
            flight->due=hold_phy?never:n.cycles+4;
            flight->error=mode==Mode::failed;
            flight->corrected=mode==Mode::correctable;
            ++n.phy_reads;
        }
    }
    void observe() {
        need(bool(d.quarantined)==bool(fault),"current independent first failure and I quarantine diverged");
        if(d.protocol_fault) need(fault&&fault->status==protocol,"nonprotocol failure set unrelated protocol sticky state");
        if(d.owner_drained)
            need(!d.stock_valid&&!d.stock_rsp_valid&&!d.mem_req_valid&&!owner&&!flight&&!upper&&!fault
                 &&!(d.extra_valid||(d.real_rsp_valid&&d.guard_return_allow)),
                 "qualified I-owner drain omitted visible input, true guard debt, upper response or current returned poison");
        if(d.flush_done&&!flush_done_seen) {
            need(fence_credit==1,"actual unchanged port-0 DCR-done arrived without its exact accepted local response token");
            --fence_credit;
            ++n.flush_dones;
        }
        flush_done_seen=bool(d.flush_done);
        if(d.fault_valid) {
            need(fault&&!reported&&fault_pins()==*fault,
                 "held first I-side fault changed full old native identity, phase, bytes or classification");
            if(d.fault_ready){++reported;++n.faults;}
            else ++n.fault_hold;
        }
    }
    void tick() {
        need(n.cycles<8000,"P71 scalar I-side gate exceeded bounded cycle budget");
        settle();
        if(!d.reset) {
            need(!d.guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,
                 "unchanged actual guard/controller/PHY misdiagnosed a verified scoped reply");
            accept_extra();
            accept_phy();
            accept_native();
            accept_guard();
            accept_upper();
            accept_source();
            accept_inbound();
            issue_guard();
            issue_native();
            issue_phy();
            observe();
        }
        d.clk=1;d.eval();++n.cycles;settle();
    }
    void cold(const char* label,Mode next=Mode::clean) {
        scope=label;mode=next;
        ++n.cases;
        source.reset();pitched.reset();owner.reset();rejected.reset();fault.reset();flight.reset();
        held_guard.reset();upper.reset();held_upper.reset();held_request.reset();
        hold_phy=false;flush_done_seen=false;expect_l1=true;read_guard_paid=false;
        token=0;fence_credit=0;reported=0;rejection_code=0;
        d.clk=0;d.reset=1;d.direct_stock=next==Mode::rejected;
        d.cpu_valid=0;d.cpu_rsp_ready=0;d.cpu_write=0;d.cpu_word=0;
        d.cpu_data=0;d.cpu_strobe=0;d.cpu_attr=0;d.cpu_tag=0;
        d.flush_req=0;d.flush_l1_only=1;d.fault_ready=0;
        d.guard_request_allow=1;d.guard_return_allow=1;d.extra_valid=0;d.extra_op=0;d.extra_tag=0;
        step(6);d.reset=0;tick();
        need(d.owner_drained&&d.ingress_empty&&!d.quarantined&&!d.fault_valid&&!d.flush_done,
             "coordinated reset did not empty genuine instruction/flush/PHY transport");
    }
    void submit(const Req& q) {
        need(!source&&!pitched&&!(q.addr&3),"bad directed source setup");
        source=q;
        d.cpu_valid=1;d.cpu_word=q.addr/4;d.cpu_tag=q.tag;d.cpu_data=q.data;
        d.cpu_strobe=q.mask;d.cpu_attr=q.attr;d.cpu_write=q.write;
        settle();
        until([&]{return !source;},"actual source could not accept complete intended stock I request");
        d.cpu_valid=0;settle();
    }
    void start_flush(bool l1) {
        need(!d.direct_stock&&!d.flush_req&&!d.flush_done,"real stock I-side flush was not rearmed");
        expect_l1=l1;
        d.flush_l1_only=l1;d.flush_req=1;settle();
    }
    void release_flush() {
        need(d.flush_req&&d.flush_done,"released real stock DCR flush before complete matching token");
        const auto before=n.flushes;
        for(unsigned k=0;k<hold;++k) {
            need(d.flush_done&&!d.stock_valid&&n.flushes==before&&!d.mem_req_valid,
                 "held DCR request duplicated a downstream fence or new physical read");
            tick();
        }
        d.flush_req=0;settle();
        until([&]{return !d.flush_done&&d.owner_drained;},"actual DCR pulse and I-owner drain did not close");
    }
    void read_upper(const Req& q) {
        const auto before=n.upper_reads;
        d.cpu_rsp_ready=1;settle();submit(q);
        until([&]{return n.upper_reads==before+1&&d.owner_drained;},
              "genuine guarded fetch did not deliver selected original tagged instruction");
        d.cpu_rsp_ready=0;settle();
    }
    void take_fault(unsigned status,unsigned tag,Quad addr,unsigned op) {
        until([&]{return bool(d.fault_valid);},"no typed retained first I memory fault");
        const Receipt expected{status,tag,op,addr};
        for(unsigned k=0;k<hold;++k) {
            need(d.quarantined&&fault_pins()==expected&&d.fault_valid&&!d.owner_drained,
                 "retained typed fault became credit, changed or withdrew");
            tick();
        }
        d.fault_ready=1;tick();d.fault_ready=0;settle();
        need(reported==1&&!d.fault_valid&&d.quarantined&&!d.owner_drained
             &&bool(d.protocol_fault)==(status==protocol),"receipt consumption incorrectly unparked or rediagnosed I transport");
    }
    void ordered() {
        cold("physical read then held upper then genuine port-0 DCR flush");
        const auto first_word=opcode(first_fetch);
        need(first_word!=opcode(base)&&first_word!=opcode(first_fetch-4),"directed I word lacks a distinct lane witness");
        hold_phy=true;d.guard_request_allow=0;
        submit({first_fetch,0xe});
        until([&]{return d.mem_req_valid&&!d.mem_req_ready;},"actual first native guard request was not escrowed");
        for(unsigned k=0;k<hold;++k) {
            need(owner&&d.mem_req_valid&&!d.mem_req_ready&&!flight&&!d.native_req_valid&&!d.owner_drained,
                 "live guard offer was not stable independent of awaiting actual admission");
            tick();
        }
        d.guard_request_allow=1;settle();
        until([&]{return flight&&flight->cas&&flight->due==never;},"actual qualified PHY read did not appear");
        start_flush(true);
        until([&]{return d.stock_valid&&(d.stock_attr&1);},"real stock DCR request was not visible while PHY read was owed");
        for(unsigned k=0;k<hold;++k) {
            need(flight&&flight->due==never&&d.stock_valid&&!d.stock_ready&&!d.stock_rsp_valid
                 &&d.guard_return_allow&&!d.flush_done&&!d.owner_drained,
                 "genuine flush accepted ahead of the outstanding physical I read");
            ++n.fence_lower_hold;tick();
        }
        flight->due=n.cycles+1;hold_phy=false;
        until([&]{return d.stock_rsp_valid&&d.stock_rsp_tag==0xe;},
              "real guarded I return failed to become a stable stock full-tag upper response");
        for(unsigned k=0;k<hold;++k) {
            need(!flight&&d.stock_rsp_valid&&d.stock_rsp_tag==0xe&&d.stock_rsp_data==first_word
                 &&d.cpu_rsp_valid&&!d.stock_rsp_ready&&d.stock_valid&&!d.stock_ready&&!d.flush_done&&!d.owner_drained,
                 "actual core-side held response did not retain correct original full tag/data and serialize real flush");
            ++n.fence_upper_hold;tick();
        }
        d.cpu_rsp_ready=1;settle();
        until([&]{return d.flush_done;},"real matching I response and local DCR mux did not retire ordered flush");
        need(n.upper_reads==1&&n.flushes==1&&n.flush_dones==0,
             "first DCR/fetch did not complete in exact independent order");
        release_flush();
        start_flush(false);
        until([&]{return d.flush_done;},"genuine byteen-zero all-level-shaped DCR token failed local ordering response");
        release_flush();
        need(n.guard_sent==1&&n.guard_done==1&&n.phy_reads==1&&n.flushes==2&&n.flush_dones==2,
             "I DCR local flush created or replaced an actual guarded media operation");
        read_upper({last_fetch,0xa});
    }
    void correctable() {
        cold("single physically corrected codeword",Mode::correctable);
        const auto before=n.corrected;
        read_upper({base+0x8c,0xc});
        need(n.corrected==before+1&&!d.quarantined&&!d.fault_valid,
             "corrected clean whole physical beat did not produce original legal instruction exactly once");
    }
    void failed() {
        cold("matching physical I READ error ahead of genuine DCR",Mode::failed);
        hold_phy=true;d.cpu_rsp_ready=1;
        const auto prior=n.upper_reads, flush_count=n.flushes;
        const Quad addr=base+0xb8;
        submit({addr,0xe});
        until([&]{return flight&&flight->cas&&flight->due==never;},"matching actual failed media token was not queued");
        start_flush(true);
        until([&]{return d.stock_valid&&(d.stock_attr&1);},"genuine stock flush was not independently waiting");
        flight->due=n.cycles+1;hold_phy=false;
        take_fault(media,0xe,addr,fetch);
        for(unsigned k=0;k<hold;++k) {
            need(!flight&&!owner&&d.stock_valid&&!d.stock_ready&&!d.stock_rsp_valid&&!d.cpu_rsp_valid
                 &&!d.flush_done&&!d.mem_req_valid&&n.upper_reads==prior&&n.flushes==flush_count,
                 "actual failed I media fabricated an instruction, local fence or further physical work");
            tick();
        }
    }
    void extra(unsigned op,unsigned tag) {
        d.extra_valid=1;d.extra_op=op;d.extra_tag=tag;settle();tick();
        d.extra_valid=0;settle();
    }
    void early() {
        cold("extra same-tag/op during held pre-admission",Mode::early);
        const auto before=n.guard_sent, returned=n.guard_done, reads=n.upper_reads;
        d.guard_request_allow=0;d.cpu_rsp_ready=1;
        submit({base+0x13c,0x8});
        until([&]{return d.mem_req_valid&&!d.mem_req_ready;},"earliest true read was not retained before admission");
        extra(0,d.mem_req_tag);
        take_fault(protocol,0x8,base+0x13c,fetch);
        need(d.mem_req_valid&&!d.mem_req_ready&&!d.stock_rsp_valid&&!flight&&n.guard_sent==before,
             "early lookalike consumed a never-issued operation or canceled its escrow");
        d.guard_request_allow=1;settle();
        until([&]{return n.guard_done==returned+1;},"previous valid actual read did not settle independently after wrong premature reply");
        need(n.guard_sent==before+1&&n.upper_reads==reads&&!d.stock_rsp_valid&&d.quarantined,
             "poisoned real read resurrected an instruction or never truly issued");
    }
    void wrong_tag() {
        cold("wrong complete tag with physical old return held",Mode::wrong);
        const auto before=n.guard_done, reads=n.upper_reads;
        d.guard_return_allow=0;d.cpu_rsp_ready=1;
        submit({base+0x174,0x6});
        until([&]{return bool(d.real_rsp_valid);},"real matched old HBM response was not held at its producer");
        const auto actual_tag=unsigned(d.real_rsp_tag);
        d.guard_return_allow=1;extra(0,actual_tag^0x80u);
        d.guard_return_allow=0;settle();
        take_fault(protocol,0x6,base+0x174,fetch);
        need(d.real_rsp_valid&&d.real_rsp_tag==actual_tag&&!d.real_rsp_ready&&flight&&flight->native_paid
             &&n.guard_done==before&&!d.stock_rsp_valid,"different complete tag paid or damaged the real old terminal");
        d.guard_return_allow=1;settle();
        until([&]{return n.guard_done==before+1;},"matching original true lower terminal could not independently drain while parked");
        need(n.upper_reads==reads&&!d.stock_rsp_valid&&!d.owner_drained,"true paid old transport fabricated success after wrong existing tag");
    }
    void late() {
        cold("unowned stale echo during held authentic upper word",Mode::late);
        const auto reads=n.upper_reads;
        submit({base+0x1f4,0xe});
        until([&]{return d.stock_rsp_valid&&d.cpu_rsp_valid&&!d.cpu_rsp_ready;},"qualified old stable I instruction not actually offered");
        tick(); // sample the real upper offer before adding any unrelated echo
        start_flush(true);
        extra(1,0xa7);
        take_fault(protocol,0,0,unowned);
        need(d.stock_rsp_valid&&d.cpu_rsp_valid&&d.stock_rsp_tag==0xe&&d.stock_rsp_data==opcode(base+0x1f4)
             &&!d.flush_done&&!d.owner_drained,"unowned stale echo revoked previously offered legal higher-level response");
        d.cpu_rsp_ready=1;settle();
        until([&]{return n.upper_reads==reads+1;},"old genuine held upper instruction could not settle after unrelated late echo");
        for(unsigned k=0;k<hold;++k) {
            need(!d.stock_rsp_valid&&!d.cpu_rsp_valid&&!d.flush_done&&!d.owner_drained&&!d.stock_ready,
                 "parked instruction path duplicated old credit or created fake local flush");
            tick();
        }
    }
    void reject(const char* label,const Req& q,unsigned kind) {
        cold(label,Mode::rejected);
        const auto requests=n.guard_sent,phy=n.phy_reads;
        rejected=q;rejection_code=kind;
        submit(q);
        take_fault(kind,q.tag,q.addr,kind==outside?fetch:(q.attr&1)?local_flush:malformed);
        need(!pitched&&!owner&&!d.mem_req_valid&&!d.native_req_valid&&!d.stock_rsp_valid&&!d.cpu_rsp_valid
             &&!d.stock_ready&&n.guard_sent==requests&&n.phy_reads==phy,
             "rejected exact raw stock request reached narrowed physical address or invented I data");
    }
public:
    void run() {
        ordered();
        correctable();
        failed();
        early();
        wrong_tag();
        late();
        reject("forbidden instruction write", {base+8,0xe,0,15,0,true},bad_shape);
        reject("short stock I read mask", {base+0x14,0xc,0,7},bad_shape);
        reject("stock I read carries write data", {base+0x1c,0xa,0x1234},bad_shape);
        reject("device class on stock fetch", {base+0x28,0x8,0,15,2},bad_shape);
        reject("incorrect reserved DCR selector on data request", {base+0x30,0xd},bad_shape);
        reject("wrong complete DCR tag despite flush attr", {0,3,0,1,1},bad_shape);
        reject("exclusive exact code window end", {end,0xe},outside);
        reject("separate peer code allocation", {0x21034,0xc},outside);
        reject("full stock address must not alias a valid physical beat", {0x800000000000ULL|first_fetch,0xa},outside);
        need(n.cases==15&&n.cpu_sent==16&&n.stock_taken==18&&n.upper_reads==4
             &&n.guard_sent==7&&n.guard_done==7&&n.native_sent==7&&n.native_done==7&&n.phy_reads==7
             &&n.phy_errors==1&&n.corrected==1&&n.flushes==2&&n.flush_dones==2&&n.faults==13&&n.extras==3
             &&n.fence_lower_hold==hold&&n.fence_upper_hold==hold
             &&n.req_hold>=2*hold&&n.media_hold>=hold&&n.upper_hold>=2*hold&&n.fault_hold>=13*hold,
             "whole native I/stock flush/read-only verdict accounting did not close");
        std::cout<<"PASS dxa_v2_rv64_guarded_instruction_mem checks="<<n.checks<<" cycles="<<n.cycles
            <<" cases="<<n.cases<<" source_requests="<<n.cpu_sent<<" stock_accepts="<<n.stock_taken<<" upper_reads="<<n.upper_reads
            <<" guard_requests="<<n.guard_sent<<" guard_returns="<<n.guard_done<<" native_requests="<<n.native_sent
            <<" native_returns="<<n.native_done<<" phy_reads="<<n.phy_reads<<" phy_errors="<<n.phy_errors
            <<" corrected_reads="<<n.corrected<<" local_flushes="<<n.flushes<<" true_stock_flush_done="<<n.flush_dones
            <<" faults="<<n.faults<<" extra_echoes="<<n.extras<<" held_guard_request="<<n.req_hold<<" held_true_guard_echo="<<n.media_hold
            <<" held_upper_response="<<n.upper_hold<<" held_flush_on_lower="<<n.fence_lower_hold<<" held_flush_on_upper="<<n.fence_upper_hold
            <<" held_fault="<<n.fault_hold<<"\n";
        d.final();
    }
};
}

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench test; test.run(); return 0; }
    catch(const std::exception& e) {std::cerr<<"dxa_v2_rv64_guarded_instruction_mem: "<<e.what()<<'\n';return 1;}
}
