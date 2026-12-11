// SPDX-License-Identifier: Apache-2.0

package VX_dxa_v2_tmem_shared_ports_pkg;
    import VX_tmem_pkg::*;

    // This bounded composition uses the stock eight-lane full-word interface.
    typedef struct packed {
        logic [TMEM_TAG_W-1:0] tag;
        logic [TMEM_REGION_ID_W-1:0] region_id;
        logic [4:0] warp_id;
        logic [TMEM_ROW_W-1:0] row_base;
        logic [TMEM_COL_W-1:0] col_base;
        logic [7:0] num_rows;
        logic [9:0] num_cols;
        logic col_major;
        logic cell32_mode;
        logic [7:0][63:0] data;
        logic [7:0][7:0] byte_en;
        logic last;
    } tile_store_t;

    typedef struct packed {
        logic [TMEM_TAG_W-1:0] tag;
        logic [4:0] warp_id;
        tmem_status_e status;
    } tile_store_ack_t;

    typedef struct packed {
        logic [TMEM_TAG_W-1:0] tag;
        logic [TMEM_ROW_W-1:0] row;
        logic [TMEM_COL_W-1:0] col;
    } tile_load_t;

    typedef struct packed {
        logic [TMEM_TAG_W-1:0] tag;
        logic [4:0] warp_id;
        tmem_status_e status;
        logic [7:0][63:0] data;
        logic [7:0] lane_mask;
        logic last;
        logic ecc_ce;
        logic ecc_ue;
    } tile_load_rsp_t;

    typedef struct packed {
        logic [TMEM_NUM_BANKS-1:0] valid;
        logic [7:0][TMEM_BANK_ADDR_W-1:0] addr;
        logic [7:0][63:0] data;
    } tile_full_commit_t;

    // Parallel passive provenance; never replace the raw commit-valid bus.
    // As with tile_full_commit_t, keep all banks' flags to reject events
    // outside the fixed low-eight-bank import geometry.
    typedef struct packed {
        logic [TMEM_NUM_BANKS-1:0] valid, conflict;
        logic [7:0][TMEM_TAG_W+4:0] token;
    } tile_commit_origin_t;
endpackage
