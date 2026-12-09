#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reversibly specialize the P150 pin ledger to two clean programmed windows."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD="hbm3e_axi_banked_guarded_rs_autonomous_top"
NEW="hbm3e_axi_banked_guarded_rs_programmable_top"
PIN="b20b4edd3f21f0998e09d759ccf4aa00632cc51b7fed81bdee8629c0c66e9de1"

def project(raw):
    if sha256(raw).hexdigest()!=PIN: raise ValueError("expected the exact P150 driver")
    t=raw.decode("ascii")
    edits=[]
    def swap(a,b):
        nonlocal t
        if t.count(a)!=1: raise ValueError(f"changed anchor {a[:90]!r}")
        t=t.replace(a,b,1)
        edits.append((a,b))
    swap(f'#include "Vtb_{OLD}.h"',f'#include "Vtb_{NEW}.h"')
    swap(f'    Vtb_{OLD} d;',f'    Vtb_{NEW} d;')
    swap("constexpr unsigned rs_format = 1, mask = 0xe, period = 17, quota = 3;","constexpr unsigned rs_format = 1, period = 17, quota = 1;")
    swap("constexpr Addr span_start = address[X], span_end = address[Q] + 64;",
         """struct Window { Addr start,end; unsigned mask,beats; };
constexpr std::array<Window,2> windows{{
    {address[X],address[2],0x2,1}, {address[2],address[Q]+64,0xc,2}
}};""")
    swap("    bool corrected(unsigned l) const { return !media_case && runs == 1 && l == X; }",
         "    bool corrected(unsigned) const { return false; }")
    swap("    bool media(unsigned l) const { return media_case && runs == 1 && l == Q; }",
         "    bool media(unsigned) const { return false; }")
    swap("d.arm_rounds == (arms ? 1u : quota) && arms < (media_case ? 2u : 1u),",
         "d.arm_rounds == quota && arms < windows.size() &&\n                d.arm_start_addr == windows.at(arms).start && d.arm_end_addr == windows.at(arms).end,")
    swap("""        if (d.span_run_valid) {
            need(allow_run""","""        if (d.span_run_valid) {
            const auto& w=windows.at(arms-1);
            need(allow_run""")
    swap("d.span_run_start_addr == span_start &&\n                d.span_run_end_addr == span_end && d.span_run_max_attempts == quota",
         "d.span_run_start_addr == w.start &&\n                d.span_run_end_addr == w.end && d.span_run_max_attempts == w.beats")
    swap("""        const bool first_bad = media(Q), first_repaired = corrected(X);
        need(r.launch == mask && r.receive == mask && r.last_child < cycle &&""",
         """        const auto& w=windows.at(reports);
        const bool first_bad = media(Q), first_repaired = corrected(X);
        need(r.launch == w.mask && r.receive == w.mask && r.last_child < cycle &&""")
    swap("""d.round_start_addr == span_start && d.round_end_addr == span_end &&
            d.round_plan_end_addr == span_end && d.round_target_mask == mask &&
            d.round_launch_mask == mask && d.round_receipt_mask == mask &&
            d.round_total_attempted == 3 && d.round_total_clean == (first_bad || first_repaired ? 2u : 3u) &&""",
         """d.round_start_addr == w.start && d.round_end_addr == w.end &&
            d.round_plan_end_addr == w.end && d.round_target_mask == w.mask &&
            d.round_launch_mask == w.mask && d.round_receipt_mask == w.mask &&
            d.round_total_attempted == w.beats && d.round_total_clean == w.beats &&""")
    swap('need(mask & selected, "unselected lane entered an autonomous patrol");',
         'need(windows.at(reports).mask & selected, "unselected lane entered an autonomous patrol");')
    swap("""        const unsigned before = arms;
        d.arm_valid = 1; d.arm_epoch""","""        const unsigned before = arms;
        d.arm_start_addr=windows.at(before).start;d.arm_end_addr=windows.at(before).end;
        d.arm_valid = 1; d.arm_epoch""")
    start=t.index("    void positive() {")
    end=t.index("public:\n",start)
    swap(t[start:end],"""    void programmable() {
        phase="first authorized subwindow and original host peer during report hold";
        arm(epoch0,quota);
        until([&] { return d.round_valid; }, "first programmed result not offered");
        offer_read(Y,0x47);take_read();
        take_round(7);
        need(arms==1&&runs==1&&reports==1&&!d.active&&!d.arm_ready&&rd==2,
             "first lease was not retired or spent epoch reused");
        phase="second authorized subwindow and original host peer during report hold";
        arm(epoch1,quota);
        until([&] { return d.round_valid; }, "second programmed result not offered");
        offer_read(Y,0x5a);take_read();
        take_round(7);
        need(arms==2&&runs==2&&reports==2&&rounds[0].epoch==epoch0&&rounds[1].epoch==epoch1&&
             rounds[0].index==1&&rounds[1].index==1&&rounds[0].tag!=rounds[1].tag&&
             rd==5&&paid_r==2&&accepted_ar==paid_r&&!wr&&!stops&&!d.active&&backing==initial,
             "two epoch-selected windows or independent stock read receipts differ");
        quiet();
    }

""")
    old="""        if (!media_case) {
            backing[X][0] ^= 0xa1; backing[X][1] ^= 0x13;
            need(backing[X] != clean[X], "expected one corrupt symbol in each interleave");
        }
        initial = backing;"""
    swap(old,"        initial = backing;")
    swap("        d.media_format_valid = 0; d.media_format = 0;",
         "        d.arm_start_addr=windows[0].start;d.arm_end_addr=windows[0].end;\n        d.media_format_valid = 0; d.media_format = 0;")
    swap("        if (media_case) media_fault(); else positive();","        programmable();")
    swap("""child_launched == 6 &&
            child_received == 6 && scrub_accepted == 6 && phy_terms == rd + wr &&
            native_terms == phy_terms && guard_terms == 6 + paid_b + paid_r""",
         """child_launched == 3 &&
            child_received == 3 && scrub_accepted == 3 && phy_terms == rd + wr &&
            native_terms == phy_terms && guard_terms == 3 + paid_b + paid_r""")
    swap('        std::cout << "PASS hbm3e_axi_banked_guarded_rs_autonomous_" << (media_case ? "read_media_error" : "mounted")',
         '        std::cout << "PASS hbm3e_axi_banked_guarded_rs_programmable_mounted"')
    swap("""        if (argc == 1) Fixture(false).run();
        else if (argc == 2 && std::string(argv[1]) == "--read-media-error") Fixture(true).run();
        else throw std::runtime_error("expected no argument or --read-media-error");""",
         """        if (argc != 1) throw std::runtime_error("expected no fixture arguments");
        Fixture(false).run();""")
    swap('std::cerr << "FAIL hbm3e_axi_banked_guarded_rs_autonomous: "',
         'std::cerr << "FAIL hbm3e_axi_banked_guarded_rs_programmable: "')
    reverse=t
    for a,b in reversed(edits):
        if reverse.count(b)!=1: raise ValueError("ambiguous exact inverse")
        reverse=reverse.replace(b,a,1)
    if reverse.encode("ascii")!=raw: raise ValueError("exact driver inverse did not recover P150")
    return t.encode("ascii"),len(edits)

def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument("--source",type=Path,required=True)
    cli.add_argument("--out-dir",type=Path,required=True)
    a=cli.parse_args()
    output,n=project(a.source.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    name="tb_"+NEW+".cpp"
    (a.out_dir/name).write_bytes(output)
    print(json.dumps({"artifact":name,"edits":n,"inverse_verified":True,
                      "sha256":sha256(output).hexdigest()},sort_keys=True))
if __name__=="__main__": main()
