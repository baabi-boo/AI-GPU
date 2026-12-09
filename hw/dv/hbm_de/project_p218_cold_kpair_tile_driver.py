#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the product tile through host reports and actual modeled PHY stalls."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

PIN="d471cc30a5e5dbdedac4b739a480c7608058ec1b26b7d67b2d51f94a5fd956c8"
REMOVED=set("""source_terminal_allow gzip_terminal_allow record_terminal_allow store_terminal_allow
tile_gate write_store_terminal_allow readback_terminal_allow ld_terminal_allow array_terminal_allow
cfg_terminal_allow read_terminal_allow write_terminal_allow p212_close_cfg_terminal_allow
verify_cfg_allow verify_data_allow auth_base auth_end export_cmd_dst verify_cmd_dst""".split())


def one(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f"expected one P217 smoke driver anchor: {a!r}")
    return s.replace(a,b,1)


def project(s):
    used=set()
    for n in sorted(REMOVED):
        s,k=re.subn(r"[ \t]*d\."+n+r"=[^;\n]*;", "", s)
        if not k:
            raise ValueError("old test-only driver not found: "+n)
        used.add(n)
    assert used==REMOVED
    s=one(s,"    std::array<std::deque<Flight>,2> return_queue;",
        """    std::array<std::deque<Flight>,2> return_queue;
    struct HeldPhy {
        unsigned op, bank, row, col, token;
        Code write_data;
    };
    std::array<std::optional<HeldPhy>,2> held_phy{};
    unsigned phy_backpressure_samples=0;""")
    s=one(s,'''            if(bit(d.phy_cmd_valid,c)) {
                const unsigned op=d.phy_cmd_op[c];''',
        '''            if(held_phy[c])
                require(bit(d.phy_cmd_valid,c),"native PHY withdrew a held command");
            if(bit(d.phy_cmd_valid,c)) {
                const unsigned op=d.phy_cmd_op[c];
                Code write_data{};
                if(op==write_op)
                    for(unsigned i=0;i<write_data.size();++i)
                        write_data[i]=Byte(d.phy_cmd_wcode[c][i/4]>>(8*(i%4)));
                const HeldPhy now{op,d.phy_cmd_bank[c],d.phy_cmd_row[c],
                                  d.phy_cmd_col[c],d.phy_cmd_token[c],write_data};
                if(held_phy[c]) {
                    const auto& old=*held_phy[c];
                    require(now.op==old.op && now.bank==old.bank && now.row==old.row &&
                            now.col==old.col && now.token==old.token && now.write_data==old.write_data,
                            "actual native command changed under PHY backpressure");
                }
                if(bit(d.phy_cmd_ready,c)) held_phy[c].reset();
                else { held_phy[c]=now; ++phy_backpressure_samples; }''')
    s=one(s,"                d.boot_data_addr=64*(first+boot_data_count);",
        "                d.boot_data_addr=64*(first+boot_data_count);")
    s=one(s,"            d.boot_rsp_ready=boot_hold>=hold;",
        """            d.boot_rsp_ready=boot_hold>=hold;
            d.phy_cmd_ready=(t%7<4?1u:0u) | ((t+2)%7<4?2u:0u);""")
    s=one(s,"require(c2_hold>=hold && d.p212_close_cfg_pay && ++c2_paid==1,",
          "require(d.p212_close_cfg_pay && ++c2_paid==1,")
    s=one(s,'require(revoke_hold>=hold && ++revoke_paid==1,"duplicate or premature normal revoke receipt");',
          'require(++revoke_paid==1,"duplicate normal revoke receipt");')
    s=one(s,"        require(feed_hold>=hold && gzip_hold>=hold && de_hold>=hold && result_hold>=hold &&",
          "        require(result_hold>=hold &&")
    s=one(s,'''                    writes==2 && array==1 && final==1 && store_holds[0]>=hold &&
                    store_holds[1]>=hold && store_holds[2]>=hold && ld_holds[0]>=hold &&
                    ld_holds[1]>=hold && ld_holds[2]>=hold && array_hold>=hold && final_hold>=hold &&
                    write_hold>=hold && read_hold>=hold && write_result==1 && read_command==1 &&''',
          '''                    writes==2 && array==1 && final==1 &&
                    write_hold>=hold && write_result==1 && read_command==1 &&''')
    s=one(s,"                    cfg_hold>=hold && auth_hold>=hold && export_take==1 &&",
          "                    auth_hold>=hold && export_take==1 &&")
    s=one(s,'''                native_write_paid==writes_expected && client_paid==writes_expected &&
                (!writes_expected || client_hold>=hold),"actual one-write versus no-write obligation");''',
          '''                native_write_paid==writes_expected && client_paid==writes_expected,
                "actual one-write versus no-write obligation");''')
    s=one(s,"                (!reader || (vcfg_hold>=hold && verify_client_hold>=hold && verify_hold>=hold)),",
          "                (!reader || verify_hold>=hold),")
    s=one(s,"                (!reader || (revoke_hold>=hold && !d.p211_grant_active)),",
          "                (!reader || !d.p211_grant_active),")
    s=one(s,"        d.compute_valid=bad_crc; // observe a held but forever unaccepted offer on CRC failure.",
        "        d.phy_cmd_ready=3; // Drain any held real native maintenance after the traffic phase.\n"
        "        d.compute_valid=bad_crc; // observe a held but forever unaccepted offer on CRC failure.")
    s=one(s,"                (must_close_write ? (c2_hold>=hold && !d.p212_c2_active && !d.dest_grant_live &&",
          "                (must_close_write ? (!d.p212_c2_active && !d.dest_grant_live &&")
    s=one(s,'                "cold source boot debt, independent import hold or mount count changed");',
          r'''                "cold source boot debt, independent import hold or mount count changed");
        require(phy_backpressure_samples>0 && !held_phy[0] && !held_phy[1],
                "actual PHY backpressure or matched end-of-run drain was not exercised");
        std::printf("P218_PRODUCT_COLD_TILE_PASS phy_stalls=%u fixed_dst=%u\n",phy_backpressure_samples,dst);''')
    if any(re.search(r"\bd\."+n+r"\b",s) for n in REMOVED):
        raise ValueError("old writable test configuration escaped to smoke driver")
    return s


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("expected exact hold-rich P217 driver")
    with a.out.open("x") as f:
        f.write(project(raw.decode()))


if __name__=="__main__":
    main()
