// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_checkpoint.hpp>

namespace aigpu::b2::drm {

namespace impl {
struct JournalState;
}

/// Bound the serialized archives retained in memory. The interval
/// limits the number of dependent deltas following a full checkpoint.
struct Retention {
  std::size_t bytes = 128U << 20;
  std::size_t entries = 16;
  std::size_t max_deltas = 7;
  ImageLimits image;
};

struct Revision {
  std::uint64_t number;
  std::uint64_t dependency; // predecessor for a delta, zero for a full checkpoint
  std::uint32_t checksum;   // checksum of the expanded checkpoint
  std::size_t bytes;
  std::size_t expanded_bytes; // serialized size when materialized as a full checkpoint
  std::size_t depth;
};

struct History {
  std::uint64_t latest = 0;
  std::size_t retained_bytes = 0;
  std::vector<Revision> entries;
};

/// A bounded in-memory sequence of immutable checkpoints. Copies
/// share the same history. Revision numbers start at one. Readers
/// retain referenced archives through concurrent publication and
/// eviction. Writers use optimistic concurrency and may fail busy.
class Journal final {
public:
  explicit Journal(Retention policy = {});

  History history() const;
  Checkpoint read(std::uint64_t number = 0) const;
  /// Return the exact full or incremental archive for the named
  /// revision. Use the accompanying dependency to select the decoder.
  std::pair<Revision, std::vector<std::uint8_t>> export_record(std::uint64_t number = 0) const;

  /// A supplied expectation compares the latest revision, including
  /// zero for the empty journal. Retention evicts whole dependency groups.
  Revision append(const Checkpoint& checkpoint, std::optional<std::uint64_t> expected = {}) const;
  Revision append(const Delta& changes, std::uint64_t expected) const;

  /// Replace a revision with an independent full archive. Forget
  /// older entries, preserving the numbers and content of its suffix.
  void compact(std::uint64_t number) const;

  /// A graph command ordered with all other uses of this DRM lease.
  /// Binding guards compare at execution. Successful replay appends
  /// one revision. Failure leaves the journal unchanged by this command.
  Command capture(const Bridge& bridge, std::vector<Binding> bindings,
                  std::optional<std::uint64_t> expected = {}) const;

private:
  std::shared_ptr<impl::JournalState> state_;
};

} // namespace aigpu::b2::drm
