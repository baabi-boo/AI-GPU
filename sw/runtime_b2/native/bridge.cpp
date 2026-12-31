// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

#include <cstring>

namespace aigpu::b2::native {
namespace {

using impl::Access;
using impl::require;
using Resources = std::vector<detail::DynamicUse>;

const impl::BridgeState& checked(const std::shared_ptr<impl::BridgeState>& state) {
  return *Access::valid(state, "empty native bridge");
}

const impl::DeviceState& owner(const impl::BridgeState& bridge) {
  return *Access::state(bridge.queue)->device;
}

Command native_command(const impl::BridgeState& bridge, Kind kind, std::string label,
                       std::vector<Use> host, Resources device, HostFunction function) {
  return detail::Access::controlled(kind, std::move(label), std::move(host),
                                    std::move(function), {bridge.domain, true}, std::move(device));
}

void describe(const Launch& launch, Resources& resources) {
  for (const auto& binding : launch.params().bindings()) {
    // Device bindings affect reported byte counts. They are already resident
    // and consume no bytes from the host command staging budget.
    resources.push_back({binding.buffer.size(), binding.mode, false});
  }
}

} // namespace

Bridge::Bridge(const Stream& stream, Queue queue) {
  auto pool = detail::capture_pool(stream);
  auto device = Access::state(queue)->device;
  impl::Lock lock(*device);
  auto domain = device->domain.lock();
  if (domain) {
    require(domain->pool == pool, Code::wrong_context, "device bound to another host context");
  } else {
    domain = std::make_shared<detail::Domain>(std::move(pool));
    device->domain = domain;
  }
  state_ = std::make_shared<impl::BridgeState>();
  state_->queue = std::move(queue);
  state_->domain = std::move(domain);
}

Command Bridge::upload(Region destination, b2::Buffer source) const {
  const auto& bridge = checked(state_);
  impl::validate(owner(bridge), destination);
  const auto bytes = destination.bytes();
  require(bytes == source.size(), Code::invalid_argument, "bridge upload size mismatch");
  return native_command(bridge, Kind::native_upload, "native upload",
                        {{std::move(source), Mode::read}}, {{bytes, Mode::write, false}},
                        [queue = bridge.queue, destination = std::move(destination)](Arguments& args) {
    queue.write(destination, args.read(0), args.size(0)).wait();
  });
}

Command Bridge::download(b2::Buffer destination, Region source) const {
  const auto& bridge = checked(state_);
  impl::validate(owner(bridge), source);
  const auto bytes = source.bytes();
  require(bytes == destination.size(), Code::invalid_argument, "bridge download size mismatch");
  return native_command(bridge, Kind::native_download, "native download",
                        {{std::move(destination), Mode::write}}, {{bytes, Mode::read, false}},
                        [queue = bridge.queue, source = std::move(source)](Arguments& args) {
    auto result = queue.read(source);
    const auto& bytes = result.get();
    std::memcpy(args.write(0), bytes.data(), bytes.size());
  });
}

Command Bridge::copy(Region destination, Region source) const {
  const auto& bridge = checked(state_);
  impl::validate_copy(owner(bridge), destination, source);
  const auto bytes = source.bytes();
  return native_command(bridge, Kind::native_copy, "native copy", {},
                        {{bytes, Mode::write, false}, {bytes, Mode::read, false}},
                        [queue = bridge.queue, destination = std::move(destination),
                         source = std::move(source)](Arguments&) {
    queue.copy(destination, source).wait();
  });
}

Command Bridge::fill(Buffer destination, const void* pattern, std::size_t bytes) const {
  const auto& bridge = checked(state_);
  impl::validate_pattern(owner(bridge), destination, pattern, bytes);
  const auto size = destination.size();
  const auto* first = static_cast<const std::uint8_t*>(pattern);
  std::vector<std::uint8_t> saved(first, first + bytes);
  return native_command(bridge, Kind::native_fill, "native fill", {}, {{size, Mode::write, false}},
                        [queue = bridge.queue, destination = std::move(destination),
                         saved = std::move(saved)](Arguments&) {
    queue.fill(destination, saved.data(), saved.size()).wait();
  });
}

Command Bridge::fill(Buffer destination, std::uint8_t byte) const {
  return fill(std::move(destination), &byte, 1);
}

Command Bridge::launch(Launch dispatch) const {
  const auto& bridge = checked(state_);
  impl::validate(owner(bridge), dispatch);
  Resources resources;
  describe(dispatch, resources);
  auto label = dispatch.kernel().entry().name.substr(0, 256);
  return native_command(bridge, Kind::native_launch, std::move(label), {}, std::move(resources),
                        [queue = bridge.queue, dispatch = std::move(dispatch)](Arguments&) {
    queue.launch(dispatch).wait();
  });
}

Command Bridge::batch(Batch dispatches) const {
  const auto& bridge = checked(state_);
  impl::validate(owner(bridge), dispatches);
  Resources resources;
  for (const auto& dispatch : dispatches.launches()) {
    describe(dispatch, resources);
  }
  return native_command(bridge, Kind::native_batch, "native batch", {}, std::move(resources),
                        [queue = bridge.queue, dispatches = std::move(dispatches)](Arguments&) {
    queue.batch(dispatches).wait();
  });
}

Command Bridge::barrier() const {
  const auto& bridge = checked(state_);
  return native_command(bridge, Kind::native_barrier, "native barrier", {}, {},
                        [queue = bridge.queue](Arguments&) {
    queue.barrier().wait();
  });
}

Command Bridge::exclusive(std::string label, std::vector<Use> host, Client client) const {
  return exclusive(std::move(label), std::move(host), {}, std::move(client));
}

namespace {

Command bind_client(const impl::BridgeState& bridge, std::string label, std::vector<Use> host,
                    std::vector<Binding> device_operands, Bridge::Sequence client) {
  Resources resources;
  resources.reserve(device_operands.size());
  for (const auto& operand : device_operands) {
    require(Access::state(operand.buffer)->device.get() == &owner(bridge), Code::wrong_context,
            "native client operand belongs to another device");
    require(operand.mode == Mode::read || operand.mode == Mode::write || operand.mode == Mode::read_write,
            Code::invalid_argument, "unknown native client access mode");
    resources.push_back({operand.buffer.size(), operand.mode, false});
  }
  return native_command(bridge, Kind::native_client, std::move(label), std::move(host),
                        std::move(resources),
                        [queue = bridge.queue, client = std::move(client),
                         retained = std::move(device_operands)](Arguments& args) {
    // Hold the device views through completion of every queue operation.
    (void)retained;
    client(queue, args);
  });
}

} // namespace

Command Bridge::exclusive(std::string label, std::vector<Use> host,
                          std::vector<Binding> device_operands, Client client) const {
  const auto& bridge = checked(state_);
  require(static_cast<bool>(client), Code::invalid_argument, "empty native bridge client");
  return bind_client(bridge, std::move(label), std::move(host), std::move(device_operands),
                     [client = std::move(client)](const Queue& queue, Arguments& args) {
    queue.exclusive([&](vx_device_h device, vx_queue_h handle) {
      client(device, handle, args);
    });
  });
}

Command Bridge::sequence(std::string label, std::vector<Use> host,
                         std::vector<Binding> device_operands, Sequence function) const {
  const auto& bridge = checked(state_);
  require(static_cast<bool>(function), Code::invalid_argument, "empty native queue sequence");
  return bind_client(bridge, std::move(label), std::move(host), std::move(device_operands),
                     [function = std::move(function)](const Queue& queue, Arguments& args) {
    try {
      function(queue, args);
    } catch (...) {
      // Preserve the callback error even when a pending command also
      // fails while draining the queue.
      try {
        queue.finish();
      } catch (...) {
      }
      throw;
    }
    queue.finish();
  });
}

} // namespace aigpu::b2::native
