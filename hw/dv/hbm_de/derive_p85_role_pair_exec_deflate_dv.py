#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the raw DEFLATE stock-pair witness from the exact P84 fixture.

Inputs are the deterministic P84 projection of frozen P72, not product RTL.
Generate a fresh P85 fixture directory, or verify both identities with --check.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

TOP = "tb_dxa_v2_rv64_guarded_role_pair_exec_tile"
P84_DIRECT = "36505ef021c3b5898e960a5b5662b3095d7be0b8"
P84_TREE = "ced7d73a6f885b8e78f87169f93ea3c8320f0835"
INPUTS = {
    f"{TOP}_top.sv": "b9ecbad90a7a8b84b4cbc4c32822889ef827d73adfa214c8317a458edabe2b3e",
    f"{TOP}.cpp": "8c9b8c897a698f982f4a75cd3d992bba9631153d154bc65b88ef4c5d78363998",
}


def once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"nonunique base anchor {old.splitlines()[0]!r}")
    return text.replace(old, new, 1)


def span(text: str, first: str, following: str, new: str) -> str:
    if text.count(first) != 1 or text.count(following) != 1:
        raise ValueError(f"nonunique fixture span: {first!r} to {following!r}")
    a, b = text.index(first), text.index(following)
    if a >= b:
        raise ValueError("reversed fixture span")
    return text[:a] + new + text[b:]


def derive_sv(sv: str) -> str:
    # Only trusted bind parameters and fixture constants change.
    for old, new in (
        ('.INSTANCE_ID("native-p84-pair-snappy")', '.INSTANCE_ID("native-p85-pair-deflate")'),
        ("    wire [31:0] payload_base = 32'h50240 + 32'(submit_case)*32'h80;\n"
         "    wire [31:0] source_base = payload_base + 32'h34;",
         "    wire [31:0] payload_base = (submit_case == 0) ? 32'h50240 : 32'h502c0;\n"
         "    wire [31:0] source_base = (submit_case == 0) ? 32'h5027d : 32'h502ed;\n"
         "    wire [31:0] input_length = (submit_case == 0) ? 32'd12 : 32'd19;"),
        (".bind_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(416))",
         ".bind_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(384))"),
        (".bind_extent(40'h0302020202)", ".bind_extent(40'h0202020202)"),
        (".bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(48))",
         ".bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(32))"),
        (".bind_input_bytes(32'd30)", ".bind_input_bytes(input_length)"),
        (".bind_swizzle(2'd1)", ".bind_swizzle(2'd0)"),
        (".bind_codec(2'd1)", ".bind_codec(2'd2)"),
    ):
        sv = once(sv, old, new)
    return sv


GEOMETRY = r"""constexpr unsigned addr(unsigned j){return j==0?0x5027d:0x502ed;}
constexpr unsigned input_bytes(unsigned j){return j==0?12:19;}
constexpr unsigned rank=5,element_log2=0,codec_deflate=2,dst_swizzle=0;
constexpr unsigned lmem_base=0x160;
constexpr std::array<unsigned,5> extents{{2,2,2,2,2}};
// Independent decoded little-endian words; never obtained from the encoded
// payload, the DUT, or the earlier job's SRAM state.
constexpr std::array<std::array<Quad,4>,2> record{{
    {0x09c27f3109c27f31ULL,0x09c27f3109c27f31ULL,0x09c27f3109c27f31ULL,0xb45922e109c27f31ULL},
    {0xff41ff41ff41ff41ULL,0xff41ff41ff41ff41ULL,0xff41ff41ff41ff41ULL,0xff414141ff41ff41ULL}
}};
constexpr Quad decoded_word(unsigned j,unsigned i){return record[j?1:0].at(i);}
constexpr Byte decoded(unsigned j,unsigned i){return Byte(decoded_word(j,i/8)>>(8*(i%8)));}
constexpr unsigned physical_offset(unsigned i){return i;}
constexpr unsigned probe(unsigned r){return lmem_base+physical_offset(r?24:0);}
constexpr Quad stock_probe(unsigned j,unsigned r){return decoded_word(j,r?3:0);}
constexpr Quad footprint_mask=0xffffffffULL;
static_assert(extents[0]*extents[1]*extents[2]*extents[3]*extents[4]==width
              &&probe(0)==0x160&&probe(1)==0x178);
"""

