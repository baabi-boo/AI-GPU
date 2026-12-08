#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project exact P96 mounted stock verification to the raw-Snappy profile."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

INPUT_NAME = "tb_dxa_v2_rv64_guarded_role_pair_rs_host_tile.cpp"
INPUT_SHA = "f8b9a8d9ea31e8802e34e63112eb7fcdeb5a1d5cd223513e11e6825e27339125"
OUTPUT_NAME = "tb_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.cpp"
OUTPUT_SHA = "fc38c2100ad298a810df53db755c1c07666abb6200a223aa89bac70645fae07e"

WORDS = """constexpr unsigned codec_snappy=1, snappy_distance=3, dxa_de_error=5;
constexpr std::array<Quad,6> snappy_words{{
    0x80bd05e24ca67319ULL,0x51c67d2210e94fb3ULL,0x80bd05e24ca67319ULL,
    0x51c67d2210e94fb3ULL,0x80bd05e24ca67319ULL,0xdd6237fc03a4895aULL
}};
constexpr Quad decoded_word(unsigned,unsigned i){return snappy_words[i];}
constexpr Byte decoded(unsigned j,unsigned i){return Byte(decoded_word(j,i/8)>>(8*(i%8)));}
constexpr unsigned stock_probe_offset(unsigned r){return r?0x178:0x160;}
constexpr Quad stock_probe(unsigned r){return snappy_words[(stock_probe_offset(r)-0x160)/8];}
static_assert(stock_probe(0)==0x80bd05e24ca67319ULL&&stock_probe(1)==0x51c67d2210e94fb3ULL
              &&stock_probe_offset(1)+8<=0x160+48);
"""

FRAMES = """// Independent raw packet fixtures. The valid input is length48,
// literal16, COPY2 length24/distance16 (overlap), literal8. The
// semantically invalid packet starts with COPY2 distance zero. Its
// HBM media remains clean; the raw decoder must consume all 30 bytes.
constexpr std::array<Byte,30> good_frame{{
    0x30,0x3c,0x19,0x73,0xa6,0x4c,0xe2,0x05,0xbd,0x80,0xb3,0x4f,0xe9,0x10,0x22,
    0x7d,0xc6,0x51,0x5e,0x10,0x00,0x1c,0x5a,0x89,0xa4,0x03,0xfc,0x37,0x62,0xdd
}};
constexpr std::array<Byte,30> bad_frame{{
    0x30,0x02,0x00,0x00,0xa5,0xb2,0xbf,0xcc,0xd9,0xe6,0xf3,0x00,0x0d,0x1a,0x27,
    0x34,0x41,0x4e,0x5b,0x68,0x75,0x82,0x8f,0x9c,0xa9,0xb6,0xc3,0xd0,0xdd,0xea
}};
constexpr Byte frame(bool malformed,unsigned off) {return (malformed?bad_frame:good_frame)[off];}
static_assert(frame(false,1)==0x3c&&frame(true,1)==0x02&&frame(false,29)==0xdd&&
              frame(true,29)==0xea&&addr(0)+reads[2].off==0x3018&&addr(0)+reads[4].off==0x3024);
"""

NARROW = """            const auto slice=reads[j.returned];
            Quad expected=0;
            for(unsigned i=0;i<(1u<<slice.size);++i)
                expected|=Quad(frame(j.malformed(),slice.off+i))<<(8*i);
            need(!d.src_error&&!d.src_corrected&&!d.feed_error&&d.src_value==expected,
                 "raw Snappy input did not originate in the exact matching clean media slice");
            if(d.src_rsp_ready){++j.returned;j.read_bytes+=1u<<slice.size;}
"""

