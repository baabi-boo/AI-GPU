#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Optional mounted P121 observation board, no stimulus through hierarchy."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
from derive_p121_stock_abort_top import PUBLIC, OLD, NEW

SHA = '833a778bfe4b73aa1814a70df709bcb5f230e2fb0f479310da3b5c2910768ff5'
BOARD = 'tb_'+OLD.removeprefix('VX_')+'_top'
PROJECTION = 'tb_'+NEW.removeprefix('VX_')+'_top'

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('exact mounted P120 ancestor changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(old,new):
        nonlocal text
        if text.count(old)!=1:
            raise ValueError('wrong frozen board anchor '+old)
        text=text.replace(old,new,1)
        edits.append((old,new))
    put(f'module {BOARD} import',f'module {PROJECTION} import')
    a='    input wire clk,\n'
    put(a,PUBLIC+a)
    put('    input wire [1:0] p120_result_ready,\n',
        '    input wire [1:0] p120_result_allow,\n')
    put('        .p120_result_ready(p120_result_ready),\n','        .p120_result_allow(p120_result_allow),\n')
    put(f'\n{OLD} #(\n',f'\n{NEW} #(\n')
    put('"native-p120-rs-stock-failure-discard"','"native-p121-rs-stock-abort-tombstone"')
    a='    ) u_dut (\n'
    pins=''.join('        .'+line.rstrip(',').split()[-1]+',\n' for line in PUBLIC.splitlines())
    put(a,a+pins)
    inverse=text
    for old,new in reversed(edits):
        if inverse.count(new)!=1:
            raise ValueError('nonunique board inverse ' + new)
        inverse=inverse.replace(new,old,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('inverse failed')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    body,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':SHA,'output':sha256(body).hexdigest(),'edits':n,'inverse_verified':True},
                     sort_keys=True))

if __name__=='__main__':
    main()