PACKETS = r"""struct Slice {unsigned off, size;};
constexpr std::array<Slice,4> pulls{{{0,0},{1,1},{3,3},{11,3}}};
constexpr Slice source_slice(unsigned j,unsigned k) {
    return !j&&k==3 ? Slice{11,0} : pulls.at(k);
}
// Raw BFINAL=1 with independently generated BTYPE=01 and BTYPE=10 frames.
constexpr std::array<Byte,12> fixed_frame{{
    0x33,0xac,0x3f,0xc4,0x89,0x0b,0x3f,0x54,0x8a,0xdc,0x02,0x00
}};
constexpr std::array<Byte,19> dynamic_frame{{
    0x0d,0x83,0x05,0x09,0x00,0x00,0x00,0x80,0xb6,0xf9,0x7f,0x94,0x11,0xb8,0xbb,0xbb,0xbb,0xbb,0x60
}};
constexpr Byte frame(unsigned j,unsigned i){return j?dynamic_frame.at(i):fixed_frame.at(i);}
static_assert((fixed_frame[0]&7)==3&&(dynamic_frame[0]&7)==5
              &&fixed_frame.size()==input_bytes(0)&&dynamic_frame.size()==input_bytes(1)
              &&addr(0)+source_slice(0,2).off==0x50280&&addr(0)+input_bytes(0)==0x50289
              &&addr(1)+source_slice(1,3).off==0x502f8&&addr(1)+input_bytes(1)==0x50300
              &&beat_of(addr(1)+source_slice(1,3).off)==0x140b);
"""

