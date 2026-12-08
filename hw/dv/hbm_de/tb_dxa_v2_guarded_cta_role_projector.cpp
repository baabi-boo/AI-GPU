// SPDX-License-Identifier: Apache-2.0
// Independent encoded PHY, stock bank and per-role ledgers. The group source
// is the actual P41 instance, not a fabricated event stream or terminal.
#include "Vtb_dxa_v2_guarded_cta_role_projector_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Row=std::array<Byte,32>;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned hold=8, never=std::numeric_limits<unsigned>::max();
constexpr unsigned roles=3, selected=5, width=48, budget=12000, timeout=3200;
constexpr std::array<Word,4> epochs{{0x0101005a,0x0102005a,0x0103005a,0x0104005a}};
constexpr bool bit(unsigned x,unsigned n){return (x&(1u<<n))!=0;}
constexpr unsigned addr(unsigned j){return j==1?0x5b4:0x534;}
constexpr unsigned row_base(unsigned j){return j==1?0x260/32:0x160/32;}
constexpr std::array<unsigned,5> rows{{row_base(0),row_base(0)+1,row_base(1),row_base(1)+1,127}};
constexpr std::array<Quad,2> motifs{{0x80bd05e24ca67319ULL,0xf32ed560179942b6ULL}};
constexpr std::array<Quad,2> tail{{0x51c67d2210e94fb3ULL,0xdd6237fc03a4895aULL}};
constexpr Quad decoded_word(unsigned j,unsigned i){return i<4?motifs[j]:tail[i-4];}
constexpr Byte decoded(unsigned j,unsigned i){return Byte(decoded_word(j,i/8)>>(8*(i%8)));}
struct Slice {unsigned off, size;};
constexpr std::array<Slice,5> reads{{{0,2},{4,3},{12,3},{20,3},{28,1}}};
constexpr Byte frame(unsigned j,unsigned off) {
    if(!off) return 0x8f;
    if(off<=8) return decoded(j,off-1);
    if(off==9) return 8;
    if(off==10) return 0;
    if(off==11) return 5;
    if(off==12) return 0xf0;
    if(off==13) return 1;
    return decoded(j,off+18);
}
static_assert(frame(0,1)==0x19&&frame(1,1)==0xb6&&frame(0,29)==0xdd
              &&addr(0)+reads[2].off==0x540&&addr(1)+reads[2].off==0x5c0);
