#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add exact P127 ports to the prior passive board, without traffic behavior."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
from derive_p127_stock_route_custody_top import OLD, NEW, PORTS, wire

PIN='aa2c9143b6448e227ed6b1d3da2d5d9433d4d8177edb60abf10f39ff5fc25d84'
OLD_BOARD='tb_'+OLD.removeprefix('VX_')+'_top'
NEW_BOARD='tb_'+NEW.removeprefix('VX_')+'_top'

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('expected exact P126 passive board')
    s=raw.decode()
    names=['p127_'+name for _,_,name in PORTS]
    decls=''.join(wire(direction,width,name)+',\n' for (direction,width,_),name in zip(PORTS,names,strict=True))
    if len(names)!=len(PORTS) or len(names)!=len(set(names)):
        raise ValueError('unbound top port')
    a='    input wire p126_cmd_valid,\n'
    b='        .p126_cmd_valid,\n'
    anchor='    assign audit_c0_capture = u_dut.u_audit.c0_capture;\n'
    edits=[
        ('module '+OLD_BOARD+' import','module '+NEW_BOARD+' import'),
        (OLD+' #(\n',NEW+' #(\n'),
        (a,decls+'    output wire p127_actual_prior_book,\n'+a),
        (b,''.join('        .'+n+',\n' for n in names)+b),
        (anchor,'    assign p127_actual_prior_book = u_dut.u_route_custody.prior_book;\n'+anchor),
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
        raise ValueError('P127 passive board changed untouched data')
    return s.encode(),len(edits),len(names)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();raw,edits,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(raw)
    print(json.dumps({'input':PIN,'output':sha256(raw).hexdigest(),'edits':edits,'inverse':True,'product_ports':n},sort_keys=True))
if __name__=='__main__':
    main()
