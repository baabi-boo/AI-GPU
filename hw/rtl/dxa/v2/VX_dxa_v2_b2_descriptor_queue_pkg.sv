// SPDX-License-Identifier: Apache-2.0
// Typed fields for the optional one-QID, three-CTA trusted queue profile.
package VX_dxa_v2_b2_descriptor_queue_pkg;
    typedef struct packed {
        logic [8-1:0] tag;
        logic [2:0] rank;
        logic [1:0] elem_log2;
        logic [32-1:0] source_base;
        logic [4:0][8-1:0] shape;
        logic [4:0][8-1:0] extent;
        logic [4:0][8:0] origin;
        logic [4:0][32-1:0] strides;
        logic [14-1:0] expected_bytes;
        logic [63:0] oob_fill;
        logic [1:0] swizzle;
        logic im2col;
        logic [8-1:0] batch;
        logic [1:0][8-1:0] step;
        logic [1:0][8-1:0] dilation;
        logic [1:0][8-1:0] pad;
        logic decompress;
        logic [1:0] codec;
        logic [31:0] input_bytes;
    } stage_desc_t;

    typedef struct packed {
        logic [2:0] publish_status;
        logic [7:0] publish_committed_bytes;
        logic fetch_valid;
        logic [2:0] fetch_status;
        logic [1:0] fetch_meta_beats;
        logic fetch_corrected;
        logic child_valid;
        logic [3-1:0] agg_cta_mask;
        logic [3-1:0] agg_notified_mask;
        logic [1:0] agg_outcome;
        logic [3:0] agg_status;
        logic [2:0] agg_codec_status;
        logic [3-1:0][14-1:0] agg_bytes;
        logic lease_protocol_fault;
    } service_report_t;
endpackage
