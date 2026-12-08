// SPDX-License-Identifier: Apache-2.0
// Private source-level checker; not a production role or mounted result.
module tb_p137_policy;
    import VX_p2_clean_same_home_buffer_policy_pkg::*;
    logic a, b, c, d, e, expected_launch, observed_launch;
    p2_shbuf_admit_e expected_admit, observed_admit;
    int wait_count, immediate_count, queue_count, promote_count;

    function automatic logic digit4(input int n);
        case (n % 4)
            0: return 1'b0;
            1: return 1'b1;
            2: return 1'bx;
            3: return 1'bz;
            default: return 1'bx;
        endcase
    endfunction

    initial begin
        wait_count = 0;
        immediate_count = 0;
        queue_count = 0;
        promote_count = 0;
        for (int v = 0; v < 256; v++) begin
            a = digit4(v);
            b = digit4(v / 4);
            c = digit4(v / 16);
            d = digit4(v / 64);
            expected_admit = P2_SHBUF_WAIT;
            if (a === 1'b1 && b === 1'b0 && d === 1'b0) begin
                if (c === 1'b0)
                    expected_admit = P2_SHBUF_IMMEDIATE;
                else if (c === 1'b1)
                    expected_admit = P2_SHBUF_QUEUE;
            end
            observed_admit = p2_shbuf_admit(a, b, c, d);
            if (observed_admit !== expected_admit)
                $fatal(1, "admit mismatch vector=%0d inputs=%b%b%b%b expected=%b got=%b",
                       v, a, b, c, d, expected_admit, observed_admit);
            case (observed_admit)
                P2_SHBUF_WAIT: wait_count++;
                P2_SHBUF_IMMEDIATE: immediate_count++;
                P2_SHBUF_QUEUE: queue_count++;
                default: $fatal(1, "arbitration returned a reserved encoding");
            endcase
        end
        for (int v = 0; v < 1024; v++) begin
            a = digit4(v);
            b = digit4(v / 4);
            c = digit4(v / 16);
            d = digit4(v / 64);
            e = digit4(v / 256);
            expected_launch = a === 1'b1 && b === 1'b1 && c === 1'b0
                           && d === 1'b0 && e === 1'b0;
            observed_launch = p2_shbuf_promote(a, b, c, d, e);
            if (observed_launch !== expected_launch)
                $fatal(1, "promote mismatch vector=%0d inputs=%b%b%b%b%b expected=%b got=%b",
                       v, a, b, c, d, e, expected_launch, observed_launch);
            if (observed_launch)
                promote_count++;
        end
        if (wait_count != 254 || immediate_count != 1 || queue_count != 1 || promote_count != 1)
            $fatal(1, "bad classification totals");
        $display("PASS p137_shbuf_policy_4state admit=256 wait=%0d immediate=%0d queue=%0d promote=1024 launches=%0d",
                 wait_count, immediate_count, queue_count, promote_count);
        $finish;
    end
endmodule
