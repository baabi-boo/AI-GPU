// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_cache.hpp>
#include <aigpu/graph.hpp>

namespace aigpu::b2::drm {
namespace impl {
struct PagePlan;
struct PageSchedule;
}

/// Software queue packet limits. Pages count distinct managed backing
/// pages per packet, independently of residency or virtual aliases.
struct PacketLimits {
  std::uint32_t pages = DRM_AIGPU_SERVICE_PAGES;
  std::uint32_t bytes = DRM_AIGPU_COPY_MAX;
  std::uint32_t commands = 65536;
};

enum class PacketKind : std::uint8_t { copy, signal };

struct PagePacket {
  PacketKind kind;
  std::size_t destination_offset;
  std::size_t source_offset;
  std::size_t bytes;
  std::uint32_t source_pages;
  std::uint32_t destination_pages;
  std::uint32_t shared_pages;

  std::uint32_t pages() const noexcept;
};

struct PageCost {
  std::size_t payload_bytes = 0;
  std::size_t queue_read_bytes = 0;
  std::size_t page_references = 0;
  std::uint32_t peak_pages = 0;
  std::uint32_t copies = 0;
  std::uint32_t signals = 0;
  std::uint32_t commands = 0;
  bool reverse = false;
};

struct BatchReport {
  int status = 0;
  std::size_t programs = 0;
  std::size_t complete = 0;
  std::size_t retired = 0;
  std::uint64_t service_count = 0;
  std::uint64_t read_bytes = 0;
  std::uint64_t written_bytes = 0;
  std::vector<Report> reports;

  void check() const;
};

/// Sequential programs over the same mapped operands. Each program
/// gets a new ring and the supplied budget. Submission is stopped on
/// the first error. A failed program may have a retired prefix.
class PageBatches final {
public:
  std::size_t size() const;
  Program program(std::size_t index) const;
  Cost cost() const;

  /// Hold the lease mutex across all component programs.
  BatchReport run(Budget per_program = {}) const;

  /// Append one ordered node per program. External synchronous users
  /// must keep conflicting work out of the entire graph's execution.
  std::vector<Node> append(Graph& graph, const Bridge& bridge, Budget per_program = {},
                           const std::vector<Node>& after = {}) const;
  Executable compile(const Bridge& bridge, Budget per_program = {}) const;

private:
  friend class PageMove;
  explicit PageBatches(std::shared_ptr<const impl::PageSchedule> state);
  std::shared_ptr<const impl::PageSchedule> state_;
};

/// Split copies at physical page boundaries when a packet would
/// exceed its working set. All operands must be mapped on one lease.
/// Linear moves support overlap even through two different mappings.
class PageMove final {
public:
  static PageMove copy(Region destination, Region source, PacketLimits limits = {});
  static PageMove blit(Box destination, Box source, std::size_t row_bytes, std::uint32_t rows,
                       std::uint32_t planes = 1, PacketLimits limits = {});
  static PageMove fill64(Region destination, std::uint64_t value, PacketLimits limits = {});

  PageCost cost() const;
  PagePacket packet(std::size_t index) const;
  /// Insert the entire move or fail without changing the encoder.
  void encode(Encoder& encoder, std::uint32_t lane) const;
  PageBatches batches(std::uint32_t lane, std::uint32_t packets = DRM_AIGPU_QUEUE_MAX) const;

private:
  explicit PageMove(std::shared_ptr<const impl::PagePlan> state);
  std::shared_ptr<const impl::PagePlan> state_;
};

} // namespace aigpu::b2::drm