template<std::size_t N> Quad le(const std::array<Byte,N>& x,unsigned o,unsigned n) {
    Quad v=0;
    for(unsigned i=0;i<n;++i) v|=Quad(x.at(o+i))<<(8*i);
    return v;
}
template<std::size_t N,class Wide> std::array<Byte,N> unpack(const Wide& x) {
    std::array<Byte,N> b{};
    for(unsigned i=0;i<N;++i) b[i]=Byte(x[i/4]>>(8*(i%4)));
    return b;
}
template<std::size_t N,class Wide> void pack(Wide& x,const std::array<Byte,N>& b) {
    static_assert(N%4==0);
    for(unsigned i=0;i<N/4;++i) x[i]=Word(le(b,4*i,4));
}
// Independent canonical LE128 offset oracle. No copied DUT publisher output.
Beat descriptor(unsigned j,unsigned part) {
    std::array<Byte,128> d{};
    d[0]=0x44; d[1]=0x58; d[2]=0x41; d[3]=0x32; d[4]=1; d[5]=1; d[6]=3; d[7]=8;
    d[8]=Byte(addr(j)); d[9]=Byte(addr(j)>>8);
    d[26]=Byte(j==2?5:6); d[94]=48; d[98]=30;
    Beat b{};
    for(unsigned i=0;i<64;++i) b[i]=d[64*part+i];
    return b;
}
Beat memory(unsigned beat) {
    Beat p{};
    const unsigned j=beat>=22?1:0;
    for(unsigned k=0;k<64;++k) {
        const unsigned a=64*beat+k;
        p[k]=(a>=addr(j)&&a<addr(j)+30)?frame(j,a-addr(j)):Byte((113*a)^(a>>4)^0x47);
    }
    return p;
}
Code encode(const Beat& in) {
    Code code{};
    for(unsigned lane=0;lane<8;++lane) {
        std::array<unsigned,73> bits{};
        unsigned q=0;
        for(unsigned p=1;p<=71;++p) if(p&(p-1)) {
            bits[p]=(in[8*lane+q/8]>>(q%8))&1;
            ++q;
        }
        for(unsigned k=1;k<=64;k*=2)
            for(unsigned p=1;p<=71;++p) if(p!=k&&(p&k)) bits[k]^=bits[p];
        for(unsigned p=1;p<=71;++p) bits[72]^=bits[p];
        for(unsigned i=0;i<72;++i) code[9*lane+i/8]|=Byte(bits[i+1]<<(i%8));
    }
    return code;
}
Row sentinel(unsigned c,unsigned row) {
    Row b{};
    for(unsigned i=0;i<32;++i) b[i]=Byte((0xa9+41*c+31*row+11*i)^(3*i+c));
    return b;
}
struct Native {
    Word tag;
    std::array<unsigned,13> fields;
    std::array<unsigned,3> bytes;
    bool operator==(const Native& n) const {return n.tag==tag&&n.fields==fields&&n.bytes==bytes;}
};
struct Flight {
    unsigned port, beat, tag;
    bool write, error;
    bool native=false, cas=false, physical_paid=false, native_paid=false;
    unsigned native_tag=0, token=0, due=never;
    Code code{};
};
struct Job {
    unsigned index;
    unsigned launches=0, guard=0, guard_done=0, bytes_fed=0, requests=0, returned=0, read_bytes=0;
    unsigned decode_launch=0, decoded_bytes=0, codec_done=0, child=0, engine=0, aggregate=0;
    unsigned n_banks=0, commits=0, physical_events=0, relays=0, results=0, raw=0;
    unsigned source_hold=0, role_hold=0, result_hold=0, raw_hold=0, lost_bank_hold=0;
    unsigned error_retained_at_bank=0, queued=0, independent=0;
    bool open_bank=false;
    std::array<unsigned,3> banks{};
    std::optional<Native> terminal;
    bool child_job() const {return index!=3;}
    bool armed() const {return index<2;}
    bool media_error() const {return index==1;}
    unsigned n_reads() const {return index==0?5:index==1?3:0;}
    unsigned n_guard() const {return child_job()?4+n_reads():0;}
    unsigned count(unsigned c) const {return c==1||!armed()?0:index==0?48:c==0?32:24;}
    unsigned bank_total() const {return (count(0)+count(2))/8;}
    unsigned outcome() const {return index==0||index==3?0:index==1?2:1;}
    unsigned engine_status() const {return index==1?3:index==2?1:0;}
    unsigned pub_status() const {return index==3?1:0;}
    unsigned kind() const {return index==0?0:index==1?3:index==2?2:1;}
    unsigned status() const {return index==3?0x11:engine_status();}
    Word epoch() const {return epochs.at(index);}
};
class Bench {
    Vtb_dxa_v2_guarded_cta_role_projector_top d;
    std::array<Job,4> jobs{{{0},{1},{2},{3}}};
    Job* active=nullptr;
    std::optional<Flight> flight;
    std::array<Code,24> backing{};
    std::array<unsigned,3> guard_transfers{},guard_returns{},endpoint_audits{};
    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,phy_errors=0,native_retire=0;
    unsigned seeds=0,readbacks=0,separate_relay_progress=0;
    void need(bool ok,const char* message) {
        ++checks;
        if(!ok) throw std::runtime_error("cycle="+std::to_string(cycles)+" group="+
            (active?std::to_string(active->index):"none")+" "+message);
    }
    void settle() {
        d.clk=0; drive_phy(); d.eval();
    }
    template<class F> void until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n) tick();
        need(done(),message);
    }
    void step(unsigned n){while(n--) tick();}
    void offer(unsigned j) {d.submit_valid=1; d.submit_case=j; d.submit_epoch=epochs.at(j);}
    void drive_phy() {
        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code v{};
            if(flight&&flight->cas&&!flight->physical_paid&&flight->due<=cycles&&((flight->beat&1)==lane)) {
                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_error|=unsigned(flight->error)<<lane;
                d.phy_cpl_token[lane]=flight->token;
                if(!flight->write) v=backing.at(flight->beat);
            }
            pack(d.phy_cpl_rcode[lane],v);
        }
    }
    Beat returned(const Job& j,const Flight& f) {
        if(f.write||f.error) return {};
        return f.port==1?descriptor(j.index,f.beat-6):memory(f.beat);
    }
    void media(Job& j) {
        for(unsigned lane=0;lane<2;++lane) if((d.phy_cpl_valid&d.phy_cpl_ready)&(1u<<lane)) {
            need(flight&&flight->cas&&!flight->physical_paid&&flight->token==d.phy_cpl_token[lane]
                 &&(flight->beat&1)==lane&&flight->error==bit(d.phy_cpl_error,lane),
                 "physical reply lacks an actual current RAM token");
            auto& f=*flight;
            if(f.write) backing[f.beat]=f.code;
            if(f.error) {
                need(j.media_error()&&j.decoded_bytes==32&&j.commits==6&&j.banks[0]==3&&j.banks[2]==3
                     &&(d.bank_valid&1)&&!(d.bank_ready&1)&&!d.bank_fire&&!j.open_bank,
                     "injected PHY error did not occur while exact true fourth physical slot0 write was held");
                ++phy_errors;
            }
            f.physical_paid=true;
        }
        if(d.native_rsp_valid) {
            need(flight&&flight->physical_paid&&!flight->native_paid
                 &&d.native_rsp_tag==flight->native_tag&&bool(d.native_rsp_write)==flight->write
                 &&bool(d.native_rsp_error)==flight->error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==returned(j,*flight),
                 "native guard return does not match accepted wire token/address");
            if(d.native_rsp_ready){flight->native_paid=true; ++native_retire;}
        }
        for(unsigned p=0;p<3;++p) if(bit(d.guard_rsp_valid,p)) {
            need(flight&&flight->native_paid&&flight->port==p
                 &&d.guard_rsp_tag[p]==flight->tag&&d.guard_rsp_op[p]==unsigned(flight->write)
                 &&bit(d.guard_rsp_error,p)==flight->error&&!bit(d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==returned(j,*flight),
                 "client guard terminal departed from real acknowledged PHY/native debt");
            if(bit(d.guard_rsp_ready,p)){flight.reset(); ++j.guard_done; ++guard_returns[p];}
        }
        for(unsigned p=0;p<3;++p) if(bit(d.guard_req_valid,p)) {
            const unsigned i=j.guard;
            need(j.launches==1&&!flight&&i<j.n_guard(),"unexpected/parallel guarded offer");
            const unsigned port=i<2?0:i<4?1:2;
            const unsigned beat=i<4?6+i%2:(addr(j.index)+reads.at(i-4).off)/64;
            const unsigned tag=i<4?2*j.index+i%2:0xd0u;
            const bool wr=i<2, error=j.media_error()&&i==6;
            need(p==port&&d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==unsigned(wr)
                 &&d.guard_strobe[p]==(wr?~Quad(0):0)&&unpack<64>(d.guard_data[p])==(wr?descriptor(j.index,i):Beat{})
                 &&(p!=2||j.child==1),
                 "actual original guard request not canonical authorized metadata or raw input read");
            if(bit(d.guard_req_ready,p)){flight=Flight{p,beat,tag,wr,error}; ++j.guard; ++guard_transfers[p];}
        }
        if(d.native_req_valid) {
            need(flight&&!flight->native&&d.native_req_beat==flight->beat
                 &&bool(d.native_req_write)==flight->write
                 &&unpack<64>(d.native_req_data)==(flight->write?descriptor(j.index,flight->beat-6):Beat{}),
                 "underlying native request did not preserve real client's physical beat");
            if(d.native_req_ready){flight->native=true; flight->native_tag=d.native_req_tag;}
        }
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3) continue;
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            need(flight&&flight->native&&!flight->cas&&flight->beat==beat&&flight->write==(op==3),
                 "physical row/channel/direction not for actual guarded demand");
            auto& f=*flight;
            f.cas=true; f.token=d.phy_cmd_token[lane]; f.due=f.error?never:cycles+3;
            f.code=unpack<72>(d.phy_cmd_wcode[lane]);
            if(f.write) {
                need(f.code==encode(descriptor(j.index,beat-6)),"encoded physical write is not canonical LE128");
                ++phy_writes;
            } else {
                need(f.port!=1||backing[beat]==encode(descriptor(j.index,beat-6)),
                    "actual metadata read was not sourced by this accepted physical write");
                ++phy_reads;
            }
        }
    }
    void banks(Job& j) {
        need(!(d.bank_valid&2)&& !(d.bank_fire&2)
             &&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4),
             "nonselected or multiple actual stock DMA writes");
        need(d.bank_fire==(d.bank_valid&d.bank_ready),"gated physical handshake was not the real SRAM edge");
        if(d.commit_valid) {
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==2*(j.commits%2),
                 "actual engine commit did not follow corresponding bank acceptance");
            if(d.commit_ready) ++j.commits;
        }
        for(unsigned c=0;c<3;++c) {
            if(bit(d.bank_valid,c)) {
                const unsigned elem=j.n_banks/2, off=8*elem%32;
                need(j.armed()&&j.child==1&&j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)
                     &&d.bank_row[c]==row_base(j.index)+(8*elem)/32&&d.bank_strobe[c]==(Word(255)<<off)
                     &&le(unpack<32>(d.bank_data[c]),off,8)==decoded_word(j.index,elem)
                     &&j.decoded_bytes>=8*(elem+1),"real DMA offer exceeded correct addressed decoded prefix");
                if(bit(d.bank_fire,c)) {
                    need(d.bank_mask[c]==1u<<(off/8),"selected physical bank did not spend exact byte enable");
                    ++j.n_banks; ++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c)) need(!d.bank_mask[c],"unowned physical bank write");
        }
        if(j.media_error()&&!j.open_bank&&j.n_banks==6&&(d.bank_valid&1)) {
            need(!(d.bank_ready&1)&&!d.bank_fire&&!d.commit_valid&&!d.source_event_valid&&!d.terminal_valid,
                 "blocked stock fourth write leaked a commit or public completion");
            ++j.lost_bank_hold;
            if(d.feed_error) ++j.error_retained_at_bank;
        }
    }
    void transfer(Job& j) {
        if(d.child_fire) {
            need(j.child_job()&&j.launches==1&&!j.child&&j.guard_done==4&&d.child_tag==j.epoch()
                 &&d.child_source==addr(j.index)&&d.child_mask==selected&&d.child_input_bytes==30&&d.child_expected==width
                 &&d.child_rank==1&&d.child_extent0==(j.index==2?5:6)
                 &&d.child_elem==3&&!d.child_codec&&d.child_decompress,"genuine P9 child did not fetch exact accepted metadata");
            ++j.child;
        }
        if(d.decoder_req_valid) {
            need(j.armed()&&j.child==1&&!j.decode_launch&&!d.decoder_codec
                 &&d.decoder_input_count==30&&d.decoder_output_count==48,"wrong real raw LZ4 decoder admission");
            if(d.decoder_req_ready) ++j.decode_launch;
        }
        if(d.src_valid) {
            need(j.armed()&&j.decode_launch==1&&j.requests==j.returned&&j.requests<j.n_reads()
                 &&d.src_addr==addr(j.index)+reads[j.requests].off&&d.src_size==reads[j.requests].size,
                 "actual compressed read skipped the exact bounded aligned input slice");
            if(d.src_ready) ++j.requests;
        }
        if(d.src_rsp_valid) {
            need(j.armed()&&j.requests==j.returned+1&&j.returned<j.n_reads()&&j.guard_done>=j.returned+5,
                 "unsolicited real compressed source result");
            const auto slice=reads[j.returned]; const bool error=j.media_error()&&j.returned==2;
            Quad expected=0;
            if(!error) for(unsigned i=0;i<(1u<<slice.size);++i) expected|=Quad(frame(j.index,slice.off+i))<<(8*i);
            need(bool(d.src_error)==error&&!d.src_corrected&&d.src_value==expected,
                 "narrow response data/errors did not originate in matching physical read");
            if(d.src_rsp_ready){++j.returned;if(!error) j.read_bytes+=1u<<slice.size;}
        }
        if(d.decoder_in_valid) {
            need(j.armed()&&j.bytes_fed<j.read_bytes&&d.decoder_input==frame(j.index,j.bytes_fed),
                 "decoder consumed a byte outside actual clean protected input");
            if(d.decoder_in_ready) ++j.bytes_fed;
        }
        if(d.decoder_out_valid) {
            const unsigned n=j.media_error()?32:48;
            need(j.armed()&&j.decoded_bytes<n&&d.decoder_output==decoded(j.index,j.decoded_bytes)
                 &&bool(d.decoder_last)==(!j.media_error()&&j.decoded_bytes==n-1),
                 "actual raw LZ4 decode disagrees with independent literal/overlap-copy reference");
            if(d.decoder_out_ready) ++j.decoded_bytes;
        }
        if(d.decoder_done_valid) {
            need(j.index==0&&!j.codec_done&&j.bytes_fed==30&&j.decoded_bytes==48&&!d.decoder_error,
                 "raw decoder clean terminal was too early or replaced a real media error");
            if(d.decoder_done_ready) ++j.codec_done;
        }
        if(d.engine_terminal_fire) {
            need(j.child_job()&&j.child==1&&!j.engine&&d.engine_tag==j.epoch()&&d.engine_mask==selected
                 &&d.engine_status==j.engine_status()&&!d.engine_codec&&j.n_banks==j.bank_total()&&j.commits==j.n_banks
                 &&j.codec_done==unsigned(j.index==0)&&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]
                 &&d.engine_bytes[2]==j.count(2),"actual engine status and per-recipient physical counts did not reconcile");
            ++j.engine;
        }
        need(!(d.source_event_valid&2)&&!(d.source_event_ready&2),"role projector accepted traffic outside mask101");
        for(unsigned c=0;c<3;c+=2) if(bit(d.source_event_valid,c)) {
            need(j.armed()&&j.engine==1&&!bit(j.physical_events,c)
                 &&d.source_event_tag[c]==j.epoch()&&d.source_event_outcome[c]==j.outcome()
                 &&d.source_event_bytes[c]==j.count(c)&&j.banks[c]*8==j.count(c),
                 "genuine source per-CTA event did not match actual paid stock prefix and epoch");
            if(bit(d.source_event_ready,c)) j.physical_events|=1u<<c;
            else ++j.source_hold;
        }
        if(d.agg_native_valid) {
            need(j.child_job()&&j.engine==1&&!j.aggregate&&j.physical_events==(j.armed()?5:0)
                &&d.agg_tag==j.epoch()&&d.agg_mask==5&&d.agg_notified==j.physical_events
                &&d.agg_outcome==j.outcome()&&d.agg_status==j.engine_status()&&!d.agg_codec
                &&d.agg_bytes[0]==j.count(0)&&!d.agg_bytes[1]&&d.agg_bytes[2]==j.count(2),
                "genuine P9 aggregate did not retain independent prefixes and completed events");
            if(d.agg_native_fire) ++j.aggregate;
        }
    }
    Native source_terminal() {
        return {d.terminal_tag,{d.terminal_publish_status,d.terminal_publish_committed_bytes,
            d.terminal_fetch_valid,d.terminal_fetch_status,d.terminal_fetch_meta_beats,d.terminal_fetch_corrected,
            d.terminal_child_valid,d.terminal_agg_cta_mask,d.terminal_agg_notified_mask,d.terminal_agg_outcome,
            d.terminal_agg_status,d.terminal_agg_codec_status,d.terminal_lease_protocol_fault},
            {d.terminal_agg_bytes[0],d.terminal_agg_bytes[1],d.terminal_agg_bytes[2]}};
    }
    Native raw_terminal() {
        return {d.raw_tag,{d.raw_publish_status,d.raw_publish_committed_bytes,
            d.raw_fetch_valid,d.raw_fetch_status,d.raw_fetch_meta_beats,d.raw_fetch_corrected,
            d.raw_child_valid,d.raw_agg_cta_mask,d.raw_agg_notified_mask,d.raw_agg_outcome,
            d.raw_agg_status,d.raw_agg_codec_status,d.raw_lease_protocol_fault},
            {d.raw_agg_bytes[0],d.raw_agg_bytes[1],d.raw_agg_bytes[2]}};
    }
    Native expected_terminal(const Job& j) {
        const unsigned child=unsigned(j.child_job());
        return {j.epoch(),{j.pub_status(),128*child,child,0,2*child,0,child,selected*child,
            j.armed()?selected:0,j.outcome(),j.engine_status(),0,0},{j.count(0),0,j.count(2)}};
    }
    void projection(Job& j) {
        const unsigned prior_relays=j.relays;
        const bool prior_terminal=bool(j.terminal);
        if(d.terminal_valid) {
            need(j.launches==1&&!prior_terminal&&j.aggregate==unsigned(j.child_job())
                 &&j.physical_events==(j.armed()?5:0)&&!flight
                 &&source_terminal()==expected_terminal(j),"real original P41 terminal is inconsistent with independently paid media/banks");
            if(d.terminal_ready) j.terminal=source_terminal();
        }
        if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal&&raw_terminal()==expected_terminal(j),
                 "retained unmodified raw terminal differs from the real original transfer");
            if(d.raw_ready) ++j.raw; else ++j.raw_hold;
        }
        for(unsigned r=0;r<2;++r) {
            const unsigned c=2*r;
            if(bit(d.role_event_valid,r)) {
                need(j.armed()&&bit(j.physical_events,c)&&!bit(prior_relays,r)
                    &&d.role_event_epoch[r]==j.epoch()&&d.role_event_outcome[r]==j.outcome()
                    &&d.role_event_bytes[r]==8*j.banks[c],"role event was created without matching genuine physical CTA");
                if(bit(d.role_event_ready,r)) j.relays|=1u<<r; else ++j.role_hold;
            }
            if(bit(d.role_result_valid,r)) {
                need(prior_terminal&&!bit(j.results,r)&&(!j.armed()||bit(prior_relays,r))
                     &&d.role_result_epoch[r]==j.epoch()&&d.role_result_kind[r]==j.kind()
                     &&d.role_result_status[r]==j.status()&&d.role_result_bytes[r]==j.count(c)
                     &&bit(d.role_result_child_admitted,r)==j.child_job()
                     &&bit(d.role_result_event_delivered,r)==j.armed(),
                     "typed role tuple changed epoch, physical prefix, event or raw diagnosis");
                if(bit(d.role_result_ready,r)) {
                    j.results|=1u<<r;
                    if(j.armed()&&!bit(prior_relays,1-r)) {++j.independent; ++separate_relay_progress;}
                } else ++j.result_hold;
            }
        }
    }
    void tick() {
        need(cycles<budget,"bounded grouped fixture cycle budget exhausted");
        if(active&&active->media_error()&&active->n_banks==6&&!active->open_bank) d.bank_allow=6;
        else d.bank_allow=7;
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,
                 "unexpected projector, unchanged guard or engine protocol fault");
            if(active) {
                auto& j=*active;
                if (j.launches&&(!j.raw||j.results!=roles||j.relays!=(j.armed()?roles:0))) {
                    need(d.lease_active&&d.lease_epoch==j.epoch()&&!d.submit_ready&&!d.publish_fire,
                         "next descriptor acquired transient old group or old public lease expired");
                    if(d.submit_valid) ++j.queued;
                    if(!j.terminal)
                        need(d.source_lease_valid&&d.source_lease_tag==j.epoch()
                             &&bool(d.source_child_admitted)==bool(j.child),
                             "P41 source lease or true child identity changed before terminal");
                    else need(!d.source_lease_valid,"projector could not hold outputs independently of real source lease");
                }
                if(d.publish_fire) {
                    need(!j.launches&&!d.lease_active&&d.submit_valid&&d.submit_ready&&d.submit_epoch==j.epoch(),
                         "real publisher accepted an unowned full-width launch");
                    ++j.launches;
                }
                media(j);
                banks(j);
                transfer(j);
                projection(j);
            } else {
                need(!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid&&!d.role_event_valid
                     &&!d.role_result_valid&&!d.publish_fire&&!d.source_lease_valid&&!d.lease_active,
                     "foreground service escaped its exact grouped lease");
                for(unsigned c=0;c<3;++c) need(!d.bank_mask[c],"unexpected DMA while independent LSU audits stock rows");
            }
        }
        d.clk=1; d.eval(); ++cycles; settle();
    }
    Row expected_row(unsigned c,unsigned row) {
        Row out=sentinel(c,row);
        for(unsigned j=0;j<2;++j) if(row==row_base(j)||row==row_base(j)+1) {
            const unsigned off=32*(row-row_base(j)), total=jobs[j].count(c);
            for(unsigned b=0;b<32&&off+b<total;++b) out[b]=decoded(j,off+b);
        }
        return out;
    }
    void probe(unsigned c,unsigned row,bool write) {
        const unsigned tag=0x40+seeds+readbacks;
        d.lsu_valid=1u<<c; d.lsu_write=write; d.lsu_tag=tag; d.lsu_row=row; d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,sentinel(c,row)); settle();
        until([&]{return bit(d.lsu_ready,c);},"true stock LSU probe request never accepted");
        tick(); d.lsu_valid=0; settle();
        if(write){++seeds; step(2); return;}
        until([&]{return bit(d.lsu_rsp_valid,c);},"true stock LSU readback never offered");
        for(unsigned n=0;n<3;++n) {
            need(d.lsu_rsp_valid==(1u<<c)&&d.lsu_rsp_tag[c]==tag&&d.lsu_rsp_mask[c]==15
                 &&unpack<32>(d.lsu_rsp_data[c])==expected_row(c,row),
                 "stock readback found a wrong decoded prefix, suffix, untouched bank or slot 1 sentinel");
            tick();
        }
        d.lsu_rsp_ready=1u<<c; tick(); d.lsu_rsp_ready=0;
        ++readbacks; ++endpoint_audits[c];
    }
    void run_job(Job& j) {
        active=&j;
        d.raw_ready=0; d.role_result_ready=0; d.role_event_ready=j.index==0?1:j.index==1?2:3;
        d.source_event_allow=j.index==0?3:7;
        until([&]{return j.launches==1;},"real group did not take previous queued, fresh full epoch");
        d.submit_valid=0; settle();
        if(j.media_error()) {
            until([&]{return flight&&flight->cas&&flight->error&&flight->due==never
                      &&j.n_banks==6&&j.commits==6&&(d.bank_valid&1)&&!(d.bank_ready&1);},
                  "could not hold real slot0 write after two equal 24-byte prefixes before true tail error");
            for(unsigned n=0;n<hold;++n) {
                need(!d.bank_fire&&flight&&!flight->physical_paid&&!d.feed_error&&!d.src_error,
                     "actual outstanding tail or withheld fourth write changed early");
                tick();
            }
            flight->due=cycles+1;
            until([&]{return d.feed_error&&j.returned==3;},"real matched physical error failed to reach narrow/codec feed");
            for(unsigned n=0;n<hold;++n) {
                need(j.n_banks==6&&j.commits==6&&d.feed_error&&!d.bank_fire&&!d.terminal_valid,
                     "physical error retired before older bank debt or changed the held destination");
                tick();
            }
            j.open_bank=true;
        }
        if(j.index==0) {
            until([&]{return j.physical_events==1&&j.relays==1&&(d.source_event_valid&4);},
                  "real upstream slot2 event was not held independent of paid source slot0");
            for(unsigned n=0;n<hold;++n) {
                need(j.physical_events==1&&d.source_event_valid==4&&!d.agg_native_valid&&!d.terminal_valid
                     &&!d.raw_valid&&!d.role_result_valid,"unpaid genuine source event allowed aggregate/role retirement");
                tick();
            }
            d.source_event_allow=7;
        }
        if(j.index+1<jobs.size()) offer(j.index+1);
        until([&]{return j.terminal.has_value();},"genuine unified P41 terminal missing");
        if(j.armed()) {
            const unsigned first=j.index==0?0:1, second=1-first;
            const unsigned low=1u<<first, high=1u<<second;
            until([&]{return (d.role_result_valid&low)&&d.raw_valid&&(d.role_event_valid&high);},
                  "one unready peer incorrectly blocked the paid role or original raw terminal");
            for(unsigned n=0;n<hold;++n) {
                need(j.relays==low&&d.role_event_valid==high&&d.role_result_valid==low&&d.raw_valid
                     &&!d.submit_ready&&d.lease_active&&!d.source_lease_valid,
                     "peer event readiness leaked to independent typed/raw result or released group");
                tick();
            }
            d.role_result_ready=low;
            until([&]{return j.results==low;},"independent typed output did not pay already relayed role");
            d.role_result_ready=0;
            if(j.index==0) {
                d.raw_ready=1; until([&]{return j.raw==1;},"raw receipt could not leave before peer role");
                d.raw_ready=0;
                need(j.relays==low&&j.results==low,"raw transfer forged peer delivered result");
            }
            d.role_event_ready=3;
            until([&]{return j.relays==3;},"second genuine role event could not retire independently");
            until([&]{return d.role_result_valid==high;},"one role still owes an independently typed result");
            for(unsigned n=0;n<hold;++n) {
                need(d.lease_active&&d.role_result_valid==high&&!d.submit_ready
                     &&bool(d.raw_valid)==bool(j.index==1),"independent role result changed while held");
                tick();
            }
            d.role_result_ready=high; until([&]{return j.results==3;},"second typed role result not transferred");
            d.role_result_ready=0;
            if(j.index==1) {
                for(unsigned n=0;n<hold;++n) {
                    need(d.lease_active&&d.raw_valid&&!d.submit_ready&&!d.role_event_valid&&!d.role_result_valid,
                        "typed pairs retired group despite an unpaid independently held original");
                    tick();
                }
                d.raw_ready=1; until([&]{return j.raw==1;},"last original error receipt not transferred");
                d.raw_ready=0;
            }
        } else {
            until([&]{return d.raw_valid&&d.role_result_valid==3;},"non-transfer must independently notify each typed sink without fabricated events");
            for(unsigned n=0;n<hold;++n) {
                need(d.lease_active&&d.role_result_valid==3&&!d.role_event_valid&&!d.source_event_valid
                     &&!d.submit_ready&&d.raw_valid,"no-event diagnosis fabricated a role event or lost kept receipt");
                tick();
            }
            const unsigned first=j.index==2?2:1;
            d.role_result_ready=first; until([&]{return j.results==first;},"no-event first role failed to retire");
            d.role_result_ready=0;
            d.raw_ready=1; until([&]{return j.raw==1;},"no-event original failed to retire");
            d.raw_ready=0;
            d.role_result_ready=3^first; until([&]{return j.results==3;},"no-event remaining role failed to retire");
            d.role_result_ready=0;
        }
        until([&]{return !d.lease_active;},"group did not release after its last actual output transfer");
        need(j.launches==1&&j.guard==j.n_guard()&&j.guard_done==j.n_guard()&&j.child==unsigned(j.child_job())
             &&j.engine==j.child&&j.aggregate==j.child&&j.physical_events==(j.armed()?5:0)&&!flight
             &&j.relays==(j.armed()?3:0)&&j.results==3&&j.raw==1
             &&j.n_banks==j.bank_total()&&j.commits==j.n_banks&&j.banks[0]*8==j.count(0)&&j.banks[2]*8==j.count(2)
             &&j.banks[1]==0&&j.requests==j.n_reads()&&j.returned==j.n_reads()&&j.decode_launch==unsigned(j.armed()),
             "per-group media, raw, typed or true recipient ledgers are incomplete");
        need(j.bytes_fed==(j.index==0?30:j.index==1?12:0)&&j.decoded_bytes==(j.index==0?48:j.index==1?32:0)
             &&j.codec_done==unsigned(j.index==0)&&j.raw_hold>=hold&&j.result_hold>=hold
             &&(!j.armed()||(j.role_hold>=hold&&j.independent==1))
             &&(!j.media_error()||(j.lost_bank_hold>=2*hold&&j.error_retained_at_bank>=hold))
             &&(j.index+1==jobs.size()||j.queued>=hold),
             "fixture did not exercise real codec length, isolated role debt, or physical bank/error overlap");
        active=nullptr;
    }
