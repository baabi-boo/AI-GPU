// SPDX-License-Identifier: Apache-2.0
#include "local_mem.h"
#include "mem_block_pool.h"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>

using namespace vortex;

namespace {

constexpr uint32_t kLanes = 4;
constexpr uint64_t kAddress = 256;
constexpr uint32_t kSeed = 0x38;

void check(bool condition, const char* reason) {
  if (!condition) {
    throw std::runtime_error(reason);
  }
}

void tick(uint32_t count) {
  for (uint32_t i = 0; i < count; ++i) {
    SimPlatform::instance().tick();
  }
}

void test_dma(LocalMem& mem, uint32_t port, uint32_t delay) {
  auto& input = mem.DmaInputs.at(port);
  auto& output = mem.DmaOutputs.at(port);
  auto block = make_mem_block();
  for (uint32_t i = 0; i < block->size(); ++i) {
    block->at(i) = static_cast<uint8_t>(kSeed + i + delay + port);
  }
  tick(4);
  input.send(MemReq(MemOp::ST, kAddress, block, ~uint64_t(0)), delay);
  check(input.empty() && input.size() == 1, "DMA reservation must precede delivery");
#ifdef SIMX_FUNCTIONAL
  // Functional channels collapse every nonzero delay to one cycle.
  constexpr uint32_t transit = 1;
#else
  const uint32_t transit = delay;
#endif
  tick(transit);
  check(!input.empty(), "DMA store not delivered");
  tick(1);
  check(!input.empty(), "DMA store bypassed registered arbitration");
  tick(1);
  check(input.size() == 0 && output.empty(), "DMA store stranded after delivery");
  tick(4);
  input.send(MemReq(MemOp::LD, kAddress, nullptr, 0, 31, 2, 27), delay);
  tick(transit + 1);
  check(output.empty(), "DMA read bypassed registered arbitration");
  tick(1);
  check(!output.empty(), "DMA read stranded after delivery");
  auto& rsp = output.peek();
  check(rsp.tag == 31 && rsp.hart_id == 2 && rsp.uuid == 27, "DMA response identity");
  check(rsp.data && *rsp.data == *block, "DMA readback differs from store");
  output.pop();
  check(SimPlatform::instance().idle(), "DMA channel did not drain");
}

void test_lsu(LocalMem& mem, uint32_t port, uint32_t delay) {
  auto& input = mem.ReqIn.at(port);
  auto& output = mem.RspOut.at(port);
  LsuReq req(kLanes);
  req.op = MemOp::ST;
  req.addrs.at(2) = kAddress;
  req.mask.set(2);
  req.byteen.at(2) = 0xf;
  req.data.at(2) = make_mem_block();
  auto value = static_cast<uint8_t>(kSeed + delay + port);
  std::fill_n(req.data.at(2)->begin(), 4, value);
  tick(4);
  input.send(req, delay);
  check(input.empty() && input.size() == 1, "LSU reservation must precede delivery");
  tick(delay + 12);
  check(input.size() == 0 && output.empty(), "LSU store stranded after delivery");
  req.op = MemOp::LD;
  req.data.at(2).reset();
  req.tag = 17;
  input.send(req, delay);
  tick(delay + 12);
  check(!output.empty(), "LSU load stranded after delivery");
  auto& rsp = output.peek();
  check(rsp.tag == 17 && rsp.mask == req.mask, "LSU response tag or lanes");
  check(rsp.data.at(2) && rsp.data.at(2)->at(0) == value, "LSU readback differs from store");
  output.pop();
  check(SimPlatform::instance().idle(), "LSU channel did not drain");
}

} // namespace

int main() {
  try {
    auto& platform = SimPlatform::instance();
    platform.initialize();
    LocalMem::Config config{4096, VX_CFG_XLEN / 8, 1, kLanes, 2, 2};
    auto single = LocalMem::Create("single", config);
    config.num_blocks = 2;
    auto dual = LocalMem::Create("dual", config);
    platform.reset();
    for (auto* device : {single.get(), dual.get()}) {
      for (auto delay : {1u, 2u, 7u}) {
        for (uint32_t port = 0; port < device->DmaInputs.size(); ++port) {
          test_dma(*device, port, delay);
        }
        for (uint32_t port = 0; port < device->ReqIn.size(); ++port) {
          test_lsu(*device, port, delay);
        }
      }
    }
    platform.finalize();
    std::cout << "Local memory wakeup PASSED" << std::endl;
    return 0;
  } catch (const std::exception& err) {
    std::cerr << "FAILED: " << err.what() << std::endl;
    return 1;
  }
}
