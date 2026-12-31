// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/managed.hpp>
#include "internal.hpp"

#include <mutex>

namespace aigpu::b2::detail {

struct ManagedRange {
  std::size_t offset;
  std::size_t size;
};

struct PageInterval {
  std::size_t begin;
  std::size_t end;

  std::size_t size() const noexcept {
    return end - begin;
  }

  bool contains(std::size_t page) const noexcept {
    return page >= begin && page < end;
  }
};

class HostStore final {
public:
  explicit HostStore(std::size_t size);
  HostStore(const HostStore&) = delete;
  HostStore& operator=(const HostStore&) = delete;
  ~HostStore();

  const std::size_t size;
  std::uint8_t* data;
};

class PageCache final {
public:
  PageCache(std::shared_ptr<Pool> pool, std::size_t bytes, const ManagedOptions& options);

  PageInterval interval(ManagedRange range) const noexcept;
  ManagedStats stats() const noexcept;
  std::vector<PageInfo> describe(PageInterval interval) const;

  std::uint8_t* map(ManagedRange range, Mode mode);
  void unmap() noexcept;
  void advise(PageInterval interval, Advice advice) noexcept;
  void prefetch(PageInterval interval, Location target);
  void flush(PageInterval interval, bool evict) noexcept;
  void prepare(ManagedRange range, Transfer& transfer);
  void commit(ManagedRange range, const Transfer& transfer) noexcept;

private:
  struct Page {
    Buffer slot;
    Advice advice{};
    std::uint64_t touched = 0;
    bool dirty = false;

    bool resident() const noexcept {
      return slot.size() != 0;
    }
  };

  struct Selection {
    std::vector<std::size_t> wanted;
    std::size_t misses = 0;
    std::size_t hits = 0;
    std::size_t read_ahead = 0;
  };

  std::size_t page_bytes(std::size_t index) const noexcept;
  std::uint8_t* host(std::size_t index) const noexcept;
  std::uint8_t* current(std::size_t index) const noexcept;
  void touch(std::size_t index) noexcept;
  void writeback(std::size_t index) noexcept;
  Buffer evict(std::size_t index) noexcept;
  void compact() noexcept;
  void populate(const std::vector<std::size_t>& wanted);
  Selection select(PageInterval interval, bool read) const;
  bool colder(std::size_t left, std::size_t right) const noexcept;

  template <typename Visitor>
  void visit(ManagedRange range, Visitor visitor) const noexcept {
    const auto pages = interval(range);
    std::size_t cursor = range.offset;
    for (std::size_t i = pages.begin; i < pages.end; ++i) {
      const auto in_page = cursor % page_size_;
      const auto remaining = range.offset + range.size - cursor;
      const auto count = std::min(remaining, page_size_ - in_page);
      visitor(i, current(i) + in_page, cursor - range.offset, count);
      cursor += count;
    }
  }

  const std::shared_ptr<Pool> pool_;
  const std::size_t page_size_;
  const std::size_t capacity_;
  HostStore store_;
  std::vector<Page> pages_;
  std::vector<std::size_t> resident_;
  std::uint64_t clock_ = 0;
  ManagedStats stats_;
};

class ManagedState final {
public:
  ManagedState(const Stream& stream, std::size_t bytes, const ManagedOptions& options);
  std::vector<PageInfo> describe(ManagedRange range) const;
  ManagedStats stats() const;
  std::uint8_t* map(ManagedRange range, Mode mode);
  void unmap() noexcept;
  void advise(ManagedRange range, Advice advice);
  void prefetch(ManagedRange range, Location target);
  void flush(ManagedRange range);
  void access(ManagedRange range, Mode mode, const ManagedFunction& function, Arguments& buffers);

  const std::shared_ptr<const Domain> domain;

private:
  void check_idle() const;

  const Stream stream_;
  mutable std::mutex mutex_;
  PageCache cache_;
  bool executing_ = false;
};

} // namespace aigpu::b2::detail
