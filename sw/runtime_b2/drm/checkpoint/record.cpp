// SPDX-License-Identifier: Apache-2.0
#include "journal.hpp"
#include "archive.hpp"

namespace aigpu::b2::drm::impl {

std::uint64_t Records::latest() const {
  return entries.empty() ? 0 : entries.back().revision.number;
}

std::size_t Records::index(std::uint64_t number) const {
  auto last = latest();
  if (!number) {
    number = last;
  }
  require(number && number <= last && last - number < entries.size(),
          Code::out_of_range, "missing DRM journal revision");
  return entries.size() - 1 - static_cast<std::size_t>(last - number);
}

void Records::remove(std::size_t count) {
  for (std::size_t i = 0; i < count; ++i) {
    retained -= entries[i].revision.bytes;
  }
  entries.erase(entries.begin(), entries.begin() + count);
}

Checkpoint Records::read(std::uint64_t number, ImageLimits limits) const {
  auto last = index(number);
  auto first = last - entries[last].revision.depth;
  const auto& full = *entries[first].data;
  auto result = Checkpoint::decode(full.data(), full.size(), limits);
  for (auto i = first + 1; i <= last; ++i) {
    const auto& bytes = *entries[i].data;
    result = result.apply(Delta::decode(bytes.data(), bytes.size(), limits), limits);
  }
  return result;
}

static Entry full(const Checkpoint& checkpoint, std::uint64_t number) {
  auto data = std::make_shared<const Bytes>(checkpoint.encode());
  Revision revision{number, 0, checksum(*data), data->size(), data->size(), 0};
  return {revision, std::move(data)};
}

void Records::insert(Entry next, const Retention& policy, const Checkpoint& checkpoint) {
  auto excess = [&] {
    return entries.size() >= policy.entries || next.revision.bytes > policy.bytes - retained;
  };
  // Only evict a full frame along with every dependent delta. A new
  // delta would lose its own base when we reach the final such group.
  while (excess()) {
    std::size_t group = 1;
    while (group < entries.size() && entries[group].revision.dependency) {
      ++group;
    }
    if (group == entries.size() && next.revision.dependency) {
      next = full(checkpoint, next.revision.number);
    }
    remove(group);
  }
  retained += next.revision.bytes;
  entries.push_back(std::move(next));
}

void Records::compact(std::uint64_t number, const Retention& policy) {
  auto position = index(number);
  auto selected = entries[position].revision;
  if (selected.dependency) {
    auto image = read(number, policy.image);
    entries[position] = full(image, selected.number);
  }
  remove(position);
  retained -= selected.bytes;
  require(entries.front().revision.bytes <= policy.bytes - retained,
          Code::out_of_memory, "DRM journal compaction exceeds budget");
  retained += entries.front().revision.bytes;
  for (std::size_t i = 1; i < entries.size() && entries[i].revision.dependency; ++i) {
    entries[i].revision.depth = i;
  }
}

JournalState::JournalState(Retention value)
  : policy(value) {
  require(policy.entries && policy.entries <= 1024 && policy.bytes && policy.max_deltas <= 1023,
          Code::invalid_argument, "invalid DRM journal retention");
}

Records JournalState::snapshot(std::optional<std::uint64_t> expected) const {
  Lock lock(mutex);
  require(!expected || records.latest() == *expected, Code::busy, "stale DRM journal revision");
  return records;
}

void JournalState::publish(Records next, const Records& previous) {
  Lock lock(mutex);
  // Compaction preserves the tail number. Compare the prefix too so
  // a concurrent append cannot resurrect entries it has forgotten.
  require(records.latest() == previous.latest() && records.entries.size() == previous.entries.size(),
          Code::busy, "concurrent DRM journal publication");
  std::swap(records, next);
}

Revision JournalState::append(const Checkpoint& checkpoint, const Records& previous,
                              const Checkpoint* base, const Delta* delta) {
  const auto& image = *valid(checkpoint.state_, "empty DRM checkpoint");
  auto size = image.extent();
  check_counts(image.views.size(), image.blocks.size(), size, policy.image);
  require(size <= policy.bytes, Code::out_of_memory, "DRM checkpoint exceeds journal budget");
  require(previous.latest() < UINT64_MAX, Code::out_of_range, "exhausted DRM journal sequence");
  auto number = previous.latest() + 1;
  Entry entry{};
  std::optional<Delta> calculated;
  if (base && previous.entries.back().revision.depth < policy.max_deltas
      && compatible(*base->state_, image)) {
    if (!delta) {
      calculated = checkpoint.since(*base);
      delta = &*calculated;
    }
    if (delta->size() < size) {
      entry.data = std::make_shared<const Bytes>(delta->encode());
      entry.revision = {number, previous.latest(), delta->result_checksum(), entry.data->size(),
                        size, previous.entries.back().revision.depth + 1};
    }
  }
  if (!entry.data) {
    entry = full(checkpoint, number);
  }
  Records next = previous;
  next.insert(std::move(entry), policy, checkpoint);
  auto result = next.entries.back().revision;
  publish(std::move(next), previous);
  return result;
}

} // namespace aigpu::b2::drm::impl
