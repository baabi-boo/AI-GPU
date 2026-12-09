#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind exact P112 stock, c0/c7 and modeled PHY evidence to a raw affine-five oracle."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_rs_audited_affine5_tile"
SOURCE_SHA256 = "db20a01c9a46f281e5475fc9b6ed550c643c294d6a1e80cbe1f6002ed61734d5"
OUTPUT = "tb_" + NEW + ".cpp"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def project(raw):
    require(sha256(raw).hexdigest() == SOURCE_SHA256, "nonexact frozen P112 driver")
    source = raw.decode("ascii")
    text = source
    edits = []

    def one(before, after):
        nonlocal text
        require(before != after and text.count(before) == 1,
                f"nonunique expected P112 C++ anchor: {before[:160]!r}")
        text = text.replace(before, after, 1)
        edits.append((before, after))

    def span(start, stop, after):
        require(text.count(start) == text.count(stop) == 1,
                f"nonunique expected P112 C++ region: {start!r} .. {stop!r}")
        begin = text.index(start)
        end = text.index(stop, begin + len(start))
        one(text[begin:end] + stop, after + stop)

    one(f'#include "Vtb_{OLD}_top.h"', f'#include "Vtb_{NEW}_top.h"')
    one(f"    Vtb_{OLD}_top d;", f"    Vtb_{NEW}_top d;")
    one("// Two independently resident raw Snappy loans, qualified by real readback before stock.",
        "// Exact affine-five bytes from two independently uploaded and audited stock scopes.")
    one("roles=3, selected=5, width=72, budget=12000, timeout=3200;",
        "roles=3, selected=5, width=48, budget=12000, timeout=3200;")
    span("constexpr unsigned source_addr(", "constexpr Word bne(", """\
constexpr unsigned source_addr(unsigned s){return unsigned(source_bases[s]);}
constexpr unsigned row_base(unsigned){return 0x160/32;}
constexpr unsigned dxa_gmem_error=3, first_upper=28;
constexpr unsigned mismatch_byte=19, overrun_offset=59;
constexpr Byte mismatch_delta=0x3b, oob_fill=0xe7;
constexpr std::array<unsigned,5> shape{2,2,2,2,2};
constexpr std::array<unsigned,5> extents{2,2,2,2,3};
constexpr std::array<unsigned,5> strides{1,3,8,17,40};
constexpr unsigned physical_elements=32;
struct Element {bool valid; unsigned off;};
constexpr Element mapped(unsigned output) {
    unsigned off=0;
    for(unsigned axis=0;axis<shape.size();++axis) {
        const unsigned coordinate=output%extents[axis]; output/=extents[axis];
        if(coordinate>=shape[axis])return {false,0};
        off+=strides[axis]*coordinate;
    }
    return {output==0,off};
}
constexpr Byte source_byte(unsigned s,unsigned off) {return Byte(0x31+0x55*off+22*s);}
constexpr Byte output_byte(unsigned s,unsigned elem) {
    const auto m=mapped(elem);
    return m.valid?source_byte(s,m.off):oob_fill;
}
constexpr Quad source_probe(unsigned s,unsigned role) {
    Quad value=0;
    for(unsigned n=0;n<8;++n)value|=Quad(output_byte(s,(role?24u:0u)+n))<<(8*n);
    return value;
}
constexpr unsigned stock_probe_offset(unsigned r){return r?0x178:0x160;}
static_assert(source_probe(0,0)==0x2dd82ed985308631ULL&&source_probe(0,1)==0x1ac51bc6721d731eULL
              &&source_probe(1,0)==0x43ee44ef9b469c47ULL&&source_probe(1,1)==0x30db31dc88338934ULL
              &&stock_probe_offset(1)+8==0x160+physical_elements);
// Role 0 reads the lowest eight logical outputs; role 2 reads outputs
// 24..31 spanning lower and upper original source beats.
""")
    one("0x04800393u,                  // 20: li   t2, 72 (expected successful byte count)",
        "0x03000393u,                  // 20: li   t2, 48 (expected successful byte count)")
    one("stock_probe_ld(1)==0x1a04b603u", "stock_probe_ld(1)==0x1784b603u")
    span("struct Slice {", "template<std::size_t N> Quad le", """\
struct Slice {unsigned off, size;};
constexpr std::array<Slice,physical_elements> affine_reads() {
    std::array<Slice,physical_elements> out{};
    unsigned n=0;
    for(unsigned e=0;e<width;++e) {
        const auto m=mapped(e);
        if(m.valid)out[n++]={m.off,0};
    }
    return out;
}
constexpr auto reads=affine_reads();
constexpr bool known_affine_partition() {
    unsigned seen=0, fill=0;
    for(unsigned i=0;i<width;++i) {
        const auto m=mapped(i);
        if(m.valid) {
            if(i>=physical_elements||reads[seen].off!=m.off||reads[seen].size||
                m.off/64!=unsigned(seen>=first_upper)||source_byte(0,m.off)==oob_fill||
                source_byte(1,m.off)==oob_fill)return false;
            if(seen&&reads[seen-1].off>=m.off)return false;
            ++seen;
        } else ++fill;
    }
    return seen==physical_elements&&fill==16&&reads[first_upper-1].off==61
        &&reads[first_upper].off==65&&reads.back().off==69&&overrun_offset+reads.back().off==128;
}
static_assert(known_affine_partition());
""")
    span("    d[0]=0x44; d[1]=0x58;", "    Beat b{};", """\
    d[0]=0x44; d[1]=0x58; d[2]=0x41; d[3]=0x32; d[4]=1; d[5]=5; d[6]=0; d[7]=0;
    for(unsigned i=0;i<8;++i)d[8+i]=Byte(Quad(source_addr(source))>>(8*i));
    for(unsigned i=0;i<shape.size();++i) {
        d[16+2*i]=Byte(shape[i]); d[26+2*i]=Byte(extents[i]);
        for(unsigned n=0;n<6;++n)d[56+6*i+n]=Byte(Quad(strides[i])>>(8*n));
    }
    d[86]=oob_fill;
    d[94]=width;
""")
    one("enum Mode { Good, AuditMismatch, UpperMedia, Wrong };", "enum Mode { Good, AuditMismatch, UpperMedia, Wrong, SpanReject };")
    one("return mode==Wrong?0u:mode==Good?2u:1u;", "return (mode==Wrong||mode==SpanReject)?0u:mode==Good?2u:1u;")
    one("unsigned launches=0, guard=0, guard_done=0, bytes_fed=0, requests=0, returned=0, read_bytes=0;",
        "unsigned launches=0, guard=0, guard_done=0, requests=0, returned=0, read_bytes=0;")
    one("unsigned decode_launch=0, decoded_bytes=0, codec_done=0, child=0, engine=0, aggregate=0;",
        "unsigned child=0, engine=0, aggregate=0, upper_phy_pay_at=0, upper_src_at=0;")
    one("    std::array<unsigned,3> banks{};", "    std::array<unsigned,3> banks{}, fill_commits{};")
    one("return media_error()?6u:reads.size();", "return media_error()?first_upper+1:reads.size();")
    one("return (count(0)+count(2))/8;", "return count(0)+count(2);")
    one("return 2*(media_error()?full_lower_prefix:width)/8;", "return 2*(media_error()?first_upper:width);")
    one("    unsigned stock_pre_b_hold=0,stock_before_receipt=0,stock_with_held_receipt=0,parked_submit_hold=0;",
        "    unsigned stock_pre_b_hold=0,stock_before_receipt=0,stock_with_held_receipt=0,parked_submit_hold=0,span_reject_hold=0;")
    span("            for(unsigned half=0;half<2;++half)fill_data", "            for(unsigned half=0;half<2;++half) {", """\
            for(unsigned i=0;i<128;++i)fill_data[src_image(s,i/64)][i%64]=source_byte(s,i);
""")
    one("mode==AuditMismatch?std::array<unsigned,lanes>{3,3,4,4}:std::array<unsigned,lanes>{};",
        "mode==AuditMismatch?std::array<unsigned,lanes>{3,3,4,4}:\n"
        "            mode==SpanReject?std::array<unsigned,lanes>{2,2,2,2}:std::array<unsigned,lanes>{};")
    one("""    bool offered_exact(const Job& j) const {
        return d.submit_valid""", """    unsigned submit_source(const Job& j) const {
        return source_addr(j.slot())+(mode==SpanReject?overrun_offset:0u);
    }
    bool offered_exact(const Job& j) const {
        return d.submit_valid""")
    one("&&d.submit_source_base==source_addr(j.slot())&&d.submit_group_epoch==j.epoch()",
        "&&d.submit_source_base==submit_source(j)&&d.submit_group_epoch==j.epoch()")
    one("d.submit_source_epoch=j.source_epoch();d.submit_group_epoch=j.epoch();d.submit_source_base=source_addr(j.slot());",
        "d.submit_source_epoch=j.source_epoch();d.submit_group_epoch=j.epoch();d.submit_source_base=submit_source(j);")
    one("        if(mode!=AuditMismatch) {\n            // B is a genuine valid stock offer",
        "        if(mode!=AuditMismatch&&mode!=SpanReject) {\n            // B is a genuine valid stock offer")
    span("    void banks(Job& j) {", "        need(!(d.source_event_valid&2)", """\
    void banks(Job& j) {
        need(!(d.bank_valid&2)&&!(d.bank_fire&2)&&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4),
             "unselected or simultaneous actual stock DMA byte writes");
        need(d.bank_fire==(d.bank_valid&d.bank_ready),"source offer did not match the real LMEM SRAM edge");
        if(d.commit_valid) {
            const unsigned c=2*(j.commits%2), elem=j.commits/2;
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==c,
                 "one-byte LMEM receipt did not follow corresponding older actual bank acceptance");
            if(d.commit_ready) {
                ++j.commits;
                if(!mapped(elem).valid)++j.fill_commits[c];
            }
        }
        for(unsigned c=0;c<3;++c) {
            if(bit(d.bank_valid,c)) {
                const unsigned elem=j.n_banks/2, off=elem%32;
                const bool in=mapped(elem).valid;
                Row expected{};
                expected[off]=output_byte(j.slot(),elem);
                need(j.armed()&&j.child==1&&j.n_banks<j.bank_limit()&&c==2*(j.n_banks%2)
                     &&d.bank_row[c]==row_base(j.index)+elem/32&&d.bank_strobe[c]==(Word(1)<<off)
                     &&unpack<32>(d.bank_data[c])==expected
                     &&(in?j.returned>elem:!j.media_error()&&j.returned==physical_elements),
                     "affine byte/fill offer exceeded exact ordinal, one-byte mask or true accepted source prefix");
                if(bit(d.bank_fire,c)) {
                    need(d.bank_mask[c]==1u<<(off/8),"selected actual physical bank did not spend exact byte lane");
                    ++j.n_banks; ++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c))need(!d.bank_mask[c],"unowned physical bank write");
        }
    }
    void transfer(Job& j) {
        if(d.child_fire) {
            need(j.child_job()&&j.launches==1&&!j.child&&j.guard_done==4&&d.child_tag==j.epoch()
                 &&d.child_source==source_addr(j.slot())&&d.child_mask==selected&&!d.child_input_bytes&&d.child_expected==width
                 &&d.child_rank==5&&d.child_extent0==extents[0]&&!d.child_elem&&!d.child_codec&&!d.child_decompress,
                 "genuine P9 child did not fetch exact owned rank-five byte descriptor metadata");
            ++j.child;
        }
        need(!d.decoder_req_valid&&!d.decoder_in_valid&&!d.decoder_out_valid&&!d.decoder_done_valid&&!d.feed_error,
             "uncompressed stock job used a decoder or private feed path");
        if(d.src_valid) {
            need(j.armed()&&j.child==1&&j.requests==j.returned&&j.requests<j.n_reads()
                 &&d.src_addr==source_addr(j.slot())+reads[j.requests].off&&d.src_size==0
                 &&j.commits==2*j.requests,
                 "true raw source address/size did not match the independently mapped in-bounds element order");
            if(d.src_ready)++j.requests;
        }
        if(d.src_rsp_valid) {
            need(j.armed()&&j.requests==j.returned+1&&j.returned<j.n_reads()&&j.guard_done>=j.returned+5,
                 "unsolicited original backed byte terminal");
            const auto slice=reads[j.returned];
            const auto x=payload_event(j.index,j.returned);
            const bool failed=media_failed(x);
            const Quad expected=failed?0u:source_byte(j.slot(),slice.off);
            need(bool(d.src_error)==failed&&!d.src_corrected&&d.src_value==expected&&original_paid(x),
                 "raw source byte or failure did not originate in the exact paid c6 result");
            if(d.src_rsp_ready) {
                if(j.returned==first_upper)j.upper_src_at=cycles;
                ++j.returned;
                if(!failed)++j.read_bytes;
            }
        }
        if(d.engine_terminal_fire) {
            need(j.child_job()&&j.child==1&&!j.engine&&d.engine_tag==j.epoch()&&d.engine_mask==selected
                 &&d.engine_status==j.engine_status()&&d.engine_codec==j.codec_status()&&j.n_banks==j.bank_total()&&j.commits==j.n_banks
                 &&j.returned==j.n_reads()&&j.read_bytes==(j.media_error()?first_upper:physical_elements)
                 &&j.fill_commits[0]==(j.media_error()?0u:width-physical_elements)
                 &&!j.fill_commits[1]&&j.fill_commits[2]==j.fill_commits[0]
                 &&j.upper_phy_pay_at&&j.upper_src_at>j.upper_phy_pay_at&&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]
                 &&d.engine_bytes[2]==j.count(2),"actual affine terminal and per-recipient paid byte/fill counts did not reconcile");
            ++j.engine;
        }
""")
    one("&&d.source_event_bytes[c]==j.count(c)&&j.banks[c]*8==j.count(c),",
        "&&d.source_event_bytes[c]==j.count(c)&&j.banks[c]==j.count(c),")
    one("&&d.role_event_bytes[r]==8*j.banks[c]", "&&d.role_event_bytes[r]==j.banks[c]")
    one("""                need(active->requests==1&&!active->returned&&!active->read_bytes&&!active->bytes_fed&&
                     !active->decoded_bytes&&!active->n_banks&&!active->commits&&!active->engine&&!d.bank_fire&&""",
        """                need(active->requests==1&&!active->returned&&!active->read_bytes&&
                     !active->n_banks&&!active->commits&&!active->engine&&!d.bank_fire&&""")
    one("unpaid first actual c6 request allowed decoded, bank or awaited-stock progress",
        "unpaid first actual c6 request allowed accepted byte, bank or awaited-stock progress")
    one("                f.phy_paid=true;debt[x].phy=true;",
        """                if(payload_read(x)&&payload_ordinal(x)==first_upper) {
                    auto& j=jobs[media_job(x)];
                    need(!j.upper_phy_pay_at,"upper affine physical READ paid twice");
                    j.upper_phy_pay_at=cycles;
                }
                f.phy_paid=true;debt[x].phy=true;""")
    one("const unsigned stock_reads=two?20u:late?6u:10u;",
        "const unsigned stock_reads=two?2*physical_elements:late?first_upper+1:physical_elements;")
    span("    void run_upper_read(Job& j) {", "    void finish_group(Job& j) {", """\
    void run_upper_read(Job& j) {
        const auto upper_event=payload_event(j.index,first_upper);
        const auto l=stripe(event[upper_event].image);
        phase="real first upper source token held after true lower bytes committed";
        until([&]{return upper_owed(j)&&j.requests==first_upper+1&&j.returned==first_upper&&
                         j.read_bytes==first_upper&&j.banks[0]==first_upper&&j.banks[2]==first_upper&&j.commits==j.n_banks;},
              "real upper source READ and both independently committed lower prefixes did not arise");
        auto& upper=live[l];
        need(upper&&upper->kind==upper_event&&upper->token&&debt[upper_event].guard,
             "missing exact first upper READ token on its own physical stripe");
        const unsigned token=*upper->token;
        j.held_prefix={j.banks[0],j.banks[2]};
        for(unsigned n=0;n<hold;++n) {
            need(upper_owed(j)&&upper->token==token&&j.read_bytes==first_upper&&j.returned==first_upper&&
                 j.held_prefix[0]==j.banks[0]&&j.held_prefix[1]==j.banks[2]&&j.commits==j.n_banks&&
                 !bit(d.phy_cpl_valid,l)&&!d.phy_cpl_error&&!d.feed_error&&
                 !debt[upper_event].phy&&!debt[upper_event].native&&!debt[upper_event].returned&&!original_paid(upper_event)&&
                 snapshot_owner==&j&&d.snapshot_valid_mask==1&&!d.snapshot_media_error&&!d.snapshot_fill_fire&&
                 j.guard_done==4+first_upper&&!d.decoder_out_valid&&!d.decoder_done_valid&&
                 !d.bank_valid&&!d.commit_valid&&!d.engine_terminal_fire&&!d.terminal_valid&&
                 !d.source_event_valid&&!d.raw_valid&&!d.txbar_offer[0]&&!d.txbar_offer[1]&&
                 !j.member[0].waiter&&!j.member[1].waiter,
                 "held true first upper READ fabricated byte/fill credit, stock wake or aggregate result");
            ++j.upper_hold;tick();
        }
        if(j.media_error())for(unsigned r=0;r<2;++r)j.member[r].failed_prefix=j.held_prefix[r];
        phase=j.media_error()?"pay matching genuine upper B affine READ media error":
                             "pay matching upper affine READ of actual original uploaded bytes";
        j.release_upper=true;
        if(j.media_error()) {
            until([&]{return j.engine==1;},"actual upper B READ error did not reach the existing raw engine");
            need(l==3&&phy_errors==1&&debt[upper_event].phy&&debt[upper_event].native&&
                 debt[upper_event].returned&&original_paid(upper_event)&&j.requests==first_upper+1&&j.returned==first_upper+1&&
                 snapshot_owner==&j&&snapshot_failed&&d.snapshot_media_error&&d.snapshot_valid_mask==1&&
                 j.read_bytes==first_upper&&j.n_banks==2*first_upper&&j.commits==j.n_banks&&
                 !j.fill_commits[0]&&!j.fill_commits[2]&&j.banks[0]==first_upper&&j.banks[2]==first_upper&&
                 d.fill_source_write_paid_mask==15&&d.fill_source_b_paid==3&&d.selected_source_epoch==source_epochs[1],
                 "true upper B media failure changed either actual older LMEM byte prefix or paid original source");
            finish_member(j,0);finish_member(j,1);
        }
    }
""")
    one("""             j.returned==j.n_reads()&&j.decode_launch==1&&j.codec_done==unsigned(!bad)&&
             j.bytes_fed==(bad?lower_input_bytes:frame_bytes)&&j.decoded_bytes==(bad?lower_literal_bytes:width),
             "actual paired group, decoder, per-role commits, or raw retained final result did not close");""",
        """             j.returned==j.n_reads()&&j.read_bytes==(bad?first_upper:physical_elements)&&
             j.banks[0]==j.count(0)&&j.banks[2]==j.count(2)&&
             j.fill_commits[0]==(bad?0u:width-physical_elements)&&j.fill_commits[2]==j.fill_commits[0],
             "actual paired group, affine source, per-role commits or retained final result did not close");""")
    one(f'        std::cout<<"PASS {OLD}_"<<label',
        f'        std::cout<<"PASS {NEW}_"<<label')
    one("""                 <<" payload_b="<<b.returned<<" payload_a="<<a.returned<<" decoded_b="<<b.decoded_bytes<<" decoded_a="<<a.decoded_bytes
                 <<" paid_b0="<<8*b.banks[0]<<" paid_b2="<<8*b.banks[2]<<" paid_a0="<<8*a.banks[0]<<" paid_a2="<<8*a.banks[2]""",
        """                 <<" payload_b="<<b.returned<<" payload_a="<<a.returned
                 <<" source_bytes_b="<<b.read_bytes<<" source_bytes_a="<<a.read_bytes
                 <<" paid_b0="<<b.banks[0]<<" paid_b2="<<b.banks[2]<<" paid_a0="<<a.banks[0]<<" paid_a2="<<a.banks[2]
                 <<" fill_b0="<<b.fill_commits[0]<<" fill_b2="<<b.fill_commits[2]
                 <<" fill_a0="<<a.fill_commits[0]<<" fill_a2="<<a.fill_commits[2]
                 <<" upper_phy_pay_b="<<b.upper_phy_pay_at<<" upper_phy_pay_a="<<a.upper_phy_pay_at
                 <<" upper_src_pay_b="<<b.upper_src_at<<" upper_src_pay_a="<<a.upper_src_at
                 <<" upper_held_b="<<b.upper_hold<<" upper_held_a="<<a.upper_hold
                 <<" span_reject_hold="<<span_reject_hold""")
    one("    void mounted() {\n", """\
    void reject_span() {
        fill_both();
        phase="hold actually audited fresh B whose exclusive affine span runs one byte past the lease";
        auto& j=jobs[0];
        const unsigned low=source_addr(j.slot()), first=submit_source(j);
        need(j.slot()==1&&first>=low&&first<low+128&&first+reads.back().off==low+128&&
             d.qualified_source==3&&d.fill_source_prepared==3&&d.fill_source_b_paid==3&&d.fill_lease_active==3,
             "wrong-span probe did not begin inside a genuinely prepared, audited exact B lease");
        prepare_group(j);active=&j;stock_offer(j);settle();
        for(unsigned n=0;n<hold+8;++n) {
            need(offered_exact(j)&&d.submit_source_base==first&&!d.bind_profile_ok&&
                 d.selector_configuration_ok&&d.selector_source_prepared==3&&d.qualified_source==3&&
                 !d.submit_ready&&!d.host_bind_fire&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_valid&&
                 !d.loan_valid&&!d.loan_adapter_active&&!d.lease_active&&!d.guard_req_valid&&!d.child_fire&&
                 !d.fill_release_fire&&!d.publish_fire&&!d.src_valid&&!d.bank_valid&&!d.raw_valid&&
                 !d.audit_rsp_valid&&!d.audit_slot_parked&&d.fill_source_b_paid==3&&d.fill_lease_active==3,
                 "one-byte affine overrun escaped before joint ownership or disturbed old audit/source authority");
            ++span_reject_hold;tick();
        }
        need(phy_reads==4&&phy_writes==4&&!phy_errors&&native_retire==8&&guard_admits==8&&
             audit_phy_reads==4&&!j.reserved&&!j.host&&!j.launches&&!j.child&&!j.requests&&!j.n_banks&&
             !j.commits&&!j.engine&&!j.raw&&!upload[0].loans&&!upload[1].loans&&
             !upload[0].release_checks&&!upload[1].release_checks&&span_reject_hold==hold+8,
             "wrong-span probe did not preserve only original four writes and four checked audit reads");
        for(unsigned s=0;s<2;++s) for(unsigned h=0;h<2;++h)
            need(backing[src_image(s,h)]==uploaded_code[src_image(s,h)]&&
                 backing[meta_image(s,h)]==initial_code[meta_image(s,h)],
                 "unaccepted wrong-span offer fabricated metadata or rewrote either source");
        for(unsigned l=0;l<lanes;++l)
            need(!live[l]&&lane_cursor[l]==lane_count[l],"wrong-span offer left native/PHY debt");
        report("affine_span_reject");
    }
    void mounted() {
""")
    one("    void run() {init();if(mode==Wrong)wrong();else mounted();d.final();}",
        "    void run() {init();if(mode==Wrong)wrong();else if(mode==SpanReject)reject_span();else mounted();d.final();}")
    one('        else if(flag=="--wrong-first")mode=Wrong;\n        else{std::cerr<<"unknown P112 mode "',
        '        else if(flag=="--wrong-first")mode=Wrong;\n'
        '        else if(flag=="--affine-span-reject")mode=SpanReject;\n        else{std::cerr<<"unknown P151 mode "')
    one(f'std::cerr<<"FAIL {OLD} "',
        f'std::cerr<<"FAIL {NEW} "')

    inverse = text
    for before, after in reversed(edits):
        require(inverse.count(after)==1, f"nonunique P151 inverse: {after[:160]!r}")
        inverse=inverse.replace(after,before,1)
    require(inverse==source,"P151 inverse did not restore exact P112")
    result=text.encode("ascii")
    return result, {"source_sha256":SOURCE_SHA256,"sha256":sha256(result).hexdigest(),
                    "file":OUTPUT,"bytes":len(result),"edits":len(edits),"inverse_verified":True}


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir",type=Path)
    mode.add_argument("--check",action="store_true")
    args=parser.parse_args()
    result,meta=project(args.source.read_bytes())
    if args.out_dir is not None:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir/OUTPUT).open("xb") as stream:
            stream.write(result)
    print(json.dumps(meta,sort_keys=True))


if __name__=="__main__":
    main()
