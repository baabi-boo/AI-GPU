// SPDX-License-Identifier: Apache-2.0
// Host control messages for the optional fixed P165 profile, not a CP opcode.
package VX_dxa_v2_b2_guarded_transport_pkg;
    typedef enum logic [2:0] {
        INITIALIZE = 3'd0, BOOT = 3'd1, SEED = 3'd2, INGEST = 3'd3,
        POST_LO = 3'd4, POST_HI = 3'd5
    } command_kind_t;

    typedef struct packed {
        command_kind_t kind;
        logic [15:0] token;
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [7:0] tag;
        logic [2:0] index;
        logic [511:0] seed_data;
    } command_t;

    typedef enum logic [1:0] {
        LOWER_TAKEN = 2'd0, NOT_ISSUED = 2'd1, BAD_COMMAND = 2'd2
    } disposition_kind_t;

    // Local capture, a paid disposition, and a paid original terminal are
    // different events. A local rejection is never an original result.
    typedef struct packed {
        disposition_kind_t status;
        command_kind_t kind;
        logic [15:0] token;
    } disposition_t;

    typedef struct packed {
        logic [15:0] token;
        logic [3:0] completed_mask;
        logic [1:0] bresp;
        logic interrupted;
    } initialization_receipt_t;

    typedef struct packed {
        logic [15:0] token;
        logic [31:0] epoch;
        logic [3:0] status;
        logic [3:0] paid_mask;
        logic writer_configured;
        logic reader_configured;
    } boot_receipt_t;

    typedef struct packed {
        logic [15:0] token;
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [7:0] tag;
        logic [3:0] status;
        logic [1:0] beats;
        logic stage_paid;
    } ingest_receipt_t;

    typedef struct packed {
        logic [15:0] token;
        logic high_word;
        logic [1:0] bresp;
    } post_receipt_t;

    typedef struct packed {
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [7:0] tag;
        logic success;
        logic [1:0] first_bresp;
        logic [1:0] second_bresp;
    } completion_header_t;
endpackage
