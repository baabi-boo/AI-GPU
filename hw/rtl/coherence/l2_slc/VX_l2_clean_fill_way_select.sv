// SPDX-License-Identifier: Apache-2.0

// Optional victim selection for an integrity-qualified INSTALL_CLEAN miss.
// The caller still owns acceptance, the matching-line case and writeback.
module VX_l2_clean_fill_way_select (
    input  wire [1:0] preferred_way,
    input  wire [3:0] ways_live,
    input  wire [1:0] preferred_dirty,
    output logic [1:0] selected_way
);
    always_comb begin : choose_way
        logic scan;
        selected_way = preferred_way;
        scan = (ways_live[preferred_way] === 1'b1) && (preferred_dirty === 2'b00);

        for (int way = 0; way < 4; ++way) begin
            if (scan) begin
                case (ways_live[way])
                    1'b0: begin
                        selected_way = 2'(way);
                        scan = 1'b0;
                    end
                    1'b1: ;
                    // An unknown earlier way could be the first vacancy.
                    default: scan = 1'b0;
                endcase
            end
        end
    end
endmodule
