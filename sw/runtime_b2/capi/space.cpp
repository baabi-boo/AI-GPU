// SPDX-License-Identifier: Apache-2.0
#include "memory.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

SpaceOptions space_options(const aigpuSpaceOptions* source) {
  if (!source) {
    return {};
  }
  check_options(*source);
  return {source->base, source->bytes, source->page_size, source->reservation_limit,
          source->mapping_limit, source->fault_capacity};
}

ReserveOptions reserve_options(const aigpuReserveOptions* source) {
  if (!source) {
    return {};
  }
  check_options(*source);
  return {source->alignment, source->leading_guard_pages, source->trailing_guard_pages,
          source->address};
}

} // namespace

aigpuResult aigpuSpaceOptionsInit(aigpuSpaceOptions* options) {
  return invoke([&] {
    const SpaceOptions defaults;
    output(options) = {
        sizeof(aigpuSpaceOptions), defaults.base, defaults.bytes, defaults.page_size,
        defaults.reservation_limit, defaults.mapping_limit, defaults.fault_capacity};
  });
}

aigpuResult aigpuReserveOptionsInit(aigpuReserveOptions* options) {
  return invoke([&] {
    const ReserveOptions defaults;
    output(options) = {
        sizeof(aigpuReserveOptions), defaults.alignment, defaults.leading_guard_pages,
        defaults.trailing_guard_pages, defaults.address};
  });
}

aigpuResult aigpuSpaceCreate(aigpuStream stream, const aigpuSpaceOptions* options,
                             aigpuSpace* space) {
  return create<VirtualSpace>(space, [&] {
    return VirtualSpace(*get<Stream>(stream), space_options(options));
  });
}

aigpuResult aigpuSpaceGetStats(aigpuSpace space, aigpuSpaceStats* stats) {
  return invoke([&] {
    const auto state = get<VirtualSpace>(space)->stats();
    output(stats) = {
        state.reservations, state.reserved_bytes, state.guard_bytes, state.mappings,
        state.mapped_bytes, state.peak_reserved_bytes, state.peak_mapped_bytes,
        state.successful_edits, state.faults, state.dropped_faults};
  });
}

aigpuResult aigpuSpaceReserve(aigpuSpace space, size_t bytes, const aigpuReserveOptions* options,
                              aigpuVirtualRange* range) {
  return create<VirtualRange>(range, [&] {
    return get<VirtualSpace>(space)->reserve(bytes, reserve_options(options));
  });
}

aigpuResult aigpuSpaceAllocate(aigpuSpace space, size_t bytes, aigpuPhysicalMemory* memory) {
  return create<PhysicalMemory>(memory, [&] {
    return get<VirtualSpace>(space)->allocate(bytes);
  });
}

aigpuResult aigpuVirtualSlice(aigpuVirtualRange range, size_t offset, size_t bytes,
                              aigpuVirtualRange* slice) {
  return create<VirtualRange>(slice, [&] {
    return get<VirtualRange>(range)->slice(offset, bytes);
  });
}

aigpuResult aigpuPhysicalSlice(aigpuPhysicalMemory memory, size_t offset, size_t bytes,
                               aigpuPhysicalMemory* slice) {
  return create<PhysicalMemory>(slice, [&] {
    return get<PhysicalMemory>(memory)->slice(offset, bytes);
  });
}

aigpuResult aigpuVirtualGetInfo(aigpuVirtualRange range, aigpuVirtualInfo* info) {
  return invoke([&] {
    auto view = get<VirtualRange>(range);
    output(info) = {view->reservation_id(), view->address(), view->size(), view->active()};
  });
}

aigpuResult aigpuPhysicalGetInfo(aigpuPhysicalMemory memory, aigpuPhysicalInfo* info) {
  return invoke([&] {
    auto view = get<PhysicalMemory>(memory);
    output(info) = {view->allocation_id(), view->offset(), view->size()};
  });
}

aigpuResult aigpuVirtualOverlaps(aigpuVirtualRange a, aigpuVirtualRange b, uint32_t* overlaps) {
  return invoke([&] {
    output(overlaps) = get<VirtualRange>(a)->overlaps(*get<VirtualRange>(b));
  });
}

aigpuResult aigpuSpaceInspect(aigpuSpace space, aigpuVirtualRange range,
                              aigpuMappings* mappings, size_t* count) {
  return snapshot<Mappings>(mappings, count, [&] {
    return get<VirtualSpace>(space)->inspect(*get<VirtualRange>(range));
  });
}

aigpuResult aigpuMappingsGet(aigpuMappings mappings, size_t position, aigpuMappingInfo* info) {
  return invoke([&] {
    auto owner = get<Mappings>(mappings);
    const auto& mapping = at(*owner, position);
    output(info) = {mapping.address, mapping.bytes, mapping.allocation_id, mapping.physical_offset,
                    static_cast<aigpuPermission>(mapping.permission)};
  });
}

aigpuResult aigpuSpaceTakeFaults(aigpuSpace space, aigpuFaults* faults, size_t* count) {
  return snapshot<Faults>(faults, count, [&] {
    return get<VirtualSpace>(space)->take_faults();
  });
}

aigpuResult aigpuFaultsGet(aigpuFaults faults, size_t position, aigpuAddressFault* fault) {
  return invoke([&] {
    auto owner = get<Faults>(faults);
    const auto& record = at(*owner, position);
    output(fault) = {record.sequence, record.reservation_id, record.address, record.argument,
                     static_cast<aigpuAccess>(record.mode), status(record.cause)};
  });
}
