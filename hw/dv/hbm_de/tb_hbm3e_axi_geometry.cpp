// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_axi.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {
constexpr unsigned okay = 0, slverr = 2, decerr = 3;
constexpr uint64_t bytes_per_page = 4096;
#if AXI_GEOMETRY_NARROW
constexpr uint64_t aperture_bytes = bytes_per_page;
#else
constexpr uint64_t aperture_bytes = uint64_t{1} << 31;
#endif

class Test {
public:
    Test() {
        dut.reset = 1;
        dut.native_req_ready = 1;
        dut.native_rsp_valid = 0;
        dut.s_awvalid = 0;
        dut.s_arvalid = 0;
        dut.s_wvalid = 0;
        dut.s_rready = 1;
        dut.s_bready = 1;
        step();
        dut.reset = 0;
    }
    void check(bool ok, const char* message) {
        ++checks;
        if (!ok) throw std::runtime_error(message);
    }
    void sample() {
        dut.clk = 0;
        dut.eval();
        if (forbid_access)
            check(!dut.native_req_valid, "rejected burst leaked a truncated native command");
    }
    void edge() {
        dut.clk = 1;
        dut.eval();
    }
    void step() {
        sample();
        edge();
    }
    void start_read(uint64_t addr, unsigned len) {
        dut.s_arvalid = 1;
        dut.s_araddr = addr;
        dut.s_arsize = 6;
        dut.s_arburst = 1;
        dut.s_arlock = 0;
        dut.s_arlen = len;
        dut.s_arid = 42;
        sample();
        check(dut.s_arready, "AR was not ready at start");
        edge();
        dut.s_arvalid = 0;
    }
    void start_write(uint64_t addr, unsigned len) {
        dut.s_awvalid = 1;
        dut.s_awaddr = addr;
        dut.s_awsize = 6;
        dut.s_awburst = 1;
        dut.s_awlock = 0;
        dut.s_awlen = len;
        dut.s_awid = 111;
        sample();
        check(dut.s_awready, "AW was not ready at start");
        edge();
        dut.s_awvalid = 0;
    }
    void reject_read(uint64_t addr, unsigned len, unsigned error) {
        forbid_access = true;
        start_read(addr, len);
        for (unsigned i = 0; i <= len; ++i) {
            // Both a stalled observation and the eventual handshake must
            // preserve status and the declared 9-bit transfer count.
            dut.s_rready = 0;
            sample();
            check(dut.s_rvalid && dut.s_rid == 42 && dut.s_rresp == error
                  && bool(dut.s_rlast) == (i == len), "rejected AR did not emit expected error/RLAST");
            edge();
            dut.s_rready = 1;
            sample();
            check(dut.s_rvalid && dut.s_rresp == error && bool(dut.s_rlast) == (i == len),
                  "rejected R changed under stall");
            edge();
        }
        sample();
        check(!dut.s_rvalid && dut.s_arready, "rejected AR did not drain");
        edge();
    }
    void reject_write(uint64_t addr, unsigned len, unsigned error) {
        forbid_access = true;
        start_write(addr, len);
        dut.s_wstrb = ~uint64_t{0};
        for (unsigned i = 0; i <= len; ++i) {
            dut.s_wvalid = 1;
            dut.s_wlast = i == len;
            sample();
            check(dut.s_wready && !dut.s_bvalid, "rejected AW did not drain exact write count");
            edge();
        }
        dut.s_wvalid = 0;
        dut.s_bready = 0;
        sample();
        check(dut.s_bvalid && dut.s_bid == 111 && dut.s_bresp == error, "rejected AW status mismatch");
        edge();
        dut.s_bready = 1;
        step();
        sample();
        check(!dut.s_bvalid && dut.s_awready, "rejected AW did not return idle");
        edge();
    }
    void valid_upper_boundary() {
        forbid_access = false;
        start_read(aperture_bytes - 64, 0);
        bool seen = false;
        for (unsigned i = 0; i < 25; ++i) {
            sample();
            if (dut.native_req_valid) {
                check(!seen && !dut.native_req_write
                      && dut.native_req_addr == aperture_bytes / 64 - 1,
                      "legal last beat lost or aliased");
                seen = true;
            }
            edge();
            if (seen) break;
        }
        check(seen, "legal access was rejected by widening fix");
        dut.native_rsp_tag = 0;
        dut.native_rsp_write = 0;
        dut.native_rsp_error = 0;
        dut.native_rsp_valid = 1;
        step();
        dut.native_rsp_valid = 0;
        sample();
        check(dut.s_rvalid && dut.s_rid == 42 && dut.s_rresp == okay && dut.s_rlast,
              "legal boundary read failed");
        edge();
    }

    VVX_hbm3e_axi dut;
    unsigned checks = 0;
    bool forbid_access = true;
};
}

int main() {
    try {
        Test t;
        // The old 13-bit accumulator aliased 129x64 (8256) to 64 bytes.
        for (auto len : std::array<unsigned, 5>{64, 127, 128, 191, 255}) {
            t.reject_read(0, len, slverr);
            t.reject_write(0, len, slverr);
        }
        t.reject_read(aperture_bytes - 64, 1, decerr);
        t.reject_write(aperture_bytes - 64, 1, decerr);
        t.valid_upper_boundary();
        std::cout << "PASS hbm3e_axi_geometry checks=" << t.checks
                  << " narrow=" << AXI_GEOMETRY_NARROW << '\n';
        t.dut.final();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
