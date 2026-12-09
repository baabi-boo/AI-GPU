// SPDX-License-Identifier: Apache-2.0
#include "Vtb_p166_dxa_le128_top.h"
#include "dxa_le128.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <functional>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using namespace vortex::dxa::le128;
using Line = std::array<std::uint8_t,64>;
constexpr unsigned slot_beat = 0x8000 / 64;
constexpr unsigned lmem = 0x80;

template<class T>
Line take_line(const T& w) {
    Line line{};
    for(unsigned i=0;i<line.size();++i) line[i]=static_cast<std::uint8_t>(w[i/4]>>(8*(i&3)));
    return line;
}
template<class T>
void give_line(T& w,const Line& line) {
    for(unsigned k=0;k<16;++k) {
        std::uint32_t v=0;
        for(unsigned j=0;j<4;++j) v|=std::uint32_t(line[4*k+j])<<(8*j);
        w[k]=v;
    }
}
Line line_of(const WireRecord& x,unsigned line) {
    Line p{};
    for(unsigned i=0;i<64;++i) p[i]=x[64*line+i];
    return p;
}
void insert_line(WireRecord& x,unsigned line,const Line& p) {
    for(unsigned i=0;i<64;++i) x[64*line+i]=p[i];
}
template<unsigned Bits,std::size_t N,class F>
std::uint64_t pack_axes(F f) {
    static_assert(N*Bits<=64);
    std::uint64_t bits=0;
    for(unsigned i=0;i<N;++i) bits|=(std::uint64_t(f(i))&((std::uint64_t{1}<<Bits)-1))<<(i*Bits);
    return bits;
}
std::uint64_t shape(const Descriptor& d) {return pack_axes<8,5>([&](auto i){return d.axes[i].shape;});}
std::uint64_t extent(const Descriptor& d) {return pack_axes<8,5>([&](auto i){return d.axes[i].extent;});}
std::uint64_t origin(const Descriptor& d) {return pack_axes<9,5>([&](auto i){return d.axes[i].origin;});}
std::uint16_t pair(const std::array<std::uint16_t,2>& p) {
    return static_cast<std::uint16_t>(pack_axes<8,2>([&](auto i){return p[i];}));
}
bool same(const Descriptor& a,const Descriptor& b) {
    for(unsigned i=0;i<5;++i) {
        const auto& x=a.axes[i]; const auto& y=b.axes[i];
        if(x.shape!=y.shape||x.extent!=y.extent||x.origin!=y.origin||x.stride!=y.stride) return false;
    }
    return a.source==b.source&&a.rank==b.rank&&a.element_log2==b.element_log2&&a.swizzle==b.swizzle&&
        a.out_of_bounds_fill==b.out_of_bounds_fill&&a.expected_bytes==b.expected_bytes&&a.input_bytes==b.input_bytes&&
        a.image.batch==b.image.batch&&a.image.step==b.image.step&&a.image.dilation==b.image.dilation&&a.image.pad==b.image.pad&&
        a.im2col==b.im2col&&a.compressed==b.compressed&&a.codec==b.codec;
}

struct Pending { unsigned tag,line,due; Line data; };
class Bench {
    VerilatedContext ctx;
    Vtb_p166_dxa_le128_top d{&ctx};
    WireRecord expected{},media{};
    std::optional<Pending> wr,rd;
    Descriptor want{};
    unsigned case_no=0,cycles=0,checks=0;
    unsigned w_offers=0,w_pays=0,r_offers=0,r_pays=0,c_pay=0,f_pay=0,p_pay=0;
    unsigned c_held=0,f_held=0,p_held=0;
    unsigned held_commands=0,held_write_offers=0,held_read_offers=0,held_reports=0;
    unsigned total_w=0,total_r=0,total_c=0,total_fetch=0,total_pub=0;
    unsigned pub_cases=0,sw_cases=0,bad_record_cases=0,bad_span_cases=0;
    unsigned status=0;
    bool pub=false;

