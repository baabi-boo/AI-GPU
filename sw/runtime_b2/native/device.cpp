// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

#include <cstdlib>

namespace aigpu::b2::native {

namespace impl {

void check(vx_result_t status, const char* operation) {
  Code code = Code::backend_error;
  switch (status) {
  case VX_SUCCESS:
    return;
  case VX_ERR_INVALID_HANDLE:
    code = Code::invalid_handle;
    break;
  case VX_ERR_INVALID_INFO:
  case VX_ERR_INVALID_VALUE:
    code = Code::invalid_argument;
    break;
  case VX_ERR_OUT_OF_HOST_MEMORY:
  case VX_ERR_OUT_OF_DEVICE_MEMORY:
    code = Code::out_of_memory;
    break;
  case VX_ERR_NOT_SUPPORTED:
    code = Code::not_supported;
    break;
  case VX_ERR_INTERNAL:
    code = Code::internal_error;
    break;
  case VX_ERR_DEVICE_LOST:
  case VX_ERR_TIMEOUT:
  case VX_ERR_EVENT_FAILED:
    break;
  }
  throw Error(code, std::string(operation) + " returned " + vx_result_string(status));
}

DeviceState::DeviceState(std::shared_ptr<Dispatcher> dispatcher)
    : dispatcher(std::move(dispatcher)) {}

DeviceState::~DeviceState() {
  if (handle) {
    std::lock_guard<std::mutex> lock(dispatcher->mutex);
    vx_device_release(handle);
    dispatcher->open = false;
  }
}

} // namespace impl

namespace {

using impl::Access;
using impl::check;
using impl::require;

std::uint64_t query(vx_device_h handle, std::uint32_t key) {
  std::uint64_t result = 0;
  check(vx_device_query(handle, key, &result), "vx_device_query");
  return result;
}

std::uint32_t positive(vx_device_h handle, std::uint32_t key) {
  const auto value = query(handle, key);
  require(value > 0 && value <= UINT32_MAX, Code::backend_error, "invalid device capability");
  return static_cast<std::uint32_t>(value);
}

Capabilities inspect(vx_device_h handle) {
  Capabilities result{};
  result.version = query(handle, VX_CAPS_VERSION);
  result.isa = query(handle, VX_CAPS_ISA_FLAGS);
  result.xlen = VX_ISA_ARCH(result.isa);
  result.threads = positive(handle, VX_CAPS_NUM_THREADS);
  result.warps = positive(handle, VX_CAPS_NUM_WARPS);
  result.cores = positive(handle, VX_CAPS_NUM_CORES);
  result.clusters = positive(handle, VX_CAPS_NUM_CLUSTERS);
  result.cores_per_socket = positive(handle, VX_CAPS_SOCKET_SIZE);
  result.issue_width = positive(handle, VX_CAPS_ISSUE_WIDTH);
  result.line_bytes = positive(handle, VX_CAPS_CACHE_LINE_SIZE);
  result.banks = positive(handle, VX_CAPS_NUM_MEM_BANKS);
  result.bank_bytes = query(handle, VX_CAPS_MEM_BANK_SIZE);
  result.global_bytes = query(handle, VX_CAPS_GLOBAL_MEM_SIZE);
  result.local_bytes = query(handle, VX_CAPS_LOCAL_MEM_SIZE);
  result.clock_mhz = query(handle, VX_CAPS_CLOCK_RATE);
  result.peak_mb_per_second = query(handle, VX_CAPS_PEAK_MEM_BW);
  result.vm = query(handle, VX_CAPS_VM_SUPPORT) != 0;
  result.pinned_bytes = query(handle, VX_CAPS_VM_PINNED_SIZE);
  require(result.xlen == 32 || result.xlen == 64, Code::not_supported, "unsupported device XLEN");
  require(result.global_bytes >= result.line_bytes && result.pinned_bytes <= result.global_bytes,
          Code::backend_error, "inconsistent device memory limits");
  return result;
}

bool driver_name(const std::string& name) {
  return !name.empty() && std::all_of(name.begin(), name.end(), [](char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
        || (c >= '0' && c <= '9') || c == '_' || c == '-';
  });
}

} // namespace

bool Capabilities::supports(std::uint64_t required_isa) const noexcept {
  return (isa & required_isa) == required_isa;
}

Device::Device(std::shared_ptr<impl::DeviceState> state)
    : state_(std::move(state)) {}

std::uint32_t Device::count() {
  std::uint32_t result = 0;
  check(vx_device_count(&result), "vx_device_count");
  return result;
}

Device Device::open(const std::string& driver, std::uint32_t ordinal) {
  require(driver_name(driver), Code::invalid_argument, "invalid native driver name");
  const auto* configured = std::getenv("VORTEX_DRIVER");
  require(configured != nullptr && driver == configured, Code::invalid_argument,
          "VORTEX_DRIVER must explicitly match the requested driver");
  require(ordinal < count(), Code::out_of_range, "device index exceeds dispatcher count");

  // libvortex resolves and retains a single backend in process-global storage.
  // Bind to the first attempted driver even if opening its device later fails.
  static const auto dispatcher = std::make_shared<impl::Dispatcher>();
  auto state = std::make_shared<impl::DeviceState>(dispatcher);
  {
    std::lock_guard<std::mutex> lock(dispatcher->mutex);
    require(dispatcher->driver.empty() || dispatcher->driver == driver,
            Code::not_supported, "the native dispatcher already selected a different driver");
    require(!dispatcher->open, Code::busy, "another native device session is live");
    if (dispatcher->driver.empty()) {
      dispatcher->driver = driver;
    }
    check(vx_device_open(ordinal, &state->handle), "vx_device_open");
    require(state->handle != nullptr, Code::backend_error, "device open returned a null handle");
    dispatcher->open = true;
  }
  state->ordinal = ordinal;
  state->caps = inspect(state->handle);
  return Device(std::move(state));
}

vx_device_h Device::handle() const {
  return Access::state(*this)->handle;
}

std::string Device::driver() const {
  return Access::state(*this)->dispatcher->driver;
}

std::uint32_t Device::ordinal() const {
  return Access::state(*this)->ordinal;
}

Capabilities Device::capabilities() const {
  return Access::state(*this)->caps;
}

MemoryInfo Device::memory_info() const {
  const auto& device = Access::state(*this);
  impl::Lock lock(*device);
  MemoryInfo result{};
  check(vx_device_memory_info(device->handle, &result.free, &result.used), "vx_device_memory_info");
  result.pinned_free = query(device->handle, VX_CAPS_VM_PINNED_FREE);
  return result;
}

} // namespace aigpu::b2::native
