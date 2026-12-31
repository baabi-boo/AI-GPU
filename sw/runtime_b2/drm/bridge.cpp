// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"
#include "cache.hpp"

namespace aigpu::b2::drm {
namespace {

using impl::Access;
using impl::require;
using Resources = std::vector<detail::DynamicUse>;

const impl::BridgeState& checked(const Bridge& bridge, const Region& region) {
  const auto& state = *Access::state(bridge);
  require(Access::object(region)->lease == state.lease, Code::wrong_context,
          "DRM bridge operand belongs to another lease");
  return state;
}

Command ordered(const impl::BridgeState& state, const char* label, std::vector<Use> host,
                Resources external, HostFunction function) {
  return detail::Access::controlled(Kind::host, label, std::move(host), std::move(function),
                                    {state.ordering, true}, std::move(external));
}

} // namespace

Bridge::Bridge(const Stream& stream, Lease lease) {
  auto pool = detail::capture_pool(stream);
  auto state = std::make_shared<impl::BridgeState>();
  state->lease = Access::state(lease);
  {
    impl::Lock lock(state->lease->mutex);
    state->ordering = state->lease->ordering.lock();
    if (state->ordering) {
      require(state->ordering->pool == pool, Code::wrong_context,
              "DRM lease already bound to another host context");
    } else {
      state->ordering = std::make_shared<detail::Domain>(std::move(pool));
      state->lease->ordering = state->ordering;
    }
  }
  state_ = std::move(state);
}

Command Bridge::upload(Region destination, b2::Buffer source, std::uint64_t expected) const {
  const auto& state = checked(*this, destination);
  const auto bytes = destination.size();
  require(bytes == source.size(), Code::invalid_argument, "DRM upload size mismatch");
  return ordered(state, "DRM upload", {{std::move(source), Mode::read}}, {{bytes, Mode::write, false}},
                 [destination = std::move(destination), expected](Arguments& args) {
    destination.write(args.read(0), args.size(0), expected);
  });
}

Command Bridge::download(b2::Buffer destination, Region source, std::uint64_t expected) const {
  const auto& state = checked(*this, source);
  const auto bytes = source.size();
  require(bytes == destination.size(), Code::invalid_argument, "DRM download size mismatch");
  return ordered(state, "DRM download", {{std::move(destination), Mode::write}}, {{bytes, Mode::read, false}},
                 [source = std::move(source), expected](Arguments& args) {
    impl::download(source, args.write(0), expected);
  });
}

Command Bridge::fill(Region destination, const void* pattern, std::size_t width,
                     std::uint64_t expected) const {
  const auto& state = checked(*this, destination);
  const auto bytes = destination.size();
  impl::validate_pattern(bytes, pattern, width);
  const auto* first = static_cast<const std::uint8_t*>(pattern);
  std::vector<std::uint8_t> saved(first, first + width);
  return ordered(state, "DRM fill", {}, {{bytes, Mode::write, false}},
                 [destination = std::move(destination), saved = std::move(saved), expected](Arguments&) {
    destination.fill(saved.data(), saved.size(), expected);
  });
}

Command Bridge::prefetch(Region region, Domain where) const {
  const auto& state = checked(*this, region);
  impl::page_extent(region);
  impl::resident_domain(where);
  return ordered(state, "DRM prefetch", {}, {}, [region = std::move(region), where](Arguments&) {
    region.prefetch(where);
  });
}

Command Bridge::discard(Region region, std::uint64_t expected) const {
  const auto& state = checked(*this, region);
  impl::page_extent(region);
  return ordered(state, "DRM discard", {}, {}, [region = std::move(region), expected](Arguments&) {
    region.discard(expected);
  });
}

Command Bridge::execute(Program program, Budget budget) const {
  const auto& state = *Access::state(*this);
  require(Access::state(program)->lease == state.lease, Code::wrong_context,
          "DRM program belongs to another lease");
  impl::validate_budget(budget);
  const auto cost = program.cost();
  Resources external;
  require(cost.read_bytes <= SIZE_MAX && cost.written_bytes <= SIZE_MAX, Code::out_of_range,
          "DRM profile byte count overflow");
  if (cost.read_bytes) {
    external.push_back({static_cast<std::size_t>(cost.read_bytes), Mode::read, false});
  }
  if (cost.written_bytes) {
    external.push_back({static_cast<std::size_t>(cost.written_bytes), Mode::write, false});
  }
  return ordered(state, "DRM queue program", {}, std::move(external),
                 [program = std::move(program), budget](Arguments&) {
    program.run(budget).check();
  });
}

CacheBridge::CacheBridge(Bridge bridge)
  : bridge_(std::move(bridge)) {
  Access::state(bridge_);
}

Command CacheBridge::advise(Region region, Advice advice, std::uint64_t expected) const {
  const auto& state = checked(bridge_, region);
  impl::page_extent(region);
  impl::encode(advice);
  return ordered(state, "DRM page advice", {}, {},
                 [cache = impl::CacheAccess::cache(state), region = std::move(region),
                  advice, expected](Arguments&) {
    cache.advise(region, advice, expected);
  });
}

Command CacheBridge::evict(Region region, std::uint64_t expected) const {
  const auto& state = checked(bridge_, region);
  impl::page_extent(region);
  return ordered(state, "DRM page eviction", {}, {},
                 [cache = impl::CacheAccess::cache(state), region = std::move(region),
                  expected](Arguments&) {
    cache.evict(region, expected);
  });
}

Command CacheBridge::trim(Pressure pressure) const {
  const auto& state = *Access::state(bridge_);
  impl::encode(pressure, false);
  return ordered(state, "DRM memory pressure", {}, {},
                 [cache = impl::CacheAccess::cache(state), pressure](Arguments&) {
    cache.trim(pressure);
  });
}

Command CacheBridge::fill(Region destination, const void* pattern, std::size_t width,
                          std::uint64_t expected) const {
  const auto& state = checked(bridge_, destination);
  const auto bytes = destination.size();
  impl::validate_pattern(bytes, pattern, width);
  const auto* first = static_cast<const std::uint8_t*>(pattern);
  std::vector<std::uint8_t> saved(first, first + width);
  return ordered(state, "DRM paged fill", {}, {{bytes, Mode::write, false}},
                 [cache = impl::CacheAccess::cache(state), destination = std::move(destination),
                  saved = std::move(saved), expected](Arguments&) {
    cache.fill(destination, saved.data(), saved.size(), expected);
  });
}

} // namespace aigpu::b2::drm
