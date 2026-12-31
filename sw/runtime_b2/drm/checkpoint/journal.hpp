// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"
#include <aigpu/drm_journal.hpp>

namespace aigpu::b2::drm::impl {

struct Entry {
  Revision revision;
  std::shared_ptr<const Bytes> data;
};

struct Records {
  std::size_t retained = 0;
  std::vector<Entry> entries;

  std::size_t index(std::uint64_t number) const;
  std::uint64_t latest() const;
  void remove(std::size_t count);
  Checkpoint read(std::uint64_t number, ImageLimits limits) const;
  void insert(Entry next, const Retention& policy, const Checkpoint& checkpoint);
  void compact(std::uint64_t number, const Retention& policy);
};

struct JournalState {
  explicit JournalState(Retention policy);
  Records snapshot(std::optional<std::uint64_t> expected) const;
  void publish(Records next, const Records& previous);
  Revision append(const Checkpoint& checkpoint, const Records& previous,
                  const Checkpoint* base, const Delta* delta);

  const Retention policy;
  mutable std::mutex mutex;
  Records records;
};

} // namespace aigpu::b2::drm::impl
