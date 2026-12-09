// SPDX-License-Identifier: Apache-2.0
#include "Vtb_p159_guarded_gzip128_tmem_kpair.h"
#include "p159_gzip_kpair_fixture.hpp"
#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned base=0x25f, first=base/64, owned=3, read_op=2, write_op=3;
constexpr unsigned epoch=0x15e09031, tag=0xe3, desc=0x72, hold=11, cap=5000;
static_assert((base+p159::member.size()-1)/64==first+owned-1);

bool bit(unsigned v,unsigned b) { return (v>>b)&1u; }
Code secded(const Beat& bytes) {
    // Standard Hamming positions (parity powers of two, final parity bit).
    Code out{};
    for (unsigned lane=0;lane<8;++lane) {
        std::array<unsigned,73> pos{};
        unsigned j=0;
        for (unsigned p=1;p<72;++p) if (p&(p-1)) {
            pos[p]=bit(bytes[lane*8+j/8],j%8);
            ++j;
        }
        for (unsigned k=1;k<=64;k*=2)
            for (unsigned p=1;p<72;++p) if ((p&k)&&p!=k) pos[k]^=pos[p];
        for (unsigned p=1;p<72;++p) pos[72]^=pos[p];
        for (unsigned p=0;p<72;++p) out[lane*9+p/8]|=Byte(pos[p+1]<<(p%8));
    }
    return out;
}
template<class Wide> void pack(Wide& out,const Code& in) {
    for (unsigned i=0;i<72;i+=4) {
        out[i/4]=std::uint32_t(in[i]) | std::uint32_t(in[i+1])<<8
                | std::uint32_t(in[i+2])<<16 | std::uint32_t(in[i+3])<<24;
    }
}

struct Flight { unsigned token, beat, due; };
class Trial {
    Vtb_p159_guarded_gzip128_tmem_kpair d;
    bool bad_crc;
    unsigned t=0, checks=0;
    std::array<Code,owned> media{};
    std::array<std::deque<Flight>,2> return_queue;
    std::array<unsigned,256> native_owned{};
    std::array<unsigned,owned> native_takes{}, native_pays{}, phy_takes{}, phy_pays{};
    unsigned alloc=0, launch=0, feed=0, gzip=0, de=0, stores=0, acks=0, result=0;
    unsigned compute=0, loads=0, readbacks=0, uops=0, writes=0, array=0, final=0;
    unsigned feed_hold=0,gzip_hold=0,de_hold=0,result_hold=0,array_hold=0,final_hold=0;
    std::array<unsigned,2> masks{}, store_holds{}, ld_holds{};
    std::array<unsigned,2> load_tags{};

