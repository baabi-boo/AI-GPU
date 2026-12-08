// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in pre-cache D-side router for one privately owned RV64 island.
// All stock cache-facing ports retain their original payload, physical port
// and tag. Only the exact typed P53 aperture goes to the private mailbox;
// its private tag gains a physical-port suffix. Source and sink must use a
// coordinated reset, preserve held ready/valid payloads, and not replay a
// recycled tag. This is not an I-cache/MMU, a device security boundary, or
// an ownership/posted-store completion certificate.
module VX_dxa_v2_rv64_mailbox_aperture import VX_gpu_pkg::*; #(
    parameter integer NUM_PORTS = DCACHE_NUM_REQS,
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    parameter integer ORDINARY_READ_SLOTS = LSU_QUEUE_OUT_SIZE * DCACHE_MEM_BATCHES + 1,
    parameter logic [BYTE_ADDR_WIDTH-1:0] MMIO_BASE = '0
) (
    input  wire clk,
    input  wire reset,

    VX_mem_bus_if.slave  core_bus_if [NUM_PORTS],
    VX_mem_bus_if.master ordinary_bus_if [NUM_PORTS],
    VX_mem_bus_if.master mailbox_bus_if,

    // Must refer to the current owner and cover all downstream ordinary
    // traffic, including accepted posted stores. No DCR-flush start should
    // depend on its own eventual completion through this certificate.
    input  wire ordinary_owner_drained,
    output wire router_idle,
    output wire owner_transport_drained,
    output logic protocol_fault
);
    localparam integer ADDR_SHIFT = $clog2(BUS_DATA_BYTES);
    localparam integer WORD_ADDR_WIDTH = BYTE_ADDR_WIDTH - ADDR_SHIFT;
    localparam integer PORT_TAG_BITS = $clog2(NUM_PORTS);
    localparam integer PORT_W = `UP(PORT_TAG_BITS);
    localparam integer MAILBOX_TAG_BITS = BUS_TAG_BITS + PORT_TAG_BITS;
    localparam integer SLOT_W = `LOG2UP(ORDINARY_READ_SLOTS);
    localparam logic [BYTE_ADDR_WIDTH:0] PAGE_BASE = {1'b0, MMIO_BASE};
    localparam logic [BYTE_ADDR_WIDTH:0] PAGE_END = PAGE_BASE + (BYTE_ADDR_WIDTH+1)'(256);
    localparam logic [BYTE_ADDR_WIDTH:0] IO_BEGIN = (BYTE_ADDR_WIDTH+1)'(`VX_MEM_IO_BASE_ADDR);
    localparam logic [BYTE_ADDR_WIDTH:0] IO_END = (BYTE_ADDR_WIDTH+1)'(`VX_MEM_IO_END_ADDR);
    localparam logic [BYTE_ADDR_WIDTH:0] COUT_BEGIN = (BYTE_ADDR_WIDTH+1)'(`VX_MEM_IO_COUT_ADDR);
    localparam logic [BYTE_ADDR_WIDTH:0] COUT_END = COUT_BEGIN + (BYTE_ADDR_WIDTH+1)'(`VX_MEM_IO_COUT_SIZE);
    localparam logic [BYTE_ADDR_WIDTH:0] EXIT_BEGIN = (BYTE_ADDR_WIDTH+1)'(`VX_MEM_IO_EXIT_CODE);
    localparam logic [BYTE_ADDR_WIDTH:0] EXIT_END = EXIT_BEGIN + (BYTE_ADDR_WIDTH+1)'(8);
    localparam bit WIDTHS_OK = NUM_PORTS > 0 && ORDINARY_READ_SLOTS > 0
                            && BYTE_ADDR_WIDTH >= 16 && BYTE_ADDR_WIDTH <= 64
                            && BUS_TAG_BITS > UUID_WIDTH
                            && (BUS_DATA_BYTES == 8 || BUS_DATA_BYTES == 16 || BUS_DATA_BYTES == 32);
    localparam bit PAGE_OK = WIDTHS_OK && `VX_CFG_XLEN == 64 && MMIO_BASE != 0
                           && MMIO_BASE[7:0] == 0 && PAGE_BASE >= IO_BEGIN && PAGE_END <= IO_END
                           && (PAGE_END <= COUT_BEGIN || PAGE_BASE >= COUT_END)
                           && (PAGE_END <= EXIT_BEGIN || PAGE_BASE >= EXIT_END);
    `STATIC_ASSERT(WIDTHS_OK, ("invalid stock D-side aperture shape"))
    `STATIC_ASSERT(MMIO_BASE == 0 || PAGE_OK, ("invalid private RV64 IO page"))
    `STATIC_ASSERT($bits(mailbox_bus_if.req_data.addr) == WORD_ADDR_WIDTH
                   && $bits(mailbox_bus_if.req_data.data) == BUS_DATA_BYTES * 8
                   && $bits(mailbox_bus_if.req_data.byteen) == BUS_DATA_BYTES
                   && $bits(mailbox_bus_if.req_data.attr) == MEM_ATTR_WIDTH
                   && $bits(mailbox_bus_if.req_data.tag) == MAILBOX_TAG_BITS
                   && $bits(mailbox_bus_if.rsp_data.tag) == MAILBOX_TAG_BITS,
                   ("private mailbox interface shape mismatch"))

    typedef struct packed {
        logic rw;
        logic [WORD_ADDR_WIDTH-1:0] addr;
        logic [BUS_DATA_BYTES*8-1:0] data;
        logic [BUS_DATA_BYTES-1:0] byteen;
        mem_bus_attr_t attr;
        logic [BUS_TAG_BITS-1:0] tag;
    } request_t;
    request_t [NUM_PORTS-1:0] core_request;
    wire [NUM_PORTS-1:0] core_valid, private_access, private_offer;
    wire [NUM_PORTS-1:0] fence_offer, fence_owed, ordinary_owed, ordinary_return_offer;
    wire [NUM_PORTS-1:0] rsp_held, ordinary_fault, mailbox_return_ready;

    // One shared mailbox request grant and one in-flight mailbox read. A
    // blocked grant holds its physical port; after the request handshake a
    // read owns that port and its full widened tag through the CPU return.
    logic mailbox_req_held_q, mailbox_read_owed_q;
    logic [PORT_W-1:0] mailbox_req_port_q, mailbox_read_port_q, mailbox_first_q;
    logic [MAILBOX_TAG_BITS-1:0] mailbox_read_tag_q;
    logic mailbox_choice_valid;
    logic [PORT_W-1:0] mailbox_choice;
    request_t mailbox_request;
    wire mailbox_busy = mailbox_req_held_q || mailbox_read_owed_q;
    wire fence_busy = (|fence_offer) || (|fence_owed);

    function automatic integer unsigned mailbox_order(input integer unsigned offset);
        integer unsigned index_in_order;
        index_in_order = int'(mailbox_first_q) + offset;
        return (index_in_order >= NUM_PORTS) ? index_in_order - NUM_PORTS : index_in_order;
    endfunction

    // A fresh fence offer wins a simultaneous *new* mailbox offer. Once a
    // mailbox request was offered but held, the fence waits until that grant
    // and any real read return finish. No ready-to-valid arbitration loop.
    always_comb begin
        mailbox_choice_valid = 1'b0;
        mailbox_choice = '0;
        if (mailbox_req_held_q) begin
            mailbox_choice_valid = private_offer[mailbox_req_port_q];
            mailbox_choice = mailbox_req_port_q;
        end else if (!mailbox_read_owed_q && !fence_busy) begin
            for (integer unsigned n = 0; n < NUM_PORTS; ++n) begin
                if (!mailbox_choice_valid && private_offer[mailbox_order(n)]) begin
                    mailbox_choice_valid = 1'b1;
                    mailbox_choice = PORT_W'(mailbox_order(n));
                end
            end
        end
    end

    assign mailbox_request = core_request[mailbox_choice];
    wire [MAILBOX_TAG_BITS-1:0] mailbox_request_tag =
        (MAILBOX_TAG_BITS'(mailbox_request.tag) << PORT_TAG_BITS) | MAILBOX_TAG_BITS'(mailbox_choice);
    assign mailbox_bus_if.req_valid = !reset && mailbox_choice_valid;
    assign mailbox_bus_if.req_data.rw = mailbox_request.rw;
    assign mailbox_bus_if.req_data.addr = mailbox_request.addr;
    assign mailbox_bus_if.req_data.data = mailbox_request.data;
    assign mailbox_bus_if.req_data.byteen = mailbox_request.byteen;
    assign mailbox_bus_if.req_data.attr = mailbox_request.attr;
    assign mailbox_bus_if.req_data.tag = mailbox_request_tag;
    wire mailbox_take = mailbox_bus_if.req_valid && mailbox_bus_if.req_ready;
    wire mailbox_match = mailbox_read_owed_q && mailbox_bus_if.rsp_data.tag == mailbox_read_tag_q;
    wire mailbox_early_offer = mailbox_take && !mailbox_request.rw
                            && mailbox_bus_if.rsp_data.tag == mailbox_request_tag;
    wire mailbox_fault = mailbox_bus_if.rsp_valid && !mailbox_match && !mailbox_early_offer;
    assign mailbox_bus_if.rsp_ready = |mailbox_return_ready;
    wire mailbox_return = mailbox_bus_if.rsp_valid && mailbox_bus_if.rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            mailbox_req_held_q <= 1'b0;
            mailbox_req_port_q <= '0;
            mailbox_read_owed_q <= 1'b0;
            mailbox_read_port_q <= '0;
            mailbox_read_tag_q <= '0;
            mailbox_first_q <= '0;
        end else begin
            mailbox_req_held_q <= mailbox_bus_if.req_valid && !mailbox_bus_if.req_ready;
            if (mailbox_bus_if.req_valid && !mailbox_bus_if.req_ready)
                mailbox_req_port_q <= mailbox_choice;
            if (mailbox_take) begin
                mailbox_first_q <= (mailbox_choice == PORT_W'(NUM_PORTS-1))
                                 ? '0 : mailbox_choice + PORT_W'(1);
                if (!mailbox_request.rw) begin
                    mailbox_read_owed_q <= 1'b1;
                    mailbox_read_port_q <= mailbox_choice;
                    mailbox_read_tag_q <= mailbox_request_tag;
                end
            end
            if (mailbox_return)
                mailbox_read_owed_q <= 1'b0;
        end
    end

    for (genvar p = 0; p < NUM_PORTS; ++p) begin : g_port
        `STATIC_ASSERT($bits(core_bus_if[p].req_data.addr) == WORD_ADDR_WIDTH
                       && $bits(core_bus_if[p].req_data.data) == BUS_DATA_BYTES * 8
                       && $bits(core_bus_if[p].req_data.byteen) == BUS_DATA_BYTES
                       && $bits(core_bus_if[p].req_data.attr) == MEM_ATTR_WIDTH
                       && $bits(core_bus_if[p].req_data.tag) == BUS_TAG_BITS
                       && $bits(core_bus_if[p].rsp_data.tag) == BUS_TAG_BITS,
                       ("native core D-side interface shape mismatch"))
        `STATIC_ASSERT($bits(ordinary_bus_if[p].req_data.addr) == WORD_ADDR_WIDTH
                       && $bits(ordinary_bus_if[p].req_data.data) == BUS_DATA_BYTES * 8
                       && $bits(ordinary_bus_if[p].req_data.byteen) == BUS_DATA_BYTES
                       && $bits(ordinary_bus_if[p].req_data.attr) == MEM_ATTR_WIDTH
                       && $bits(ordinary_bus_if[p].req_data.tag) == BUS_TAG_BITS
                       && $bits(ordinary_bus_if[p].rsp_data.tag) == BUS_TAG_BITS,
                       ("ordinary cache-facing interface shape mismatch"))

        assign core_request[p] = request_t'(core_bus_if[p].req_data);
        assign core_valid[p] = core_bus_if[p].req_valid;
        wire [BYTE_ADDR_WIDTH-1:0] byte_addr = BYTE_ADDR_WIDTH'(core_request[p].addr) << ADDR_SHIFT;
        mem_bus_attr_t attr;
        assign attr = core_request[p].attr;
        `UNUSED_VAR ({attr.amo.hart_id, attr.amo.amo_unsigned, attr.amo.amo_op})
    `ifdef VX_CFG_EXT_ZACAS_ENABLE
        `UNUSED_VAR (attr.amo.amo_cmp)
    `endif
        `UNUSED_VAR (byte_addr[7:0])
        assign private_access[p] = PAGE_OK && byte_addr[BYTE_ADDR_WIDTH-1:8] == MMIO_BASE[BYTE_ADDR_WIDTH-1:8]
                                && attr.is_addr_io && !attr.is_addr_local && !attr.is_addr_om
                                && !attr.is_flush && !attr.is_noalloc && !attr.amo.amo_valid;
        assign private_offer[p] = core_valid[p] && private_access[p];
        wire fence_token = !core_request[p].rw && attr.is_flush;
        assign fence_offer[p] = core_valid[p] && fence_token;

        // Ordinary reads, architectural fences, DCR flush tokens and AMOs
        // (all native rw=0) owe an exact tagged response. Posted writes do
        // not. The same native tag on a different physical port is legal.
        logic [ORDINARY_READ_SLOTS-1:0] valid_q, fence_q;
        logic [ORDINARY_READ_SLOTS-1:0][BUS_TAG_BITS-1:0] tag_q;
        wire [ORDINARY_READ_SLOTS-1:0] req_matches, rsp_matches;
        logic have_slot;
        logic [SLOT_W-1:0] alloc_slot;
        always_comb begin
            have_slot = 1'b0;
            alloc_slot = '0;
            for (integer s = 0; s < ORDINARY_READ_SLOTS; ++s) begin
                if (!have_slot && !valid_q[s]) begin
                    have_slot = 1'b1;
                    alloc_slot = SLOT_W'(s);
                end
            end
        end
        for (genvar s = 0; s < ORDINARY_READ_SLOTS; ++s) begin : g_tag
            assign req_matches[s] = valid_q[s] && tag_q[s] == core_request[p].tag;
            assign rsp_matches[s] = valid_q[s] && tag_q[s] == ordinary_bus_if[p].rsp_data.tag;
        end
        assign ordinary_owed[p] = |valid_q;
        assign fence_owed[p] = |(valid_q & fence_q);
        assign ordinary_return_offer[p] = ordinary_bus_if[p].rsp_valid;
        wire ordinary_permit = !private_access[p] && (!fence_token || !mailbox_busy)
                            && (core_request[p].rw || (have_slot && !(|req_matches)));
        assign ordinary_bus_if[p].req_valid = !reset && core_valid[p] && ordinary_permit;
        assign ordinary_bus_if[p].req_data = core_bus_if[p].req_data;
        assign core_bus_if[p].req_ready = !reset && (private_access[p]
            ? (mailbox_bus_if.req_valid && mailbox_choice == PORT_W'(p) && mailbox_bus_if.req_ready)
            : (ordinary_permit && ordinary_bus_if[p].req_ready));
        wire take_read = ordinary_bus_if[p].req_valid && ordinary_bus_if[p].req_ready && !core_request[p].rw;
        wire early_offer = take_read && ordinary_bus_if[p].rsp_data.tag == core_request[p].tag;
        wire ordinary_candidate = ordinary_bus_if[p].rsp_valid && (|rsp_matches);
        wire mailbox_candidate = mailbox_bus_if.rsp_valid && mailbox_match && mailbox_read_port_q == PORT_W'(p);
        // Either returning producer may be delayed behind the other. The
        // first offered payload cannot be replaced while the core holds it.
        logic hold_q, held_mailbox_q, prefer_mailbox_q;
        wire select_mailbox = hold_q ? held_mailbox_q
                                     : (mailbox_candidate && (!ordinary_candidate || prefer_mailbox_q));
        assign core_bus_if[p].rsp_valid = !reset && (select_mailbox ? mailbox_candidate : ordinary_candidate);
        assign core_bus_if[p].rsp_data.data = select_mailbox ? mailbox_bus_if.rsp_data.data
                                                            : ordinary_bus_if[p].rsp_data.data;
        assign core_bus_if[p].rsp_data.tag = select_mailbox
            ? BUS_TAG_BITS'(mailbox_bus_if.rsp_data.tag >> PORT_TAG_BITS) : ordinary_bus_if[p].rsp_data.tag;
        assign ordinary_bus_if[p].rsp_ready = !reset && !select_mailbox && ordinary_candidate && core_bus_if[p].rsp_ready;
        assign mailbox_return_ready[p] = !reset && select_mailbox && mailbox_candidate && core_bus_if[p].rsp_ready;
        wire take_ordinary_return = ordinary_bus_if[p].rsp_valid && ordinary_bus_if[p].rsp_ready;
        assign rsp_held[p] = hold_q;
        // A compliant zero-latency offer may stay held while its request
        // debt is registered. An unmatched return is never paid or sent to
        // the core. Recovery from a broken transport needs coordinated reset.
        assign ordinary_fault[p] = ordinary_bus_if[p].rsp_valid && !(|rsp_matches) && !early_offer;

        always_ff @(posedge clk) begin
            if (reset) begin
                valid_q <= '0;
                fence_q <= '0;
                tag_q <= '0;
                hold_q <= 1'b0;
                held_mailbox_q <= 1'b0;
                prefer_mailbox_q <= 1'b1;
            end else begin
                if (take_ordinary_return) begin
                    valid_q <= valid_q & ~rsp_matches;
                    fence_q <= fence_q & ~rsp_matches;
                end
                if (take_read) begin
                    valid_q[alloc_slot] <= 1'b1;
                    fence_q[alloc_slot] <= fence_token;
                    tag_q[alloc_slot] <= core_request[p].tag;
                end
                hold_q <= core_bus_if[p].rsp_valid && !core_bus_if[p].rsp_ready;
                if (core_bus_if[p].rsp_valid) begin
                    if (!core_bus_if[p].rsp_ready)
                        held_mailbox_q <= select_mailbox;
                    else
                        prefer_mailbox_q <= !select_mailbox;
                end
            end
        end
    end

    // Includes unaccepted ingress and held returns. A last returned read
    // or last accepted store does not in itself prove ordinary retirement.
    assign router_idle = !reset && !mailbox_busy && !mailbox_bus_if.rsp_valid
                      && !(|core_valid) && !(|ordinary_owed) && !(|ordinary_return_offer) && !(|rsp_held);
    assign owner_transport_drained = router_idle && ordinary_owner_drained && !protocol_fault;
    always_ff @(posedge clk) begin
        if (reset)
            protocol_fault <= 1'b0;
        else if (mailbox_fault || (|ordinary_fault))
            protocol_fault <= 1'b1;
    end
endmodule
