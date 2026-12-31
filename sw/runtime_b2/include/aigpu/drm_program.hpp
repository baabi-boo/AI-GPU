// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm.hpp>

namespace aigpu::b2::drm {

namespace impl {
struct Assembly;
struct ProgramState;
struct BridgeState;
}

enum class Compare : std::uint8_t { equal, at_least, greater, different };
enum class Scope : std::uint8_t { dma, gpu };

struct Box {
  Region region;
  std::size_t row_stride;
  std::size_t plane_stride;
};

struct Cost {
  std::uint64_t read_bytes = 0;
  std::uint64_t written_bytes = 0;
  std::uint32_t wire_bytes = 0;
  std::uint32_t padded_bytes = 0;
  std::uint32_t commands = 0;
  std::uint32_t submissions = 0;
  std::uint64_t lanes = 0;
};

struct Budget {
  std::uint32_t sweeps = 65536;
  std::uint32_t faults = 65536;
  std::uint64_t cookie = 0;
};

struct LaneResult {
  std::uint32_t lane = 0;
  std::uint32_t commands = 0;
  std::uint64_t attempts = 0;
  std::uint64_t completed = 0;
  std::uint64_t waits = 0;
  std::uint64_t misses = 0;
  std::uint64_t read_bytes = 0;
  std::uint64_t written_bytes = 0;
  int error = 0;
  std::optional<drm_aigpu_inspect> head;
};

/// A run returns the driver status and the observed completion prefix.
/// Queue snapshots can be unavailable if the context itself is lost.
struct Report {
  int status = 0;
  std::uint32_t sweeps = 0;
  std::uint32_t faults = 0;
  std::uint64_t revision = 0;
  std::uint64_t attempts = 0;
  std::uint64_t completed = 0;
  std::uint64_t read_bytes = 0;
  std::uint64_t written_bytes = 0;
  std::vector<LaneResult> lanes;

  void check() const;
};

/// Immutable prepacked queue batches with pinned operands. Every run
/// uses private temporary rings. A failure can follow retired commands.
class Program final {
public:
  Cost cost() const;
  Report run(Budget budget = {}) const;

private:
  friend class Encoder;
  friend class PageMove;
  friend struct impl::Access;
  explicit Program(std::shared_ptr<const impl::ProgramState> state);
  std::shared_ptr<const impl::ProgramState> state_;
};

/// Single-caller recording. Lanes are physical bit indices. Up to 256
/// commands per reserved lane. Finish takes an independent snapshot.
class Encoder final {
public:
  explicit Encoder(Lease lease);
  ~Encoder();
  Encoder(Encoder&&) noexcept;
  Encoder& operator=(Encoder&&) noexcept;
  Encoder(const Encoder&) = delete;
  Encoder& operator=(const Encoder&) = delete;

  /// Require an exact nonzero data version at execution, before any
  /// commands can retire. Repeating the same expectation is allowed.
  void expect(const Region& region, std::uint64_t version);
  void copy(std::uint32_t lane, Region destination, Region source);
  void blit(std::uint32_t lane, Box destination, Box source, std::size_t row_bytes,
            std::uint32_t rows, std::uint32_t planes = 1);
  void fill64(std::uint32_t lane, Region destination, std::uint64_t word);
  void signal(std::uint32_t lane, Region destination, std::uint64_t value);
  void wait(std::uint32_t lane, Region source, std::uint64_t target,
            Compare compare = Compare::equal);
  void fence(std::uint32_t lane, Scope scope);
  Program finish() const;

private:
  friend class PageMove;
  impl::Assembly& checked() const;
  std::unique_ptr<impl::Assembly> assembly_;
};

/// Host commands issued through bridges for the same lease share a
/// single scheduler ordering domain across all streams and graphs.
/// Synchronous operations outside that domain require caller ordering.
class Bridge final {
public:
  Bridge(const Stream& stream, Lease lease);
  Command upload(Region destination, b2::Buffer source, std::uint64_t expected = 0) const;
  Command download(b2::Buffer destination, Region source, std::uint64_t expected = 0) const;
  Command fill(Region destination, const void* pattern, std::size_t width,
               std::uint64_t expected = 0) const;
  Command prefetch(Region region, Domain where) const;
  Command discard(Region region, std::uint64_t expected = 0) const;
  Command execute(Program program, Budget budget = {}) const;

private:
  friend struct impl::Access;
  std::shared_ptr<impl::BridgeState> state_;
};

} // namespace aigpu::b2::drm