    void check(bool pass,const char* detail) {
        ++checks;
        if(!pass) throw std::runtime_error(std::string(detail)+" at case "+std::to_string(case_no)+", cycle "+std::to_string(cycles));
    }
    void reset_case() {
        d.reset=1; d.clk=0;
        d.publish_valid=d.direct_fetch_valid=d.publish_rsp_ready=d.direct_fetch_rsp_ready=d.dxa_cmd_ready=0;
        d.wr_req_ready=d.rd_req_ready=d.wr_rsp_valid=d.rd_rsp_valid=0;
        d.wr_rsp_op=d.rd_rsp_op=d.wr_rsp_tag=d.rd_rsp_tag=0;
        d.wr_rsp_corrected=d.rd_rsp_corrected=d.wr_rsp_error=d.rd_rsp_error=0;
        give_line(d.wr_rsp_data,{});give_line(d.rd_rsp_data,{});
        d.eval(); d.clk=1; d.eval(); d.clk=0; d.eval();
        d.reset=0;
    }
    void drive_typed() {
        d.publish_rank=want.rank; d.publish_elem_log2=want.element_log2; d.publish_source_base=want.source;
        d.publish_shape=shape(want); d.publish_extent=extent(want); d.publish_origin=origin(want);
        for(unsigned i=0;i<5;++i)d.publish_strides[i]=want.axes[i].stride;
        d.publish_expected_bytes=want.expected_bytes; d.publish_oob_fill=want.out_of_bounds_fill;
        d.publish_swizzle=want.swizzle; d.publish_im2col=want.im2col; d.publish_batch=want.image.batch;
        d.publish_step=pair(want.image.step); d.publish_dilation=pair(want.image.dilation); d.publish_pad=pair(want.image.pad);
        d.publish_decompress=want.compressed; d.publish_codec=static_cast<unsigned>(want.codec); d.publish_input_bytes=want.input_bytes;
    }
    void drive() {
        d.wr_req_ready=(cycles%4)==3;
        d.rd_req_ready=(cycles%3)==2;
        d.dxa_cmd_ready=c_held>=4;
        d.direct_fetch_rsp_ready=f_held>=3;
        d.publish_rsp_ready=p_held>=3;
        d.wr_rsp_valid=wr&&cycles>=wr->due;
        d.wr_rsp_op=1; d.wr_rsp_tag=wr?wr->tag:0;
        d.rd_rsp_valid=rd&&cycles>=rd->due;
        d.rd_rsp_op=0;d.rd_rsp_tag=rd?rd->tag:0;
        give_line(d.rd_rsp_data,rd?rd->data:Line{});
    }
    void observe() {
        check(!d.pub_protocol_fault&&!d.rd_protocol_fault,"unexpected P32/P33 protocol diagnostic");
        if(d.wr_req_valid) {
            check(pub&&!wr&&w_offers<2&&d.wr_req_op==1&&d.wr_req_beat==slot_beat+w_offers
                   &&d.wr_req_strobe==UINT64_MAX,"actual P33 typed full beat offer has wrong geometry");
            const auto line=take_line(d.wr_req_data);
            check(line==line_of(expected,w_offers),"all P33-produced bytes must match host encoder");
            if(d.wr_req_ready) wr=Pending{d.wr_req_tag,w_offers++,cycles+3,line};
            else ++held_write_offers;
        }
        if(d.wr_rsp_valid&&d.wr_rsp_ready) {
            check(wr&&wr->line==w_pays,"unexpected actual writer result");
            insert_line(media,wr->line,wr->data);
            wr.reset();++w_pays;++total_w;
        }
        if(d.rd_req_valid) {
            check(!rd&&r_offers<2&&d.rd_req_op==0&&d.rd_req_beat==slot_beat+r_offers&&
                  !d.rd_req_strobe&&take_line(d.rd_req_data)==Line{}&&(!pub||w_pays==2),
                  "actual P32 fetch started without both paid beats or with incorrect read shape");
            if(d.rd_req_ready) {
                const auto line=line_of(media,r_offers);
                rd=Pending{d.rd_req_tag,r_offers++,cycles+4,line};
            } else ++held_read_offers;
        }
        if(d.rd_rsp_valid&&d.rd_rsp_ready) {
            check(rd&&rd->line==r_pays,"unexpected actual read result payment");
            rd.reset();++r_pays;++total_r;
        }
        if(d.dxa_cmd_valid) {
            check(status==0&&r_pays==2&&!c_pay&&d.dxa_cmd_tag==d.request_tag&&d.dxa_cmd_cta_mask==5&&d.dxa_cmd_lmem_base==lmem,
                  "P32 command offered before complete successful validation or wrong context");
            check(d.dxa_cmd_rank==want.rank&&d.dxa_cmd_elem_log2==want.element_log2&&d.dxa_cmd_source_base==want.source&&
                  d.dxa_cmd_shape==shape(want)&&d.dxa_cmd_extent==extent(want)&&d.dxa_cmd_origin==origin(want)&&
                  d.dxa_cmd_expected_bytes==want.expected_bytes&&d.dxa_cmd_oob_fill==want.out_of_bounds_fill,
                  "actual independently-decoded P32 descriptor values differ from host typed inputs");
            check(d.dxa_cmd_swizzle==want.swizzle&&bool(d.dxa_cmd_im2col)==want.im2col&&d.dxa_cmd_batch==want.image.batch&&
                  d.dxa_cmd_step==pair(want.image.step)&&d.dxa_cmd_dilation==pair(want.image.dilation)&&d.dxa_cmd_pad==pair(want.image.pad)&&
                  bool(d.dxa_cmd_decompress)==want.compressed&&d.dxa_cmd_codec==static_cast<unsigned>(want.codec)&&
                  d.dxa_cmd_input_bytes==want.input_bytes,"actual P32 image/compression axes differ");
            for(unsigned i=0;i<5;++i)check(d.dxa_cmd_strides[i]==want.axes[i].stride,"actual P32 stride differs");
            if(d.dxa_cmd_ready){++c_pay;++total_c;}else {++c_held;++held_commands;}
        }
        if(d.fetch_rsp_valid) {
            check(d.fetch_rsp_tag==d.request_tag&&d.fetch_rsp_status==status&&d.fetch_rsp_meta_beats==2&&!d.fetch_rsp_corrected&&
                  r_pays==2&&c_pay==unsigned(status==0),"actual typed P32 result before expected desc command or denial");
            if(!d.p32_rsp_ready){++f_held;++held_reports;}
            else {++f_pay;++total_fetch;}
        }
        if(d.publish_rsp_valid) {
            check(pub&&status==0&&d.publish_rsp_tag==d.request_tag&&!d.publish_rsp_status&&
                  d.publish_rsp_committed_bytes==128&&d.publish_rsp_fetch_valid&&!d.publish_rsp_fetch_status&&
                  d.publish_rsp_fetch_meta_beats==2&&!d.publish_rsp_fetch_corrected&&f_pay==1,
                  "publish didn't preserve actual typed fetch receipt");
            if(d.publish_rsp_ready){++p_pay;++total_pub;}else {++p_held;++held_reports;}
        }
    }
    void tick() {
        d.clk=0;drive();d.eval();observe();
        d.clk=1;d.eval();++cycles;
    }
public:
    Bench(int argc,char** argv) {ctx.commandArgs(argc,argv);}
    void run(const Descriptor& x,bool use_pub,unsigned result,
             const std::function<void(WireRecord&)>& corrupt={}) {
        ++case_no;pub=use_pub;status=result;want=x;
        wr.reset();rd.reset();w_offers=w_pays=r_offers=r_pays=c_pay=f_pay=p_pay=0;c_held=f_held=p_held=0;
        check(encode(want,expected)==WireStatus::ok,"positive host fixture is not canonical");
        Descriptor recovered{};
        check(decode(expected,recovered)==WireStatus::ok&&same(want,recovered),"host roundtrip lost typed fields");
        media=pub?WireRecord{}:expected;
        if(corrupt) corrupt(media);
        const auto sw_status=decode(media,recovered);
        if(!pub) check((sw_status==WireStatus::ok)==(status!=3),
                       "wire validity diverged from actual RTL record grammar");
        reset_case();
        d.use_publisher=pub;d.request_tag=static_cast<std::uint8_t>(0x31+case_no);
        drive_typed();
        d.publish_valid=pub;d.direct_fetch_valid=!pub;
        d.eval();
        check(pub?bool(d.publish_ready):bool(d.direct_fetch_ready),"fresh exact descriptor ingress not ready");
        tick();d.publish_valid=d.direct_fetch_valid=0;
        for(unsigned i=0;i<280&&!(pub?p_pay:f_pay);++i) tick();
        check(r_pays==2&&r_offers==2&&f_pay==1&&c_pay==unsigned(status==0)&&
              w_pays==(pub?2:0)&&p_pay==unsigned(pub)&&!wr&&!rd,"actual terminal/guard ledgers incomplete");
        if(pub) {
            check(decode(media,recovered)==WireStatus::ok&&same(want,recovered),
                  "host decoding sampled actual P33 storage lost fields");
            ++pub_cases;
        } else ++sw_cases;
        if(status==3)++bad_record_cases;
        if(status==4)++bad_span_cases;
    }
    void finish() {
        check(case_no==pub_cases+sw_cases&&pub_cases>30&&sw_cases>40&&bad_record_cases>6&&bad_span_cases==3&&
              total_w==2*pub_cases&&total_r==2*case_no&&total_pub==pub_cases&&total_fetch==case_no&&
              total_c==case_no-bad_record_cases-bad_span_cases&&held_commands>0&&
              held_write_offers>0&&held_read_offers>0&&held_reports>0,"exact differential corpus did not really exercise holds and endpoints");
        std::cout<<"PASS p166_dxa_le128 checks="<<checks<<" cycles="<<cycles<<" cases="<<case_no
                 <<" p33_wire_cases="<<pub_cases<<" host_wire_cases="<<sw_cases<<" bad_records="<<bad_record_cases
                 <<" bad_spans="<<bad_span_cases<<" p33_actual_writes="<<total_w<<" p32_actual_reads="<<total_r
                 <<" p32_commands="<<total_c<<" p32_results="<<total_fetch<<" p33_results="<<total_pub
                 <<" held_writes="<<held_write_offers<<" held_reads="<<held_read_offers
                 <<" held_commands="<<held_commands<<" held_reports="<<held_reports<<'\n';
        d.final();
    }
};

