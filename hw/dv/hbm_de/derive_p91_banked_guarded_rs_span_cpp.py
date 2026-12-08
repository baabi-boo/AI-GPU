#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P91 mounted-span board evidence from P80 and the independent P82 GF oracle."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P80_NAME = "tb_hbm3e_banked_guarded_secded_span_service.cpp"
P80_SHA256 = "d7ae47adead052a9a2ccfc4be2bbea1b0e3df051a51cd71fad0c134017b04537"
P82_NAME = "tb_hbm3e_banked_guarded_rs_patrol_service.cpp"
P82_SHA256 = "1ae57b050e0014cac80cd60a7daa251d5e5d65eaff4bccda9f26a18c143ff4b0"
OUTPUT_NAME = "tb_hbm3e_banked_guarded_rs_span_service.cpp"
OUTPUT_SHA256 = "f61d54a1e187fbb6517fac2a1b1bcceddd2f30f90e4fc82ecc7ad1b1784c7814"
OUTPUT_BYTES = 43583


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected exact fixture anchor: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def section(t: str, first: str, after: str) -> tuple[int, int]:
    if t.count(first) != 1 or t.count(after) != 1:
        raise ValueError(f"unexpected fixture section anchors: {first!r}, {after!r}")
    lo, hi = t.index(first), t.index(after)
    if lo >= hi:
        raise ValueError("reversed exact fixture anchors")
    return lo, hi


FORMAT_OBSERVER = r"""    void closed_fence() {
        need(!d_.span_take&&!d_.span_run_ready&&!d_.span_rsp_valid&&!d_.span_busy
             &&!d_.fg_req_ready&&!d_.fg_rsp_valid
             &&!d_.child_run_valid&&!d_.child_run_fire&&!d_.child_rsp_valid&&!d_.child_rsp_fire
             &&!d_.scrub_req_valid&&!d_.scrub_rsp_valid&&!d_.native_req_valid&&!d_.native_rsp_valid,
             "closed media accepted a live span or fabricated BAD_SPAN/child/foreground work");
        for(unsigned l=0;l<lanes;++l) {
            need(!d_.lane_req_valid[l],"closed span reached a real lane guard offer");
            if(bit(d_.phy_cmd_valid,l))
                need(d_.phy_cmd_op[l]!=RD&&d_.phy_cmd_op[l]!=WR,"closed span caused actual PHY demand");
        }
        if(offer_)++cold_hold_;
    }

    void format_observation() {
        need(d_.storage_format==rs_format&&bool(d_.media_format_ready)==(format_count_==0)
             &&bool(d_.media_open)==(format_count_==1&&!wrong_case_)
             &&bool(d_.media_format_fault)==(format_count_==1&&wrong_case_),
             "format opened or changed without its exact first accepted registered declaration");
        need(bool(d_.format_take)==bool(d_.media_format_valid&&d_.media_format_ready)
             &&bool(d_.span_take)==bool(d_.span_run_valid&&d_.span_run_ready),
             "actual leaf format or span take disagreed with public admission");
        if(!d_.media_open)closed_fence();
        if(d_.format_take) {
            need(format_offer_&&d_.media_format==(wrong_case_?0u:rs_format)&&!format_count_
                 &&!d_.span_take&&offer_&&d_.span_run_valid,
                 "first format did not meet an actually offered still-unaccepted span");
            ++format_count_;
            format_cycle_=cycles_;
            format_offer_.reset(); // The public pin is updated only after this edge.
        }
    }

    void wrong_mount() {
        phase_="wrong actual format, immutable malformed span and real four-lane REF";
        host_credit_=true;
        format_offer_=0;
        until([&] { return d_.media_format_fault; },"wrong declaration did not settle sticky typed format fault");
        format_offer_=rs_format; // Distinct later correct offer; never handshakes.
        until([&] { return std::all_of(closed_refs_.begin(),closed_refs_.end(),[](unsigned n){return n>0;}); },
              "wrong-format gate interfered with true accepted refresh on every physical lane");
        for(unsigned t=0;t<hold_receipt;++t)tick();
        const auto& bad=plans[Invalid];
        need(format_count_==1&&d_.media_format_fault&&!d_.media_format_ready&&!d_.media_open
             &&format_offer_==rs_format&&d_.media_format_valid&&d_.media_format==rs_format
             &&offer_==Invalid&&d_.span_run_valid&&d_.span_run_start_addr==bad.start&&d_.span_run_end_addr==bad.end
             &&d_.span_run_tag==bad.tag&&d_.span_run_max_attempts==bad.cap&&d_.span_run_max_lane_cycles==lane_budget
             &&d_.span_run_gap_cycles==gap&&!active_&&!held_&&!case_[Invalid].admitted&&!d_.span_rsp_valid
             &&!span_admits_&&!reported_&&!total_launch_&&!total_child_&&!total_scrub_&&!total_guard_&&!total_scrub_rsp_
             &&native_started_==std::array<unsigned,lanes>{}&&native_returned_==native_started_
             &&physical_returns_==native_started_&&reads_==native_started_&&writes_==native_started_&&media_==seed_,
             "wrong mount spent a pending malformed request or changed independent stored codewords");
        for(const auto& f:flight_)need(!f,"closed mount retained an unexpected native/PHY credit");
        d_.final();
        std::cout<<"PASS hbm3e_banked_guarded_rs_span_wrong_first checks="<<checks_<<" cycles="<<cycles_
                 <<" format_accepts="<<format_count_<<" format_fault="<<unsigned(d_.media_format_fault)
                 <<" held_bad_span="<<cold_hold_<<" span_admits="<<span_admits_<<" span_receipts="<<reported_
                 <<" guard_admits="<<total_guard_<<" phy_demand="<<(reads_[0]+reads_[1]+reads_[2]+reads_[3]+writes_[0]+writes_[1]+writes_[2]+writes_[3])
                 <<" closed_ref0="<<closed_refs_[0]<<" closed_ref1="<<closed_refs_[1]
                 <<" closed_ref2="<<closed_refs_[2]<<" closed_ref3="<<closed_refs_[3]<<'\n';
        // Wrong-mode valid format and malformed span remain offered to the end.
    }

"""


