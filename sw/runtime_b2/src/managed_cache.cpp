// SPDX-License-Identifier: Apache-2.0
#include "managed_internal.hpp"

#include <sys/mman.h>

#include <cstring>
#include <numeric>
#include <tuple>

namespace aigpu::b2::detail {

namespace {

std::size_t page_count(std::size_t bytes, std::size_t page_size) noexcept {
  return (bytes - 1) / page_size + 1;
}

std::size_t granularity(std::size_t bytes, const ManagedOptions& options) {
  require(bytes > 0, Code::invalid_argument, "empty managed allocation");
  require(bytes <= static_cast<std::size_t>(std::numeric_limits<std::ptrdiff_t>::max()),
          Code::out_of_range, "managed allocation too large");
  const auto size = options.page_size;
  require(size >= Slab::alignment && (size & (size - 1)) == 0,
          Code::invalid_argument, "managed page size must be a power of two of at least 256 bytes");
  require(options.resident_limit >= size && options.resident_limit % size == 0,
          Code::invalid_argument, "managed resident limit must be a positive page multiple");
  require(page_count(bytes, size) <= 1048576, Code::out_of_range, "too many managed pages");
  return size;
}

} // namespace

HostStore::HostStore(std::size_t size)
    : size(size) {
  auto* mapping = ::mmap(nullptr, size, PROT_READ | PROT_WRITE, MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
  require(mapping != MAP_FAILED, Code::out_of_memory, "cannot reserve managed host storage");
  data = static_cast<std::uint8_t*>(mapping);
}

HostStore::~HostStore() {
  ::munmap(data, size);
}

PageCache::PageCache(std::shared_ptr<Pool> pool, std::size_t bytes, const ManagedOptions& options)
    : pool_(std::move(pool))
    , page_size_(granularity(bytes, options))
    , capacity_(std::min(page_count(bytes, page_size_), options.resident_limit / page_size_))
    , store_(bytes)
    , pages_(page_count(bytes, page_size_)) {
  resident_.reserve(capacity_);
  stats_.pages = pages_.size();
}

std::size_t PageCache::page_bytes(std::size_t index) const noexcept {
  return std::min(page_size_, store_.size - page_size_ * index);
}

std::uint8_t* PageCache::host(std::size_t index) const noexcept {
  return store_.data + index * page_size_;
}

std::uint8_t* PageCache::current(std::size_t index) const noexcept {
  const auto& page = pages_[index];
  return page.resident() ? data(page.slot) : host(index);
}

PageInterval PageCache::interval(ManagedRange range) const noexcept {
  return {range.offset / page_size_, page_count(range.offset + range.size, page_size_)};
}

ManagedStats PageCache::stats() const noexcept {
  return stats_;
}

std::vector<PageInfo> PageCache::describe(PageInterval interval) const {
  std::vector<PageInfo> result;
  result.reserve(interval.size());
  for (auto i = interval.begin; i < interval.end; ++i) {
    const auto& page = pages_[i];
    const auto location = page.resident() ? Location::pool : Location::backing;
    result.push_back({i * page_size_, page_bytes(i), location, page.dirty, page.advice, page.touched});
  }
  return result;
}

void PageCache::touch(std::size_t index) noexcept {
  pages_[index].touched = ++clock_;
}

void PageCache::writeback(std::size_t index) noexcept {
  auto& page = pages_[index];
  if (page.dirty) {
    std::memcpy(host(index), data(page.slot), page_bytes(index));
    page.dirty = false;
    --stats_.dirty_pages;
    ++stats_.writebacks;
  }
}

Buffer PageCache::evict(std::size_t index) noexcept {
  writeback(index);
  ++stats_.evictions;
  --stats_.resident_pages;
  return std::move(pages_[index].slot);
}

void PageCache::compact() noexcept {
  auto last = std::remove_if(resident_.begin(), resident_.end(), [&](auto index) {
    return !pages_[index].resident();
  });
  resident_.erase(last, resident_.end());
}

void PageCache::flush(PageInterval interval, bool drop) noexcept {
  bool evicted = false;
  for (auto i = interval.begin; i < interval.end; ++i) {
    if (drop && pages_[i].resident()) {
      evict(i);
      evicted = true;
    } else {
      writeback(i);
    }
  }
  if (evicted) {
    compact();
  }
}

std::uint8_t* PageCache::map(ManagedRange range, Mode mode) {
  const auto view = interval(range);
  // Writeable host views can change a partial page. Preserve untouched bytes first.
  flush(view, mode != Mode::read);
  for (auto i = view.begin; i < view.end; ++i) {
    touch(i);
  }
  ++stats_.host_mappings;
  stats_.mapped = true;
  return store_.data + range.offset;
}

void PageCache::unmap() noexcept {
  stats_.mapped = false;
}

void PageCache::advise(PageInterval interval, Advice advice) noexcept {
  if (advice.preferred == Preference::backing) {
    flush(interval, true);
  }
  for (auto i = interval.begin; i < interval.end; ++i) {
    pages_[i].advice = advice;
  }
}

bool PageCache::colder(std::size_t left, std::size_t right) const noexcept {
  auto key = [&](std::size_t index) {
    const auto& page = pages_[index];
    const auto preferred = page.advice.preferred;
    return std::make_tuple(preferred != Preference::backing, preferred == Preference::pool,
                           page.advice.read_mostly, page.touched, index);
  };
  return key(left) < key(right);
}

void PageCache::populate(const std::vector<std::size_t>& wanted) {
  std::vector<std::size_t> missing;
  for (auto index : wanted) {
    if (!pages_[index].resident()) {
      missing.push_back(index);
    }
  }
  if (missing.empty()) {
    return;
  }
  const auto unused = capacity_ - resident_.size();
  const auto allocate = std::min(unused, missing.size());
  const auto recycle = missing.size() - allocate;
  std::vector<std::size_t> victims;
  if (recycle) {
    for (auto index : resident_) {
      if (!std::binary_search(wanted.begin(), wanted.end(), index)) {
        victims.push_back(index);
      }
    }
    require(victims.size() >= recycle, Code::internal_error, "insufficient eviction candidates");
    std::partial_sort(victims.begin(), victims.begin() + recycle, victims.end(),
                      [&](auto a, auto b) { return colder(a, b); });
  }

  // Acquire all new slots before changing a page or flushing a dirty victim.
  std::vector<Buffer> slots;
  slots.reserve(missing.size());
  for (std::size_t i = 0; i < allocate; ++i) {
    slots.push_back(Access::buffer(pool_->allocate(page_size_)));
  }
  for (std::size_t i = 0; i < recycle; ++i) {
    slots.push_back(evict(victims[i]));
  }
  if (recycle) {
    compact();
  }
  for (std::size_t i = 0; i < missing.size(); ++i) {
    const auto index = missing[i];
    auto& page = pages_[index];
    page.slot = std::move(slots[i]);
    std::memcpy(data(page.slot), host(index), page_bytes(index));
    resident_.push_back(index);
    ++stats_.page_ins;
    ++stats_.resident_pages;
  }
  stats_.peak_resident_pages = std::max(stats_.peak_resident_pages, stats_.resident_pages);
}

void PageCache::prefetch(PageInterval interval, Location target) {
  if (target == Location::backing) {
    flush(interval, true);
    return;
  }
  require(interval.size() <= capacity_, Code::out_of_memory, "prefetch exceeds resident capacity");
  std::vector<std::size_t> pages(interval.size());
  std::iota(pages.begin(), pages.end(), interval.begin);
  populate(pages);
  for (auto index : pages) {
    touch(index);
  }
}

PageCache::Selection PageCache::select(PageInterval interval, bool read) const {
  Selection result;
  for (auto i = interval.begin; i < interval.end; ++i) {
    if (pages_[i].resident()) {
      ++result.hits;
    } else {
      ++result.misses;
    }
  }

  auto& wanted = result.wanted;
  wanted.reserve(std::min(capacity_, interval.size()));
  for (auto preference : {Preference::pool, Preference::automatic}) {
    for (auto i = interval.begin; i < interval.end && wanted.size() < capacity_; ++i) {
      if (pages_[i].advice.preferred == preference) {
        wanted.push_back(i);
      }
    }
  }
  if (read && wanted.size() < capacity_) {
    const auto ahead = pages_[interval.end - 1].advice.read_ahead;
    const auto extra = std::min(ahead, pages_.size() - interval.end);
    for (std::size_t i = 0; i < extra && wanted.size() < capacity_; ++i) {
      const auto index = interval.end + i;
      if (pages_[index].advice.preferred != Preference::backing) {
        wanted.push_back(index);
        result.read_ahead += !pages_[index].resident();
      }
    }
  }
  std::sort(wanted.begin(), wanted.end());
  return result;
}

void PageCache::prepare(ManagedRange range, Transfer& transfer) {
  const auto view = interval(range);
  auto selection = select(view, transfer.mode != Mode::write);
  populate(selection.wanted);
  stats_.demand_hits += selection.hits;
  stats_.demand_misses += selection.misses;
  stats_.read_ahead_pages += selection.read_ahead;
  for (auto i = view.begin; i < view.end; ++i) {
    touch(i);
  }
  if (transfer.mode != Mode::write) {
    visit(range, [&](std::size_t, const std::uint8_t* bytes, std::size_t offset, std::size_t count) {
      std::memcpy(transfer.bytes.data() + offset, bytes, count);
    });
  }
}

void PageCache::commit(ManagedRange range, const Transfer& transfer) noexcept {
  if (transfer.mode == Mode::read) {
    return;
  }
  visit(range, [&](std::size_t index, std::uint8_t* bytes, std::size_t offset, std::size_t count) {
    std::memcpy(bytes, transfer.bytes.data() + offset, count);
    auto& page = pages_[index];
    if (page.resident() && !page.dirty) {
      page.dirty = true;
      ++stats_.dirty_pages;
    }
  });
}

} // namespace aigpu::b2::detail