Descriptor baseline() {
    Descriptor d{};d.rank=1;d.element_log2=2;d.source=0x23d;d.axes[0]={5,5,-256,4};
    d.expected_bytes=20;d.out_of_bounds_fill=0xfedcba9876543210ULL;return d;
}
unsigned roll(std::uint32_t& s) {
    s^=s<<13;s^=s>>17;s^=s<<5;return s;
}
} // namespace

int main(int argc,char** argv) {
    try {
        Bench bench(argc,argv);
        const auto d=baseline();
        bench.run(d,true,0);bench.run(d,false,0);
        auto e=d;e.axes[0].origin=255;bench.run(e,true,0);bench.run(e,false,0);
        for(unsigned c=0;c<3;++c) {
            auto f=d;f.compressed=true;f.codec=static_cast<Codec>(c);f.input_bytes=31;f.axes[0].shape=0;
            bench.run(f,true,0);bench.run(f,false,0);
        }
        auto g=d;g.rank=5;g.im2col=true;g.swizzle=3;g.image.step={1,2};g.image.dilation={3,1};g.image.pad={1,0};
        for(auto& a:g.axes)a={3,1,-1,4};
        g.axes[4].shape=0;g.expected_bytes=4;
        bench.run(g,true,0);bench.run(g,false,0);
        std::uint32_t seed=0xa153ea12;
        for(unsigned i=0;i<36;++i) {
            auto v=d;v.rank=static_cast<std::uint8_t>(1+roll(seed)%5);v.axes={};
            v.element_log2=static_cast<std::uint8_t>(roll(seed)%4);
            v.swizzle=static_cast<std::uint8_t>(roll(seed)%4);
            v.expected_bytes=1u<<v.element_log2;
            v.source=0x220+roll(seed)%64;
            const auto fill_hi=roll(seed),fill_lo=roll(seed);
            v.out_of_bounds_fill=(std::uint64_t(fill_hi)<<32)|fill_lo;
            for(unsigned k=0;k<v.rank;++k)
                v.axes[k]={static_cast<std::uint16_t>(1+roll(seed)%4),1,
                    static_cast<std::int32_t>(roll(seed)%512)-256,roll(seed)%31};
            bench.run(v,true,0);bench.run(v,false,0);
        }
        auto bad=[&](unsigned byte,unsigned value){bench.run(d,false,3,[&](auto& x){x[byte]=static_cast<std::uint8_t>(value);});};
        bad(0,0);bad(4,2);bad(5,0);bad(5,6);bad(6,4);bad(7,0x80);bad(116,1);
        bad(17,1);bad(28,2);bad(60,1);bad(12,1);bad(95,0x40);
        bench.run(d,false,3,[](auto& x){x[36]=0;x[37]=1;x[38]=0;x[39]=0;}); // +256 outside signed nine bits
        bench.run(d,false,3,[](auto& x){x[36]=0xff;x[37]=0xfe;x[38]=0xff;x[39]=0xff;}); // -257
        auto outside=d;outside.source=0x80000000;bench.run(outside,false,4);
        outside=d;outside.axes[0].stride=0xffffffff;bench.run(outside,false,4);
        outside=d;outside.expected_bytes=16383;bench.run(outside,false,4);
        bench.finish();
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"P166 differential: "<<e.what()<<'\n';
        return 1;
    }
}