SCRUB_OBSERVER = r"""    void scrub_results() {
        need((d_.scrub_rsp_fire&~d_.scrub_rsp_valid)==0,"SCRUB result fired without actual lower valid");
        for(unsigned l=0;l<lanes;++l) {
            if(!bit(d_.scrub_rsp_valid,l))continue;
            need(active_.has_value(),"SCRUB result has no real accepted span");
            const auto& p=plans[*active_];
            unsigned job=work.size();
            for(unsigned j=p.first;j<p.first+p.count;++j) {
                const auto& st=state_[j];
                if(stripe(work[j].addr)!=l||!st.guard||st.scrub_paid||st.tag!=d_.scrub_rsp_tag[l])continue;
                need(job==work.size(),"ambiguous outstanding exact SCRUB tag in one lane");
                job=j;
            }
            need(job<work.size(),"unsolicited or repeated typed SCRUB result");
            auto& st=state_[job];
            const auto fault=work[job].fault;
            need(st.read_done&&st.phy_read_paid&&(st.write_done==(fault==Correctable))&&st.phy_write_paid==st.write_done
                 &&d_.scrub_rsp_op[l]==2&&bit(d_.scrub_rsp_zero,l)
                 &&bit(d_.scrub_rsp_corrected,l)==(fault==Correctable)
                 &&bit(d_.scrub_rsp_error,l)==(fault==Uncorrectable),
                 "typed SCRUB did not match its actual RS correction/failure or exact paid lower debt");
            if(bit(d_.scrub_rsp_fire,l)){st.scrub_paid=true;++total_scrub_rsp_;}
        }
    }

"""


