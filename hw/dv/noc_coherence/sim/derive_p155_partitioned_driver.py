#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the exact coherent witness with row custody and a separate denial run."""
import argparse
import hashlib
from pathlib import Path

PIN = "501951ebae048a106ce11caa1772b428444fdd7c2aa28161c04298eb8d8e1226"
OLD = "p2_guarded_rs_single_die_programmable"
NEW = "p2_guarded_rs_single_die_partitioned"
OBSERVE = "            if(d.media_format_ready&&d.media_format_valid)++formats;\n"
START = "public:\n    void run() {\n"
READY = "        await([&]{return d.media_open&&d.configuration_ok&&d.backing_windows_ok;});\n"
MAIN = """    if(argc!=1){std::cerr<<"Unexpected option to mounted clean-workload fixture\\n";return 2;}
    try {Bench b;b.run();}
    catch(const std::exception& e){std::cerr<<"P154 model failed: "<<e.what()<<'\\n';return 1;}"""
DENIAL = """
    void run_crossing_denial() {
        initialize();
        denied_offer=true;
        // Both adjacent rows are individually valid, and this two-beat
        // request fits their old contiguous hull. Neither row contains it.
        d.arm_epoch=epoch;d.arm_start_addr=span_base;d.arm_end_addr=target+64;
        d.arm_valid=1;
        for(unsigned n=0;n<period+2;++n)tick();
        request(clients[0]);
        for(unsigned n=0;n<period+2;++n)tick();
        check(!armed&&!launches&&!reports&&phy_reads==1&&phy_receipts==1&&
              native_reads==1&&native_receipts==1&&core_receipts==1&&
              std::none_of(flight.begin(),flight.end(),[](const auto& f){return f.has_value();}),
              "crossing arm was not isolated from the healthy actual coherent foreground read");
        // Leave the rejected producer stable through the final sampled edge.
        tick();d.final();
        std::cout << "PASS p2_guarded_rs_single_die_partitioned_crossing_denied checks="<<checks
                  <<" cycles="<<cycle<<" patrol_runs="<<launches<<" native_reads="<<native_reads
                  <<" phy_reads="<<phy_reads<<" core_responses="<<core_receipts<<'\\n';
    }
"""
EACH_EDGE = """            check(d.aperture_configuration_ok,"mounted static allowlist was not valid");
            check(d.scope_aperture_mask==(d.active?(1u<<reports):0u),
                  "selected aperture row did not follow only the actual earned lease");
            if(denied_offer) {
                check(d.arm_valid&&d.arm_epoch==epoch&&d.arm_start_addr==span_base&&
                      d.arm_end_addr==target+64&&d.arm_period_cycles==period&&d.arm_rounds==1,
                      "crossing producer changed its complete offered command");
                check(!d.arm_ready&&!d.active&&!d.span_busy&&!d.paid_run_valid&&
                      !d.paid_report_valid&&!d.round_valid&&!d.scope_aperture_mask,
                      "crossing offer generated accepted lease, stock RUN, or round report");
                for(unsigned l=0;l<lanes;++l)
                    check(!d.maintenance_req_valid[l]&&!d.maintenance_rsp_valid[l],
                          "crossing offer reached native maintenance stripe");
            }
"""


def derive(data):
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError("expected frozen programmable witness")
    t = data.decode("ascii")
    sites = [
        ('#include "Vtb_'+OLD+'_top.h"', '#include "Vtb_'+NEW+'_top.h"'),
        ("    Vtb_"+OLD+"_top d;", "    Vtb_"+NEW+"_top d;"),
        ("    bool free_first_upper=false;", "    bool free_first_upper=false, denied_offer=false;"),
        (OBSERVE, EACH_EDGE+OBSERVE),
        (START, "    void initialize() {\n"),
        (READY, READY+"    }\npublic:\n    void run() {\n        initialize();\n"),
        ('"PASS '+OLD+'_mounted checks="', '"PASS '+NEW+'_mounted checks="'),
        ("    }\n};\n}\n\nint main", "    }\n"+DENIAL+"};\n}\n\nint main"),
        (MAIN, """    const bool denial=argc==2 && std::string(argv[1])=="crossing-denied";
    if(argc!=1&&!denial){std::cerr<<"Unexpected partitioned witness option\\n";return 2;}
    try {Bench b;if(denial)b.run_crossing_denial();else b.run();}
    catch(const std::exception& e){std::cerr<<"P155 model failed: "<<e.what()<<'\\n';return 1;}"""),
    ]
    for a,b in sites:
        if t.count(a)!=1:
            raise ValueError("unbound exact driver anchor: "+repr(a))
        t=t.replace(a,b,1)
    back=t
    for a,b in reversed(sites):
        if back.count(b)!=1:
            raise ValueError("ambiguous driver inverse")
        back=back.replace(b,a,1)
    if back.encode("ascii")!=data:
        raise ValueError("driver inverse differs")
    return t.encode("ascii")


def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument("stock_driver",type=Path)
    cli.add_argument("out_dir",type=Path)
    args=cli.parse_args()
    body=derive(args.stock_driver.read_bytes())
    args.out_dir.mkdir(exist_ok=False)
    p=args.out_dir/("tb_"+NEW+"_top.cpp")
    p.write_bytes(body)
    print(hashlib.sha256(body).hexdigest(),p.name)


if __name__=="__main__":
    main()
