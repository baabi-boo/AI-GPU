// SPDX-License-Identifier: Apache-2.0
#include "memory.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

MappingEdit resolve(const aigpuMappingEdit& edit) {
  const auto action = choice(edit.action, MappingAction::protect, "invalid mapping operation");
  const auto access = choice(edit.permission, Permission::read_write, "invalid mapping permission");
  PhysicalMemory backing;
  if (action == MappingAction::map) {
    backing = *get<PhysicalMemory>(edit.physical);
  } else {
    require(edit.physical == 0, Code::invalid_argument, "unexpected mapping backing");
  }
  return {action, *get<VirtualRange>(edit.range), access, std::move(backing)};
}

} // namespace

aigpuResult aigpuCommandVmEdit(aigpuSpace space, size_t count, const aigpuMappingEdit* changes,
                               aigpuCommand* result) {
  return command(result, [&] {
    auto owner = get<VirtualSpace>(space);
    check_array(changes, count, 4096);
    std::vector<MappingEdit> edits;
    edits.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
      edits.push_back(resolve(changes[i]));
    }
    return owner->edit(std::move(edits));
  });
}

aigpuResult aigpuCommandVmRelease(aigpuSpace space, aigpuVirtualRange reservation,
                                  aigpuReleaseMode policy, aigpuCommand* result) {
  return command(result, [&] {
    auto behavior = choice(policy, ReleaseMode::discard_mappings, "invalid release policy");
    return get<VirtualSpace>(space)->release(*get<VirtualRange>(reservation), behavior);
  });
}

aigpuResult aigpuCommandVmFill(aigpuSpace space, aigpuVirtualRange destination, uint8_t value,
                               aigpuCommand* result) {
  return command(result, [&] {
    return get<VirtualSpace>(space)->fill(*get<VirtualRange>(destination), value);
  });
}

aigpuResult aigpuCommandVmCopy(aigpuSpace space, aigpuVirtualRange destination,
                               aigpuVirtualRange source, aigpuCommand* result) {
  return command(result, [&] {
    return get<VirtualSpace>(space)->copy(*get<VirtualRange>(destination), *get<VirtualRange>(source));
  });
}

aigpuResult aigpuCommandVmRead(aigpuSpace space, aigpuBuffer destination,
                               aigpuVirtualRange source, aigpuCommand* result) {
  return command(result, [&] {
    return get<VirtualSpace>(space)->copy(*get<Buffer>(destination), *get<VirtualRange>(source));
  });
}

aigpuResult aigpuCommandVmWrite(aigpuSpace space, aigpuVirtualRange destination,
                                aigpuBuffer source, aigpuCommand* result) {
  return command(result, [&] {
    return get<VirtualSpace>(space)->copy(*get<VirtualRange>(destination), *get<Buffer>(source));
  });
}

aigpuResult aigpuCommandVmHost(aigpuSpace space, const char* text,
                               size_t virtual_count, const aigpuVirtualUse* ranges,
                               size_t buffer_count, const aigpuUse* buffers,
                               aigpuCallback callback, aigpuCommand* result) {
  return command(result, [&] {
    auto owner = get<VirtualSpace>(space);
    auto function = get<Callback>(callback);
    check_array(ranges, virtual_count, 1024);
    check_array(buffers, buffer_count, 1024 - virtual_count);
    std::vector<VirtualUse> memory;
    memory.reserve(virtual_count);
    for (std::size_t i = 0; i < virtual_count; ++i) {
      memory.push_back({*get<VirtualRange>(ranges[i].range), mode(ranges[i].mode)});
    }
    return owner->access(label(text), std::move(memory), uses(buffer_count, buffers),
                         [function](Arguments& ranges, Arguments& buffers) {
      function->run(ranges, &buffers);
    });
  });
}