    void require(bool ok,const char* why) {
        ++checks;
        if(!ok) throw std::runtime_error(std::to_string(t)+": "+why);
    }
    unsigned word_addr(unsigned row) const { return row ? 48 : 24; }
    unsigned row_addr(unsigned row) const { return row ? 6 : 3; }
    unsigned store_tag(unsigned row) const { return tag^(row ? 0x80 : 0); }
    void offer_completions() {
        d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned c=0;c<2;++c) {
            d.phy_cpl_token[c]=0;
            Code code{};
            if(!return_queue[c].empty()) {
                const Flight& f=return_queue[c].front();
                if(t>=f.due) {
                    d.phy_cpl_valid|=1u<<c;
                    d.phy_cpl_token[c]=f.token;
                    code=media[f.beat-first];
                }
            }
            pack(d.phy_cpl_rcode[c],code);
        }
    }
    static unsigned sum(const std::array<unsigned,owned>& counts) {
        unsigned total=0;
        for(unsigned n:counts) total+=n;
        return total;
    }
    void observe_memory() {
        if(d.native_req_valid) {
            const unsigned beat=d.native_req_beat, id=d.native_req_tag;
            require(!d.native_req_write && beat>=first && beat<first+owned,"native read span/direction");
            if(d.native_req_ready) {
                require(native_owned[id]==0,"native tag was already owed");
                native_owned[id]=beat;
                ++native_takes[beat-first];
            }
        }
        for(unsigned c=0;c<2;++c) {
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,c)) {
                require(!return_queue[c].empty(),"PHY completion with no read");
                const auto f=return_queue[c].front();
                require(f.token==d.phy_cpl_token[c] && t>=f.due,"incorrect PHY completion token");
                ++phy_pays[f.beat-first];
                return_queue[c].pop_front();
            }
            if(bit(d.phy_cmd_valid,c)) {
                require(d.phy_cmd_op[c]!=write_op,"read-only source offered physical write");
                if(d.phy_cmd_op[c]==read_op && bit(d.phy_cmd_ready,c)) {
                    const unsigned beat=(((d.phy_cmd_row[c]*8u+d.phy_cmd_bank[c])*64u
                                           +d.phy_cmd_col[c])*2u)+c;
                    require(beat>=first && beat<first+owned,"PHY read outside exact source");
                    for(const auto& old:return_queue[c])
                        require(old.token!=d.phy_cmd_token[c],"PHY token reused before pay");
                    require(++phy_takes[beat-first]<=native_takes[beat-first],"PHY read before accepted native debt");
                    return_queue[c].push_back({d.phy_cmd_token[c],beat,t+7+c});
                }
            }
        }
        if(d.native_rsp_valid && d.native_rsp_ready) {
            const unsigned id=d.native_rsp_tag, beat=native_owned[id];
            require(!d.native_rsp_write && !d.native_rsp_error && beat>=first && beat<first+owned,
                    "paid unexpected native terminal");
            require(++native_pays[beat-first]<=phy_pays[beat-first],"native pay before physical return");
            native_owned[id]=0;
        }
    }
    void observe_import() {
        if(d.alloc_valid && d.alloc_ready) require(++alloc==1,"duplicate true allocation");
        if(d.alloc_rsp_valid) require(alloc==1 && d.alloc_status==0 && d.alloc_region==1 &&
                                      !d.alloc_col && !d.alloc_buf_b && d.alloc_cols==64,"allocation response shape");
        if(d.import_valid && d.import_ready)
            require(alloc==1 && d.allocation_live && ++launch==1,"codec launch outside held stock allocation");
        if(d.feed_terminal_valid && !d.feed_terminal_ready) ++feed_hold;
        if(d.feed_terminal_valid && d.feed_terminal_ready) require(++feed==1,"duplicate guarded source receipt");
        if(d.gzip_terminal_valid && !d.gzip_terminal_ready) ++gzip_hold;
        if(d.gzip_terminal_valid && d.gzip_terminal_ready) require(feed==1 && ++gzip==1,"expected gzip pay after source pay");
        if(d.de_valid) {
            require(feed==1 && gzip==1 && d.de_status==(bad_crc?2:0) && d.de_staged_bytes==128,
                    "128-byte checked source receipt before actual child debt or wrong status");
            for(unsigned r=0;r<2;++r) for(unsigned l=0;l<8;++l)
                require(d.de_words[8*r+l]==(bad_crc?0:p159::expected_word(r,l)),"codec record byte order or bad CRC leak");
            if(d.de_ready) require(++de==1,"duplicate accepted checked codec result");
            else ++de_hold;
        }
        if(d.st_req_valid) {
            require(!bad_crc && de==1 && stores<2 && stores==acks &&
                    (!stores || masks[0]==0xff) && d.st_row==row_addr(stores) &&
                    d.st_tag==store_tag(stores) && d.st_mask==UINT64_MAX,"premature/changed serial stock store");
            for(unsigned i=0;i<8;++i)
                require(d.st_data[i]==p159::expected_word(stores,i),"stock store did not carry correct record half");
            if(d.st_req_ready) ++stores;
        }
        if(d.commit_valid) {
            require(!bad_crc && stores>0 && !(d.commit_valid&~0xffu),"foreign mirror bank or no store");
            const unsigned half=stores-1;
            for(unsigned i=0;i<8;++i) if(bit(d.commit_valid,i)) {
                require(!bit(masks[half],i) && d.commit_address[i]==word_addr(half)
                     && d.commit_words[i]==p159::expected_word(half,i),"actual committed bank differs from booked store");
                masks[half]|=1u<<i;
            }
        }
        if(d.st_ack_valid) {
            require(!bad_crc && acks<2 && stores==acks+1 && d.st_ack_tag==store_tag(acks)
                 && d.st_ack_warp==2 && d.st_ack_status==0,"wrong stock store ACK");
            if(d.st_ack_ready) ++acks;
            else ++store_holds[acks];
        }
        if(d.result_valid) {
            require(d.result_tag==tag && d.result_epoch==epoch && d.result_de_paid && de==1 &&
                    !d.result_source_prefix_corrected,"result epoch/tag or transport debt");
            if(bad_crc) {
                require(d.result_status==1 && d.result_de_status==2 && d.result_gzip_status==5 &&
                    !d.result_raw_error && !d.result_tmem_paid && !d.result_write_mask &&
                    !d.result_tmem_status && !d.result_row_qualified && !stores,"bad CRC receipt not cleanly isolated");
            } else {
                require(d.result_status==0 && d.result_de_status==0 && d.result_gzip_status==0 &&
                    !d.result_raw_error && d.result_tmem_paid==3 && d.result_write_mask==0xffff &&
                    !d.result_tmem_status && d.result_row_qualified==3 && acks==2 &&
                    masks[0]==0xff && masks[1]==0xff,"public import offered before both stock writes were fully qualified");
            }
            // Publication safety checked before accounting for same-edge accept.
            require(!d.published && !d.compute_ready && !d.ld_valid,"import receipt offer granted compute");
            if(d.result_ready) require(++result==1,"duplicate public import result");
            else ++result_hold;
        }
    }
    void observe_compute() {
        if(!d.published || bad_crc)
            require(!d.compute_ready && !d.ld_valid && !d.uop_valid && !d.tile_valid,"compute before real publication");
        else require(result==1 && d.published_epoch==epoch,"publication did not follow paid result");
        if(d.compute_valid && d.compute_ready)
            require(!bad_crc && d.published && ++compute==1,"wrong compute grant");
        if(d.ld_valid) {
            require(compute==1 && loads==readbacks && loads<2 &&
                    d.ld_row==row_addr(loads) && d.ld_col==0,"wrong stock load order or position");
            if(d.ld_ready) {
                load_tags[loads]=d.ld_tag;
                if(loads) require(load_tags[0]!=load_tags[1],"load tag did not distinguish two rows");
                ++loads;
            }
        }
        if(d.ld_rsp_valid) {
            require(readbacks<2 && loads==readbacks+1 && d.ld_rsp_tag==load_tags[readbacks] &&
                    !d.ld_rsp_status && d.ld_lane_mask==0xff && d.ld_last && !d.ld_ecc_ce &&
                    !d.ld_ecc_ue,"stock load terminal not exact paid clean row");
            for(unsigned i=0;i<8;++i)
                require(d.ld_words[i]==p159::expected_word(readbacks,i),"stock load data differs from committed record");
            if(d.ld_rsp_ready) ++readbacks;
            else ++ld_holds[readbacks];
        }
        if(d.uop_valid) {
            require(readbacks==2 && uops<2 && d.uop_desc==desc && d.uop_step==uops &&
                    d.uop_first==!uops && d.uop_last==bool(uops),"K offer before paid reads or reordered steps");
            for(unsigned i=0;i<4;++i) for(unsigned j=0;j<8;++j) {
                require(d.uop_a[i][j]==Byte(p159::operand(uops,i,j)) &&
                        d.uop_b[i][j]==Byte(p159::operand(uops,4+i,j)),"K operand lane/sign/order differs");
            }
            if(d.uop_ready) ++uops;
        }
        if(d.wb_valid && d.wb_ready)
            require(writes<uops && d.wb_step==writes++ && d.wb_desc==desc,"stock array accumulator pay order");
        if(d.array_valid) {
            require(uops==2 && writes==2 && d.array_desc==desc,"stock array output before both writes");
            if(d.array_ready) require(++array==1,"duplicate array terminal");
            else ++array_hold;
        }
        if(d.tile_valid) {
            require(array==1 && d.tile_epoch==epoch && d.tile_desc_id==desc && !d.tile_status &&
                    !d.tile_flags && !d.tile_ld_status && !d.tile_ld_ecc_ce && !d.tile_ld_ecc_ue &&
                    d.tile_ld_paid==3 && d.tile_uop_paid==3 && d.tile_array_paid,"wrong final receipt status");
            for(unsigned i=0;i<4;++i) for(unsigned j=0;j<4;++j)
                require(d.tile_data[i][j]==std::uint32_t(p159::expected_i32[4*i+j]),"independent signed I32 cell mismatch");
            if(d.tile_ready) require(++final==1,"duplicate public tile pay");
            else ++final_hold;
        }
    }
    void tick() {
        d.clk=0;
        offer_completions();
        d.eval();
        if(!d.reset) {
            require(!d.model_fault && !d.import_protocol_fault && !d.compute_protocol_fault,"protocol fault in clean/CRC scope");
            observe_memory();
            observe_import();
            observe_compute();
        }
        d.clk=1;
        d.eval();
        ++t;
        require(t<cap,"bounded trial exceeded time limit");
    }