def project(p80: bytes, p82: bytes) -> bytes:
    if hashlib.sha256(p80).hexdigest() != P80_SHA256:
        raise ValueError("expected exact P80 SECDED-span oracle bytes")
    if hashlib.sha256(p82).hexdigest() != P82_SHA256:
        raise ValueError("expected exact P82 independent RS oracle bytes")
    ref = p82.decode("utf-8", errors="strict")
    lo, hi = section(ref, "// Independent parity oracle:", "Data pattern(unsigned seed)")
    oracle = swap(ref[lo:hi], "const Data& data", "const Beat& data")
    t = p80.decode("utf-8", errors="strict")
    lo, hi = section(t, "// Independent systematic Hamming SECDED construction", "template<std::size_t N, class Wide>\nvoid pack(")
    t = t[:lo] + oracle + t[hi:]
    t = swap(t, "hbm3e_banked_guarded_secded_span_service", "hbm3e_banked_guarded_rs_span_service", 4)
    t = swap(t, "#include <array>", "#include <algorithm>\n#include <array>")
    t = swap(t, "constexpr unsigned gap = 2, lane_budget = 350, wait_budget = 260, model_budget = 1250;",
             "constexpr unsigned gap = 2, lane_budget = 900, wait_budget = 1200, model_budget = 5000;\n"
             "constexpr unsigned rs_format = 1;")
    t = swap(t, "Single", "Correctable", 7)
    t = swap(t, "Double", "Uncorrectable", 4)
    t = swap(t, "    bool escrow = false, guard = false;",
             "    bool escrow = false, guard = false, scrub_paid = false;")
    t = swap(t, "    std::array<unsigned, lanes> reads_{}, writes_{}, physical_returns_{}, refs_{};",
             "    std::array<unsigned, lanes> reads_{}, writes_{}, physical_returns_{}, refs_{}, closed_refs_{};")
    t = swap(t, "    std::optional<unsigned> active_, offer_;",
             "    const bool wrong_case_;\n    std::optional<unsigned> active_, offer_, format_offer_;")
    t = swap(t, "    unsigned total_launch_ = 0, total_child_ = 0, total_scrub_ = 0, total_guard_ = 0;",
             """    unsigned format_count_ = 0, format_cycle_ = 0, span_admits_ = 0, cold_hold_ = 0;
    unsigned total_launch_ = 0, total_child_ = 0, total_scrub_ = 0, total_guard_ = 0, total_scrub_rsp_ = 0;""")
    t = swap(t, """    void prepare() {
        for (unsigned j = 0; j < work.size(); ++j) {""",
             """    void prepare() {
        Beat anchor{};
        for(unsigned j=0;j<anchor.size();++j)anchor[j]=Byte(j);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto known=encode(anchor);
        need(std::equal(parity.begin(),parity.end(),known.begin()+64),"P82 independent RS1 known parity changed");
        for (unsigned j = 0; j < work.size(); ++j) {""")
    t = swap(t, """            if (work[j].fault == Correctable) seed_[j][0] ^= 0x10;
            if (work[j].fault == Uncorrectable) seed_[j][0] ^= 0x30; // Same 72-bit chunk, two flips.""",
             """            if (work[j].fault == Correctable) {
                seed_[j][0] ^= 0xa1; seed_[j][1] ^= 0x13; // One bad symbol per alternating interleave.
            }
            if (work[j].fault == Uncorrectable) {
                seed_[j][0] ^= 4; seed_[j][10] ^= 1; // Known two-symbol same-interleave UE, no PHY error.
            }""")
    t = swap(t, "        d_.span_run_valid = offer_.has_value();",
             """        d_.media_format_valid = format_offer_.has_value();
        d_.media_format = format_offer_.value_or(0);
        d_.span_run_valid = offer_.has_value();""")
    t = swap(t, "        d_.phy_cpl_error = 0;",
             "        d_.phy_cpl_error = 0;\n        d_.phy_cpl_write = 0;")
    t = swap(t, "                d_.phy_cpl_token[l] = f->token;",
             "                d_.phy_cpl_token[l] = f->token;\n                if(f->write)d_.phy_cpl_write|=1u<<l;")
    t = swap(t, "&& token < 64 && op == (f->write ? WR : RD)", "&& token < 256 && op == (f->write ? WR : RD)")
    t = swap(t, "                    ++refs_[l];",
             "                    ++refs_[l];\n                    if(d_.media_format_fault&&!d_.media_open)++closed_refs_[l];")
    t = swap(t, "actual native data or real modeled SECDED result differs",
             "actual native data or real modeled RS1 result differs")
    t = swap(t, "                 && !bit(d_.phy_cpl_error, l), \"actual modeled PHY edge lacks matching accepted full CAS token\");",
             "                 && bit(d_.phy_cpl_write,l)==f->write && !bit(d_.phy_cpl_error, l),\n"
             "                 \"actual modeled PHY edge lacks matching accepted full CAS token and direction\");")
    t = swap(t, "    void child_receipts() {\n", SCRUB_OBSERVER+"    void child_receipts() {\n")
    t = swap(t, "need(w.guard && w.read_done && w.phy_read_paid && w.write_done",
             "need(w.guard && w.scrub_paid && w.read_done && w.phy_read_paid && w.write_done")
    t = swap(t, "        need(offer_.has_value() && !active_ && !held_, \"unoffered or overlapping span accepted\");",
             """        need(d_.span_take&&d_.media_open&&format_count_==1&&format_cycle_<cycles_
             &&offer_.has_value()&&!active_&&!held_, "unregistered format, unoffered or overlapping span accepted");
        ++span_admits_;""")
    t = swap(t, "    void tick() {\n", FORMAT_OBSERVER+"    void tick() {\n")
    t = swap(t, "            observe_holds();", "            format_observation();\n            observe_holds();")
    t = swap(t, "            child_receipts();", "            scrub_results();\n            child_receipts();")
    t = swap(t, "    Bench(int argc, char** argv) { context_.commandArgs(argc, argv); }",
             "    Bench(int argc, char** argv, bool wrong) : wrong_case_(wrong) { context_.commandArgs(argc, argv); }")
    t = swap(t, """        phase_ = "exact top-of-aperture five-beat span";
        present(TopEdge);""",
             """        phase_ = "real pre-format held span, no child, PHY data or BAD_SPAN";
        present(wrong_case_?Invalid:TopEdge);
        for(unsigned t=0;t<8;++t)tick();
        if(wrong_case_){wrong_mount();return;}
        format_offer_=rs_format;
        until([&]{return d_.media_open;},"exact good format never registered");
        phase_ = "exact top-of-aperture five-beat span";""")
    t = swap(t, "need(state_[i].guard && state_[i].read_done",
             "need(state_[i].guard && state_[i].scrub_paid && state_[i].read_done")
    t = swap(t, "&& total_launch_ == 8 && total_child_ == 8 && total_scrub_ == 9 && total_guard_ == 9",
             "&& format_count_==1&&span_admits_==Cases&&d_.media_open&&!d_.media_format_fault\n"
             "             && total_launch_ == 8 && total_child_ == 8 && total_scrub_ == 9 && total_guard_ == 9 && total_scrub_rsp_==9")
    t = swap(t, '<< " cycles=" << cycles_ << " cases=" << reported_ << " child_launches=" << total_launch_',
             '<< " cycles=" << cycles_ << " cases=" << reported_ << " format_accepts=" << format_count_\n'
             '                  << " cold_hold=" << cold_hold_ << " guard_returns=" << total_scrub_rsp_ << " child_launches=" << total_launch_')
    t = swap(t, """int main(int argc, char** argv) {
    try {
        Bench(argc, argv).run();""",
             """int main(int argc, char** argv) {
    bool wrong=false;
    if(argc==2&&std::string(argv[1])=="--wrong-first")wrong=true;
    else if(argc!=1){
        std::cerr<<"usage: "<<argv[0]<<" [--wrong-first]\\n";
        return 2;
    }
    try {
        Bench(argc, argv, wrong).run();""")
    return t.encode("utf-8")


def derive(p80: bytes, p82: bytes) -> bytes:
    result = project(p80, p82)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P91 C++ differs from its sealed receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p80_cpp", type=Path, help=f"exact {P80_NAME}")
    parser.add_argument("p82_cpp", type=Path, help=f"exact {P82_NAME}")
    parser.add_argument("out_dir", nargs="?", type=Path, help="new directory for one C++ driver")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p80_cpp.read_bytes(), args.p82_cpp.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as output:
            output.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