TAIL = """    void run_malformed_tail() {
        phase="true final physical c6 READ held after 28 clean raw decoder input bytes";
        until([&]{return tail_owed()&&job.requests==5&&job.returned==4&&job.bytes_fed==28;},
              "malformed clean-media Snappy did not consume its prefix with genuine final READ owed");
        need(live[stripe(Src)]&&live[stripe(Src)]->token.has_value(),"missing real final source PHY tag");
        const unsigned tag=*live[stripe(Src)]->token;
        for(unsigned n=0;n<hold;++n) {
            need(tail_owed()&&live[stripe(Src)]->token==tag&&job.read_bytes==28&&job.bytes_fed==28&&
                 !bit(d.phy_cpl_valid,stripe(Src))&&!d.phy_cpl_error&&!d.feed_error&&
                 !debt[P4RD].phy&&!debt[P4RD].native&&!debt[P4RD].returned&&!debt[P4RD].upstream&&
                 job.guard_done==8&&!job.decoded_bytes&&!job.n_banks&&!job.commits&&!job.codec_done&&
                 !d.decoder_out_valid&&!d.decoder_done_valid&&!d.bank_valid&&!d.commit_valid&&
                 !d.engine_terminal_fire&&!d.terminal_valid&&!d.source_event_valid&&!d.raw_valid&&
                 !d.txbar_offer[0]&&!d.txbar_offer[1]&&!job.member[0].waiter&&!job.member[1].waiter,
                 "withheld matched final clean source completion was bypassed by diagnostic, DMA or stock wake");
            ++bad_tail_hold;tick();
        }
        phase="actual final source pay and typed clean-media Snappy DISTANCE diagnostic";
        release_bad_tail=true;
        until([&]{return job.codec_done==1;},
              "clean final source return did not permit the real raw-Snappy distance terminal");
        need(debt[P4RD].phy&&debt[P4RD].native&&debt[P4RD].returned&&debt[P4RD].upstream&&
             job.requests==5&&job.returned==5&&job.read_bytes==30&&job.bytes_fed==30&&
             !job.decoded_bytes&&!job.n_banks&&!job.commits&&!d.feed_error,
             "typed failure was not from all paid clean input with zero useful output");
        finish_member(job,0);finish_member(job,1);
    }
"""

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project(data: bytes) -> bytes:
    if digest(data) != INPUT_SHA:
        raise ValueError(f"expected exact P96 C++ {INPUT_SHA}, got {digest(data)}")
    text = data.decode("utf-8", errors="strict")

    def edit(before: str, after: str, count: int = 1) -> None:
        nonlocal text
        found = text.count(before)
        if found != count:
            raise ValueError(f"frozen P96 anchor count {found}, expected {count}: {before[:90]!r}")
        text = text.replace(before, after)

    def region(first: str, following: str, new: str) -> None:
        if text.count(first) != 1 or text.count(following) != 1:
            raise ValueError(f"moved or ambiguous exact region {first!r}, {following!r}")
        start = text.index(first)
        stop = text.index(following)
        if start >= stop:
            raise ValueError("reversed frozen P96 region")
        edit(text[start:stop], new)

    edit("dxa_v2_rv64_guarded_role_pair_rs_host_tile", "dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile", 5)
    edit("// Real mounted source fill, one shared RS fabric, and two untouched stock islands.",
         "// Profile-specific raw Snappy on the mounted P96 fill/loan and two stock islands.")
    region("constexpr std::array<Quad,3> motifs", "// Architectural RV64 instructions", WORDS)
    edit("// Architectural RV64 instructions delivered unchanged at the real I port.",
         "// RV64 fixture instructions at the real I port. Role1's stock LD probes 0x178.")
    edit("struct Slice {unsigned off, size;};", """constexpr Word stock_probe_ld(unsigned r) {
    return (Word(stock_probe_offset(r))<<20)|(image[local_i]&0x000fffffu);
}
static_assert(stock_probe_ld(0)==0x1604b603u&&stock_probe_ld(1)==0x1784b603u);
struct Slice {unsigned off, size;};""")
    region("constexpr Byte frame(unsigned j,unsigned off)", "template<std::size_t N> Quad le", FRAMES)
    edit("d[6]=3; d[7]=8;", "d[6]=3; d[7]=0x18;")
    edit("FirstMedia", "Malformed", 6)
    edit("media_error()", "malformed()", 33)
    edit("constexpr std::array<unsigned,lanes> good_limit{6,1,3,2}, error_limit{2,0,2,2}, wrong_limit{};",
         "constexpr std::array<unsigned,lanes> good_limit{6,1,3,2}, malformed_limit{6,0,2,2}, wrong_limit{};")
    edit("error_limit", "malformed_limit", 2)
    edit("Quad(malformed()?3:0)", "Quad(malformed()?dxa_de_error:0)")
    edit("return malformed()?typed():motifs[group];", "return malformed()?typed():stock_probe(role);")
    edit("unsigned n_reads() const {return malformed()?1:5;}", "unsigned n_reads() const {return reads.size();}")
    edit("unsigned engine_status() const {return malformed()?3:0;}",
         """unsigned engine_status() const {return malformed()?dxa_de_error:0;}
    unsigned codec_status() const {return malformed()?snappy_distance:0;}""")
    edit("d.local_rsp_data[r][0]==motifs[j->group]", "d.local_rsp_data[r][0]==stock_probe(r)")
    edit("const unsigned expected_word=((stock_lmem_base+0x160)>>3)&0xffff;",
         "const unsigned expected_word=((stock_lmem_base+stock_probe_offset(r))>>3)&0xffff;")
    edit("const auto i=pc_index(a); return r&&i==9 ? 0x50000693u : image[i];",
         """const auto i=pc_index(a);
        if(i==local_i)return stock_probe_ld(r);
        return r&&i==9 ? 0x50000693u : image[i];""")

    edit("fill_data[8+i]=frame(0,i);", "fill_data[8+i]=frame(mode==Malformed,i);")
    edit("unsigned first_read_hold=0,audit_r=0,peer_r=0,old_cold_w=0;",
         "unsigned first_read_hold=0,bad_tail_hold=0,audit_r=0,peer_r=0,old_cold_w=0;")
    edit("bool release_fill=false,release_payload0=false,fill_guard_w=false,fill_guard_done=false;",
         "bool release_fill=false,release_payload0=false,release_bad_tail=false,fill_guard_w=false,fill_guard_done=false;")
    edit("bool media_failed(Event x) const {return mode==Malformed&&x==P0RD;}",
         "bool tail_owed() const {return mode==Malformed&&has_phy(P4RD)&&!release_bad_tail;}")
    edit("if((x==FillWR&&!release_fill)||(x==P0RD&&!release_payload0))continue;",
         """if((x==FillWR&&!release_fill)||(x==P0RD&&!release_payload0)||
               (x==P4RD&&mode==Malformed&&!release_bad_tail))continue;""")
    edit("            if(media_failed(x))d.phy_cpl_error|=1u<<l;\n", "")
    edit("event[x].wr||media_failed(x)?Code{}:f.snapshot", "event[x].wr?Code{}:f.snapshot")
    edit("bit(d.phy_cpl_error,l)==media_failed(x)", "!bit(d.phy_cpl_error,l)")
    edit("m.wr||media_failed(x)?Code{}:f.snapshot", "m.wr?Code{}:f.snapshot")
    region("                if(media_failed(x)){", "                f.phy_paid=true;debt[x].phy=true;", "")
    for old in ("bit(d.guard_rsp_error,p)", "bit(d.bridge_rsp_error,c)", "bit(d.lane_native_rsp_error,l)"):
        edit(f"{old}==media_failed(x)", f"!{old}")
    edit("m.wr||media_failed(x)?Beat{}:event_data(x)", "m.wr?Beat{}:event_data(x)", 3)
    # Any asserted PHY error is rejected while verifying its matching return.
    # This fixture never schedules one; no artificial media-failure path.
    edit("phy_errors=0,native_retire=0", "native_retire=0")
    edit("<<\" phy_errors=\"<<phy_errors", "<<\" phy_errors=0\"")

    edit("d.child_elem==3&&!d.child_codec&&d.child_decompress",
         "d.child_elem==3&&d.child_codec==codec_snappy&&d.child_decompress")
    edit("j.child==1&&!j.decode_launch&&!d.decoder_codec",
         "j.child==1&&!j.decode_launch&&d.decoder_codec==codec_snappy")
    edit("raw LZ4 decoder", "raw Snappy decoder")
    edit("raw LZ4 decode disagrees", "raw Snappy decode disagrees")
    region("            const auto slice=reads[j.returned]; const bool error=", "        }\n        if(d.decoder_in_valid)", NARROW)
    edit("d.decoder_input==frame(j.index,j.bytes_fed)", "d.decoder_input==frame(j.malformed(),j.bytes_fed)")
    edit("        if(d.decoder_out_valid) {",
         """        need(!d.feed_error,"raw codec result was replaced by a false HBM feed error");
        if(d.decoder_out_valid) {""")
    edit("""            need(!j.malformed()&&!j.codec_done&&j.bytes_fed==30&&j.decoded_bytes==48&&!d.decoder_error,
                 "raw decoder clean terminal was too early or replaced a real media error");""",
         """            need(!j.codec_done&&j.bytes_fed==30&&j.returned==reads.size()&&
                 j.decoded_bytes==j.count(0)&&d.decoder_error==j.codec_status(),
                 "raw Snappy terminal did not consume all real protected bytes or lost exact OK/DISTANCE status");""")
    edit("d.engine_status==j.engine_status()&&!d.engine_codec", "d.engine_status==j.engine_status()&&d.engine_codec==j.codec_status()")
    edit("j.codec_done==unsigned(!j.malformed())", "j.codec_done==1")
    edit("d.agg_status==j.engine_status()&&!d.agg_codec", "d.agg_status==j.engine_status()&&d.agg_codec==j.codec_status()")
    edit("j.outcome(),j.engine_status(),0,0}", "j.outcome(),j.engine_status(),j.codec_status(),0}")

    edit("const bool wanted=mode==Good||x<=P0RD;", "const bool wanted=mode==Good||x<=P4RD;")
    edit("    void mounted() {\n", TAIL+"    void mounted() {\n")
    edit("""        else step(12);
        phase=mode==Good?"true decoded writes, two distinct real RV64 stock WAIT and retire":
                         "genuine first payload READ failure on real physical token";
        release_payload0=true;
        if(mode==Malformed) {
            until([&]{return d.feed_error&&job.returned==1;},"matching failed first payload did not settle real narrow feed error");
            finish_member(job,0);finish_member(job,1);
        } else {""",
         """        else step(4);
        phase="true raw Snappy decoded writes and separate stock WAIT/retire";
        release_payload0=true;
        if(mode==Malformed) {
            run_malformed_tail();
        } else {""")
    edit("phy_reads==9&&phy_writes==3&&!phy_errors&&native_retire==12",
         "phy_reads==9&&phy_writes==3&&native_retire==12")
    edit("""            need(!pre_hold&&!audit_r&&!peer_r&&first_read_hold>=12&&
                 !job.bytes_fed&&!job.decoded_bytes&&!job.codec_done&&!job.commits&&!job.group_retires&&
                 phy_reads==3&&phy_writes==3&&phy_errors==1&&native_retire==6&&guard_admits==6&&""",
         """            need(!pre_hold&&!audit_r&&!peer_r&&first_read_hold>=4&&bad_tail_hold>=hold&&
                 job.bytes_fed==30&&job.returned==5&&!job.decoded_bytes&&job.codec_done==1&&
                 !job.commits&&!job.group_retires&&
                 phy_reads==7&&phy_writes==3&&native_retire==10&&guard_admits==10&&""")
    edit("typed first-read stock failure acquired new credit or released the real protected owner",
         "typed Snappy failure acquired new credit or released the real protected owner")
    edit('"first_payload_media_error"', '"malformed_snappy"')
    edit('"--first-payload-media-error"', '"--malformed-snappy"')
    edit('<<" first_payload_hold="<<first_read_hold', '<<" first_payload_hold="<<first_read_hold<<" bad_tail_hold="<<bad_tail_hold')
    edit('<<" payload_reads="<<guard_returns[2]<<" decoded_bytes="<<job.decoded_bytes',
         '<<" payload_reads="<<guard_returns[2]<<" codec_input="<<job.bytes_fed\n'
         '                 <<" codec_status="<<job.codec_status()<<" decoded_bytes="<<job.decoded_bytes')
    if any(old in text for old in ("FirstMedia", "media_error()", "media_failed(", "raw LZ4", "motifs[")):
        raise ValueError("legacy codec or media-failure fixture branch retained")
    return text.encode("utf-8")


def derive(data: bytes) -> bytes:
    result = project(data)
    if digest(result) != OUTPUT_SHA:
        raise ValueError("derived P101 fixture differs from its sealed receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p96_cpp", type=Path, help=f"exact verified P96 {INPUT_NAME}")
    parser.add_argument("out_dir", type=Path, nargs="?", help="fresh output directory for the generated C++")
    parser.add_argument("--check", action="store_true", help="verify exact derivation without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of --check or a fresh output directory")
    try:
        result = derive(args.p96_cpp.read_bytes())
        if not args.check:
            args.out_dir.mkdir(exist_ok=False)
            with (args.out_dir / OUTPUT_NAME).open("xb") as output:
                output.write(result)
    except (ValueError, OSError) as error:
        parser.exit(1, f"P101 derivation refused: {error}\n")
    print(f"{OUTPUT_SHA} {len(result)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
