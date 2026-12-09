#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the tracked stock endpoint and observe its genuine setup events."""
import argparse
from hashlib import sha256
from pathlib import Path

PINS={
    "board":"d1cd94a6ea5b9ca5a400b85baa8fe76320f4efcc7947e47a649bd8f4efba8cc7",
    "driver":"5de0c22702ab16364ab5c006a711fbd022222c3c48c4fa08a2ee6d4885d56f8b",
}

def one(s,before,after):
    if s.count(before)!=1:
        raise ValueError(f"expected one exact P215 anchor: {before!r}")
    return s.replace(before,after,1)

def board(s):
    s=one(s,'''    input wire alloc_valid,
    output wire alloc_ready, alloc_rsp_valid, allocation_live,
    output wire [2:0] alloc_status,
    output wire [TMEM_REGION_ID_W-1:0] alloc_region,
    output wire [TMEM_COL_W-1:0] alloc_col, alloc_buf_b,
    output wire [9:0] alloc_cols,''','''    input wire alloc_valid, alloc_rsp_ready,
    input wire [31:0] alloc_id,
    output wire alloc_ready, alloc_rsp_valid, allocation_live, p216_lease_fault,
    output wire [31:0] alloc_rsp_id,
    output wire [1:0] alloc_status, alloc_stock_seen,
    output wire [2:0] p216_alloc_status, p216_query_status,
    output wire p216_stock_valid, p216_stock_ready, p216_stock_rsp_valid,
    output wire [2:0] p216_stock_op, p216_stock_rsp_status,
    output wire p216_query_valid, p216_query_allocated, p216_query_active_buf, p216_query_double_buf,
    output wire [TMEM_REGION_ID_W-1:0] p216_query_region,
    output wire [TMEM_COL_W-1:0] p216_query_col,
    output wire [9:0] p216_query_cols,
    output wire [7:0] p216_query_rows,
    output wire [1:0] p216_query_swizzle,
    output wire [4:0] p216_query_warp,
    output wire [TMEM_NUM_ALLOC_UNITS-1:0] p216_query_granules,''')
    s=one(s,"    tmem_alloc_rsp_t alloc_rsp;",
          "    tmem_status_e p216_alloc_status_t, p216_query_status_t;")
    s=one(s,'''    assign alloc_rsp_valid=alloc_rsp.valid;
    assign alloc_status=alloc_rsp.status;
    assign alloc_region=alloc_rsp.region_id;
    assign alloc_col=alloc_rsp.col_offset;
    assign alloc_buf_b=alloc_rsp.buf_b_col_offset;
    assign alloc_cols=alloc_rsp.num_columns;''','''    assign p216_alloc_status = p216_alloc_status_t;
    assign p216_query_status = p216_query_status_t;''')
    s=one(s,'''    p159_stock_tmem_fixture u_stock (
        .clk, .reset, .alloc_valid, .alloc_ready, .alloc_rsp, .allocation_live,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp,
        .full_write_commit, .deadlock_fault_out(deadlock_fault), .bounds_fault_out(bounds_fault)
    );''','''    VX_dxa_v2_stock_tmem_kpair_endpoint u_stock (
        .clk, .reset, .prepare_valid(alloc_valid), .prepare_ready(alloc_ready), .prepare_id(alloc_id),
        .prepare_rsp_valid(alloc_rsp_valid), .prepare_rsp_ready(alloc_rsp_ready), .prepare_rsp_id(alloc_rsp_id),
        .prepare_rsp_status(alloc_status), .prepare_rsp_stock_seen(alloc_stock_seen),
        .prepare_rsp_alloc_status(p216_alloc_status_t), .prepare_rsp_query_status(p216_query_status_t),
        .allocation_live, .lease_protocol_fault(p216_lease_fault), .deadlock_fault, .bounds_fault,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp, .full_write_commit
    );
    assign p216_stock_valid = u_stock.stock_alloc_valid;
    assign p216_stock_ready = u_stock.stock_alloc_ready;
    assign p216_stock_op = u_stock.alloc_op;
    assign p216_stock_rsp_valid = u_stock.stock_alloc_rsp.valid;
    assign p216_stock_rsp_status = u_stock.stock_alloc_rsp.status;
    assign p216_query_valid = u_stock.stock_query_valid;
    assign p216_query_allocated = u_stock.stock_query_entry.allocated;
    assign p216_query_active_buf = u_stock.stock_query_entry.active_buf;
    assign p216_query_double_buf = u_stock.stock_query_entry.double_buf_en;
    assign p216_query_region = u_stock.stock_query_entry.region_id;
    assign p216_query_col = u_stock.stock_query_entry.col_offset;
    assign p216_query_cols = u_stock.stock_query_entry.num_columns;
    assign p216_query_rows = u_stock.stock_query_entry.num_rows;
    assign p216_query_swizzle = u_stock.stock_query_entry.swizzle;
    assign p216_query_warp = u_stock.stock_query_entry.owner_warp;
    assign p216_query_granules = u_stock.stock_query_entry.granule_mask;''')
    return one(s,".tmem_protocol_fault(bounds_fault || deadlock_fault)",
                 ".tmem_protocol_fault(bounds_fault || deadlock_fault || p216_lease_fault)")

