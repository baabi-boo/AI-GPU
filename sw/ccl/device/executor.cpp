// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"
#include "../src/common.hpp"

namespace aigpu::ccl::resident {

Engine::Engine(native::Module module, native::PagePool pool)
    : kernel_(module.kernel("aigpu_ccl_resident_v1"))
    , pool_(std::move(pool)) {
  const auto device = module.device();
  ccl::detail::require(device.handle() == pool_.device().handle(), Code::invalid_argument,
                       "resident module and allocator belong to different devices");
  const auto caps = device.capabilities();
  ccl::detail::require(caps.xlen == 64 && caps.supports(VX_ISA_STD_F | VX_ISA_STD_D),
                       Code::unsupported, "resident collectives require RV64 with F and D");
  const std::uint16_t one = 1;
  ccl::detail::require(*reinterpret_cast<const unsigned char*>(&one) == 1, Code::unsupported,
                       "resident dispatch ABI requires a little-endian host");
}

Result Engine::run(native::Queue queue, const transport::Communicator& comm,
                   const RankPlan& plan, native::Buffer input, transport::Call call,
                   const native::WaitList& after) const {
  detail::Scratch scratch;
  detail::Execution execution(scratch, plan, std::move(queue), kernel_, pool_, std::move(input), after);
  const auto receipt = comm.drive(plan.program(), execution, call);
  return execution.result(receipt);
}

} // namespace aigpu::ccl::resident
