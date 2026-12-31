// SPDX-License-Identifier: Apache-2.0
#include "dispatch.hpp"

namespace aigpu::b2::capi {
namespace {

std::vector<native::Binding> operands(std::size_t count, const aigpuNativeUse* uses) {
  check_array(uses, count, 65536);
  std::vector<native::Binding> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    result.push_back({*get<native::Buffer>(uses[i].buffer), mode(uses[i].mode)});
  }
  return result;
}

Code client_error(aigpuResult value) {
  const auto code = static_cast<Code>(value);
  switch (code) {
  case Code::pending:
  case Code::timeout:
  case Code::cancelled:
  case Code::would_deadlock:
  case Code::dependency_failed:
    return Code::callback_failed;
  default:
    return std::string_view(name(code)) == "unknown" ? Code::callback_failed : code;
  }
}

} // namespace

class NativeClient final {
public:
  NativeClient(aigpuNativeFunction function, void* data, aigpuDestroyFunction destroy,
               std::shared_ptr<native::Module> module, std::vector<native::Binding> operands)
      : function_(function)
      , data_(data)
      , destroy_(destroy)
      , module_(std::move(module))
      , bindings_(std::move(operands)) {
    arguments_.reserve(bindings_.size());
    for (const auto& use : bindings_) {
      const auto& buffer = use.buffer;
      arguments_.push_back({buffer.handle(), buffer.offset(), buffer.size(),
                            buffer.address(), static_cast<aigpuAccess>(use.mode)});
    }
  }

  NativeClient(const NativeClient&) = delete;
  NativeClient& operator=(const NativeClient&) = delete;

  ~NativeClient() {
    if (destroy_) {
      try {
        destroy_(data_);
      } catch (...) {
        // No exception from a foreign destructor can escape final release.
      }
    }
  }

  const std::vector<native::Binding>& bindings() const noexcept {
    return bindings_;
  }

  void run(vx_device_h device, vx_queue_h queue, Arguments* staging) const {
    std::vector<aigpuArgument> host;
    if (staging) {
      append_arguments(host, *staging);
    }
    const auto status = function_(data_, device, queue, module_ ? module_->handle() : nullptr,
                                  arguments_.empty() ? nullptr : arguments_.data(), arguments_.size(),
                                  host.empty() ? nullptr : host.data(), host.size());
    if (status != AIGPU_SUCCESS) {
      throw Error(client_error(status), std::string("native client returned ") + name(static_cast<Code>(status)));
    }
  }

private:
  aigpuNativeFunction function_;
  void* data_;
  aigpuDestroyFunction destroy_;
  std::shared_ptr<native::Module> module_;
  std::vector<native::Binding> bindings_;
  std::vector<aigpuNativeArgument> arguments_;
};

template <> inline constexpr auto object_type<NativeClient> = aigpuObjectType(AIGPU_TYPE_NATIVE_CLIENT);

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuNativeClientCreate(aigpuNativeFunction function, void* data,
                                    aigpuDestroyFunction destroy, aigpuNativeModule module,
                                    size_t count, const aigpuNativeUse* buffers,
                                    aigpuNativeClient* client) {
  return invoke([&] {
    require(function != nullptr, Code::invalid_argument, "missing native client");
    Output<NativeClient> result(client);
    auto retained = module ? get<native::Module>(module) : nullptr;
    result.emplace(function, data, destroy, std::move(retained), operands(count, buffers));
  });
}

aigpuResult aigpuNativeQueueExclusive(aigpuNativeQueue queue, aigpuNativeClient client) {
  return invoke([&] {
    const auto owner = get<NativeClient>(client);
    get<native::Queue>(queue)->exclusive([&](vx_device_h device, vx_queue_h handle) {
      owner->run(device, handle, nullptr);
    });
  });
}

aigpuResult aigpuNativeClientCommand(aigpuNativeBridge bridge, aigpuNativeClient client,
                                     const char* text, size_t count, const aigpuUse* buffers,
                                     aigpuCommand* result) {
  return command(result, [&] {
    const auto owner = get<NativeClient>(client);
    return get<native::Bridge>(bridge)->exclusive(
        label(text), uses(count, buffers), owner->bindings(),
        [owner](vx_device_h device, vx_queue_h queue, Arguments& args) {
          owner->run(device, queue, &args);
        });
  });
}
