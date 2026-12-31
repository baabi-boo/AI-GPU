// SPDX-License-Identifier: Apache-2.0
#include "memory.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

ManagedOptions managed_options(const aigpuManagedOptions* source) {
  if (!source) {
    return {};
  }
  check_options(*source);
  return {source->page_size, source->resident_limit};
}

Advice advice_from(const aigpuAdvice& source) {
  const auto policy = choice(source.preferred, Preference::pool, "invalid managed preference");
  return {policy, flag(source.read_mostly), source.read_ahead};
}

} // namespace

aigpuResult aigpuManagedOptionsInit(aigpuManagedOptions* options) {
  return invoke([&] {
    const ManagedOptions defaults;
    output(options) = {sizeof(aigpuManagedOptions), defaults.page_size, defaults.resident_limit};
  });
}

aigpuResult aigpuManagedAllocate(aigpuStream stream, size_t bytes,
                                 const aigpuManagedOptions* options, aigpuManagedBuffer* buffer) {
  return create<ManagedBuffer>(buffer, [&] {
    return ManagedBuffer::allocate(*get<Stream>(stream), bytes, managed_options(options));
  });
}

aigpuResult aigpuManagedSlice(aigpuManagedBuffer buffer, size_t offset, size_t bytes,
                              aigpuManagedBuffer* slice) {
  return create<ManagedBuffer>(slice, [&] {
    return get<ManagedBuffer>(buffer)->slice(offset, bytes);
  });
}

aigpuResult aigpuManagedGetInfo(aigpuManagedBuffer buffer, aigpuManagedInfo* info) {
  return invoke([&] {
    const auto view = get<ManagedBuffer>(buffer);
    output(info) = {view->offset(), view->size()};
  });
}

aigpuResult aigpuManagedOverlaps(aigpuManagedBuffer a, aigpuManagedBuffer b, uint32_t* overlaps) {
  return invoke([&] {
    output(overlaps) = get<ManagedBuffer>(a)->overlaps(*get<ManagedBuffer>(b));
  });
}

aigpuResult aigpuManagedGetStats(aigpuManagedBuffer buffer, aigpuManagedStats* stats) {
  return invoke([&] {
    const auto state = get<ManagedBuffer>(buffer)->stats();
    output(stats) = {state.pages, state.resident_pages, state.dirty_pages,
                     state.peak_resident_pages, state.page_ins, state.writebacks,
                     state.evictions, state.demand_misses, state.demand_hits,
                     state.read_ahead_pages, state.host_mappings, state.mapped};
  });
}

aigpuResult aigpuManagedPages(aigpuManagedBuffer buffer, aigpuPages* pages, size_t* count) {
  return snapshot<Pages>(pages, count, [&] {
    return get<ManagedBuffer>(buffer)->pages();
  });
}

aigpuResult aigpuPagesGet(aigpuPages pages, size_t position, aigpuPageInfo* info) {
  return invoke([&] {
    const auto snapshot = get<Pages>(pages);
    const auto& page = at(*snapshot, position);
    const auto& advice = page.advice;
    const aigpuAdvice view{static_cast<aigpuPreference>(advice.preferred),
                           advice.read_mostly, advice.read_ahead};
    output(info) = {page.offset, page.bytes, static_cast<aigpuLocation>(page.location),
                    page.dirty, view, page.last_access};
  });
}

aigpuResult aigpuManagedMap(aigpuManagedBuffer buffer, aigpuAccess access,
                            aigpuHostMapping* mapping) {
  return create<MappedView>(mapping, [&] {
    const auto permissions = mode(access);
    return MappedView{get<ManagedBuffer>(buffer)->map(permissions), permissions};
  });
}

aigpuResult aigpuHostMappingData(aigpuHostMapping mapping, aigpuArgument* data) {
  return invoke([&] {
    auto owner = get<MappedView>(mapping);
    auto& view = owner->data;
    output(data) = {owner->mode == Mode::write ? nullptr : view.read(),
                    owner->mode == Mode::read ? nullptr : view.write(),
                    view.size(), static_cast<aigpuAccess>(owner->mode)};
  });
}

aigpuResult aigpuCommandPrefetch(aigpuManagedBuffer buffer, aigpuLocation target,
                                 aigpuCommand* result) {
  return command(result, [&] {
    auto location = choice(target, Location::pool, "invalid prefetch location");
    return get<ManagedBuffer>(buffer)->prefetch(location);
  });
}

aigpuResult aigpuCommandAdvise(aigpuManagedBuffer buffer, const aigpuAdvice* advice,
                               aigpuCommand* result) {
  return command(result, [&] {
    return get<ManagedBuffer>(buffer)->advise(advice_from(input(advice)));
  });
}

aigpuResult aigpuCommandFlush(aigpuManagedBuffer buffer, aigpuCommand* result) {
  return command(result, [&] {
    return get<ManagedBuffer>(buffer)->flush();
  });
}

aigpuResult aigpuCommandManagedFill(aigpuManagedBuffer buffer, uint8_t value, aigpuCommand* result) {
  return command(result, [&] {
    return get<ManagedBuffer>(buffer)->fill(value);
  });
}

aigpuResult aigpuCommandManagedRead(aigpuBuffer destination, aigpuManagedBuffer source,
                                    aigpuCommand* result) {
  return command(result, [&] {
    return get<ManagedBuffer>(source)->copy_to(*get<Buffer>(destination));
  });
}

aigpuResult aigpuCommandManagedWrite(aigpuManagedBuffer destination, aigpuBuffer source,
                                     aigpuCommand* result) {
  return command(result, [&] {
    return get<ManagedBuffer>(destination)->copy_from(*get<Buffer>(source));
  });
}

aigpuResult aigpuCommandManagedHost(aigpuManagedBuffer buffer, aigpuAccess access,
                                    const char* text, size_t count, const aigpuUse* buffers,
                                    aigpuCallback callback, aigpuCommand* result) {
  return command(result, [&] {
    auto function = get<Callback>(callback);
    return get<ManagedBuffer>(buffer)->access(label(text), mode(access), uses(count, buffers),
                                             [function](Arguments& view, Arguments& args) {
      function->run(view, &args);
    });
  });
}
