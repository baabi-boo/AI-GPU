#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Expose named fields of the original P168 upper completion to native C++."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

cli=ArgumentParser(allow_abbrev=False)
cli.add_argument("--source",type=Path,required=True)
cli.add_argument("--out",type=Path,required=True)
a=cli.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="a591ff2ec2f733765b2ea08447d10f796cc85ef07ed3e7224ea9296962dd0d67":
    raise ValueError("P168 board no longer matches measured bytes")
s=raw.decode("ascii")

def replace(old,new):
    global s
    if s.count(old)!=1:raise ValueError("lost exact P168 board anchor")
    s=s.replace(old,new,1)

replace("module tb_p168_guarded_host_transport_top","module tb_p169_dxa_transport_client_top")
replace("    output wire tr_completion_payload_exact,\n",'''    output wire tr_completion_payload_exact,
    output wire [2:0] tr_service_publish_status,
    output wire [7:0] tr_service_publish_committed_bytes,
    output wire tr_service_fetch_valid,
    output wire [2:0] tr_service_fetch_status,
    output wire [1:0] tr_service_fetch_meta_beats,
    output wire tr_service_fetch_corrected,
    output wire tr_service_child_valid,
    output wire [2:0] tr_service_aggregate_cta_mask,
    output wire [2:0] tr_service_aggregate_notified_mask,
    output wire [1:0] tr_service_aggregate_outcome,
    output wire [3:0] tr_service_aggregate_status,
    output wire [2:0] tr_service_aggregate_codec_status,
    output wire [13:0] tr_service_committed_bytes [3],
    output wire tr_service_lease_protocol_fault,
''')
replace("    assign tr_completion_payload_exact = (tr_completion_service === report);",'''    assign tr_completion_payload_exact = (tr_completion_service === report);
    assign tr_service_publish_status = tr_completion_service.publish_status;
    assign tr_service_publish_committed_bytes = tr_completion_service.publish_committed_bytes;
    assign tr_service_fetch_valid = tr_completion_service.fetch_valid;
    assign tr_service_fetch_status = tr_completion_service.fetch_status;
    assign tr_service_fetch_meta_beats = tr_completion_service.fetch_meta_beats;
    assign tr_service_fetch_corrected = tr_completion_service.fetch_corrected;
    assign tr_service_child_valid = tr_completion_service.child_valid;
    assign tr_service_aggregate_cta_mask = tr_completion_service.agg_cta_mask;
    assign tr_service_aggregate_notified_mask = tr_completion_service.agg_notified_mask;
    assign tr_service_aggregate_outcome = tr_completion_service.agg_outcome;
    assign tr_service_aggregate_status = tr_completion_service.agg_status;
    assign tr_service_aggregate_codec_status = tr_completion_service.agg_codec_status;
    for (genvar c=0;c<3;++c) begin : g_named_bytes
        assign tr_service_committed_bytes[c] = tr_completion_service.agg_bytes[c];
    end
    assign tr_service_lease_protocol_fault = tr_completion_service.lease_protocol_fault;''')
with a.out.open("x",encoding="ascii") as f:
    f.write(s)
