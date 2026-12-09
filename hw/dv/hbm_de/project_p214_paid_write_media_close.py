#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount and check only the previously retained, paid export media error."""
import argparse
from hashlib import sha256
from pathlib import Path

BOARD="ceb03b78dd9ef9f1e201981a1e2d4ce4ae80b7df14131e1498be8ea5dc52b3ce"
DRIVER="b61b18d73d6c3580851e723fe28c32af9c1ce871962b71d586591f89f440043c"


def one(s,old,new):
    if s.count(old)!=1:
        raise ValueError(f"expected one exact P213 anchor: {old!r}")
    return s.replace(old,new,1)


def board(s):
    return one(s,
        "    VX_dxa_v2_verified_export_close_bind #(.ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1)) u_close_provenance (",
        "    VX_dxa_v2_verified_export_close_bind #(.ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1),\n"
        "        .ALLOW_EXPORT_WRITE_MEDIA_CLOSE(1'b1)) u_close_provenance (")


def driver(s):
    s=one(s,'''    void observe_export() {
        require(!d.grant_protocol_fault''','''    bool close_parent_paid() const {
        if (media_error)
            return export_paid==1 && client_paid==1 && native_write_paid==1 &&
                phy_write_paid==1 && verify_take==0 && verify_paid==0 && revoke_paid==0;
        return verify_paid==1 && revoke_paid==1;
    }
    void observe_export() {
        require(!d.grant_protocol_fault''')
    s=one(s,'''                require(verify_paid==1 && revoke_paid==1 && !d.p211_grant_active &&''',
            '''                require(close_parent_paid() && !d.p211_grant_active &&''')
    s=one(s,'''                require(verify_paid==1 && d.p212_c2_active && d.dest_grant_live && d.p212_close_cfg_busy &&''',
            '''                require(close_parent_paid() && d.p212_c2_active && d.dest_grant_live && d.p212_close_cfg_busy &&''')
    s=one(s,'''            if(d.export_rsp_ready) require(++export_paid==1,"duplicate public export receipt");''',
            '''            if (media_error)
                require(d.p212_c2_active && d.dest_grant_live && c2_take==0 && c2_paid==0 &&
                        !d.p211_grant_active && !d.p212_write_close_seen,
                        "held original WRITE_MEDIA availability was mistaken for payment");
            if(d.export_rsp_ready) require(++export_paid==1,"duplicate public export receipt");''')
    s=one(s,'''        const bool must_close_write=verify_eligible();
        while(bad_crc ? result==0 : (verify_eligible() ?
              (verify_paid==0 || (must_close_write && c2_paid==0)) : export_paid==0)) {''',
            '''        const bool must_close_write=verify_eligible() || media_error;
        while(bad_crc ? result==0 : ((verify_eligible() ? verify_paid==0 : export_paid==0) ||
              (must_close_write && c2_paid==0))) {''')
    return s


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("board","driver"),required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    expected,project=(BOARD,board) if a.role=="board" else (DRIVER,driver)
    if sha256(raw).hexdigest()!=expected:
        raise ValueError("expected the exact accepted P213 board or driver")
    with a.out.open("xb") as dst:
        dst.write(project(raw.decode()).encode())


if __name__=="__main__":
    main()
