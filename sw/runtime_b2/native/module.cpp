// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::native {

namespace impl {

ModuleState::~ModuleState() {
  // Keep the module alive while its weak kernel cache unlinks the last kernel.
  for (auto kernel : kernels) {
    if (kernel) {
      vx_kernel_release(kernel);
    }
  }
  if (handle) {
    vx_module_release(handle);
  }
}

} // namespace impl

using impl::Access;
using impl::check;
using impl::require;

Module Device::load(const Image& image) const {
  const auto& device = Access::state(*this);
  const auto& parsed = *Access::state(image);
  const std::uint16_t endian = 1;
  require(*reinterpret_cast<const unsigned char*>(&endian) == 1,
          Code::not_supported, "native Vortex image loading requires a little-endian host");
  const auto& caps = device->caps;
  // Under VM the loader reserves whole 4 KiB translation pages starting
  // at the aligned-down base. Its buffer must release the same address.
  require(parsed.base % caps.line_bytes == 0 && (!caps.vm || parsed.base % 4096 == 0),
          Code::malformed_data, "unaligned kernel image base");
  require(parsed.base < caps.global_bytes && parsed.size <= caps.global_bytes - parsed.base,
          Code::out_of_range, "kernel image exceeds global memory");
  if (caps.xlen == 32) {
    require(parsed.base + parsed.size - 1 <= UINT32_MAX, Code::out_of_range,
            "kernel image exceeds 32-bit addressing");
  }

  auto state = std::make_shared<impl::ModuleState>();
  state->device = device;
  state->entries = parsed.entries;
  state->kernels.resize(parsed.entries.size());
  for (std::size_t i = 0; i < parsed.entries.size(); ++i) {
    const auto& entry = parsed.entries[i];
    if (!caps.supports(VX_ISA_STD_C)) {
      require(entry.pc % 4 == 0, Code::malformed_data, "unaligned kernel instruction address");
    }
    state->names.emplace(entry.name, i);
  }

  impl::Lock lock(*device);
  check(vx_module_load_bytes(device->handle, parsed.image.data(), parsed.image.size(),
                             &state->handle), "vx_module_load_bytes");
  // Eager resolution keeps one native reference per symbol throughout the
  // module lifetime. Concurrent lookup and release never touch the weak cache.
  for (std::size_t i = 0; i < parsed.entries.size(); ++i) {
    const auto& entry = parsed.entries[i];
    check(vx_module_get_kernel(state->handle, entry.name.c_str(), &state->kernels[i]),
          "vx_module_get_kernel");
    std::uint64_t actual_pc = 0;
    check(vx_kernel_address(state->kernels[i], &actual_pc), "vx_kernel_address");
    require(actual_pc == entry.pc, Code::backend_error, "native kernel entry mismatch");
  }
  return Access::module(std::move(state));
}

Module::Module(std::shared_ptr<impl::ModuleState> state)
    : state_(std::move(state)) {}

vx_module_h Module::handle() const {
  return Access::state(*this)->handle;
}

Device Module::device() const {
  return Access::device(Access::state(*this)->device);
}

std::vector<Entry> Module::entries() const {
  return Access::state(*this)->entries;
}

Kernel Module::kernel(const std::string& name) const {
  const auto& state = Access::state(*this);
  const auto it = state->names.find(name);
  require(it != state->names.end(), Code::invalid_argument, "kernel name absent from native module");
  return Access::kernel(state, it->second);
}

Kernel::Kernel(std::shared_ptr<impl::ModuleState> state, std::size_t index)
    : state_(std::move(state))
    , index_(index) {}

vx_kernel_h Kernel::handle() const {
  return Access::state(*this)->kernels[index_];
}

Module Kernel::module() const {
  return Access::module(Access::state(*this));
}

Entry Kernel::entry() const {
  return Access::state(*this)->entries[index_];
}

std::array<std::uint32_t, 3> Kernel::block_hint() const {
  std::array<std::uint32_t, 3> hint{};
  check(vx_kernel_get_max_block_size(handle(), &hint[0], &hint[1], &hint[2]),
        "vx_kernel_get_max_block_size");
  return hint;
}

} // namespace aigpu::b2::native