RUN = r"""    void good_paid(const Job& j) {
        need(j.child==1&&j.decode_launch==1&&j.bytes_fed==input_bytes(j.index)&&j.decoded_bytes==width
             &&j.codec_done==1&&j.engine==1&&j.aggregate==1&&j.returned==j.n_reads()
             &&j.footprint==std::array<Quad,3>{footprint_mask,0,footprint_mask}
             &&j.n_banks==64&&j.commits==64&&j.group_retires==1,
             "success did not conserve actual fixed/dynamic bytes and both selected stock footprints");
        need(d.runtime_ready&&d.boot_mounted&&!d.group_quarantined&&!d.lease_active
             &&backing.at(6)==descriptor(j.index,0)&&backing.at(7)==descriptor(j.index,1),
             "success did not preserve the exact descriptor and true own group retirement");
    }
public:
    void run() {
        cold_boot();
        auto& fixed=jobs[0]; auto& dynamic=jobs[1];
        run_job(fixed);good_paid(fixed);
        need(!d.submit_valid&&d.submit_epoch==fixed.epoch()&&!d.submit_ready&&!d.host_bind_fire,
             "the retired fixed epoch incorrectly authorized replay");
        configure_submit(dynamic.index);settle();
        until([&]{return d.submit_ready&&d.bind_ranges_ok;},
              "fresh dynamic epoch, member sequences and true post-retirement phase did not qualify");
        need(!d.submit_valid&&!d.host_bind_fire&&!d.lease_active,
             "readiness spent an unoffered fresh dynamic context");
        run_job(dynamic);good_paid(dynamic);
        need(!d.submit_valid&&d.submit_epoch==dynamic.epoch()&&!d.submit_ready&&!d.host_bind_fire,
             "second retired identity incorrectly authorized replay");
        const unsigned fetches=i_guard_paid[0]+i_guard_paid[1];
        need(boot_starts_total==1&&boot_frames_total==boot_beats.size()&&boot_receipts_total==1&&mounts_total==1
             &&live_handoffs==1&&guard_transfers==guard_returns&&guard_transfers[boot_client]==2*boot_beats.size()
             &&guard_transfers[0]==4&&guard_transfers[1]==4&&guard_transfers[2]==8
             &&guard_transfers[3]==4&&guard_transfers[4]==4
             &&guard_transfers[first_i_client]==i_guard_paid[0]&&guard_transfers[first_i_client+1]==i_guard_paid[1]
             &&i_req==i_ret&&i_ret==fetches+4&&d_req==d_ret
             &&phy_reads==fetches+44&&phy_writes==32&&native_retire==fetches+76
             &&paid_backing_stores==4&&masked_reads==std::array<unsigned,2>{2,2}
             &&cold_refused==hold&&boot_waits>hold&&receipt_waits>=hold&&first_fetch_hold==2*hold&&exit_hold==4*hold,
             "same cold model did not conserve real physical, firmware, and both group retirement debts");
        for(unsigned beat:boot_beats) if(beat>=0x1400)
            need(backing.at(beat)==provisioned(beat),"an immutable input frame or stock instruction beat was modified");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_exec_deflate checks="<<checks<<" cycles="<<cycles
            <<" boots="<<boot_starts_total<<" boot_frames="<<boot_frames_total<<" boot_receipts="<<boot_receipts_total
            <<" mounts="<<mounts_total<<" registered_handoffs="<<live_handoffs<<" stock_i_reads="<<fetches
            <<" fixed_epoch="<<fixed.epoch()<<" dynamic_epoch="<<dynamic.epoch()
            <<" source_reads_fixed="<<fixed.returned<<" source_reads_dynamic="<<dynamic.returned
            <<" fixed_codec_in="<<fixed.bytes_fed<<" fixed_codec_out="<<fixed.decoded_bytes
            <<" dynamic_codec_in="<<dynamic.bytes_fed<<" dynamic_codec_out="<<dynamic.decoded_bytes
            <<" fixed_bank="<<fixed.n_banks<<" fixed_commits="<<fixed.commits
            <<" dynamic_bank="<<dynamic.n_banks<<" dynamic_commits="<<dynamic.commits
            <<" fixed_role0_ld="<<recovered_output[fixed.index][0]<<" fixed_role1_ld="<<recovered_output[fixed.index][1]
            <<" dynamic_role0_ld="<<recovered_output[dynamic.index][0]<<" dynamic_role1_ld="<<recovered_output[dynamic.index][1]
            <<" peer_wait_code_hold="<<fixed.member[0].peer_held+dynamic.member[0].peer_held
            <<" good_wakes="<<fixed.member[0].wakes+fixed.member[1].wakes+dynamic.member[0].wakes+dynamic.member[1].wakes
            <<" good_lmem_reads="<<fixed.member[0].local_returns+fixed.member[1].local_returns
                                +dynamic.member[0].local_returns+dynamic.member[1].local_returns
            <<" real_native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
            <<" group_retires="<<fixed.group_retires+dynamic.group_retires<<"\n";
        d.final();
    }
"""


