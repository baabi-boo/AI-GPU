// SPDX-License-Identifier: Apache-2.0

// Optional CP-local register address geometry. The caller supplies the full
// 16-bit local byte address, without the legacy 4 KiB window's truncation.
// This decodes address fields only; it does not select, provision, or operate
// a queue or replace the stock register bank.
module VX_cp_b2_queue_aperture (
    input  wire [15:0] addr,
    output wire        in_aperture,
    output wire        global_hit,
    output wire        queue_hit,
    output wire [5:0]  queue_id,
    output wire [5:0]  byte_offset
);
    localparam logic [15:0] GLOBAL_END = 16'h0040;
    localparam logic [15:0] QUEUE_BASE = 16'h0100;
    localparam logic [15:0] QUEUE_END = QUEUE_BASE + 16'(64 * 64);
    localparam logic [15:0] APERTURE_END = 16'h2000;

    wire aligned_word = addr[1:0] == 2'b00;
    assign in_aperture = addr < APERTURE_END;
    assign global_hit = in_aperture && aligned_word && addr < GLOBAL_END;
    assign queue_hit = in_aperture && aligned_word && addr >= QUEUE_BASE && addr < QUEUE_END;
    assign queue_id = queue_hit ? 6'((addr - QUEUE_BASE) >> 6) : '0;
    // Both register block bases are 64-byte aligned.
    assign byte_offset = (global_hit || queue_hit) ? addr[5:0] : '0;
endmodule