def driver(s):
    s=one(s,"    unsigned alloc=0, launch=0, feed=0, gzip=0, de=0, stores=0, acks=0, result=0;",
          '''    unsigned alloc=0, launch=0, feed=0, gzip=0, de=0, stores=0, acks=0, result=0;
    constexpr static unsigned setup_id=0x1e2a0bea;
    unsigned stock_setup_alloc=0, stock_alloc_receipt=0, stock_query_take=0, stock_query_receipt=0;
    unsigned setup_hold=0, setup_pay=0, early_import=0;''')
    s=one(s,'''        if(d.alloc_valid && d.alloc_ready) require(++alloc==1,"duplicate true allocation");
        if(d.alloc_rsp_valid) require(alloc==1 && d.alloc_status==0 && d.alloc_region==1 &&
                                      !d.alloc_col && !d.alloc_buf_b && d.alloc_cols==64,"allocation response shape");
        if(d.import_valid && d.import_ready)
            require(alloc==1 && d.allocation_live && ++launch==1,"codec launch outside held stock allocation");''',
          '''        require(!d.p216_lease_fault,"unexpected typed lease evidence fault");
        if(d.alloc_valid && d.alloc_ready) require(++alloc==1,"duplicate host prepare");
        if(!setup_pay) {
            require(!d.import_ready && !d.allocation_live && !d.feed_terminal_valid,
                    "no paid prepare, but the original import or lower feed was authorized");
            if(d.import_valid) ++early_import;
        }
        if(d.p216_stock_valid && d.p216_stock_ready) {
            if(d.p216_stock_op==0)
                require(alloc==1 && !stock_alloc_receipt && ++stock_setup_alloc==1,
                        "wrong or duplicate genuine stock ALLOC");
            else
                require(d.p216_stock_op==2 && stock_alloc_receipt==1 && ++stock_query_take==1,
                        "genuine stock QUERY preceded ALLOC receipt");
        }
        if(d.p216_stock_rsp_valid) {
            require(!d.p216_stock_rsp_status && !setup_pay,"new unidentified stock allocation return");
            if(d.p216_query_valid)
                require(stock_query_take==1 && ++stock_query_receipt==1 && d.p216_query_allocated &&
                        !d.p216_query_active_buf && !d.p216_query_double_buf && d.p216_query_region==1 &&
                        !d.p216_query_col && d.p216_query_cols==64 && d.p216_query_rows==32 &&
                        !d.p216_query_swizzle && d.p216_query_warp==2 && d.p216_query_granules==3,
                        "actual registered QUERY didn't verify exact region");
            else
                require(stock_setup_alloc==1 && ++stock_alloc_receipt==1,
                        "foreign stock ALLOC reply");
        }
        if(d.alloc_rsp_valid) {
            require(alloc==1 && stock_alloc_receipt==1 && stock_query_receipt==1 &&
                    d.alloc_rsp_id==setup_id && d.alloc_stock_seen==3 && !d.alloc_status &&
                    !d.p216_alloc_status && !d.p216_query_status && !d.allocation_live,
                    "typed setup report changed or installed a live lease before pay");
            if(d.alloc_rsp_ready) require(setup_hold>=hold && ++setup_pay==1,"prepare paid early or twice");
            else ++setup_hold;
        }
        if(d.import_valid && d.import_ready)
            require(setup_pay==1 && d.allocation_live && ++launch==1,"codec launch outside paid lease");''')
    s=one(s,"        d.reset=1; d.alloc_valid=0; d.import_valid=0; d.compute_valid=0;",
        "        d.reset=1; d.alloc_valid=0; d.alloc_rsp_ready=0; d.alloc_id=setup_id; d.import_valid=0; d.compute_valid=0;")
    s=one(s,"            d.alloc_valid=alloc==0;",
        "            d.alloc_valid=alloc==0; d.alloc_rsp_ready=setup_hold>=hold;")
    return one(s,"        require(feed_hold>=hold && gzip_hold>=hold && de_hold>=hold && result_hold>=hold &&",
        '''        require(stock_setup_alloc==1 && stock_alloc_receipt==1 && stock_query_take==1 &&
                stock_query_receipt==1 && setup_pay==1 && setup_hold>=hold && early_import>=hold &&
                d.allocation_live && !d.p216_lease_fault,"missing real paid TMEM setup");
        std::printf("P216_STOCK_TMEM_LEASE_PASS alloc=%u query=%u held=%u pays=%u early_import=%u\\n",
                    stock_alloc_receipt,stock_query_receipt,setup_hold,setup_pay,early_import);
        require(feed_hold>=hold && gzip_hold>=hold && de_hold>=hold && result_hold>=hold &&''')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=PINS,required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PINS[a.role]:
        raise ValueError("expected exact P215 shipped service projection")
    transform=board if a.role=="board" else driver
    with a.out.open("x") as output:
        output.write(transform(raw.decode()))

if __name__=="__main__":
    main()