def derive_cpp(cpp: str) -> str:
    def edit(old: str, new: str) -> None:
        nonlocal cpp
        cpp = once(cpp, old, new)

    edit("// P84 uses one exact cold boot for sequential good and malformed rank-five raw Snappy epochs.",
         "// P85 verifies two valid rank-five raw DEFLATE epochs through one real cold boot.")
    edit("constexpr unsigned roles=3, selected=5, width=48, budget=12000, timeout=3200;",
         "constexpr unsigned roles=3, selected=5, width=32, budget=12000, timeout=3200;")
    edit("constexpr std::array<Word,3> epochs{{0x0101005a,0x0102005a,0x0103005a}};",
         "constexpr std::array<Word,2> epochs{{0x0101005a,0x0102005a}};")
    cpp = span(cpp, "constexpr unsigned addr(unsigned j)", "// Architectural RV64 instructions", GEOMETRY)
    cpp = span(cpp, "struct Slice {unsigned off, size;};", "template<std::size_t N> Quad le", PACKETS)
    edit("    0x03000393u,              // 24 li t2,48",
         "    0x02000393u,              // 24 li t2,32")
    edit("d[6]=element_log2; d[7]=dst_swizzle | 8u | (codec_snappy<<4);",
         "d[6]=element_log2; d[7]=dst_swizzle | 8u | (codec_deflate<<4);")
    edit("    d[94]=width; d[98]=input_bytes;", "    d[94]=width; d[98]=Byte(input_bytes(j));")
    edit("""    bool malformed() const {return group==1;}
    Word seq() const {return seq_for(group,role);}
    unsigned count(unsigned) const {return malformed()?0:width;}
    Quad typed() const {return (Quad(malformed()?DE_ERROR:0)<<32)|count(0);}
    Quad output() const {return malformed()?typed():stock_probe(role);}""",
         """    bool malformed() const {return false;}
    Word seq() const {return seq_for(group,role);}
    unsigned count(unsigned) const {return width;}
    Quad typed() const {return width;}
    Quad output() const {return stock_probe(group,role);}""")
    edit("""    bool malformed() const {return index==1;}
    unsigned n_reads() const {return reads.size();}
    unsigned n_guard() const {return 4+n_reads();}
    unsigned count(unsigned c) const {return c==1||malformed()?0:width;}
    unsigned bank_total() const {return count(0)+count(2);}
    unsigned outcome() const {return malformed()?CTA_TRANSFER:0;}
    unsigned engine_status() const {return malformed()?DE_ERROR:0;}
    unsigned codec() const {return malformed()?DISTANCE:0;}
    unsigned pub_status() const {return 0;}
    unsigned kind() const {return malformed()?ROLE_TRANSFER:0;}""",
         """    bool malformed() const {return false;}
    unsigned n_reads() const {return pulls.size();}
    unsigned n_guard() const {return 4+n_reads();}
    unsigned count(unsigned c) const {return c==1?0:width;}
    unsigned bank_total() const {return count(0)+count(2);}
    unsigned outcome() const {return 0;}
    unsigned engine_status() const {return 0;}
    unsigned codec() const {return 0;}
    unsigned pub_status() const {return 0;}
    unsigned kind() const {return 0;}""")
    edit("    std::array<Job,3> jobs{{{0},{1},{2}}};", "    std::array<Job,2> jobs{{{0},{1}}};")
    edit("    std::array<std::array<Quad,2>,3> recovered_output{};",
         "    std::array<std::array<Quad,2>,2> recovered_output{};")
    edit("    unsigned bad_tail_hold=0,bad_host_hold=0,blocked_reuse=0;\n    bool release_bad_tail=false;\n", "")
    edit("""            for(unsigned j=0;j<frames.size();++j)
                if(a>=addr(j)&&a<addr(j)+input_bytes) bytes[i]=frame(j,unsigned(a)-addr(j));""",
         """            for(unsigned j=0;j<jobs.size();++j)
                if(a>=addr(j)&&a<addr(j)+input_bytes(j)) bytes[i]=frame(j,unsigned(a)-addr(j));""")
    edit("beat_of(addr(j.index)+reads.at(i-4).off)", "beat_of(addr(j.index)+source_slice(j.index,i-4).off)")
    edit("""            if(client==2&&job&&job->malformed()&&!release_bad_tail
               &&job->requests==job->n_reads()&&f->beat==beat_of(addr(job->index)+reads.back().off))
                postpone=true;
""", "")
    edit('        if(j.malformed()) need(!d.bank_valid&&!d.bank_fire&&!d.commit_valid,"malformed Snappy emitted a stock bank offer or commit");\n', "")
    edit("need(!j.malformed()&&j.child==1&&j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)&&delta<64",
         "need(j.child==1&&j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)&&delta<width")
    edit("unpack<32>(d.bank_data[c])[off]==decoded(elem)", "unpack<32>(d.bank_data[c])[off]==decoded(j.index,elem)")
    edit("real bank offer changed rank-five swizzled physical offset, literal/copy byte or one-byte strobe",
         "real bank offer changed rank-five physical offset, decoded DEFLATE byte or one-byte strobe")
    edit("constexpr Quad extent_record=0x0302020202ULL;", "constexpr Quad extent_record=0x0202020202ULL;")
    edit("d.child_input_bytes==input_bytes", "d.child_input_bytes==input_bytes(j.index)")
    edit("d.child_codec==codec_snappy", "d.child_codec==codec_deflate")
    edit("d.decoder_codec==codec_snappy", "d.decoder_codec==codec_deflate")
    edit("d.decoder_input_count==input_bytes", "d.decoder_input_count==input_bytes(j.index)")
    edit("wrong actual raw Snappy decoder admission", "wrong actual raw DEFLATE decoder admission")
    edit("reads.at(j.requests).off&&d.src_size==reads.at(j.requests).size",
         "source_slice(j.index,j.requests).off&&d.src_size==source_slice(j.index,j.requests).size")
    edit("const auto slice=reads.at(j.returned);", "const auto slice=source_slice(j.index,j.returned);")
    edit("need(!j.malformed()&&j.decoded_bytes<width&&d.decoder_output==decoded(j.decoded_bytes)",
         "need(j.decoded_bytes<width&&d.decoder_output==decoded(j.index,j.decoded_bytes)")
    edit("raw Snappy produced a wrong overlapping-copy byte, wrong last, or malformed output",
         "raw fixed/dynamic DEFLATE failed the independently decoded byte or final-byte position")
    edit("j.bytes_fed==input_bytes&&j.returned==reads.size()", "j.bytes_fed==input_bytes(j.index)&&j.returned==j.n_reads()")
    edit("decoder did not drain the complete real input or lost its exact DISTANCE/OK diagnostic",
         "decoder did not consume the complete clean frame and report a genuine successful terminal")
    edit("d.local_rsp_data[r][0]==stock_probe(r)", "d.local_rsp_data[r][0]==stock_probe(j->group,r)")
    edit("    void run_job(Job& j) {\n        begin_job(j);",
         "    void run_job(Job& j) {\n        hold_first_fetch=true;\n        begin_job(j);")
    edit("code, ordinary seed or either exact Snappy frame escaped true physical boot provisioning",
         "code, ordinary seed or exact valid DEFLATE frame escaped true physical boot provisioning")
    cpp = span(cpp, "    void run_malformed(Job& j)", "};\n}\nint main(int argc,char** argv)", RUN)
    edit('std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_snappy: "',
         'std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_deflate: "')
    for obsolete in ("Snappy", "codec_snappy", "run_malformed(", "release_bad_tail", "0xa7", "DISTANCE"):
        if obsolete in cpp:
            raise ValueError(f"undesired fixture text remained: {obsolete}")
    return cpp


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def derive(directory: Path) -> dict[str, bytes]:
    snapshots: dict[str, str] = {}
    for name, expected in INPUTS.items():
        blob = (directory/name).read_bytes()
        actual = digest(blob)
        if actual != expected:
            raise ValueError(f"{name}: expected {expected}, got {actual}")
        snapshots[name] = blob.decode("utf-8")
    return {name: (derive_sv(text) if name.endswith(".sv") else derive_cpp(text)).encode("utf-8")
            for name, text in snapshots.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="exact generated P84 fixture directory")
    parser.add_argument("output", type=Path, nargs="?", help="fresh derived fixture directory")
    parser.add_argument("--check", action="store_true", help="verify, derive and hash without writing")
    args = parser.parse_args()
    if bool(args.check) == (args.output is not None):
        parser.error("provide exactly one of --check and a fresh output directory")
    try:
        outputs = derive(args.baseline)
        if args.output is not None:
            args.output.mkdir()
            for name, data in outputs.items():
                with (args.output/name).open("xb") as out:
                    out.write(data)
        for name, data in outputs.items():
            print(f"{digest(data)} {len(data)} {name}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"derive P85 fixture: {exc}\n")


if __name__ == "__main__":
    main()
