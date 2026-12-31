// SPDX-License-Identifier: Apache-2.0
#include "journal.hpp"

namespace aigpu::b2::drm {

using impl::require;
using impl::valid;

Journal::Journal(Retention policy)
  : state_(std::make_shared<impl::JournalState>(policy)) {
}

History Journal::history() const {
  const auto& state = *valid(state_, "empty DRM journal");
  impl::Lock lock(state.mutex);
  History result;
  result.latest = state.records.latest();
  result.retained_bytes = state.records.retained;
  result.entries.reserve(state.records.entries.size());
  for (const auto& entry : state.records.entries) {
    result.entries.push_back(entry.revision);
  }
  return result;
}

Checkpoint Journal::read(std::uint64_t number) const {
  const auto& state = *valid(state_, "empty DRM journal");
  return state.snapshot({}).read(number, state.policy.image);
}

std::pair<Revision, impl::Bytes> Journal::export_record(std::uint64_t number) const {
  const auto& state = *valid(state_, "empty DRM journal");
  auto records = state.snapshot({});
  const auto& entry = records.entries[records.index(number)];
  return {entry.revision, *entry.data};
}

Revision Journal::append(const Checkpoint& checkpoint, std::optional<std::uint64_t> expected) const {
  auto& state = *valid(state_, "empty DRM journal");
  auto previous = state.snapshot(expected);
  std::optional<Checkpoint> base;
  if (!previous.entries.empty() && previous.entries.back().revision.depth < state.policy.max_deltas) {
    base = previous.read(0, state.policy.image);
  }
  return state.append(checkpoint, previous, base ? &*base : nullptr, nullptr);
}

Revision Journal::append(const Delta& changes, std::uint64_t expected) const {
  auto& state = *valid(state_, "empty DRM journal");
  auto previous = state.snapshot(expected);
  auto base = previous.read(expected, state.policy.image);
  auto result = base.apply(changes, state.policy.image);
  return state.append(result, previous, &base, &changes);
}

void Journal::compact(std::uint64_t number) const {
  auto& state = *valid(state_, "empty DRM journal");
  auto previous = state.snapshot({});
  auto next = previous;
  next.compact(number, state.policy);
  state.publish(std::move(next), previous);
}

Command Journal::capture(const Bridge& bridge, std::vector<Binding> bindings,
                         std::optional<std::uint64_t> expected) const {
  const auto& state = *impl::Access::state(bridge);
  const auto& journal = *valid(state_, "empty DRM journal");
  auto lease = impl::Access::lease(state);
  auto limits = journal.policy.image;
  require(!bindings.empty(), Code::invalid_argument, "empty DRM journal capture");
  impl::check_counts(bindings.size(), 0, 0, limits);
  std::vector<const impl::Object*> objects;
  std::size_t bytes = 0;
  for (const auto& binding : bindings) {
    const auto* object = impl::Access::object(binding.region).get();
    require(object->lease == state.lease, Code::wrong_context, "foreign DRM journal capture");
    if (std::find(objects.begin(), objects.end(), object) == objects.end()) {
      bytes = detail::checked_add(bytes, object->storage);
      objects.push_back(object);
    }
  }
  impl::check_counts(bindings.size(), bytes / impl::block_size, 0, limits);
  return detail::Access::controlled(Kind::host, "DRM journal capture", {},
                                    [self = *this, lease, bindings = std::move(bindings),
                                     limits, expected](Arguments&) {
    self.append(Checkpoint::capture(lease, bindings, limits), expected);
  }, {state.ordering, true}, {{bytes, Mode::read, false}});
}

} // namespace aigpu::b2::drm
