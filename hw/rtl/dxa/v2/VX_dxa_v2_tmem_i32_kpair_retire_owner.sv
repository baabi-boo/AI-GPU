// SPDX-License-Identifier: Apache-2.0

// Optional one-shot K16 result retirement in the original exclusive TMEM
// allocation. The binder supplies actual compute acceptance and dedicated,
// registered stock terminals. No allocation, HBM traffic, undo, or retry.
// Losing current permission never reroutes or withdraws an older obligation.
module VX_dxa_v2_tmem_i32_kpair_retire_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter bit REQUIRE_RESULT_WRITE_ORIGIN = 1'b0,
    // Only the composition with a separately paid external stock row
    // verifier may close this writer without its internal row-read command.
    parameter bit ALLOW_EXTERNAL_READBACK_TERMINAL = 1'b0
) (
    input  wire                                  clk,
    input  wire                                  reset,
    input  wire                                  published,
    input  wire [31:0]                           published_epoch,
    input  wire                                  route_protocol_fault,
    input  wire                                  tile_protocol_fault,
    output wire                                  begin_ready,
    input  wire                                  begin_fire,
    input  wire [31:0]                           begin_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0]            begin_desc_id,
    input  wire [TMEM_TAG_W-1:0]                  begin_import_tag,
    input  wire [TMEM_TAG_W-1:0]                  begin_result_store_tag,
    input  wire [127:0]                          begin_used_store_classes, begin_used_load_classes,

    input  wire                                  tile_terminal_allow,
    input  wire                                  tile_valid,
    output wire                                  tile_ready,
    input  wire [31:0]                           tile_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0]            tile_desc_id,
    input  wire [1:0]                            tile_status,
    input  wire [3:0][3:0][31:0]                 tile_data,
    input  tcu_v2_fp_flags_t                      tile_flags,
    input  wire [1:0]                            tile_ld_paid,
    input  tmem_status_e [1:0]                    tile_ld_status,
    input  wire [1:0]                            tile_ld_ecc_ce, tile_ld_ecc_ue,
    input  wire [1:0]                            tile_uop_paid,
    input  wire                                  tile_array_paid,

    output wire                                  st_req_valid,
    input  wire                                  st_req_ready,
    output wire tile_store_t                     st_req,
    input  wire                                  st_terminal_allow,
    input  wire                                  st_ack_valid,
    output wire                                  st_ack_ready,
    input  tile_store_ack_t                      st_ack,
    input  tile_full_commit_t                    full_write_commit,
    input  tile_commit_origin_t                  full_write_origin,

    output wire                                  write_rsp_valid,
    input  wire                                  write_rsp_ready,
    output wire [31:0]                           write_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0]            write_rsp_desc_id,
    output wire [1:0]                            write_rsp_status,
    output wire                                  write_rsp_tile_paid,
    output wire [1:0]                            write_rsp_tile_status,
    output wire tcu_v2_fp_flags_t                write_rsp_tile_flags,
    output wire [1:0]                            write_rsp_tile_ld_paid,
    output wire tmem_status_e [1:0]               write_rsp_tile_ld_status,
    output wire [1:0]                            write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue,
    output wire [1:0]                            write_rsp_tile_uop_paid,
    output wire                                  write_rsp_tile_array_paid,
    output wire                                  write_rsp_st_paid,
    output wire tmem_status_e                    write_rsp_st_status,
    output wire [7:0]                            write_rsp_write_mask,
    output wire                                  write_retired,
    output wire                                  result_access,

    input  wire                                  read_cmd_valid,
    output wire                                  read_cmd_ready,
    input  wire [31:0]                           read_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0]            read_cmd_desc_id,
    output wire                                  ld_valid,
    input  wire                                  ld_ready,
    output wire tile_load_t                      ld_req,
    input  wire                                  ld_terminal_allow,
    input  wire                                  ld_rsp_valid,
    output wire                                  ld_rsp_ready,
    input  tile_load_rsp_t                       ld_rsp,

    output wire                                  read_rsp_valid,
    input  wire                                  read_rsp_ready,
    output wire [31:0]                           read_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0]            read_rsp_desc_id,
    output wire [1:0]                            read_rsp_status,
    output wire [7:0][63:0]                      read_rsp_data,
    output wire                                  read_rsp_ld_paid,
    output wire tmem_status_e                    read_rsp_ld_status,
    output wire [7:0]                            read_rsp_ld_lane_mask,
    output wire                                  read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue,

    output wire                                  busy,
    output wire                                  parked,
    output wire                                  protocol_fault,
    input wire terminal_take,
    input wire [31:0] terminal_epoch,
    output wire terminal_ready
);
    localparam logic [1:0] OK = 2'd0, LD_FAIL = 2'd1, PROTOCOL_FAIL = 2'd3;
    localparam logic [1:0] STORE_FAIL = 2'd2, READ_MISMATCH = 2'd2;
    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_ROW_W-1:0] ROW = TMEM_ROW_W'(4);
    localparam logic [TMEM_COL_W-1:0] COL = '0;
    localparam logic [TMEM_BANK_ADDR_W-1:0] WORD = tmem_bank_word_addr(ROW, COL);

    function automatic bit plain_row_ok();
        for (int b = 0; b < 8; ++b) begin
            if (tmem_swizzled_bank(ROW, TMEM_COL_W'(b), TMEM_SWIZZLE_NONE) != TMEM_BANK_ID_W'(b)
                || tmem_bank_word_addr(ROW, TMEM_COL_W'(b)) != WORD)
                return 1'b0;
        end
        return 1'b1;
    endfunction
    if (TMEM_TAG_W != 8 || TCU_V2_DESC_ID_W != TMEM_TAG_W || TMEM_REGION_ID_W != 4
        || TMEM_ROW_W != 7 || TMEM_COL_W != 9 || TMEM_BANK_ADDR_W != 10
        || TMEM_NUM_BANKS != 32 || TMEM_BANK_DEPTH_WORDS != 1024
        || TMEM_BANK_WIDTH_BITS != 64 || TMEM_BANK_WIDTH_BYTES != 8
        || WORD != 10'd32 || !plain_row_ok())
        begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_tmem_i32_kpair_retire_owner: incompatible TMEM profile");
    end

    typedef enum logic [3:0] {
        IDLE, WAIT_TILE, OFFER_ST, WAIT_ST, HOLD_WRITE, READ_ARMED, OFFER_LD, WAIT_LD, HOLD_READ, DONE, PARK
    } phase_t;
    typedef struct packed {
        logic [1:0] status;
        tcu_v2_fp_flags_t flags;
        logic [1:0] ld_paid;
        tmem_status_e [1:0] ld_status;
        logic [1:0] ld_ecc_ce, ld_ecc_ue, uop_paid;
        logic array_paid;
    } tile_receipt_t;

    phase_t phase_q;
    logic [31:0] epoch_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_id_q;
    logic [TMEM_TAG_W-1:0] store_tag_q;
    logic [7:0][63:0] row_q;
    tile_receipt_t tile_receipt_q;
    logic tile_paid_q, st_paid_q, ld_paid_q, write_retired_q;
    logic [1:0] write_status_q, read_status_q;
    tmem_status_e st_status_q, ld_status_q;
    logic [7:0] write_mask_q, ld_mask_q;
    logic ld_ce_q, ld_ue_q;
    logic fault_q, tile_refused_q, ack_refused_q, ld_refused_q, st_held_q, ld_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction
    function automatic bit clean_ld(input tmem_status_e status, input logic ce, ue);
        return (status === TMEM_STATUS_OK) && (ce === 1'b0) && (ue === 1'b0);
    endfunction
    function automatic bit failed_ld(input tmem_status_e status, input logic ce, ue);
        return ((status === TMEM_STATUS_OK) && (ce === 1'b1) && (ue === 1'b0))
            || ((status === TMEM_STATUS_ECC_UE) && (ue === 1'b1) && known_bit(ce))
            || ((status === TMEM_STATUS_NOT_ALLOCED) && (ce === 1'b0) && (ue === 1'b0));
    endfunction

    wire live = reset === 1'b0;
    wire active_scope = phase_q != IDLE && phase_q != DONE && phase_q != PARK;
    wire terminal_owned = (terminal_take === 1'b1) && terminal_ready;
    wire publication_ok = (published === 1'b1) && known_bit(^published_epoch) && (published_epoch != 0);
    wire bad_scope = ((published !== 1'b0) && !publication_ok)
        || ((active_scope || write_retired_q) && (!publication_ok || (published_epoch !== epoch_q)));
    wire route_fault = route_protocol_fault !== 1'b0;
    wire source_fault = tile_protocol_fault !== 1'b0;

    wire tile_receipt_t tile_receipt = '{
        status: tile_status, flags: tile_flags, ld_paid: tile_ld_paid, ld_status: tile_ld_status,
        ld_ecc_ce: tile_ld_ecc_ce, ld_ecc_ue: tile_ld_ecc_ue,
        uop_paid: tile_uop_paid, array_paid: tile_array_paid
    };
    // Accept only a registered, exact epoch/descriptor debt with known
    // metadata. A matched malformed payload may drain only as protocol error.
    wire tile_owned = phase_q == WAIT_TILE && !tile_refused_q
        && (tile_epoch === epoch_q) && (tile_desc_id === desc_id_q) && known_bit(^tile_receipt);
    wire tile_offer = tile_valid === 1'b1;
    assign tile_ready = live && tile_offer && tile_owned && (tile_terminal_allow === 1'b1);
    wire tile_take = tile_offer && tile_ready;
    wire bad_tile_head = (tile_valid !== 1'b0) && (!tile_offer || !tile_owned);
    wire lower_clean = clean_ld(tile_ld_status[0], tile_ld_ecc_ce[0], tile_ld_ecc_ue[0]);
    wire upper_clean = clean_ld(tile_ld_status[1], tile_ld_ecc_ce[1], tile_ld_ecc_ue[1]);
    wire tile_good = (tile_status === OK) && (tile_ld_paid === 2'b11) && lower_clean && upper_clean
        && (tile_uop_paid === 2'b11) && (tile_array_paid === 1'b1)
        && (tile_flags === '0) && known_bit(^tile_data);
    wire lower_failed = (tile_ld_paid === 2'b01) && upper_clean
        && failed_ld(tile_ld_status[0], tile_ld_ecc_ce[0], tile_ld_ecc_ue[0]);
    wire upper_failed = (tile_ld_paid === 2'b11) && lower_clean
        && failed_ld(tile_ld_status[1], tile_ld_ecc_ce[1], tile_ld_ecc_ue[1]);
    wire tile_failed = (tile_status === LD_FAIL) && (lower_failed || upper_failed)
        && (tile_uop_paid === 2'b00) && (tile_array_paid === 1'b0)
        && (tile_data === '0) && (tile_flags === '0);
    wire bad_tile_payload = tile_offer && tile_owned && !tile_good && !tile_failed;

    wire [7:0][63:0] packed_tile;
    for (genvar r = 0; r < 4; ++r) begin : g_row
        for (genvar p = 0; p < 2; ++p) begin : g_pair
            assign packed_tile[2*r+p] = {tile_data[r][2*p+1], tile_data[r][2*p]};
        end
    end
    assign st_req = '{
        tag: store_tag_q, region_id: REGION, warp_id: WARP, row_base: ROW, col_base: COL,
        num_rows: 8'd1, num_cols: 10'd8, col_major: 1'b0, cell32_mode: 1'b0,
        data: row_q, byte_en: '1, last: 1'b1
    };
    wire st_owned = phase_q == WAIT_ST;
    wire ack_offer = st_ack_valid === 1'b1;
    wire ack_owned = st_owned && !st_paid_q && !ack_refused_q
        && (st_ack.tag === store_tag_q) && (st_ack.warp_id === WARP)
        && ((st_ack.status === TMEM_STATUS_OK) || (st_ack.status === TMEM_STATUS_NOT_ALLOCED));
    assign st_ack_ready = live && ack_offer && ack_owned && (st_terminal_allow === 1'b1);
    wire ack_take = ack_offer && st_ack_ready;
    wire bad_ack_head = (st_ack_valid !== 1'b0) && (!ack_offer || !ack_owned);
    wire ack_after = st_paid_q || ack_take;
    wire tmem_status_e st_status_after = ack_take ? st_ack.status : st_status_q;

    wire [7:0] write_take, bad_bank, orphan_origin;
    for (genvar b = 0; b < 8; ++b) begin : g_bank
        // No ACK or current request can substitute for these actual bank edges.
        wire owned_origin = !REQUIRE_RESULT_WRITE_ORIGIN
            || ((full_write_origin.valid[b] === 1'b1) && (full_write_origin.conflict[b] === 1'b0)
                && (full_write_origin.token[b] === {WARP,store_tag_q}));
        assign orphan_origin[b] = REQUIRE_RESULT_WRITE_ORIGIN
            && (full_write_commit.valid[b] !== 1'b1)
            && ((full_write_origin.valid[b] !== 1'b0) || (full_write_origin.conflict[b] !== 1'b0));
        assign write_take[b] = live && st_owned && (full_write_commit.valid[b] === 1'b1)
            && !write_mask_q[b] && (full_write_commit.addr[b] === WORD)
            && (full_write_commit.data[b] === row_q[b]) && owned_origin;
        assign bad_bank[b] = (full_write_commit.valid[b] !== 1'b0) && !write_take[b];
    end
    wire [7:0] write_after = write_mask_q | write_take;
    wire bad_write = (|bad_bank) || (full_write_commit.valid[31:8] !== 24'd0)
        || (|orphan_origin) || (REQUIRE_RESULT_WRITE_ORIGIN
             && ({full_write_origin.valid[31:8],full_write_origin.conflict[31:8]} !== 48'd0));
    wire bad_failed_st = ack_offer && ack_owned && (st_ack.status == TMEM_STATUS_NOT_ALLOCED)
        && (write_after != 8'd0);

    // The result load has a distinct tag from either compute operand load.
    assign ld_req = '{tag: (desc_id_q ^ 8'h40), row: ROW, col: COL};
    wire ld_offer = ld_rsp_valid === 1'b1;
    wire ld_owned = phase_q == WAIT_LD && !ld_refused_q
        && (ld_rsp.tag === ld_req.tag) && (ld_rsp.warp_id === WARP) && (ld_rsp.last === 1'b1)
        && known_bit(^{ld_rsp.status, ld_rsp.lane_mask, ld_rsp.ecc_ce, ld_rsp.ecc_ue});
    assign ld_rsp_ready = live && ld_offer && ld_owned && (ld_terminal_allow === 1'b1);
    wire ld_pay = ld_offer && ld_rsp_ready;
    wire bad_ld_head = (ld_rsp_valid !== 1'b0) && (!ld_offer || !ld_owned);
    wire full_result_ld = (ld_rsp.lane_mask === 8'hff) && known_bit(^ld_rsp.data);
    wire result_ld_good = full_result_ld && clean_ld(ld_rsp.status, ld_rsp.ecc_ce, ld_rsp.ecc_ue);
    wire result_ld_failed = failed_ld(ld_rsp.status, ld_rsp.ecc_ce, ld_rsp.ecc_ue)
        && ((ld_rsp.status === TMEM_STATUS_NOT_ALLOCED)
            ? ((ld_rsp.lane_mask === 8'd0) && (ld_rsp.data === '0)) : full_result_ld);
    wire result_ld_equal = ld_rsp.data === row_q;
    wire bad_ld_payload = ld_offer && ld_owned && !result_ld_good && !result_ld_failed;

    wire bad_route = bad_tile_head || bad_tile_payload || bad_ack_head || bad_write
        || bad_failed_st || bad_ld_head || bad_ld_payload;
    // The second writer cannot recycle either input row's tag or an
    // earlier real ST. Its later separate result LD must not alias an
    // existing stock LD tag class. Untagged legacy configurations retain
    // their original fixed derivative and do not consult these inputs.
    wire fresh_result_tags = !REQUIRE_RESULT_WRITE_ORIGIN
        || (known_bit(^{begin_result_store_tag,begin_used_store_classes,begin_used_load_classes})
            && begin_result_store_tag[6:0] != begin_import_tag[6:0]
            && (begin_used_store_classes[begin_result_store_tag[6:0]] === 1'b0)
            && (begin_used_load_classes[begin_desc_id[6:0] ^ 7'h40] === 1'b0));
    // This is local capacity in the actual joint compute handshake. Neither
    // begin_fire nor the consumer's VALID-derived diagnostic feeds it.
    assign begin_ready = live && phase_q == IDLE && publication_ok && !fault_q && !route_fault
        && !bad_route && known_bit(^{begin_epoch, begin_desc_id, begin_import_tag})
        && (begin_epoch === published_epoch) && fresh_result_tags;
    wire begin_take = (begin_fire === 1'b1) && begin_ready;
    wire bad_begin = (begin_fire !== 1'b0) && !begin_take;
    wire read_cmd_known = known_bit(^{read_cmd_epoch, read_cmd_desc_id});
    wire bad_read_cmd = phase_q == READ_ARMED && (read_cmd_valid !== 1'b0)
        && ((read_cmd_valid !== 1'b1) || !read_cmd_known);
    wire fault_now = live && (route_fault || source_fault || bad_scope || bad_route || bad_begin || bad_read_cmd);
    wire bad_terminal = live && (terminal_take !== 1'b0) && !terminal_owned;
    wire fault_active = fault_q || fault_now;
    wire caller_used_external_readback = ALLOW_EXTERNAL_READBACK_TERMINAL
        && phase_q == READ_ARMED && read_cmd_valid === 1'b0;
    assign terminal_ready = live && (phase_q == DONE || caller_used_external_readback) && write_retired_q &&
                            !fault_q && !fault_now && (terminal_epoch === epoch_q);
    assign protocol_fault = live && fault_active;

    assign st_req_valid = live && phase_q == OFFER_ST && (st_held_q || !fault_active);
    wire st_take = st_req_valid && (st_req_ready === 1'b1);
    assign write_retired = live && write_retired_q;
    assign result_access = write_retired && !fault_active && phase_q != PARK
        && !(phase_q == HOLD_READ && read_status_q != OK);
    assign read_cmd_ready = live && phase_q == READ_ARMED && result_access && read_cmd_known
        && (read_cmd_epoch === epoch_q) && (read_cmd_desc_id === desc_id_q);
    wire read_cmd_take = (read_cmd_valid === 1'b1) && read_cmd_ready;
    assign ld_valid = live && phase_q == OFFER_LD && (ld_held_q || !fault_active);
    wire ld_take = ld_valid && (ld_ready === 1'b1);

    assign write_rsp_valid = live && phase_q == HOLD_WRITE;
    assign write_rsp_epoch = write_rsp_valid ? epoch_q : '0;
    assign write_rsp_desc_id = write_rsp_valid ? desc_id_q : '0;
    assign write_rsp_status = write_rsp_valid ? write_status_q : OK;
    assign write_rsp_tile_paid = write_rsp_valid && tile_paid_q;
    wire tile_receipt_t reported_tile = write_rsp_tile_paid ? tile_receipt_q : '0;
    assign write_rsp_tile_status = reported_tile.status;
    assign write_rsp_tile_flags = reported_tile.flags;
    assign write_rsp_tile_ld_paid = reported_tile.ld_paid;
    assign write_rsp_tile_ld_status = reported_tile.ld_status;
    assign write_rsp_tile_ld_ecc_ce = reported_tile.ld_ecc_ce;
    assign write_rsp_tile_ld_ecc_ue = reported_tile.ld_ecc_ue;
    assign write_rsp_tile_uop_paid = reported_tile.uop_paid;
    assign write_rsp_tile_array_paid = reported_tile.array_paid;
    assign write_rsp_st_paid = write_rsp_valid && st_paid_q;
    assign write_rsp_st_status = write_rsp_st_paid ? st_status_q : TMEM_STATUS_OK;
    assign write_rsp_write_mask = write_rsp_valid ? write_mask_q : '0;
    wire write_pay = write_rsp_valid && (write_rsp_ready === 1'b1);

    assign read_rsp_valid = live && phase_q == HOLD_READ;
    assign read_rsp_epoch = read_rsp_valid ? epoch_q : '0;
    assign read_rsp_desc_id = read_rsp_valid ? desc_id_q : '0;
    assign read_rsp_status = read_rsp_valid ? read_status_q : OK;
    assign read_rsp_data = read_rsp_valid && read_status_q == OK ? row_q : '0;
    assign read_rsp_ld_paid = read_rsp_valid && ld_paid_q;
    assign read_rsp_ld_status = read_rsp_ld_paid ? ld_status_q : TMEM_STATUS_OK;
    assign read_rsp_ld_lane_mask = read_rsp_ld_paid ? ld_mask_q : '0;
    assign read_rsp_ld_ecc_ce = read_rsp_ld_paid && ld_ce_q;
    assign read_rsp_ld_ecc_ue = read_rsp_ld_paid && ld_ue_q;
    wire read_pay = read_rsp_valid && (read_rsp_ready === 1'b1);
    assign busy = live && active_scope;
    assign parked = live && (fault_active || phase_q == PARK
        || (write_rsp_valid && write_status_q != OK) || (read_rsp_valid && read_status_q != OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            epoch_q <= '0;
            desc_id_q <= '0;
            store_tag_q <= '0;
            row_q <= '0;
            tile_receipt_q <= '0;
            tile_paid_q <= 1'b0;
            st_paid_q <= 1'b0;
            ld_paid_q <= 1'b0;
            write_retired_q <= 1'b0;
            write_status_q <= OK;
            read_status_q <= OK;
            st_status_q <= TMEM_STATUS_OK;
            ld_status_q <= TMEM_STATUS_OK;
            write_mask_q <= '0;
            ld_mask_q <= '0;
            ld_ce_q <= 1'b0;
            ld_ue_q <= 1'b0;
            fault_q <= 1'b0;
            tile_refused_q <= 1'b0;
            ack_refused_q <= 1'b0;
            ld_refused_q <= 1'b0;
            st_held_q <= 1'b0;
            ld_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now || bad_terminal) fault_q <= 1'b1;
            if (bad_tile_head) tile_refused_q <= 1'b1;
            if (bad_ack_head) ack_refused_q <= 1'b1;
            if (bad_ld_head) ld_refused_q <= 1'b1;
            st_held_q <= st_req_valid && !st_take;
            ld_held_q <= ld_valid && !ld_take;
            case (phase_q)
                IDLE: if (begin_take) begin
                    epoch_q <= begin_epoch;
                    desc_id_q <= begin_desc_id;
                    // P159's two original stores use import tag and import tag XOR 80.
                    store_tag_q <= REQUIRE_RESULT_WRITE_ORIGIN ? begin_result_store_tag : (begin_import_tag ^ 8'h40);
                    phase_q <= WAIT_TILE;
                end else if (fault_active) begin
                    phase_q <= PARK;
                end
                WAIT_TILE: if (tile_take) begin
                    tile_paid_q <= 1'b1;
                    tile_receipt_q <= tile_receipt;
                    if (fault_active || !tile_good) begin
                        write_status_q <= fault_active ? PROTOCOL_FAIL : LD_FAIL;
                        phase_q <= HOLD_WRITE;
                    end else begin
                        row_q <= packed_tile;
                        phase_q <= OFFER_ST;
                    end
                end
                OFFER_ST: if (st_take) begin
                    phase_q <= WAIT_ST;
                end else if (fault_active && !st_held_q) begin
                    write_status_q <= PROTOCOL_FAIL;
                    phase_q <= HOLD_WRITE;
                end
                WAIT_ST: begin
                    write_mask_q <= write_after;
                    if (ack_take) begin
                        st_paid_q <= 1'b1;
                        st_status_q <= st_ack.status;
                    end
                    if (ack_after && st_status_after == TMEM_STATUS_NOT_ALLOCED) begin
                        write_status_q <= fault_active ? PROTOCOL_FAIL : STORE_FAIL;
                        phase_q <= HOLD_WRITE;
                    end else if (ack_after && (&write_after)) begin
                        write_status_q <= fault_active ? PROTOCOL_FAIL : OK;
                        phase_q <= HOLD_WRITE;
                    end
                end
                HOLD_WRITE: if (write_pay) begin
                    if (write_status_q == OK && !fault_active) begin
                        write_retired_q <= 1'b1;
                        phase_q <= READ_ARMED;
                    end else begin
                        phase_q <= PARK;
                    end
                end
                READ_ARMED: if (terminal_owned) begin
                    write_retired_q <= 1'b0;
                    row_q <= '0;
                    phase_q <= DONE;
                end else if (read_cmd_take) begin
                    phase_q <= OFFER_LD;
                end else if (fault_active) begin
                    phase_q <= PARK;
                end
                OFFER_LD: if (ld_take) begin
                    phase_q <= WAIT_LD;
                end else if (fault_active && !ld_held_q) begin
                    read_status_q <= PROTOCOL_FAIL;
                    phase_q <= HOLD_READ;
                end
                WAIT_LD: if (ld_pay) begin
                    ld_paid_q <= 1'b1;
                    ld_status_q <= ld_rsp.status;
                    ld_mask_q <= ld_rsp.lane_mask;
                    ld_ce_q <= ld_rsp.ecc_ce;
                    ld_ue_q <= ld_rsp.ecc_ue;
                    if (fault_active) begin
                        read_status_q <= PROTOCOL_FAIL;
                    end else if (!result_ld_good) begin
                        read_status_q <= LD_FAIL;
                    end else if (!result_ld_equal) begin
                        read_status_q <= READ_MISMATCH;
                    end else begin
                        read_status_q <= OK;
                        // This was the immutable comparison value. Now hold
                        // the actual stock returned words for the public read.
                        row_q <= ld_rsp.data;
                    end
                    phase_q <= HOLD_READ;
                end
                HOLD_READ: if (read_pay)
                    phase_q <= parked ? PARK : DONE;
                DONE: if (terminal_owned) begin
                    write_retired_q <= 1'b0;
                end
                PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    phase_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        terminal_owned |=> phase_q == DONE && !write_retired && !result_access);
    assert property (@(posedge clk) disable iff (reset)
        begin_take |=> phase_q == WAIT_TILE && {epoch_q, desc_id_q} == $past({begin_epoch, begin_desc_id}));
    assert property (@(posedge clk) disable iff (reset)
        tile_take && tile_good && !fault_active |=> phase_q == OFFER_ST && row_q == $past(packed_tile));
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid && !st_take |=> st_req_valid && $stable(st_req));
    assert property (@(posedge clk) disable iff (reset)
        (ack_take || (|write_take)) |-> st_owned);
    assert property (@(posedge clk) disable iff (reset)
        st_owned && ack_after && st_status_after == TMEM_STATUS_OK && write_after != 8'hff
        |=> phase_q == WAIT_ST);
    assert property (@(posedge clk) disable iff (reset)
        write_rsp_valid && write_rsp_status == OK |-> write_rsp_tile_paid && write_rsp_tile_status == OK
        && write_rsp_tile_ld_paid == 2'b11 && write_rsp_tile_uop_paid == 2'b11
        && write_rsp_tile_array_paid && write_rsp_st_paid && write_rsp_st_status == TMEM_STATUS_OK
        && write_rsp_write_mask == 8'hff);
    assert property (@(posedge clk) disable iff (reset)
        write_rsp_valid && !write_pay |=> write_rsp_valid && $stable({write_rsp_epoch, write_rsp_desc_id,
            write_rsp_status, write_rsp_tile_paid, reported_tile, write_rsp_st_paid,
            write_rsp_st_status, write_rsp_write_mask}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(write_retired_q) |-> $past(write_pay && write_status_q == OK && !fault_active));
    assert property (@(posedge clk) disable iff (reset)
        ld_valid |-> write_retired_q && !write_rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        ld_valid && !ld_take |=> ld_valid && $stable(ld_req));
    assert property (@(posedge clk) disable iff (reset)
        ld_pay && result_ld_good && result_ld_equal && !fault_active
        |=> read_rsp_valid && read_rsp_ld_paid && read_rsp_status == OK && read_rsp_data == $past(ld_rsp.data));
    assert property (@(posedge clk) disable iff (reset)
        read_rsp_valid && !read_pay |=> read_rsp_valid && $stable({read_rsp_epoch, read_rsp_desc_id,
            read_rsp_status, read_rsp_data, read_rsp_ld_paid, read_rsp_ld_status, read_rsp_ld_lane_mask,
            read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue}));
`endif
endmodule