public:
    void run() {
        d.clk=0; d.reset=1; d.submit_valid=0; d.submit_case=0; d.submit_epoch=0;
        d.lsu_valid=0; d.lsu_write=0; d.lsu_row=0; d.lsu_tag=0; d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,Row{});
        d.raw_ready=d.role_event_ready=d.role_result_ready=0; d.source_event_allow=7;
        for(unsigned i=0;i<backing.size();++i) backing[i]=encode(memory(i));
        need(backing[6]!=encode(descriptor(0,0))&&backing[7]!=encode(descriptor(0,1)),
             "metadata model must start dirty before any genuine write");
        step(6); d.reset=0; tick();
        for(unsigned c=0;c<3;++c) for(unsigned row:rows) probe(c,row,true);
        offer(0);
        for(auto& j:jobs) run_job(j);
        for(unsigned c=0;c<3;++c) for(unsigned row:rows) probe(c,row,false);
        step(3);
        need(seeds==15&&readbacks==15&&endpoint_audits==std::array<unsigned,3>{5,5,5}
            &&guard_transfers==std::array<unsigned,3>{6,6,8}&&guard_returns==guard_transfers
            &&phy_reads==14&&phy_writes==6&&phy_errors==1&&native_retire==20&&separate_relay_progress==2
            &&backing[6]==encode(descriptor(2,0))&&backing[7]==encode(descriptor(2,1)),
             "physical, untouched-slot or independent role conservation totals failed");
        std::cout<<"PASS dxa_v2_guarded_cta_role_projector checks="<<checks<<" cycles="<<cycles
                 <<" groups=4 launched_children=3 slot0_good="<<8*jobs[0].banks[0]<<" slot2_good="<<8*jobs[0].banks[2]
                 <<" slot0_failed_prefix="<<8*jobs[1].banks[0]<<" slot2_failed_prefix="<<8*jobs[1].banks[2]
                 <<" slot1_service_writes=0 bank_commits="<<jobs[0].commits+jobs[1].commits
                 <<" guard_publishes="<<guard_transfers[0]<<" guard_metadata_reads="<<guard_transfers[1]
                 <<" guard_payload_reads="<<guard_transfers[2]<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
                 <<" phy_errors="<<phy_errors<<" native_returns="<<native_retire<<" stock_seeds="<<seeds
                 <<" stock_readbacks="<<readbacks<<" untouched_slot_readbacks="<<endpoint_audits[1]
                 <<" source_events=4 relayed_events=4 role_results=8 original_results=4"
                 <<" child_preflights=1 publisher_rejects=1 independent_roles="<<separate_relay_progress
                 <<" held_native_event="<<jobs[0].source_hold<<" held_failed_bank="<<jobs[1].lost_bank_hold
                 <<" held_error_after_tail="<<jobs[1].error_retained_at_bank
                 <<" held_raw="<<jobs[0].raw_hold+jobs[1].raw_hold+jobs[2].raw_hold+jobs[3].raw_hold
                 <<" held_results="<<jobs[0].result_hold+jobs[1].result_hold+jobs[2].result_hold+jobs[3].result_hold
                 <<" queued="<<jobs[0].queued+jobs[1].queued+jobs[2].queued<<"\n";
        d.final();
    }
};
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Bench b; b.run(); return 0;}
    catch(const std::exception& e){std::cerr<<"test_dxa_v2_guarded_cta_role_projector: "<<e.what()<<"\n";return 1;}
}
