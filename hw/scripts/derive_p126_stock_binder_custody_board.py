#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add exact P126 ports to the prior passive board, without traffic behavior."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
import re
from derive_p126_stock_binder_custody_top import OLD, NEW, PORTS

PIN='ca641f312fd64602acf1f04b0eab617f1e27e50d2e6f11e3194a839de8899b2a'
OLD_BOARD='tb_'+OLD.removeprefix('VX_')+'_top'
NEW_BOARD='tb_'+NEW.removeprefix('VX_')+'_top'

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('expected exact P125 passive board')
    s=raw.decode()
    names=re.findall(r'(p126_[a-z0-9_]+),\n',PORTS)
    if len(names)!=len(PORTS.splitlines()) or len(names)!=len(set(names)):
        raise ValueError('unbound top port')
    a='    input wire p125_cmd_valid,\n'
    b='        .p125_cmd_valid,\n'
    anchor='    assign audit_c0_capture = u_dut.u_audit.c0_capture;\n'
    edits=[
        ('module '+OLD_BOARD+' import','module '+NEW_BOARD+' import'),
        (OLD+' #(\n',NEW+' #(\n'),
        (a,PORTS+'    output wire p126_actual_prior_book,\n'+a),
        (b,''.join('        .'+n+',\n' for n in names)+b),
        (anchor,'    assign p126_actual_prior_book = u_dut.u_binder_custody.prior_book;\n'+anchor),
    ]
    for x,y in edits:
        if s.count(x)!=1:
            raise ValueError('nonunique prior board anchor '+x)
        s=s.replace(x,y,1)
    inv=s
    for x,y in reversed(edits):
        if inv.count(y)!=1:
            raise ValueError('nonunique inverse')
        inv=inv.replace(y,x,1)
    if inv.encode()!=raw:
        raise ValueError('P126 passive board changed untouched data')
    return s.encode(),len(edits),len(names)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();raw,edits,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(raw)
    print(json.dumps({'input':PIN,'output':sha256(raw).hexdigest(),'edits':edits,'inverse':True,'product_ports':n},sort_keys=True))
if __name__=='__main__':
    main()
