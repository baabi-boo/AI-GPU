# SPDX-License-Identifier: Apache-2.0
"""Project the stock memory attachment for the configured origin proof."""
from pathlib import Path
from hashlib import sha256
from runpy import run_path
import argparse


PARENT="1194fb3f5b2e17b82418509f903c0d5dbc49d647e64af27fd07c5b7cc414c8a8"


def build(source):
    body=source.read_bytes()
    if sha256(body).hexdigest()!=PARENT:
        raise ValueError("stock memory attachment changed; review and repin")
    previous=run_path(str(Path(__file__).with_name("derive_p158_stock_tmem_fixture.py")))
    header=previous["HEADER"].replace("p158_stock_tmem_fixture","p233_stock_tmem_fixture")
    text=body.decode("ascii")
    start="    VX_tmem_top #(\n"
    if text.count(start)!=1 or not text.endswith("endmodule\n"):
        raise ValueError("missing unique stock memory attachment")
    bind=text[text.index(start):-len("endmodule\n")]
    if bind.count("    );\n")!=1:
        raise ValueError("ambiguous stock memory attachment")
    def one(s,a,b):
        if s.count(a)!=1:
            raise ValueError("ambiguous attachment "+a)
        return s.replace(a,b)
    header=one(header,"    output wire deadlock_fault_out, bounds_fault_out",
        "    output wire [TMEM_NUM_BANKS-1:0] full_write_origin_valid, full_write_origin_conflict,\n"
        "    output wire [TMEM_NUM_BANKS-1:0][TMEM_TAG_W+4:0] full_write_origin_token,\n"
        "    output wire deadlock_fault_out, bounds_fault_out")
    for port in ("ld_rsp_warp_id","deadlock_fault_out","bounds_fault_out",
                 "full_write_origin_valid","full_write_origin_token","full_write_origin_conflict"):
        bind=one(bind,"`UNUSED_PIN("+port+")",f".{port}({port})")
    bind=one(bind,".EXPORT_FULL_WRITE_COMMIT (1)",
             ".EXPORT_FULL_WRITE_COMMIT (1), .EXPORT_FULL_WRITE_ORIGIN (1)")
    return (header+bind+"endmodule\n").encode("ascii")


def main():
    cli=argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument("--source",required=True,type=Path)
    cli.add_argument("--output",required=True,type=Path)
    args=cli.parse_args()
    with args.output.open("xb") as f:
        f.write(build(args.source))


if __name__=="__main__":
    main()