public:
    explicit Trial(bool corrupt):bad_crc(corrupt) {
        const auto bytes=bad_crc?p159::bad_crc_member():p159::member;
        std::array<Beat,owned> beats{};
        for(unsigned i=0;i<bytes.size();++i) beats[(base%64+i)/64][(base+i)%64]=bytes[i];
        for(unsigned i=0;i<owned;++i) media[i]=secded(beats[i]);
    }
    void run() {
        d.reset=1; d.alloc_valid=0; d.import_valid=0; d.compute_valid=0;
        d.import_base=base; d.import_bytes=p159::member.size();
        d.import_window_base=first*64; d.import_window_end=(first+owned)*64;
        d.import_tag=tag; d.import_epoch=epoch; d.compute_desc_id=desc; d.compute_epoch=epoch;
        d.source_terminal_allow=0; d.gzip_terminal_allow=0; d.record_terminal_allow=0;
        d.store_terminal_allow=0; d.ld_terminal_allow=0; d.array_terminal_allow=0;
        d.result_ready=0; d.tile_ready=0; d.phy_cmd_ready=3;
        for(unsigned i=0;i<4;++i) tick();
        d.reset=0;
        while(bad_crc ? result==0 : final==0) {
            d.alloc_valid=alloc==0;
            d.import_valid=launch==0;
            d.compute_valid=compute==0;
            d.source_terminal_allow=feed_hold>=hold;
            d.gzip_terminal_allow=feed==1 && gzip_hold>=hold;
            d.record_terminal_allow=de_hold>=hold;
            d.store_terminal_allow=acks<2 && store_holds[acks]>=hold;
            d.result_ready=result_hold>=hold;
            d.ld_terminal_allow=readbacks<2 && ld_holds[readbacks]>=hold;
            d.array_terminal_allow=array_hold>=hold;
            d.tile_ready=final_hold>=hold;
            tick();
        }
        d.alloc_valid=0; d.import_valid=0;
        d.compute_valid=bad_crc; // observe a held but forever unaccepted offer on CRC failure.
        for(unsigned i=0;i<3*hold;++i) tick();
        require(feed_hold>=hold && gzip_hold>=hold && de_hold>=hold && result_hold>=hold &&
                alloc==1 && launch==1 && feed==1 && gzip==1 && de==1 && result==1,
                "missing exercised source/import hold or terminal");
        for(unsigned i=0;i<owned;++i)
            require(native_takes[i] && native_takes[i]==native_pays[i] &&
                    native_takes[i]==phy_takes[i] && phy_takes[i]==phy_pays[i],"source beat not fully and causally paid");
        if(bad_crc)
            require(!stores && !acks && !compute && !loads && !readbacks && !uops &&
                    !writes && !array && !final && !d.published,"CRC failure leaked destination work");
        else
            require(stores==2 && acks==2 && readbacks==2 && loads==2 && compute==1 && uops==2 &&
                    writes==2 && array==1 && final==1 && store_holds[0]>=hold &&
                    store_holds[1]>=hold && ld_holds[0]>=hold && ld_holds[1]>=hold &&
                    array_hold>=hold && final_hold>=hold,"missing healthy held stock and final terminals");
        std::printf("PASS p159_gzip128_tmem_%s checks=%u cycles=%u native=%u phy=%u stores=%u loads=%u uops=%u wb=%u final=%u\n",
                    bad_crc?"bad_crc":"kpair",checks,t,sum(native_pays),sum(phy_pays),stores,readbacks,uops,writes,final);
        d.final();
    }
};
}
int main(int argc,char** argv) {
    const bool bad=argc==2 && std::string(argv[1])=="bad-crc";
    if(argc>1&&!bad) return 2;
    try { Trial(bad).run(); return 0; }
    catch(const std::exception& ex) { std::fprintf(stderr,"FAIL p159 %s\n",ex.what()); return 1; }
}
